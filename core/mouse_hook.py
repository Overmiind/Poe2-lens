"""Ctrl + mouse wheel = switching stash tabs (as in PoE Overlay).

A low-level mouse hook (WH_MOUSE_LL) sees EVERY mouse movement in the system. If the Python callback waits for the GIL
held by an OCR thread, the cursor starts to lag. So the hook is installed only while Ctrl is held and the game is active
(checked every 20 ms) and removed as soon as Ctrl is released. The rest of the time the mouse is not touched at all.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
from ctypes import wintypes
from typing import Callable

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

WH_MOUSE_LL, WM_MOUSEWHEEL, HC_ACTION = 14, 0x020A, 0
QS_ALLINPUT, PM_REMOVE, WM_QUIT = 0x04FF, 0x0001, 0x0012


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


_FUNCTYPE = ctypes.WINFUNCTYPE if IS_WINDOWS else ctypes.CFUNCTYPE   # WinAPI stdcall callback
_LowLevelProc = _FUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class CtrlWheelHook:
    def __init__(self, active: Callable[[], bool], on_wheel: Callable[[int], None]):
        """active() means "the game is focused and the feature is on"; on_wheel(+1/-1) is called in a separate thread
        (SendInput must not be called from the hook callback)."""
        self.active = active
        self.on_wheel = on_wheel
        self._tid = 0
        self._hook = None
        self._proc = _LowLevelProc(self._callback)   # keep a reference, otherwise it is garbage collected

    def start(self) -> None:
        if IS_WINDOWS:
            threading.Thread(target=self._run, name="ctrl-wheel", daemon=True).start()

    def stop(self) -> None:
        if self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)

    def _callback(self, code: int, wparam: int, lparam: int) -> int:
        u = ctypes.windll.user32
        if code == HC_ACTION and wparam == WM_MOUSEWHEEL and u.GetAsyncKeyState(0x11) & 0x8000:
            info = ctypes.cast(lparam, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
            delta = ctypes.c_short(info.mouseData >> 16).value
            if delta:
                threading.Thread(target=self.on_wheel, args=(-1 if delta > 0 else 1,), daemon=True).start()
                return 1                                  # the wheel event is consumed: the game does not get it
        return u.CallNextHookEx(None, code, wparam, lparam)

    def _run(self) -> None:
        u, k32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = k32.GetCurrentThreadId()
        u.SetWindowsHookExW.restype = ctypes.c_void_p
        u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        u.CallNextHookEx.restype = ctypes.c_ssize_t
        msg = wintypes.MSG()
        while True:
            u.MsgWaitForMultipleObjects(0, None, False, 20, QS_ALLINPUT)
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if msg.message == WM_QUIT:
                    if self._hook:
                        u.UnhookWindowsHookEx(ctypes.c_void_p(self._hook))
                    return
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            want = bool(u.GetAsyncKeyState(0x11) & 0x8000) and self.active()
            if want and not self._hook:
                self._hook = u.SetWindowsHookExW(WH_MOUSE_LL, self._proc, k32.GetModuleHandleW(None), 0)
            elif not want and self._hook:
                u.UnhookWindowsHookEx(ctypes.c_void_p(self._hook))
                self._hook = None
