"""Captures the client area of the Path of Exile 2 window.

* ``GameWindow``     – finds the HWND, client area coordinates in (physical) screen pixels, focus check.
* ``DxcamBackend``   – DXGI Desktop Duplication (the fastest, ~2–4 ms per frame).
* ``MssBackend``     – BitBlt through mss (a fallback that works everywhere).
* ``WindowCapture``  – the single entry point: a frame of the whole window or a sub-region + a frame cache for N ms, so
  that several modules in one tick do not capture again.
* ``ImageFileSource``– the same interface on top of PNG/JPG, for tests on screenshots.

Important: the overlay excludes itself from capture with ``SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`` (see
ui/overlay_window.py), otherwise our own badges would get into OCR.
"""
from __future__ import annotations

import ctypes
import logging
import queue
import sys
import threading
import time
from abc import ABC, abstractmethod
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from core.geometry import Rect, UIScaler

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import win32api
    import win32gui
    import win32process


def enable_dpi_awareness() -> None:
    """Physical pixels in all WinAPI calls (call before QApplication is created)."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except (AttributeError, OSError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()


@dataclass(slots=True)
class Frame:
    """A frame of the client area (or a part of it) in BGR."""

    image: np.ndarray
    origin: Rect                 # where this frame is in client area coordinates
    client: Rect                 # client area of the window in screen coordinates
    scaler: UIScaler
    timestamp: float = field(default_factory=time.perf_counter)
    cursor: tuple[int, int] | None = None   # cursor in client area coordinates

    def crop(self, r: Rect) -> np.ndarray:
        """A crop by a rectangle in client area coordinates."""
        return r.translate(-self.origin.x, -self.origin.y).crop(self.image)

    def sub(self, r: Rect) -> "Frame":
        r = r.intersect(self.origin)
        return Frame(self.crop(r), r, self.client, self.scaler, self.timestamp, self.cursor)


# ---------------------------------------------------------------------------
def window_process(hwnd: int) -> int:
    """The process id of the window; 0: the window is gone."""
    try:
        return win32process.GetWindowThreadProcessId(hwnd)[1] if win32gui.IsWindow(hwnd) else 0
    except win32gui.error:
        return 0


class GameWindow:
    """Keeps track of the PoE2 window's HWND."""

    def __init__(self, titles: tuple[str, ...], window_class: str | None = None):
        self.titles = titles
        self.window_class = window_class
        self.hwnd: int = 0
        self._last_lookup = 0.0

    def find(self, force: bool = False) -> int:
        if not IS_WINDOWS:
            return 0
        now = time.monotonic()
        if self.hwnd and win32gui.IsWindow(self.hwnd) and not force:
            return self.hwnd
        if now - self._last_lookup < 1.0 and not force:
            return 0
        self._last_lookup = now
        found: list[int] = []

        def _enum(hwnd: int, _):
            if not win32gui.IsWindowVisible(hwnd):
                return True
            title = win32gui.GetWindowText(hwnd)
            cls = win32gui.GetClassName(hwnd)
            if (self.window_class and cls == self.window_class) or title in self.titles:
                found.append(hwnd)
            return True

        win32gui.EnumWindows(_enum, None)
        self.hwnd = found[0] if found else 0
        if self.hwnd:
            log.info("PoE2 window found: hwnd=%s", self.hwnd)
        return self.hwnd

    def client_rect(self) -> Rect | None:
        """The client area (without the frame/title) in physical screen pixels."""
        if not self.find():
            return None
        try:
            _, _, w, h = win32gui.GetClientRect(self.hwnd)
            x, y = win32gui.ClientToScreen(self.hwnd, (0, 0))
        except win32gui.error:
            self.hwnd = 0
            return None
        if w <= 0 or h <= 0 or win32gui.IsIconic(self.hwnd):
            return None
        return Rect(x, y, w, h)

    def is_foreground(self) -> bool:
        return bool(self.hwnd) and win32gui.GetForegroundWindow() == self.hwnd

    @staticmethod
    def cursor_pos() -> tuple[int, int]:
        return win32api.GetCursorPos()

    @staticmethod
    def key_down(vk: int) -> bool:
        return bool(win32api.GetAsyncKeyState(vk) & 0x8000)


# ---------------------------------------------------------------------------
class CaptureBackend(ABC):
    name = "base"

    @abstractmethod
    def grab(self, region: Rect) -> np.ndarray | None:
        """region is in physical screen coordinates. Returns BGR uint8."""

    def close(self) -> None:  # pragma: no cover - optional
        pass


class MssBackend(CaptureBackend):
    """mss is not thread-safe: keep a separate instance per thread."""

    name = "mss"

    def __init__(self):
        import importlib.util
        if importlib.util.find_spec("mss") is None:
            raise ImportError("mss is not installed")
        self._local = threading.local()

    def _sct(self):
        sct = getattr(self._local, "sct", None)
        if sct is None:
            import mss
            sct = self._local.sct = mss.mss()
        return sct

    def grab(self, region: Rect) -> np.ndarray | None:
        shot = self._sct().grab({"left": region.x, "top": region.y, "width": region.w, "height": region.h})
        img = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
        return np.ascontiguousarray(img[:, :, :3])


class _Worker:
    """Calls in a separate daemon thread: a hung call blocks neither the one waiting for it nor the program's exit."""

    def __init__(self, name: str):
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        threading.Thread(target=self._run, name=name, daemon=True).start()

    def submit(self, fn: Callable) -> Future:
        job: Future = Future()
        self._jobs.put((job, fn))
        return job

    def _run(self) -> None:
        while True:
            job, fn = self._jobs.get()
            try:
                job.set_result(fn())
            except Exception as exc:
                job.set_exception(exc)


class DxcamBackend(CaptureBackend):
    """DXGI Desktop Duplication. dxcam.grab() returns None if the screen has not changed since the last capture of ANY
    region. So the monitor is captured as a whole, the last frame is kept and the regions are cut out of it: several
    regions in a row see the same picture.

    A display driver update recreates the screen (it was DISPLAY1 and becomes DISPLAY11). The previous output is gone
    then, and dxcam waits for it inside grab() forever. That is why it is called in its own thread: if it does not
    answer within ``WAIT_S``, mss does the capturing until dxcam is back."""

    REUSE_S = 0.012                 # captures more frequent than this take the frame already captured
    WAIT_S = 1.0                    # the usual recovery after a display mode change takes milliseconds

    name = "dxcam"

    def __init__(self):
        import dxcam
        self._dxcam = dxcam
        self._cams: dict[int, tuple[object, Rect]] = {}
        self._last: dict[int, tuple[np.ndarray, float]] = {}     # monitor -> (frame, time)
        self._lock = threading.Lock()
        self._worker = _Worker("dxcam")
        self._stuck: Future | None = None                        # the call that did not return
        self._spare = MssBackend()
        self._init_outputs()

    def _init_outputs(self) -> None:
        idx = 0
        while True:
            try:
                cam = self._dxcam.create(device_idx=0, output_idx=idx, output_color="BGR", max_buffer_len=2)
            except Exception:  # dxcam raises various exceptions when there is no output
                break
            if cam is None:
                break
            try:
                dc = cam._output.desc.DesktopCoordinates
                mon = Rect(dc.left, dc.top, dc.right - dc.left, dc.bottom - dc.top)
            except AttributeError:
                mon = Rect(0, 0, cam.width, cam.height)
            self._cams[idx] = (cam, mon)
            idx += 1
        if not self._cams:
            raise RuntimeError("dxcam: no outputs")

    def grab(self, region: Rect) -> np.ndarray | None:
        cx, cy = region.center
        for idx, (cam, mon) in self._cams.items():
            if mon.contains(cx, cy):
                local = region.intersect(mon).translate(-mon.x, -mon.y)
                if local.is_empty():
                    return None
                try:
                    full = self._full(idx, cam)
                except TimeoutError:
                    return self._spare.grab(region)
                # a copy, so that a small crop does not keep the whole frame in memory
                return None if full is None else local.crop(full).copy()
        return None

    def _full(self, idx: int, cam) -> np.ndarray | None:
        with self._lock:
            if self._stuck is not None:
                if not self._stuck.done():
                    raise TimeoutError
                self._stuck = None
                log.info("dxcam is back")
            last = self._last.get(idx)
            now = time.perf_counter()
            if last is not None and now - last[1] < self.REUSE_S:
                return last[0]
            job = self._worker.submit(cam.grab)
            try:
                img = job.result(self.WAIT_S)
            except TimeoutError:
                self._stuck = job
                self._last.clear()  # after coming back the old frame is no longer "current"
                log.warning("dxcam does not answer (was the video driver updated?), using mss")
                raise
            if img is None:         # the screen has not changed: the previous frame is up to date
                return last[0] if last is not None else None
            self._last[idx] = (img, now)
            return img

    def close(self) -> None:
        if self._stuck is not None and not self._stuck.done():
            return                  # releasing would wait for the same hung call
        for cam, _ in self._cams.values():
            try:
                cam.release()
            except Exception:
                pass


def create_backend(kind: str) -> CaptureBackend:
    if kind in ("auto", "dxcam") and IS_WINDOWS:
        try:
            b = DxcamBackend()
            log.info("Capture backend: dxcam")
            return b
        except Exception as exc:
            if kind == "dxcam":
                raise
            log.warning("dxcam unavailable (%s), falling back to mss", exc)
    log.info("Capture backend: mss")
    return MssBackend()


# ---------------------------------------------------------------------------
class FrameSource(ABC):
    """A shared interface for the live window and test screenshots."""

    @abstractmethod
    def client_rect(self) -> Rect | None: ...

    @abstractmethod
    def grab(self, sub: Rect | None = None) -> Frame | None: ...

    def is_foreground(self) -> bool:
        return True

    def cursor_client(self) -> tuple[int, int] | None:
        return None

    def key_down(self, vk: int) -> bool:
        return False


class WindowCapture(FrameSource):
    def __init__(self, backend: str = "auto", ui_scale: float = 1.0,
                 titles: tuple[str, ...] = ("Path of Exile 2",), window_class: str | None = "POEWindowClass",
                 frame_cache_ms: float = 40.0):
        self.window = GameWindow(titles, window_class)
        self.backend = create_backend(backend)
        self.ui_scale = ui_scale
        self.frame_cache_s = frame_cache_ms / 1000.0
        self._cache: Frame | None = None
        self._lock = threading.Lock()
        self._scaler: UIScaler | None = None

    def client_rect(self) -> Rect | None:
        return self.window.client_rect()

    def is_foreground(self) -> bool:
        return self.window.is_foreground()

    def cursor_client(self) -> tuple[int, int] | None:
        cr = self.client_rect()
        if cr is None:
            return None
        x, y = self.window.cursor_pos()
        return x - cr.x, y - cr.y

    def key_down(self, vk: int) -> bool:
        return self.window.key_down(vk)

    def _scaler_for(self, cr: Rect) -> UIScaler:
        s = self._scaler
        if s is None or s.width != cr.w or s.height != cr.h:
            s = self._scaler = UIScaler(cr.w, cr.h, self.ui_scale)
        return s

    def grab(self, sub: Rect | None = None) -> Frame | None:
        """sub is a region in client area coordinates; None = the whole window. If the cache holds a fresh full
        frame, the sub-region is cut out of it without a capture."""
        cr = self.client_rect()
        if cr is None:
            return None
        now = time.perf_counter()
        with self._lock:
            cached = self._cache
            if cached is not None and now - cached.timestamp < self.frame_cache_s and cached.client == cr:
                return cached if sub is None else cached.sub(sub)
        local = Rect(0, 0, cr.w, cr.h) if sub is None else sub.clamp_to(cr.w, cr.h)
        if local.is_empty():
            return None
        img = self.backend.grab(local.translate(cr.x, cr.y))
        if img is None:
            return None
        frame = Frame(img, local, cr, self._scaler_for(cr), now, self.cursor_client())
        if sub is None:
            with self._lock:
                self._cache = frame
        return frame

    def close(self) -> None:
        self.backend.close()


class ImageFileSource(FrameSource):
    """A screenshot instead of the game: for offline module tests and ROI calibration."""

    def __init__(self, path: str | Path, ui_scale: float = 1.0, cursor: tuple[int, int] | None = None):
        img = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if img is None:
            raise FileNotFoundError(path)
        self.image = img
        self.cursor = cursor
        h, w = img.shape[:2]
        self.rect = Rect(0, 0, w, h)
        self.scaler = UIScaler(w, h, ui_scale)

    def client_rect(self) -> Rect | None:
        return self.rect

    def cursor_client(self) -> tuple[int, int] | None:
        return self.cursor

    def grab(self, sub: Rect | None = None) -> Frame | None:
        full = Frame(self.image, self.rect, self.rect, self.scaler, time.perf_counter(), self.cursor)
        return full if sub is None else full.sub(sub)


# Virtual key codes used by the modules
VK_MENU = 0x12      # Alt
VK_CONTROL = 0x11
VK_LBUTTON = 0x01
VK_ESCAPE = 0x1B
VK_LEFT = 0x25
VK_RIGHT = 0x27
