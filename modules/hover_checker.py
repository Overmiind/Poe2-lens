"""Price of the item under the cursor.

Main mode (CV), when the cursor has stopped (debounce ~130 ms):
1. capture a vertical strip around the cursor (the tooltip may be above, below or beside it);
2. find the tooltip header, the plate with the name between two long lines;
3. OCR of the header + ~3 rows below it (Stack Size, Level);
4. MarketService -> a badge under the tooltip header (or to the right of it).
The name that was found is published to the ``ctx.publish_hover`` bus: Ritual/inventory remember the icon of the cell
under the cursor (self-learning).

The exact price by item text (Ctrl+C) is in the price check window, ``modules/price_check.py``.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import numpy as np

import config
from core.geometry import Rect
from modules.base import ModuleContext, Tick, VisionModule
from pricing import ru_client
from pricing.market_service import MarketService, PriceResult
from pricing.text_normalize import parse_level, parse_stack_size
from ui.draw_items import Badge, DrawItem, ModuleOutput
from vision.detectors import find_tooltip_headers, segment_rows
from vision.ocr_engine import Prep, luminance_max

log = logging.getLogger(__name__)


class HoverChecker(VisionModule):
    name = "hover"
    setting = "enable_hover"
    on_demand = True
    cursor_bound = True

    def __init__(self, ctx: ModuleContext):
        super().__init__(ctx)
        self._last_serial = -1
        self.badge_position = ctx.settings.hover_badge_position

    def due(self, tick: Tick) -> bool:
        return tick.resting and tick.cursor is not None and tick.rest_serial != self._last_serial

    def process(self, tick: Tick) -> ModuleOutput | None:
        self._last_serial = tick.rest_serial
        sc = tick.scaler
        cx, cy = tick.cursor
        half_w = sc.px(760)
        region = Rect(cx - half_w, 0, half_w * 2, tick.client.h).clamp_to(tick.client.w, tick.client.h)
        frame = tick.grab(region)
        if frame is None:
            return None
        items: list[DrawItem] = []
        self.debug_rect(items, region, "hover search", "#FF4040")
        local_cursor = (cx - region.x, cy - region.y)
        header, info, price = None, None, None
        for h in find_tooltip_headers(frame.image, local_cursor, sc.scale * sc.ui_scale)[:self.MAX_HEADERS]:
            h_info = self._read_header(frame.image, h, sc)
            self.debug_rect(items, h.translate(region.x, region.y), f"header: {h_info.name[:24]}", "#FFFF00")
            h_price = h_info.lookup(self.ctx.market) if h_info.name else None
            if header is None or (h_price is not None and h_price.found):
                header, info, price = h.translate(region.x, region.y), h_info, h_price
            if h_price is not None and h_price.found:
                break
        if header is None:
            return self.output(items, ttl=3.0) if self.ctx.debug else ModuleOutput(self.name, [])
        if price is None or not price.found:
            if self.ctx.debug:
                items.append(Badge(header.center[0], header.y2 + sc.px(2), f"? {info.name[:28]}", "none",
                                   "center-top", sc.px(13), dim=True))
            return self.output(items, ttl=30.0)

        cell = sc.px(config.CELL_SIZE_REF)
        self.ctx.publish_hover(price.name, Rect(cx - cell // 2, cy - cell // 2, cell, cell), frame)
        # everything except uniques can stack; if the size was not read, do not make up a total
        known = info.stack_read or bool(price.entry and price.entry.base)
        label = self.ctx.market.label(price, known)
        if price.count > 1:
            label += f"  ({self.ctx.market.format_ex(price.unit_ex, hint=False)} ea)"
        icon = self.ctx.market.currency_for(price.total_ex)
        stale = self.ctx.market.is_stale(price) or not known
        if self.badge_position == "right_of_header":
            b = Badge(header.x2 + sc.px(6), header.y + header.h // 2, label, icon, "left-center", sc.px(15), dim=stale)
        else:
            # on the separator line between the header and the stats, so the stats are not covered
            b = Badge(header.center[0], header.y2 - sc.px(9), label, icon, "center-top", sc.px(14), dim=stale)
        items.append(b)
        # the TTL is long: the cursor movement signal from the pipeline puts it out
        return self.output(items, ttl=30.0)


    MAX_HEADERS = 4            # header candidates to read: the price filters out the extra lines

    def _read_header(self, img, h: Rect, sc) -> "HoverInfo":
        """The name (and the base for uniques) between the header lines + the rows below (Stack Size, Level)."""
        inset, side = sc.px(4), int(h.w * 0.09)            # frame lines and the ornament at the edges
        inner = Rect(h.x + side, h.y + inset, h.w - 2 * side, h.h - 2 * inset)
        rows = [inner]
        if h.h >= sc.px(40):
            half = inner.h // 2
            rows = [Rect(inner.x, inner.y, inner.w, half), Rect(inner.x, inner.y + half, inner.w, inner.h - half)]
        head = [self._line(img, r) for r in rows]
        body_r = Rect(inner.x, h.y2 + sc.px(3), inner.w, sc.px(100)).clamp_to(img.shape[1], img.shape[0])
        body = body_r.crop(img)
        lines = [self._line(body, Rect(0, b.y, body_r.w, b.h).inflate(0, sc.px(3)))
                 for b in segment_rows(body, min_h=sc.px(8), max_h=sc.px(40), text_thr=110, merge_gap=sc.px(3))[:4]]
        # Stack Size is always the first row below the header; it is read separately because segmentation sometimes
        # glues it to bright items showing through the tooltip
        lines.insert(0, self._line(img, Rect(inner.x, h.y2 + sc.px(5), inner.w, sc.px(26))))
        return HoverInfo.from_ocr([ru_client.item_line(h) for h in head], ru_client.tooltip_text("\n".join(lines)))

    def _line(self, img, r: Rect) -> str:
        """One row of light text in the middle of the tooltip: the crop is narrowed to the letters. Outer groups
        separated by a wide gap are inventory items behind the semi-transparent background."""
        crop = r.crop(img)
        if crop.size == 0:
            return ""
        bright = luminance_max(crop) > 125
        cols = np.flatnonzero(bright.sum(axis=0) >= 2)
        if cols.size:
            pad, mid = crop.shape[0] // 2, crop.shape[1] / 2
            groups = np.split(cols, np.flatnonzero(np.diff(cols) > crop.shape[0] * 0.9) + 1)
            g = min(groups, key=lambda c: max(c[0] - mid, mid - c[-1], 0))
            crop = crop[:, max(0, g[0] - pad):g[-1] + pad]
        return self.ctx.ocr.read_text(crop, Prep.GRAY, scale=max(1.0, 48 / crop.shape[0]), line=True).replace("\n", " ").strip()


# ---------------------------------------------------------------------------
@dataclass(slots=True)
class HoverInfo:
    name: str
    base: str = ""
    count: int = 1
    level: int | None = None
    rarity: str = ""
    candidates: list[str] = field(default_factory=list)
    stack_read: bool = False

    @staticmethod
    def from_ocr(head_lines: list[str], body: str) -> "HoverInfo":
        head = [h.strip() for h in head_lines if h.strip()]
        name = head[0] if head else ""
        base = head[1] if len(head) > 1 else ""
        stack = parse_stack_size(body)
        level = parse_level(name) or parse_level(body)
        name = re.sub(r"\(\s*level.*?\)", "", name, flags=re.IGNORECASE).strip()
        cands = [c for c in (" ".join(head), name, base) if c]
        return HoverInfo(name, base, stack[0] if stack else 1, level, "", cands, stack is not None)

    def lookup(self, market: MarketService) -> PriceResult | None:
        if self.base:
            u = market.get_unique(self.name, self.base, fuzzy=True)
            if u.found:
                return u
        best: PriceResult | None = None
        for c in self.candidates:
            r = market.get_price(c, self.count, self.level)
            if r.found and (best is None or r.confidence > best.confidence):
                best = r
                if r.confidence >= 99:
                    break
        return best
