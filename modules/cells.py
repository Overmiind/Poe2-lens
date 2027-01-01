"""A 1x1 item in a grid cell (Ritual altar, inventory): name, tier and stack size.

Recognition, by priority:
  a) IconMemory (dHash of the icon): filled when the cursor hovers an item (tooltip -> name);
  b) IconMatcher: templates assets/templates/icons/<Name>.png; "Greater"/"Perfect" by the II/III in the corner.
Stack: the white digits in the top left corner are compared with samples (``vision.digits``). The result is cached by
the cell contents. The matcher does not recognize pieces of large items.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

import numpy as np

import config
from core.geometry import Rect
from vision.detectors import snap_grid
from vision.digits import StackReader
from vision.ocr_engine import OcrEngine, luminance_max


@dataclass(frozen=True, slots=True)
class CellItem:
    name: str | None
    count: int = 1
    count_known: bool = True   # there are digits in the corner, but they were not read
    source: str = ""           # memory | template


class CellReader:
    CACHE = 512

    def __init__(self, ctx):
        self.ctx = ctx
        self.stacks = StackReader(config.TEMPLATES_DIR / "digits")
        self._cache: dict[bytes, CellItem] = {}

    def clear(self) -> None:
        self._cache.clear()

    def grid(self, img: np.ndarray, x: float, y: float, cell: float, cols: int, rows: int,
             slack: int) -> Iterator[tuple[Rect, CellItem]]:
        """Non-empty cells of the grid whose top left corner is at (x, y) ± slack."""
        x0, y0 = snap_grid(img, x, y, cell, cols, rows, slack)
        for row in range(rows):
            for col in range(cols):
                r = Rect.from_xyxy(x0 + col * cell, y0 + row * cell, x0 + (col + 1) * cell, y0 + (row + 1) * cell)
                c = r.crop(img)
                if c.size and np.percentile(luminance_max(c), 95) >= 80:
                    yield r, self.read(c)

    def read(self, cell_img: np.ndarray) -> CellItem:
        key = OcrEngine.image_key(cell_img, "cell")
        item = self._cache.get(key)
        if item is None:
            name, source = self.identify(cell_img)
            item = CellItem(name, *self.stacks.read(cell_img), source) if name else CellItem(None)
            self._cache[key] = item
            if len(self._cache) > self.CACHE:
                self._cache.pop(next(iter(self._cache)))
        return item

    def identify(self, cell_img: np.ndarray) -> tuple[str | None, str]:
        mem, matcher = self.ctx.icon_memory, self.ctx.icon_matcher
        if mem is not None:
            n = mem.lookup(cell_img)
            # tiers share one picture: the memory keeps the last one seen, but the cell may hold another
            if n and not (matcher is not None and matcher.tiered(n)):
                return n, "memory"
        if matcher is not None and len(matcher):
            m = matcher.match(cell_img)
            if m:
                return m[0], "template"
        return None, ""

    def learnable(self, name: str) -> bool:
        """Whether the icon can be remembered under this name: items with levels and tiers share a picture."""
        matcher = self.ctx.icon_matcher
        return not (matcher is not None and matcher.tiered(name)) and self.ctx.market.get_price(name).level is None
