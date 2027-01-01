"""Scheduler: a light loop in its own QThread + a worker pool for CV/OCR.

The PySide6 GUI thread only draws. The layout:

    VisionPipeline (QThread, ~60 Hz, microseconds per iteration)
      ├─ every 0.5 s: find the PoE2 window, focus -> geometry/visibility signals
      ├─ every 16 ms: GetCursorPos/GetAsyncKeyState -> detect "the cursor has stopped"
      └─ for every module with due(tick)==True that is not busy -> ThreadPoolExecutor
             module.process(tick)  (ROI capture + OCR)  -> output_ready signal (queued)

Dynamic FPS: modules set their own idle/active intervals (2 FPS when idle, 5–8 FPS while an Expedition/Ritual window is
open); Hover runs only when the cursor stops. While the game is not focused, modules do not run at all.

Hotkey mode (``on_demand()`` -> True): modules with ``on_demand`` do not run in the background; ``request_scan()`` runs
each of them once (Hover as soon as the cursor stops) and the result stays for ``scan_ttl`` seconds. While it is
visible, the overlay checks four times a second whether the window under the price tags is still there (image
comparison, no OCR): once it is closed, the layer goes out.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Callable

from PySide6.QtCore import QObject, QThread, Signal

from core.geometry import Rect, UIScaler
from modules.base import Tick, VisionModule
from ui.draw_items import ModuleOutput
from vision.capture import VK_CONTROL, VK_ESCAPE, VK_LBUTTON, VK_LEFT, VK_MENU, VK_RIGHT, FrameSource
from vision.detectors import same_picture

log = logging.getLogger(__name__)


class CursorRestDetector:
    def __init__(self, debounce_s: float, move_tol_px: int = 3):
        self.debounce_s = debounce_s
        self.tol = move_tol_px
        self.last_pos: tuple[int, int] | None = None
        self.last_move = time.monotonic()
        self.resting = False
        self.serial = 0

    def update(self, pos: tuple[int, int] | None, now: float) -> tuple[bool, bool]:
        """-> (resting, just_moved_after_rest)"""
        moved_after_rest = False
        if pos is None:
            return False, False
        if self.last_pos is None or abs(pos[0] - self.last_pos[0]) > self.tol or abs(pos[1] - self.last_pos[1]) > self.tol:
            if self.resting:
                moved_after_rest = True
            self.resting = False
            self.last_pos = pos
            self.last_move = now
        elif not self.resting and now - self.last_move >= self.debounce_s:
            self.resting = True
            self.serial += 1
        return self.resting, moved_after_rest


class VisionPipeline(QObject):
    output_ready = Signal(object)          # ModuleOutput
    game_rect_changed = Signal(object)     # Rect | None
    game_focus_changed = Signal(bool)
    WATCH_S = 0.25                         # how often to check that the window under the price tags is still open

    def __init__(self, source: FrameSource, modules: list[VisionModule], workers: int = 2,
                 hover_debounce_ms: int = 130, loop_hz: float = 60.0,
                 on_demand: Callable[[], bool] = lambda: False, scan_ttl: Callable[[], float] = lambda: 20.0):
        super().__init__()
        self.source = source
        self.modules = modules
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="cv")
        self.rest = CursorRestDetector(hover_debounce_ms / 1000.0)
        self.loop_dt = 1.0 / loop_hz
        self._stop = threading.Event()
        self._emit_lock = threading.Lock()     # "the cursor left" and the hover price tag must not overtake each other
        self._thread: QThread | None = None
        self._client = None
        self._focused = None
        self._last_window_check = 0.0
        self.on_demand = on_demand
        # (module, seconds) for the performance monitor
        self.on_module_run: Callable[[str, float], None] | None = None
        self.scan_ttl = scan_ttl
        self._scan_lock = threading.Lock()
        self._scan_pending: set[VisionModule] = set()
        self._scan_deadline = 0.0
        self._shown: dict[VisionModule, ModuleOutput] = {}      # hotkey price tags whose window we are waiting to close
        self._watching = False
        self._last_watch = 0.0
        # left clicks are caught in the loop (60 Hz), not in the module tick (every 0.25–1 s): otherwise a short click
        # on a loot label between ticks was lost
        self._prev_lmb = False
        self._left = 0.0                       # when the last click or Esc press happened
        self._clicks: list[tuple[float, tuple[int, int] | None]] = []

    # life cycle --------------------------------------------------------------------
    def start(self) -> None:
        self._thread = QThread()
        self._thread.setObjectName("vision-pipeline")
        self.moveToThread(self._thread)
        self._thread.started.connect(self._run)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.quit()
            self._thread.wait(2000)
        self.pool.shutdown(wait=False, cancel_futures=True)

    def request_scan(self) -> None:
        """Scan hotkey (from any thread): every screen module runs once."""
        with self._scan_lock:
            self._scan_pending = {m for m in self.modules if m.on_demand and m.enabled}
            self._scan_deadline = time.monotonic() + 2.0
        log.info("scan requested: %s", ", ".join(m.name for m in self._scan_pending))

    def _scan_due(self, m: VisionModule, tick: Tick) -> bool:
        """The module is waiting for a single run by hotkey. Hover waits for the cursor to stop (up to 2 s):
        otherwise the price tag would go out as soon as the cursor freezes."""
        with self._scan_lock:
            if m not in self._scan_pending:
                return False
            if tick.now > self._scan_deadline:
                self._scan_pending.discard(m)
                return False
            if m.cursor_bound and not (tick.resting and tick.cursor is not None):
                return False
            self._scan_pending.discard(m)
            return True

    # loop --------------------------------------------------------------------------
    def _run(self) -> None:
        log.info("Vision pipeline started (%d modules)", len(self.modules))
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                self._iteration(t0)
            except Exception:
                log.exception("pipeline iteration failed")
            dt = time.monotonic() - t0
            self._stop.wait(max(0.001, self.loop_dt - dt))

    def _iteration(self, now: float) -> None:
        if now - self._last_window_check > 0.5 or self._client is None:
            self._last_window_check = now
            client = self.source.client_rect()
            if client != self._client:
                self._client = client
                self.game_rect_changed.emit(client)
            focused = client is not None and self.source.is_foreground()
            if focused != self._focused:
                self._focused = focused
                self.game_focus_changed.emit(focused)
        if self._client is None or not self._focused:
            return
        cursor = self.source.cursor_client()
        lmb = self.source.key_down(VK_LBUTTON)
        if lmb and not self._prev_lmb:
            self._clicks.append((now, cursor))
        leave = lmb and not self._prev_lmb or any(self.source.key_down(k) for k in (VK_ESCAPE, VK_LEFT, VK_RIGHT))
        self._prev_lmb = lmb
        self._clicks = [c for c in self._clicks if now - c[0] < 3.0]
        with self._emit_lock:
            resting, moved = self.rest.update(cursor, now)
            if leave:
                self._left = now
                for m in self.modules:
                    if m.clear_on_input and m.active:
                        self._clear(m)
            if moved:
                # the cursor left: put out the hover price tag at once, without waiting for OCR
                self.output_ready.emit(ModuleOutput("hover", []))
        tick = Tick(now=now, client=self._client, scaler=self._scaler(), grab=self.source.grab, cursor=cursor,
                    resting=resting, rest_serial=self.rest.serial, alt=self.source.key_down(VK_MENU),
                    lmb=lmb, ctrl=self.source.key_down(VK_CONTROL), clicks=tuple(self._clicks))
        on_demand = self.on_demand()
        for m in self.modules:
            if not m.enabled or m.busy:
                continue
            t = tick
            if m.on_demand and (on_demand or m.hotkey_only):
                if not self._scan_due(m, tick):
                    continue
                t = replace(tick, scan=True)
            elif not m.due(tick):
                continue
            m.busy = True
            m.last_run = now
            fut = self.pool.submit(self._run_module, m, t)
            fut.add_done_callback(lambda _f, mod=m: setattr(mod, "busy", False))

        if self._shown and not self._watching and now - self._last_watch >= self.WATCH_S:
            self._watching, self._last_watch = True, now
            self.pool.submit(self._watch)

    def _clear(self, m: VisionModule) -> None:
        """Put out the module's layer (under ``_emit_lock``)."""
        m.active = False
        self._shown.pop(m, None)
        self.output_ready.emit(ModuleOutput(m.name, []))

    def _watch(self) -> None:
        """The window under the price tags was closed (or the list was scrolled): the price tags no longer refer to
        anything."""
        try:
            with self._emit_lock:
                self._shown = {m: out for m, out in self._shown.items() if not out.expired}
                shown = list(self._shown.items())
            for m, out in shown:
                if self._on_screen(out.marks):
                    continue
                with self._emit_lock:
                    if self._shown.get(m) is out:           # the hotkey may have been pressed again while we were looking
                        self._clear(m)
                        log.info("%s: the window is gone, prices removed", m.name)
        except Exception:
            log.exception("window check failed")
        finally:
            self._watching = False

    def _on_screen(self, marks: list) -> bool:
        """One sign is enough: the game's tooltip may cover the others."""
        box = Rect.from_xyxy(min(r.x for r, _ in marks), min(r.y for r, _ in marks),
                             max(r.x2 for r, _ in marks), max(r.y2 for r, _ in marks))
        frame = self.source.grab(box)
        return frame is None or any(same_picture(pic, frame.crop(r)) for r, pic in marks)

    def _scaler(self) -> UIScaler:
        c = self._client
        cached = getattr(self, "_cached_scaler", None)
        if cached is None or cached.width != c.w or cached.height != c.h:
            ui_scale = getattr(self.source, "ui_scale", 1.0)
            cached = self._cached_scaler = UIScaler(c.w, c.h, ui_scale)
        return cached

    def _run_module(self, m: VisionModule, tick: Tick) -> None:
        t0 = time.perf_counter()
        try:
            out = m.process(tick)
        except Exception:
            log.exception("module %s failed", m.name)
            return
        dt = (time.perf_counter() - t0) * 1000
        if self.on_module_run is not None:
            self.on_module_run(m.name, dt / 1000)
        if m.cursor_bound or dt > 250:
            log.log(logging.INFO if dt > 250 else logging.DEBUG, "timing: %s %.0f ms", m.name, dt)
        if not m.enabled:                      # turned off in the settings while OCR was running
            out = ModuleOutput(m.name, [])
        if out is None:
            return
        if tick.scan and not m.cursor_bound and out.items:
            out.ttl_s = max(out.ttl_s, self.scan_ttl())     # no background scanning: the layer will not refresh itself
        with self._emit_lock:
            # the cursor moved while OCR was running: nobody would put this price tag out any more
            if m.cursor_bound and not (self.rest.resting and self.rest.serial == tick.rest_serial):
                return
            if m.clear_on_input and self._left > tick.now:      # the tab was switched while it was being read
                m.active = False
                return
            if tick.scan and out.items and out.marks:
                self._shown[m] = out
            else:
                self._shown.pop(m, None)
            self.output_ready.emit(out)
