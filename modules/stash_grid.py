"""Stash Grid Overlay: highlights the cell of the item from a trade request.

The position in the whisper "left 7, top 3" counts from 1. A regular tab is 12x12, a quad one is 24x24 (a coordinate >
12 always means quad). It is drawn as a layer of the transparent overlay (without a separate window) and goes out after
``ttl`` seconds.

The place of the grid is taken from the screen if the stash is already open (``found``): a row of tabs inside a folder
moves it down. If it is closed, the place comes from the settings.
"""
from __future__ import annotations

from core.geometry import Rect, UIScaler
from ui.draw_items import FrameBox, Grid, ModuleOutput


def stash_highlight(scaler: UIScaler, grid_roi, tab: str, left: int, top: int, quad: bool | None = None,
                    ttl: float = 20.0, found: tuple[Rect, int] | None = None) -> ModuleOutput:
    area: Rect = found[0] if found else scaler.to_px(grid_roi)
    if quad is None:
        quad = left > 12 or top > 12 or (found is not None and found[1] == 24)
    n = 24 if quad else 12
    cw, ch = area.w / n, area.h / n
    cell = Rect(int(area.x + (left - 1) * cw), int(area.y + (top - 1) * ch), int(round(cw)), int(round(ch)))
    label = f'{tab}  ({left}, {top})' if tab else f"({left}, {top})"
    return ModuleOutput("stash_grid", [Grid(area, n, n, label=label),
                                       FrameBox(cell.inflate(2), "#FFD700", 3, glow=True)], ttl)


def clear() -> ModuleOutput:
    return ModuleOutput("stash_grid", [])
