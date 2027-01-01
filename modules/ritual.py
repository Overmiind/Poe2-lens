"""Values the items on the Ritual altar (the "FAVOURS" window).

1. Trigger: the gold plate in the ``ritual_title`` strip with "Favours" on it (OCR), or the grid below it.
2. The 12x10 grid is at a constant distance from the plate; the exact place comes from the cell lines. 1x1 items (omens,
   currency) are searched by cells. The matcher does not recognize pieces of large uniques.
3. Name, tier and stack size: ``modules.cells``.
4. Render: a price tag in the bottom left corner of the cell + a gold frame on the most expensive one.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

from rapidfuzz import fuzz

import config
from core.geometry import Rect
from modules.base import ModuleContext, Tick, VisionModule
from modules.cells import CellReader
from pricing.market_service import PriceResult, best_known
from ui.draw_items import Badge, DrawItem, FrameBox, ModuleOutput
from vision.capture import Frame
from vision.detectors import find_gold_plates, has_grid
from vision.ocr_engine import OcrEngine, Prep

log = logging.getLogger(__name__)


@dataclass(slots=True)
class AltarItem:
    rect: Rect                 # client coordinates
    name: str | None
    count: int
    price: PriceResult | None
    source: str = ""           # memory | template | hover
    count_known: bool = True   # there are digits in the corner, but they were not read


class RitualModule(VisionModule):
    name = "ritual"
    setting = "enable_ritual"
    on_demand = True
    hint_text = "Press {key} to see the prices"

    def __init__(self, ctx: ModuleContext):
        super().__init__(ctx)
        s = ctx.settings
        self.idle_interval = 1.0 / max(0.5, s.idle_fps)
        self.active_interval = 1.0 / max(1.0, s.active_fps)
        self._title: tuple[bytes, Rect | None] = (b"", None)      # title strip hash -> plate
        self.cells = CellReader(ctx)
        self._items: list[AltarItem] = []
        self._grid_key: bytes | None = None
        self._lock = threading.Lock()
        self._had_output = False
        ctx.hover_listeners.append(self._on_hover)

    # -------------------------------------------------------------------------
    COLS, ROWS = 12, 10
    GRID_TOP = 267 - 152           # from the centre of the plate to the top of the grid, px 1080p

    def locate(self, tick: Tick) -> Rect | None:
        """The "Favours" plate in client area coordinates; None: the window is closed."""
        band = tick.grab(self.roi(tick, "ritual_title"))
        if band is None:
            return None
        key = OcrEngine.image_key(band.image, "ritual-title")
        if key == self._title[0]:
            return self._title[1]
        k = tick.scaler.scale * tick.scaler.ui_scale
        found = None
        for r in find_gold_plates(band.image, k):
            plate = r.translate(band.origin.x, band.origin.y)
            text = self.ctx.ocr.read_text(r.crop(band.image), Prep.DARK, scale=48 / max(1, r.h), line=True)
            # in another language the word differs: then the window is recognized by the 12x10 grid under the plate
            if (fuzz.partial_ratio("favours", text.lower()) >= 75 and len(text) >= 5) or self._grid_under(plate, tick):
                found = plate
                break
        self._title = (key, found)
        return found

    def grid_rect(self, plate: Rect, tick: Tick) -> Rect:
        sc = tick.scaler
        cell = sc.scale * config.CELL_SIZE_REF * sc.ui_scale
        cx, cy = plate.x + plate.w / 2, plate.y + plate.h / 2
        # with a gamepad and a mouse the plates differ in window height, not in the distance to the grid
        return Rect(int(round(cx - cell * self.COLS / 2)), int(round(cy + sc.px(self.GRID_TOP))),
                    int(round(cell * self.COLS)), int(round(cell * self.ROWS)))

    def _grid_under(self, plate: Rect, tick: Tick) -> bool:
        slack = tick.scaler.px(9)
        f = tick.grab(self.grid_rect(plate, tick).inflate(slack + 3))
        cell = tick.scaler.scale * config.CELL_SIZE_REF * tick.scaler.ui_scale
        return f is not None and has_grid(f.image, slack + 3, slack + 3, cell, self.COLS, self.ROWS, slack)

    def hint_place(self, tick: Tick) -> tuple[int, int, str] | None:
        plate = self.locate(tick)
        return (plate.x + plate.w // 2, plate.y2 + tick.scaler.px(10), "center-top") if plate else None

    def process(self, tick: Tick) -> ModuleOutput | None:
        items: list[DrawItem] = []
        plate = self.locate(tick)
        self.debug_rect(items, self.roi(tick, "ritual_title"), f"ritual title: {'OPEN' if plate else '-'}")
        if plate is None:
            self.active = False
            if self._had_output or self.ctx.debug:
                self._had_output = False
                return self.output(items)
            return None

        self.active = True
        slack = tick.scaler.px(9)
        area = self.grid_rect(plate, tick).inflate(slack + 3)
        gf, pf = tick.grab(area), tick.grab(plate)
        if gf is None:
            return None
        self.debug_rect(items, area, "ritual grid")
        key = OcrEngine.image_key(gf.image, "ritual-grid")
        if key != self._grid_key:
            scanned = self.scan(gf, tick, slack)
            with self._lock:
                self._items = scanned
            self._grid_key = key
        items.extend(self.render(tick))
        self._had_output = True
        # not the plate alone: the tooltip of an item in the top rows covers it
        return self.output(items, marks=self.marks(pf, [plate]) + self.marks(gf, [it.rect for it in self._items]))

    # -------------------------------------------------------------------------
    def scan(self, gf: Frame, tick: Tick, slack: int) -> list[AltarItem]:
        sc = tick.scaler
        cell = sc.scale * config.CELL_SIZE_REF * sc.ui_scale
        out: list[AltarItem] = []
        for r, it in self.cells.grid(gf.image, slack + 3, slack + 3, cell, self.COLS, self.ROWS, slack):
            price = self.ctx.market.get_price(it.name, it.count) if it.name else None
            out.append(AltarItem(r.translate(gf.origin.x, gf.origin.y), it.name, it.count, price, it.source, it.count_known))
        return out

    # learning from the tooltip --------------------------------------------------
    def _on_hover(self, name: str, cursor_cell: Rect, frame: Frame) -> None:
        if not self.active or self.ctx.icon_memory is None:
            return
        cx, cy = cursor_cell.center
        with self._lock:
            target = next((it for it in self._items if it.rect.contains(cx, cy)), None)
        if target is None or target.name == name or not self.cells.learnable(name):
            return
        # the icon is taken from the fresh hover frame (client area coordinates)
        img = frame.crop(target.rect)
        if img.size == 0:
            return
        self.ctx.icon_memory.remember(img, name)
        target.name, target.source = name, "hover"
        target.price = self.ctx.market.get_price(name, target.count)
        self._grid_key = None     # recalculate on the next tick
        self.cells.clear()
        log.info("Ritual: learned icon -> %s", name)

    # -------------------------------------------------------------------------
    def render(self, tick: Tick) -> list[DrawItem]:
        sc = tick.scaler
        with self._lock:
            items = list(self._items)
        priced = [i for i in items if i.price and i.price.found]
        best = best_known(priced, lambda i: i.price, lambda i: i.count_known)
        out: list[DrawItem] = []
        market = self.ctx.market
        for it in items:
            if it.price and it.price.found:
                hi = it is best and len(priced) > 1
                icon = market.currency_for(it.price.total_ex)
                out.append(Badge(it.rect.x + sc.px(2), it.rect.y2 - sc.px(2), market.label(it.price, it.count_known, hint=False),
                                 icon, "left-bottom", sc.px(11), highlight=hi,
                                 dim=not it.count_known or market.is_stale(it.price)))
                if hi:
                    out.append(FrameBox(it.rect.inflate(sc.px(2)), config.COLOR_GOLD, sc.px(2), glow=True))
            count = it.count if it.count_known else "?"
            self.debug_rect(out, it.rect, f"{it.name or '?'} x{count} [{it.source}]", "#FF5050")
        return out
