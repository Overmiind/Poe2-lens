"""Base class of the modules and the shared service context."""
from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Iterable

from core.geometry import NormRect, Rect, UIScaler
from pricing.market_service import MarketService
from ui.draw_items import DebugRect, DrawItem, ModuleOutput
from vision.capture import Frame
from vision.ocr_engine import OcrEngine
from vision.templates import IconMatcher, IconMemory

log = logging.getLogger(__name__)

Grab = Callable[[Rect | None], Frame | None]


@dataclass(slots=True)
class Tick:
    """A snapshot of the input/window state at the moment a module task starts."""

    now: float
    client: Rect                       # client area of the game (screen px)
    scaler: UIScaler
    grab: Grab                         # captures a region of the client area
    cursor: tuple[int, int] | None = None   # cursor in client area coordinates
    resting: bool = False              # the cursor has been still for longer than the debounce
    rest_serial: int = 0               # grows with every new stop
    alt: bool = False
    lmb: bool = False
    ctrl: bool = False
    scan: bool = False                 # a single run by the scan hotkey
    clicks: tuple = ()                 # left clicks of the last 3 s: (time, cursor), noticed within 16 ms


@dataclass
class ModuleContext:
    ocr: OcrEngine
    market: MarketService
    settings: object
    icon_matcher: IconMatcher | None = None
    icon_memory: IconMemory | None = None
    debug: bool = False
    # reading ready-made rows on parchment (PP-OCR); None: the model is not loaded yet, ``ocr`` reads them
    row_ocr: OcrEngine | None = None
    # the "item recognized from its tooltip" bus (hover -> ritual / inventory diff)
    hover_listeners: list[Callable[[str, Rect, Frame], None]] = field(default_factory=list)

    def publish_hover(self, name: str, cell: Rect, frame: Frame) -> None:
        for cb in self.hover_listeners:
            try:
                cb(name, cell, frame)
            except Exception:
                log.exception("hover listener failed")


class VisionModule(ABC):
    name = "base"
    idle_interval = 0.5          # s, trigger check
    active_interval = 0.2        # s, while the module's window is open
    cursor_bound = False         # the result is valid only while the cursor stays still
    on_demand = False            # reads the screen: with scan_mode=hotkey, only by hotkey
    hotkey_only = False          # runs only by hotkey, even in background mode
    clear_on_input = False       # a click or Esc puts the layer out: the screen may already show something else
    hint_text = ""               # hint when the window is opened for the first time (modules.first_hints)
    setting = ""                 # the enable_* flag in the settings, read on the fly

    def __init__(self, ctx: ModuleContext):
        self.ctx = ctx
        self.active = False
        self.last_run = 0.0
        self.busy = False

    @property
    def enabled(self) -> bool:
        return not self.setting or bool(getattr(self.ctx.settings, self.setting))

    # scheduling ---------------------------------------------------------------
    def due(self, tick: Tick) -> bool:
        interval = self.active_interval if self.active else self.idle_interval
        return tick.now - self.last_run >= interval

    @abstractmethod
    def process(self, tick: Tick) -> ModuleOutput | None:
        """Runs in a worker. None means "leave the layer alone", an empty ModuleOutput clears it."""

    def hint_place(self, tick: Tick) -> tuple[int, int, str] | None:
        """The module's window is open: where to show the hint (x, y, align). Only a check, the contents are not
        read."""
        return None

    # helpers --------------------------------------------------------------------
    def roi(self, tick: Tick, name: str) -> Rect:
        nr: NormRect = self.ctx.settings.roi(name)
        return tick.scaler.to_px(nr)

    def debug_rect(self, items: list[DrawItem], r: Rect, label: str, color: str = "#FF2020") -> None:
        if self.ctx.debug:
            items.append(DebugRect(r, label, color))

    @staticmethod
    def marks(frame: Frame | None, rects: Iterable[Rect]) -> list:
        """Signs of the open window for ``ModuleOutput.marks``, from the same frame the prices were calculated from."""
        return [(r, frame.crop(r).copy()) for r in rects] if frame is not None else []

    def output(self, items: list[DrawItem], ttl: float | None = None, marks: list | None = None) -> ModuleOutput:
        if ttl is None:
            ttl = max(1.0, (self.active_interval if self.active else self.idle_interval) * 4)
        return ModuleOutput(self.name, items, ttl, time.monotonic(), marks or [])
