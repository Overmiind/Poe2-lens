"""Values the Expedition rewards in the "Runeshape Combinations" window (on the left; the rune journal opens the same
window).

Pipeline:
1. Capture the ``expedition_list`` ROI; if the picture has not changed (hash), return the previous result without OCR.
2. Find the rows: dark text on light parchment plates (``segment_dark_rows``). The window title is in a handwritten font
   and changes with the tab, so "the window is open" means "a row like Nx Name or a known item was found".
3. OCR every row in single-line mode + a cache by row hash.
4. Parse "Nx Name" -> MarketService -> unit * count.
5. Render: a badge to the right of the window next to the row, a gold frame on the most expensive one.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import config
from core.geometry import Rect
from modules.base import ModuleContext, Tick, VisionModule
from pricing import ru_client
from pricing.market_service import PriceResult, best_known
from pricing.text_normalize import parse_item_line
from ui.draw_items import Badge, DrawItem, FrameBox, ModuleOutput
from vision.detectors import segment_dark_rows
from vision.ocr_engine import OcrEngine, Prep

log = logging.getLogger(__name__)


@dataclass(slots=True)
class RewardRow:
    rect: Rect               # client area coordinates
    text: str
    price: PriceResult | None
    count_known: bool = True   # "Nx" was not read: the total is unknown
    is_reward: bool = False    # looks like a reward row, not a random pattern of the scene


class ExpeditionModule(VisionModule):
    name = "expedition"
    setting = "enable_expedition"
    on_demand = True
    hint_text = "Press {key} to see the prices"
    WINDOW_RIGHT = 32              # from the list to the right edge of the window, px 1080p
    LINE_H = 48                    # row height for OCR: the native size of PP-OCR models (RapidOCR)

    def __init__(self, ctx: ModuleContext):
        super().__init__(ctx)
        s = ctx.settings
        self.idle_interval = 1.0 / max(0.5, s.idle_fps)
        self.active_interval = 1.0 / max(1.0, s.active_fps)
        self._list_key: bytes | None = None
        self._rows: list[RewardRow] = []
        self._had_output = False
        self._hint_key: bytes | None = None

    # ---------------------------------------------------------------------------
    def process(self, tick: Tick) -> ModuleOutput | None:
        items: list[DrawItem] = []
        list_r = self.roi(tick, "expedition_list")
        lf = tick.grab(list_r)
        if lf is None:
            return None
        key = OcrEngine.image_key(lf.image, "exp-list")
        if key != self._list_key or not self.ctx.market.ready:
            self._rows = self.scan_rows(lf.image, list_r, tick)
            self._list_key = key if self.ctx.market.ready else None
        self.active = any(r.is_reward for r in self._rows)
        self.debug_rect(items, list_r, f"expedition list: {len(self._rows)} rows" if self.active else "expedition: -")
        if not self.active:
            if self._had_output or self.ctx.debug:
                self._had_output = False
                return self.output(items)
            return None
        items.extend(self.render(self._rows, list_r, tick))
        self._had_output = True
        return self.output(items, marks=self.marks(lf, (r.rect for r in self._rows if r.is_reward)))

    def hint_place(self, tick: Tick) -> tuple[int, int, str] | None:
        """The window title cannot be read, so "open" means two reward rows among the first five."""
        list_r = self.roi(tick, "expedition_list")
        lf = tick.grab(list_r)
        if lf is None:
            return None
        key = OcrEngine.image_key(lf.image, "exp-hint")
        if key == self._hint_key:                 # this picture was already checked: not our window
            return None
        rows = self.scan_rows(lf.image, list_r, tick, limit=5)
        if sum(r.is_reward for r in rows) < 2:
            self._hint_key = key
            return None
        return list_r.x2 + tick.scaler.px(self.WINDOW_RIGHT), rows[0].rect.center[1], "left-center"

    # ---------------------------------------------------------------------------
    def scan_rows(self, img, list_r: Rect, tick: Tick, limit: int | None = None) -> list[RewardRow]:
        """CV segmentation -> row-by-row OCR without a detector (~20–50 times faster than full OCR of the list).
        Every row is cached by hash, so when the list scrolls or one row is highlighted, only that row is recognized."""
        sc = tick.scaler
        ocr = self.ctx.row_ocr or self.ctx.ocr
        rows: list[RewardRow] = []
        for band in segment_dark_rows(img, sc.scale * sc.ui_scale)[:limit]:
            half = sc.px(13)                      # the crop height is constant, it does not follow the letters of the row
            cy = band.y + band.h // 2
            crop = Rect(band.x - sc.px(12), cy - half, band.w + sc.px(24), 2 * half).crop(img)
            text = ocr.read_text(crop, Prep.DARK, scale=self.LINE_H / (2 * half), line=True)
            rows.append(self._row(band.translate(list_r.x, list_r.y), text.replace("\n", " ")))
        rows.sort(key=lambda r: r.rect.y)
        if log.isEnabledFor(logging.DEBUG):
            for r in rows:
                log.debug("expedition row %r -> %s", r.text, r.price)
        return rows

    def _row(self, rect: Rect, text: str) -> RewardRow:
        parsed = parse_item_line(ru_client.item_line(text))
        price = self.ctx.market.get_price(parsed.name, parsed.count, parsed.level) if parsed else None
        # gems have no "Nx" in the row, their count is always 1
        known = parsed.count_read or parsed.level is not None if parsed else True
        reward = parsed is not None and (parsed.count_read or bool(price and price.found))
        return RewardRow(rect, text, price, known, reward)

    def render(self, rows: list[RewardRow], list_r: Rect, tick: Tick) -> list[DrawItem]:
        sc = tick.scaler
        market = self.ctx.market
        priced = [r for r in rows if r.price and r.price.found]
        best = best_known(priced, lambda r: r.price, lambda r: r.count_known)
        out: list[DrawItem] = []
        right = list_r.x2 + sc.px(self.WINDOW_RIGHT)
        font = sc.px(15)
        for r in rows:
            cy = r.rect.y + r.rect.h // 2
            if r.price and r.price.found:
                is_best = r is best and len(priced) > 1
                out.append(Badge(right, cy, market.label(r.price, r.count_known), _icon(r.price, market),
                                 "left-center", font, highlight=is_best,
                                 dim=r.price.confidence < 90 or not r.count_known or market.is_stale(r.price)))
                if is_best:
                    band = Rect(list_r.x - sc.px(4), r.rect.y - sc.px(5), list_r.w + sc.px(8), r.rect.h + sc.px(10))
                    out.append(FrameBox(band, config.COLOR_GOLD, sc.px(2), glow=True))
            elif self.ctx.debug:
                out.append(Badge(right, cy, "?", "none", "left-center", font, dim=True))
            self.debug_rect(out, r.rect, r.text[:40], "#FF6060")
        return out


def _icon(price: PriceResult, market) -> str:
    return market.currency_for(price.total_ex)
