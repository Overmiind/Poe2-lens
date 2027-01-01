"""What the open stash tab is worth (Alt+S): a price on every cell, the total of the tab and of all viewed ones.

1. Trigger: the gold "Stash" plate above the left panel.
2. Items are found by the dark blue background (``vision.stash``), so the layout of the special tabs (currency,
   essences, runes, Abyss…) does not have to be known and a new tab works by itself.
3. The name comes from the icon (``IconMatcher.match_slot``), the stack from the digits (``SlotDigits``), the price from
   poe.ninja.

What is not visible on the screen is not made up: "≥" means several items share the picture and the cheapest one is
taken; "×?" means the stack was not read and the total includes one piece; gear and uniques are not valued.

PoE 2 has no public stash API, so only the open tab is read, and only when the hotkey is pressed.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

import cv2
import numpy as np
from rapidfuzz import fuzz

import config
from core.geometry import Rect
from modules.base import ModuleContext, Tick, VisionModule
from pricing import ru_client
from pricing.market_service import PriceResult
from pricing.text_normalize import normalize_name
from ui.draw_items import Badge, DrawItem, ModuleOutput, PriceList
from ui.i18n import tr
from vision.detectors import find_stash_grid
from vision.ocr_engine import OcrEngine, Prep, luminance_max
from vision.stash import CELL, SlotDigits, find_items

log = logging.getLogger(__name__)

@dataclass(slots=True)
class StashItem:
    rect: Rect                          # client coordinates
    names: tuple[str, ...]              # several: one picture for all of them; empty: not recognized
    count: int = 1
    count_known: bool = True
    price: PriceResult | None = None
    at_least: bool = False              # the real price is not lower than this one

    @property
    def value(self) -> float:
        return self.price.total_ex if self.price else 0.0


@dataclass(slots=True)
class TabValue:
    strip: np.ndarray                   # strip of tab headers: the selected one looks different
    names: frozenset
    value: float
    at_least: bool


@dataclass
class StashTotals:
    """The total of the tabs viewed in a row. Viewing a tab again replaces its previous value."""

    KEEP_S = 600.0                      # this long without new views, and the count starts over
    SAME_STRIP = 1.2                    # on screenshots: the same tab is up to 0.5, a neighbouring one from 1.8

    tabs: list[TabValue] = field(default_factory=list)
    seen: float = 0.0

    @staticmethod
    def strip(img: np.ndarray) -> np.ndarray:
        return cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (48, 6), interpolation=cv2.INTER_AREA).astype(np.float32)

    def _same(self, a: TabValue, b: TabValue) -> bool:
        if np.abs(a.strip - b.strip).mean(axis=0).max() > self.SAME_STRIP:
            return False
        # the rune tab has several pages under one header: they hold different items
        smaller = min(len(a.names), len(b.names))
        return smaller == 0 or len(a.names & b.names) >= 0.4 * smaller

    def add(self, tab: TabValue, now: float) -> None:
        if now - self.seen > self.KEEP_S:
            self.tabs.clear()
        self.seen = now
        self.tabs = [t for t in self.tabs if not self._same(t, tab)] + [tab]

    @property
    def value(self) -> float:
        return sum(t.value for t in self.tabs)

    @property
    def at_least(self) -> bool:
        return any(t.at_least for t in self.tabs)


class StashValueModule(VisionModule):
    name = "stash"
    setting = "enable_stash"
    on_demand = True
    hotkey_only = True                  # the tab changes with every hover: it is not read in the background
    clear_on_input = True               # click or Esc: the tab may have changed, the price tags go out
    hint_text = "Press {key} to see the prices"

    TITLE = Rect(270, 45, 125, 50)      # where the word is on the plate, px 1080p from the top left corner
    SAME_WORD = 0.6                     # on screenshots: the stash is from 0.74, other windows up to 0.46
    AREA = Rect(0, 86, 672, 760)        # from the tab headers to the bottom of the tallest tab
    TABS = Rect(16, 75, 633, 67)        # tab headers: the regular row and the row inside a folder
    LIST_AT = (690, 110)                # where the summary goes: to the right of the panel
    ROWS = 8
    QUAD_SURE = 0.84                    # digits in 24x24 are half the size: read only the clear ones

    def __init__(self, ctx: ModuleContext):
        super().__init__(ctx)
        self.digits = SlotDigits(config.TEMPLATES_DIR / "digits")
        self.totals = StashTotals()
        self._word = cv2.imread(str(config.TEMPLATES_DIR / "titles" / "stash.png"), cv2.IMREAD_GRAYSCALE)
        self._title: tuple[bytes, bool] = (b"", False)

    @staticmethod
    def _px(r: Rect, k: float) -> Rect:
        return Rect.from_xyxy(r.x * k, r.y * k, r.x2 * k, r.y2 * k)

    def is_open(self, tick: Tick) -> bool:
        """The word "Stash" on the plate, compared with a sample: OCR reads the decorative font only now and then. In
        another language the word differs, and there OCR reads it."""
        k = tick.scaler.scale * tick.scaler.ui_scale
        f = tick.grab(self._px(self.TITLE, k))
        if f is None:
            return False
        key = OcrEngine.image_key(f.image, "stash-title")
        if key != self._title[0]:
            g = cv2.cvtColor(cv2.resize(f.image, (self.TITLE.w, self.TITLE.h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            found = float(cv2.matchTemplate(g, self._word, cv2.TM_CCOEFF_NORMED).max()) >= self.SAME_WORD
            if not found and ru_client.tables() is not None:
                text = self.ctx.ocr.read_text(f.image, Prep.DARK, scale=1.5, line=True)
                found = fuzz.partial_ratio("тайник", text.lower()) >= 75
            self._title = (key, found)
        return self._title[1]

    def hint_place(self, tick: Tick) -> tuple[int, int, str] | None:
        k = tick.scaler.scale * tick.scaler.ui_scale
        return (int(self.LIST_AT[0] * k), int(self.LIST_AT[1] * k), "left-center") if self.is_open(tick) else None

    def process(self, tick: Tick) -> ModuleOutput | None:
        self.active = self.is_open(tick)
        if not self.active:
            return ModuleOutput(self.name, [])
        k = tick.scaler.scale * tick.scaler.ui_scale
        area = self._px(self.AREA, k).clamp_to(tick.client.w, tick.client.h)
        frame = tick.grab(Rect(0, 0, area.x2, area.y2))
        if frame is None:
            return None
        items, big = self.scan(frame.image, area, k)
        for it in items:
            self.appraise(it)
        tab = TabValue(StashTotals.strip(self._px(self.TABS, k).crop(frame.image)),
                       frozenset(n for it in items for n in it.names[:1]), sum(it.value for it in items),
                       any(it.price and (it.at_least or not it.count_known) for it in items))
        self.totals.add(tab, time.monotonic())
        covered = tick.cursor is not None and area.contains(*tick.cursor)
        log.info("stash tab: %d items, %d not recognised, %d larger, %d stacks not read, %.1f ex",
                 len(items), sum(not it.names for it in items), len(big), sum(not it.count_known for it in items), tab.value)
        return self.output(self.render(items, len(big), tab, k, covered), ttl=3.0,
                           marks=self.marks(frame, [self._px(self.TITLE, k), *(it.rect for it in items)]))

    # reading ----------------------------------------------------------------------
    def scan(self, img: np.ndarray, area: Rect, k: float) -> tuple[list[StashItem], list[Rect]]:
        """(1x1 items, larger items). img starts at the top left corner of the window."""
        grid = find_stash_grid(img, k)
        quad = grid is not None and grid[1] == 24
        part = area.crop(img)
        if quad:                                               # the cells are half the size: read them enlarged
            part = cv2.resize(part, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        slots, big = find_items(part, CELL * k)
        place = lambda r: (Rect(r.x // 2, r.y // 2, r.w // 2, r.h // 2) if quad else r).translate(area.x, area.y)
        matcher, out = self.ctx.icon_matcher, []
        for r in slots:
            crop = r.crop(part)
            if crop.size == 0 or np.percentile(luminance_max(crop), 95) < 80:
                continue                                       # a backdrop without an item
            found = matcher.match_slot(crop) if matcher is not None else None
            count, known = self.digits.read_at(part, r, CELL * k, self.QUAD_SURE if quad else 0.0)
            out.append(StashItem(place(r), found[0] if found else (), count, known))
        return out, [place(r) for r in big]

    def _price(self, name: str, count: int) -> PriceResult | None:
        """The name is known exactly, so a similar one will not do: "Lesser Charging Rune" is not "Charging Rune".
        Icon file names only lack colons and brackets."""
        p = self.ctx.market.get_price(name, count, fuzzy=False)
        if not p.found:
            letters = lambda s: re.sub(r"[^a-z0-9]", "", normalize_name(s))
            p = self.ctx.market.get_price(name, count)
            if not p.found or letters(p.name) != letters(name):
                return None
        return p

    def appraise(self, it: StashItem) -> None:
        prices = [p for p in (self._price(n, it.count) for n in it.names) if p is not None]
        if prices:
            it.price = min(prices, key=lambda p: p.total_ex)
            it.at_least = len(prices) < len(it.names) or max(p.total_ex for p in prices) > it.price.total_ex

    # output -----------------------------------------------------------------------
    def _number(self, value: float) -> str:
        return self.ctx.market.format_ex(value, hint=False).rsplit(" ", 1)[0]

    def render(self, items: list[StashItem], big: int, tab: TabValue, k: float, covered: bool) -> list[DrawItem]:
        market, out = self.ctx.market, []
        priced = [it for it in items if it.price]
        for it in priced:
            text = ("≥" if it.at_least else "") + self._number(it.value) + ("" if it.count_known else " ×?")
            out.append(Badge(it.rect.x, it.rect.y2, text, market.currency_for(it.value), "left-bottom", max(9, round(11 * k)),
                             highlight=bool(market.div_in_ex) and it.value >= market.div_in_ex,
                             dim=not it.count_known or market.is_stale(it.price)))
        groups: dict[str, list] = {}
        for it in priced:
            g = groups.setdefault(it.price.name if len(it.names) == 1 else " / ".join(it.names[:2]), [0, 0.0, False])
            g[0], g[1], g[2] = g[0] + it.count, g[1] + it.value, g[2] or it.at_least or not it.count_known
        money = lambda v, least: ("≥ " if least else "") + market.format_ex(v)
        cost = lambda v, least: ("≥ " if least else "") + market.format_ex(v, hint=False)
        rows = [(f"{n}× {name}" if len(name) <= 40 else f"{n}× {name[:39]}…", cost(v, least), market.currency_for(v))
                for name, (n, v, least) in sorted(groups.items(), key=lambda g: -g[1][1])[:self.ROWS]]
        notes = []
        if len(self.totals.tabs) > 1:
            notes.append(tr("Tabs viewed: {n}, in total {sum}", n=len(self.totals.tabs),
                            sum=money(self.totals.value, self.totals.at_least)))
        unread = sum(not it.count_known for it in priced)
        if unread:
            notes.append(tr("Stack size not read: {n} (counted as one)", n=unread))
        skipped = len(items) - len(priced) + big
        if skipped:
            notes.append(tr("Without a price: {n}", n=skipped))
        if covered:
            notes.append(tr("Move the cursor off the stash: a tooltip hides items"))
        x, y = (int(v * k) for v in self.LIST_AT)
        out.append(PriceList(x, y, tr("Tab: {sum}", sum=money(tab.value, tab.at_least)), tuple(rows), tuple(notes),
                             max(11, round(13 * k))))
        return out
