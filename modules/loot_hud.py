"""Live HUD: map timer, gold, experience, profit and the loot grid.

Data sources (no memory reading):
* Client.txt -> MapTimer (starts when a Map* zone is generated, pauses in the hideout/town, a new map = a new seed),
  character level;
* experience bar -> its fill share (CV); absolute experience if there is assets/data/xp_table.json ({"1": 0, "2": 525,
  ...}, total experience per level);
* gold -> the counter in the open inventory (``vision.digits``);
* loot, one of two sources (switched in the HUD menu):
  - ``LabelWatcher``: item labels on the ground, OCR of the plates (more often while Alt is held); a pickup = a click on
    the label + the label disappearing;
  - ``InventoryDiff``: a snapshot of the inventory in the hideout before the map and after coming back
    (``modules.cells``: 1x1 icons, tiers and stack sizes).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Callable

import config
from core.geometry import Rect
from core.log_watcher import AreaGenerated, Died, LevelUp, LogEvent, ZoneEntered
from modules.base import ModuleContext, Tick, VisionModule
from modules.cells import CellReader
from pricing import ru_client
from pricing.text_normalize import ParsedLine, lost_count, parse_item_line
from ui.draw_items import DebugRect, DrawItem, ModuleOutput
from vision.detectors import bar_fill_ratio, find_gold_plates, find_loot_labels, has_grid, plate_text
from vision.digits import read_number
from vision.ocr_engine import OcrEngine, Prep

log = logging.getLogger(__name__)


# ============================================================================ state
class MapTimer:
    """Map timer driven by Client.txt events (thread-safe)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.area_id = ""
        self.area_name = ""
        self.seed: int | None = None
        self.started_at: float | None = None
        self.accum = 0.0
        self.running = False
        self.maps_done = 0
        self.deaths = 0
        self.total = 0.0                 # total time on maps (without hideout and town)
        self.listeners: list[Callable[[str], None]] = []   # "map_start" | "map_pause" | "map_resume"

    def _emit(self, ev: str) -> None:
        for cb in self.listeners:
            try:
                cb(ev)
            except Exception:
                log.exception("timer listener failed")

    def on_area(self, ev: AreaGenerated) -> None:
        fire = None
        with self._lock:
            now = time.monotonic()
            if ev.is_map:
                if ev.seed != self.seed or ev.area_id != self.area_id:
                    if self.seed is not None:
                        self.maps_done += 1
                    if self.running:             # straight from one map to another
                        self.total += now - (self.started_at or now)
                    self.area_id, self.seed = ev.area_id, ev.seed
                    self.accum, self.started_at, self.running = 0.0, now, True
                    fire = "map_start"
                elif not self.running:
                    self.started_at, self.running = now, True
                    fire = "map_resume"
            elif ev.is_safe and self.running:
                self.accum += now - (self.started_at or now)
                self.total += now - (self.started_at or now)
                self.running, self.started_at = False, None
                fire = "map_pause"
        if fire:
            self._emit(fire)

    def on_zone_name(self, name: str) -> None:
        with self._lock:
            if self.running:
                self.area_name = name

    def elapsed(self) -> float:
        with self._lock:
            run = time.monotonic() - self.started_at if self.running and self.started_at else 0.0
            return self.accum + run

    def total_elapsed(self) -> float:
        with self._lock:
            run = time.monotonic() - self.started_at if self.running and self.started_at else 0.0
            return self.total + run


@dataclass
class LootEntry:
    name: str
    count: int = 0
    unit_ex: float = 0.0
    category: str = ""
    level: int | None = None         # gems of different levels are different entries with different prices
    at_least: bool = False           # the count of some pickups was not read: there are at least ``count`` of them

    @property
    def total_ex(self) -> float:
        return self.count * self.unit_ex


class LootLedger:
    def __init__(self, market):
        self.market = market
        self._lock = threading.Lock()
        self.entries: dict[str, LootEntry] = {}

    def add(self, raw_name: str, count: int = 1, level: int | None = None, count_known: bool = True) -> LootEntry | None:
        price = self.market.get_price(raw_name, count, level)
        name = price.name if price.found else raw_name
        key = f"{name} (Level {level})" if level is not None else name
        with self._lock:
            e = self.entries.setdefault(key, LootEntry(name, level=level))
            e.count += count
            e.at_least |= not count_known
            if price.found:
                e.unit_ex, e.category = price.unit_ex, price.category
            return e

    def replace(self, counts: dict[str, int]) -> None:
        with self._lock:
            self.entries.clear()
        for n, c in counts.items():
            if c > 0:
                self.add(n, c)

    def reprice(self) -> None:
        with self._lock:
            names = list(self.entries.values())
        for e in names:
            p = self.market.get_price(e.name, 1, e.level)
            if p.found:
                e.unit_ex = p.unit_ex

    def clear(self) -> None:
        with self._lock:
            self.entries.clear()

    def snapshot(self) -> list[LootEntry]:
        with self._lock:
            return sorted((replace(e) for e in self.entries.values()),
                          key=lambda e: e.total_ex, reverse=True)


class XpTracker:
    def __init__(self, table_path=config.DATA_DIR / "xp_table.json"):
        self.level: int | None = None
        self.start_level: int | None = None
        self.start_ratio: float | None = None
        self.ratio: float | None = None
        self.table: dict[int, int] = {}
        if table_path.exists():
            try:
                self.table = {int(k): int(v) for k, v in json.loads(table_path.read_text()).items()}
            except (OSError, ValueError):
                log.warning("xp_table.json invalid")

    def reset(self) -> None:
        self.start_level, self.start_ratio = self.level, self.ratio

    def update_ratio(self, r: float) -> None:
        self.ratio = r
        if self.start_ratio is None:
            self.start_ratio, self.start_level = r, self.level

    def _abs(self, level: int, ratio: float) -> float | None:
        if level not in self.table or level + 1 not in self.table:
            return None
        lo, hi = self.table[level], self.table[level + 1]
        return lo + ratio * (hi - lo)

    def gain(self) -> tuple[float | None, float]:
        """-> (absolute experience or None, % of the level)."""
        if self.ratio is None or self.start_ratio is None:
            return None, 0.0
        lvl_diff = (self.level or 0) - (self.start_level or self.level or 0)
        pct = (lvl_diff + self.ratio - self.start_ratio) * 100.0
        if self.level and self.start_level:
            a, b = self._abs(self.level, self.ratio), self._abs(self.start_level, self.start_ratio)
            if a is not None and b is not None:
                return a - b, pct
        return None, pct


@dataclass
class HudState:
    timer_s: float = 0.0
    map_name: str = ""
    running: bool = False
    gold_gain: int = 0
    xp_abs: float | None = None
    xp_pct: float = 0.0
    profit_ex: float = 0.0
    profit_div: float = 0.0
    per_hour_div: float = 0.0
    loot: list[LootEntry] = field(default_factory=list)
    source: str = "labels"
    status: str = ""
    div_in_ex: float = 0.0
    price: Callable[[float], tuple[str, str]] | None = None      # Ex -> (text, icon)


# ============================================================================ loot sources
@dataclass
class _Label:
    name: str
    count: int
    level: int | None
    rect: Rect               # client coordinates
    seen: float
    count_known: bool = True


class LabelWatcher:
    """Item labels on the ground.

    An item counts as picked up if its label was clicked (left button) and then disappeared within ~1.5 label heights
    during 3 s. Deduplication: the same (name, position ± tolerance) within 3 s is one label.
    """

    PICKUP_WINDOW = 3.0

    def __init__(self, ctx: ModuleContext, ledger: LootLedger):
        self.ctx = ctx
        self.ledger = ledger
        self.visible: list[_Label] = []
        self.pending: list[tuple[_Label, float]] = []
        self._last_click = 0.0
        self._ocr_cache: dict[bytes, ParsedLine | None] = {}

    def wants_fast(self, tick: Tick) -> bool:
        return tick.alt or bool(self.pending)

    def scan(self, tick: Tick, debug: list[DrawItem]) -> None:
        sc = tick.scaler
        roi = tick.scaler.to_px(self.ctx.settings.roi("loot_labels"))
        f = tick.grab(roi)
        if f is None:
            return
        now = tick.now
        labels: list[_Label] = []
        for r in find_loot_labels(f.image, sc.px(40), sc.px(14), sc.px(40)):
            crop = r.crop(f.image)
            key = OcrEngine.image_key(crop, "label")
            parsed = self._ocr_cache.get(key, ...)
            if parsed is ...:
                text = self.ctx.ocr.read_text(plate_text(crop), Prep.GRAY, scale=max(1.0, 48 / crop.shape[0]), line=True)
                parsed = self._ocr_cache[key] = parse_item_line(ru_client.item_line(text.replace("\n", " ")))
                if len(self._ocr_cache) > 2048:
                    self._ocr_cache.pop(next(iter(self._ocr_cache)))
            if parsed is None:
                continue
            price = self.ctx.market.get_price(parsed.name, 1, parsed.level)
            if not price.found:
                continue          # value only what exists on the market (filters out junk and OCR errors)
            known = parsed.count_read or not lost_count(parsed.name, price.name)
            client_r = r.translate(roi.x, roi.y)
            labels.append(_Label(price.name, parsed.count, parsed.level, client_r, now, known))
            if self.ctx.debug:
                debug.append(_dbg(client_r, f"{parsed.count if known else '?'}x {price.name}"))
        # clicks since the last scan (the pipeline catches them at 60 Hz): the label may already be gone by now, so the
        # labels of the last scan are searched too
        before, self.visible = self.visible, labels
        for t, pos in tick.clicks:
            if t <= self._last_click or pos is None:
                continue
            self._last_click = t
            cx, cy = pos
            hit = next((l for l in labels + before if l.rect.inflate(sc.px(4)).contains(cx, cy)), None)
            if hit and not any(_same(hit, p[0], sc.px(30)) for p in self.pending):
                self.pending.append((hit, t))

        still: list[tuple[_Label, float]] = []
        for lab, t0 in self.pending:
            present = any(l.name == lab.name and _near(l.rect, lab.rect, lab.rect.h * 1.5 + sc.px(20))
                          for l in labels)
            if not present and now - t0 > 0.25:
                self.ledger.add(lab.name, lab.count, lab.level, lab.count_known)
                log.info("Loot picked: %dx %s", lab.count, lab.name)
            elif now - t0 < self.PICKUP_WINDOW:
                still.append((lab, t0))
        self.pending = still


class InventoryDiff:
    """A snapshot of the inventory every time it is opened; the diff is "hideout before the map" -> "after". It
    counts the 1x1 items ``CellReader`` recognizes: currency, runes, omens."""

    PLATE_W, PLATE_H = (235, 290), (36, 54)        # the "Inventory" plate, px 1080p

    def __init__(self, ctx: ModuleContext, ledger: LootLedger):
        self.ctx = ctx
        self.ledger = ledger
        self.cells = CellReader(ctx)
        self.last_snapshot: Counter | None = None
        self.baseline: Counter | None = None
        self.unread: set[str] = set()              # items whose stack size was not read
        self._baseline_unread: set[str] = set()
        self.awaiting_after = False
        self._title: tuple[bytes, bool] = (b"", False)
        self._grid_key: bytes | None = None

    def on_timer_event(self, ev: str) -> None:
        if ev == "map_start":
            self.baseline, self._baseline_unread = self.last_snapshot, self.unread
            self.awaiting_after = False
        elif ev == "map_pause":
            self.awaiting_after = True

    def _grid(self, tick: Tick) -> tuple[Rect, float, int]:
        """(grid area with a margin, cell size, margin)."""
        sc = tick.scaler
        slack = sc.px(4)
        return (sc.to_px(self.ctx.settings.roi("inventory_grid")).inflate(slack + 3),
                sc.scale * config.CELL_SIZE_REF * sc.ui_scale, slack)

    def inventory_open(self, tick: Tick) -> bool:
        """The title plate is in its place and there are lines of a 12x5 grid below it. The word on the plate is not
        read, so the client language does not matter."""
        f = tick.grab(tick.scaler.to_px(self.ctx.settings.roi("inventory_title")))
        if f is None:
            return False
        key = OcrEngine.image_key(f.image, "inv-title")
        if key == self._title[0]:
            return self._title[1]
        k = tick.scaler.scale * tick.scaler.ui_scale
        opened = any(self.PLATE_W[0] * k <= r.w <= self.PLATE_W[1] * k and self.PLATE_H[0] * k <= r.h <= self.PLATE_H[1] * k
                     for r in find_gold_plates(f.image, k))
        if opened:
            area, cell, slack = self._grid(tick)
            g = tick.grab(area)
            opened = g is not None and has_grid(g.image, slack + 3, slack + 3, cell, config.INVENTORY_COLS,
                                                config.INVENTORY_ROWS, slack)
        self._title = (key, opened)
        return opened

    def scan(self, tick: Tick, debug: list[DrawItem], inv_open: bool) -> None:
        if not inv_open:
            return
        area, cell, slack = self._grid(tick)
        f = tick.grab(area)
        if f is None:
            return
        key = OcrEngine.image_key(f.image, "inv")
        if key == self._grid_key:
            return
        self._grid_key = key
        snap: Counter = Counter()
        unread: set[str] = set()
        for r, it in self.cells.grid(f.image, slack + 3, slack + 3, cell, config.INVENTORY_COLS, config.INVENTORY_ROWS, slack):
            if it.name:
                snap[it.name] += it.count
                if not it.count_known:
                    unread.add(it.name)
            if self.ctx.debug:
                debug.append(_dbg(r.translate(area.x, area.y), f"{it.name or '?'} x{it.count if it.count_known else '?'}"))
        self.last_snapshot, self.unread = snap, unread
        if self.awaiting_after and self.baseline is not None:
            # a difference with an unread stack is made up: such an item is not counted
            diff = {k: v for k, v in (snap - self.baseline).items() if k not in unread | self._baseline_unread}
            self.ledger.replace(diff)
            log.info("Inventory diff: %s%s", diff, f", stacks not read: {sorted(unread)}" if unread else "")


def _dbg(r: Rect, label: str) -> DebugRect:
    return DebugRect(r, label, "#FF4040")


def _near(a: Rect, b: Rect, tol: float) -> bool:
    (ax, ay), (bx, by) = a.center, b.center
    return abs(ax - bx) <= tol and abs(ay - by) <= tol


def _same(a: _Label, b: _Label, tol: float) -> bool:
    return a.name == b.name and _near(a.rect, b.rect, tol)


# ============================================================================ module
class LootHudModule(VisionModule):
    name = "loot_hud"
    setting = "enable_hud"
    idle_interval = 1.0
    active_interval = 0.25

    def __init__(self, ctx: ModuleContext, on_state: Callable[[HudState], None]):
        super().__init__(ctx)
        self.on_state = on_state
        self.timer = MapTimer()
        self.ledger = LootLedger(ctx.market)
        self.xp = XpTracker()
        self.labels = LabelWatcher(ctx, self.ledger)
        self.inventory = InventoryDiff(ctx, self.ledger)
        self.timer.listeners.append(self._on_timer)
        self.source = ctx.settings.loot_source
        self.gold_start: int | None = None
        self.gold_now: int | None = None
        self._gold_key: bytes | None = None
        self._last_xp = 0.0
        self._session_base = 0.0         # MapTimer.total_elapsed() at the start of the session
        ctx.market.on_update(lambda _snap: self.ledger.reprice())

    # log events (called from the watcher thread) -----------------------------------
    def on_log_event(self, ev: LogEvent) -> None:
        if isinstance(ev, AreaGenerated):
            self.timer.on_area(ev)
        elif isinstance(ev, ZoneEntered):
            self.timer.on_zone_name(ev.name)
        elif isinstance(ev, LevelUp):
            self.xp.level = ev.level
            if self.xp.start_level is None:
                self.xp.start_level = ev.level - 1 if self.xp.start_ratio is not None else ev.level
        elif isinstance(ev, Died):
            self.timer.deaths += 1

    def _on_timer(self, ev: str) -> None:
        self.inventory.on_timer_event(ev)
        if ev == "map_start":
            if self.source == "labels":
                self.ledger.clear()
            self.gold_start = self.gold_now
            self.xp.reset()
            self._session_base = self.timer.total_elapsed()

    def reset_session(self) -> None:
        self.ledger.clear()
        self.gold_start = self.gold_now
        self.xp.reset()
        self._session_base = self.timer.total_elapsed()

    def set_source(self, source: str) -> None:
        self.source = source
        self.ledger.clear()

    # scheduling: faster with Alt held / while waiting for a pickup -----------------
    def due(self, tick: Tick) -> bool:
        fast = self.source == "labels" and self.timer.running and self.labels.wants_fast(tick)
        interval = self.active_interval if fast else self.idle_interval
        return tick.now - self.last_run >= interval

    def process(self, tick: Tick) -> ModuleOutput | None:
        debug: list[DrawItem] = []
        sc = tick.scaler
        # experience: every 2 s, a bar 1–2 px high, takes microseconds
        if tick.now - self._last_xp > 2.0:
            self._last_xp = tick.now
            xr = sc.to_px(self.ctx.settings.roi("xp_bar"))
            xf = tick.grab(xr)
            if xf is not None:
                ratio = bar_fill_ratio(xf.image)
                if ratio is not None:
                    self.xp.update_ratio(ratio)
            self.debug_rect(debug, xr, f"xp {self.xp.ratio or 0:.3f}")

        inv_open = self.inventory.inventory_open(tick)
        if inv_open:
            self._read_gold(tick, debug)
        if self.source == "labels":
            if self.timer.running:
                self.labels.scan(tick, debug)
        else:
            self.inventory.scan(tick, debug, inv_open)

        self.on_state(self.build_state())
        return self.output(debug, ttl=3.0) if self.ctx.debug else None

    def _read_gold(self, tick: Tick, debug: list[DrawItem]) -> None:
        r = tick.scaler.to_px(self.ctx.settings.roi("inventory_gold"))
        f = tick.grab(r)
        if f is None:
            return
        self.debug_rect(debug, r, f"gold {self.gold_now}")
        key = OcrEngine.image_key(f.image, "gold")
        if key == self._gold_key:
            return
        self._gold_key = key
        v = read_number(self.ctx.ocr, f.image)
        if v is not None:
            self.gold_now = v
            if self.gold_start is None:
                self.gold_start = v

    def build_state(self) -> HudState:
        loot = self.ledger.snapshot()
        profit_ex = sum(e.total_ex for e in loot)
        div = self.ctx.market.div_in_ex or 0.0
        xp_abs, xp_pct = self.xp.gain()
        # only time on maps: hideout and town do not dilute the profit
        elapsed_h = max(1e-6, (self.timer.total_elapsed() - self._session_base) / 3600)
        profit_div = profit_ex / div if div else 0.0
        status = ""
        if not self.ctx.market.ready:
            status = "prices: loading…"
        elif self.source == "inventory_diff" and self.inventory.baseline is None:
            status = "open inventory in hideout before the map"
        return HudState(
            timer_s=self.timer.elapsed(), map_name=self.timer.area_name or self.timer.area_id,
            running=self.timer.running,
            gold_gain=(self.gold_now - self.gold_start) if self.gold_now is not None and self.gold_start is not None else 0,
            xp_abs=xp_abs, xp_pct=xp_pct, profit_ex=profit_ex, profit_div=profit_div,
            per_hour_div=profit_div / elapsed_h if elapsed_h > 0.02 else 0.0,
            loot=loot, source=self.source, status=status, div_in_ex=div,
            price=lambda ex: (self.ctx.market.format_ex(ex, hint=False), self.ctx.market.currency_for(ex)))
