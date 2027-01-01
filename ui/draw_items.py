"""Drawing primitives that the modules hand over to the overlay.

CV/OCR modules know nothing about Qt: they return a list of ``DrawItem`` in client area coordinates of the game window
(physical pixels). So the same result can be rendered both in the PySide6 overlay and to a PNG with OpenCV
(``ui/cv_preview.py``) for tests on screenshots.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from core.geometry import Rect


@dataclass(frozen=True, slots=True)
class Badge:
    """A dark plate with a currency icon and a price.

    align is the point of the badge that is tied to (x, y):
    ``right-center``  – right edge at x, vertical centre at y (to the left of a row);
    ``left-bottom``   – bottom left corner (a price tag in the corner of a cell);
    ``center-top``    – centre of the top edge (below the tooltip header);
    ``left-center``   – left edge, vertical centre (to the right of an object).
    """

    x: int
    y: int
    text: str
    icon: str = "exalted"          # exalted | divine | chaos | none
    align: str = "right-center"
    font_px: int = 16
    highlight: bool = False
    dim: bool = False              # low OCR confidence: a dimmed colour


@dataclass(frozen=True, slots=True)
class FrameBox:
    rect: Rect
    color: str = "#FFD700"
    width: int = 2
    glow: bool = True
    radius: int = 4


@dataclass(frozen=True, slots=True)
class DebugRect:
    rect: Rect
    label: str = ""
    color: str = "#FF2020"


@dataclass(frozen=True, slots=True)
class Grid:
    """Stash grid (Stash Grid Overlay): lines of cols x rows inside rect + labels."""

    rect: Rect
    cols: int
    rows: int
    color: str = "#7F7F7F"
    outline: str = "#C8AA6E"
    label: str = ""


@dataclass(frozen=True, slots=True)
class PriceList:
    """Stash tab summary: a title, "item, price" rows and notes. (x, y) is the top left corner."""

    x: int
    y: int
    title: str
    rows: tuple[tuple[str, str, str], ...] = ()       # (item, price, currency icon)
    notes: tuple[str, ...] = ()
    font_px: int = 14


DrawItem = Badge | FrameBox | DebugRect | Grid | PriceList


@dataclass(slots=True)
class ModuleOutput:
    module: str
    items: list[DrawItem] = field(default_factory=list)
    ttl_s: float = 1.5             # the layer goes out if the module has not updated it within ttl
    created: float = field(default_factory=time.monotonic)
    # pieces of the game window under the price tags: (place, snapshot). Gone from the screen: the window was closed,
    # the layer goes out (core.pipeline)
    marks: list = field(default_factory=list)

    @property
    def expired(self) -> bool:
        return time.monotonic() - self.created > self.ttl_s
