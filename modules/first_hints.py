"""The "press Alt+S" hint when a window the overlay can read is opened for the first time.

In hotkey mode the overlay does not look at the screen, so without a hint the feature is easy to miss. Once a second it
only checks whether the window is open; prices and modifiers are not read. As soon as the hint has been shown (or the
user has pressed the hotkey in this window), the check of this window stops for good.
"""
from __future__ import annotations

import logging
import time
from typing import Callable

from modules.base import ModuleContext, Tick, VisionModule
from ui.draw_items import Badge, ModuleOutput
from ui.i18n import tr

log = logging.getLogger(__name__)


def key_label(spec: str) -> str:
    """«ctrl+shift+h» -> «Ctrl+Shift+H»."""
    return "+".join(p.strip().capitalize() for p in spec.split("+"))


class FirstUseHints(VisionModule):
    name = "first_hint"
    idle_interval = 1.0
    SHOW_S = 10.0

    def __init__(self, ctx: ModuleContext, windows: list[VisionModule], on_seen: Callable[[], None] = lambda: None):
        super().__init__(ctx)
        self.windows = windows
        self.on_seen = on_seen                    # save the settings (called from a worker)
        self._pressed = 0.0

    @property
    def enabled(self) -> bool:
        s = self.ctx.settings
        return s.show_first_hints and s.scan_mode == "hotkey" and bool(s.hotkey_scan)

    def pending(self) -> list[VisionModule]:
        return [w for w in self.windows if w.enabled and w.name not in self.ctx.settings.hints_seen]

    def due(self, tick: Tick) -> bool:
        return super().due(tick) and bool(self.pending())

    def scan_pressed(self) -> None:
        """The hotkey was pressed: the hint is no longer needed (main puts the layer itself out)."""
        self._pressed = time.monotonic()

    def _seen(self, window: VisionModule) -> None:
        s = self.ctx.settings
        s.hints_seen = [*s.hints_seen, window.name]
        self.on_seen()

    def process(self, tick: Tick) -> ModuleOutput | None:
        for w in self.pending():
            if w.busy:
                continue
            if w.active:                          # the hotkey has already been pressed in this window
                self._seen(w)
                continue
            place = w.hint_place(tick)
            if place is None:
                continue
            if self._pressed > tick.now:          # it was pressed while the check was running
                return None
            log.info("first-time hint: %s", w.name)
            self._seen(w)
            x, y, align = place
            text = tr(w.hint_text, key=key_label(self.ctx.settings.hotkey_scan))
            return self.output([Badge(x, y, text, "none", align, tick.scaler.px(16), highlight=True)], self.SHOW_S)
        return None
