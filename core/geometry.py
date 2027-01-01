"""Geometry and ROI scaling.

All ROIs in the config are given in normalized coordinates (0.0–1.0) relative to a 16:9 reference canvas. The PoE2
interface scales with the window height and is centred horizontally (on ultrawide screens the side panels stick to the
edges), so every ROI has an anchor:

* ``center``  – the 16:9 canvas is centred in the window (centred windows: Expedition, Ritual);
* ``left``    – the canvas sticks to the left edge (inventory/stash on the left);
* ``right``   – the canvas sticks to the right edge (character inventory);
* ``stretch`` – the whole window (search over the entire screen);
* ``bottom``  – bottom of the window, stretched: the left edge is measured from the left edge of the window, the right
  one from the right edge (experience bar: longer on ultrawide, with the same margins).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

REF_W, REF_H = 1920, 1080


@dataclass(frozen=True, slots=True)
class Rect:
    """A rectangle in pixels (integer coordinates)."""

    x: int
    y: int
    w: int
    h: int

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2

    @property
    def area(self) -> int:
        return max(0, self.w) * max(0, self.h)

    def is_empty(self) -> bool:
        return self.w <= 0 or self.h <= 0

    def translate(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def inflate(self, dx: int, dy: int | None = None) -> "Rect":
        dy = dx if dy is None else dy
        return Rect(self.x - dx, self.y - dy, self.w + 2 * dx, self.h + 2 * dy)

    def intersect(self, other: "Rect") -> "Rect":
        x1, y1 = max(self.x, other.x), max(self.y, other.y)
        x2, y2 = min(self.x2, other.x2), min(self.y2, other.y2)
        return Rect(x1, y1, max(0, x2 - x1), max(0, y2 - y1))

    def clamp_to(self, width: int, height: int) -> "Rect":
        return self.intersect(Rect(0, 0, width, height))

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px < self.x2 and self.y <= py < self.y2

    def iou(self, other: "Rect") -> float:
        inter = self.intersect(other).area
        union = self.area + other.area - inter
        return inter / union if union else 0.0

    def crop(self, image: np.ndarray) -> np.ndarray:
        """Cuts the area out of an image (clipped to its bounds)."""
        r = self.clamp_to(image.shape[1], image.shape[0])
        return image[r.y:r.y2, r.x:r.x2]

    @staticmethod
    def from_xyxy(x1: float, y1: float, x2: float, y2: float) -> "Rect":
        return Rect(int(round(x1)), int(round(y1)), int(round(x2 - x1)), int(round(y2 - y1)))


@dataclass(frozen=True, slots=True)
class NormRect:
    """ROI in fractions of the 16:9 reference canvas."""

    x: float
    y: float
    w: float
    h: float
    anchor: str = "center"

    @staticmethod
    def from_ref_px(x: int, y: int, w: int, h: int, anchor: str = "center") -> "NormRect":
        """Convenience constructor from pixels of a 1920x1080 screenshot."""
        return NormRect(x / REF_W, y / REF_H, w / REF_W, h / REF_H, anchor)

    def to_list(self) -> list:
        return [round(self.x, 5), round(self.y, 5), round(self.w, 5), round(self.h, 5), self.anchor]


class UIScaler:
    """Converts normalized ROIs to pixels of the PoE2 window's client area."""

    def __init__(self, width: int, height: int, ui_scale: float = 1.0):
        self.width = width
        self.height = height
        self.ui_scale = ui_scale
        # The game interface grows with the window height: at 1920x1200 it is 1.11 times larger than at 1920x1080, and
        # the side panels stick to the edges (checked on 16:10 screenshots). Narrower than 16:10, it follows the width.
        self.scale = min(height / REF_H, width / (REF_H * 1.6))
        self.canvas_w = REF_W * self.scale
        self.canvas_h = REF_H * self.scale
        self.offset_y = (height - self.canvas_h) / 2

    def _origin(self, anchor: str) -> tuple[float, float]:
        if anchor == "left":
            return 0.0, self.offset_y
        if anchor == "right":
            return self.width - self.canvas_w, self.offset_y
        return (self.width - self.canvas_w) / 2, self.offset_y

    def to_px(self, nr: NormRect) -> Rect:
        if nr.anchor == "stretch":
            return Rect.from_xyxy(nr.x * self.width, nr.y * self.height,
                                  (nr.x + nr.w) * self.width, (nr.y + nr.h) * self.height)
        if nr.anchor == "bottom":
            return Rect.from_xyxy(nr.x * self.canvas_w, self.height - (1 - nr.y) * self.canvas_h,
                                  self.width - (1 - nr.x - nr.w) * self.canvas_w,
                                  self.height - (1 - nr.y - nr.h) * self.canvas_h)
        ox, oy = self._origin(nr.anchor)
        return Rect.from_xyxy(ox + nr.x * self.canvas_w, oy + nr.y * self.canvas_h,
                              ox + (nr.x + nr.w) * self.canvas_w, oy + (nr.y + nr.h) * self.canvas_h)

    def to_norm(self, r: Rect, anchor: str = "center") -> NormRect:
        """The inverse conversion, used by the calibration tool."""
        if anchor == "stretch":
            return NormRect(r.x / self.width, r.y / self.height, r.w / self.width, r.h / self.height, anchor)
        if anchor == "bottom":
            x, y = r.x / self.canvas_w, 1 - (self.height - r.y) / self.canvas_h
            return NormRect(x, y, 1 - (self.width - r.x2) / self.canvas_w - x, r.h / self.canvas_h, anchor)
        ox, oy = self._origin(anchor)
        return NormRect((r.x - ox) / self.canvas_w, (r.y - oy) / self.canvas_h,
                        r.w / self.canvas_w, r.h / self.canvas_h, anchor)

    def px(self, ref_pixels: float) -> int:
        """A size in 1080p pixels -> the current resolution (frame thickness, margins)."""
        return max(1, int(round(ref_pixels * self.scale * self.ui_scale)))
