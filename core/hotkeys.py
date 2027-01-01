"""Global hotkeys (RegisterHotKey) and copying the item text.

As in PoE Overlay: on Alt+D the overlay sends the game ONE Ctrl+C press (the game puts the text of the item under the
cursor on the clipboard), reads the clipboard and restores its previous contents. One key press by the user means one
action; nothing in the game is automated.

RegisterHotKey runs in its own thread with its own message queue: the reaction takes < 1 ms, without low-level keyboard
hooks.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from ctypes import wintypes
from typing import Callable

from pricing import ru_client

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
VK_CONTROL, VK_C, VK_ESCAPE = 0x11, 0x43, 0x1B
VK_SHIFT, VK_MENU = 0x10, 0x12
INPUT_KEYBOARD, KEYEVENTF_KEYUP = 1, 0x0002
CF_UNICODETEXT = 13

_NAMED_VK = {"space": 0x20, "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "insert": 0x2D, "delete": 0x2E,
             "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "`": 0xC0, "backquote": 0xC0,
             "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """«ctrl+d», «alt+shift+f2», «ctrl+space» -> (modifiers, vk)."""
    mods, vk = 0, 0
    for part in spec.lower().replace(" ", "").split("+"):
        if part in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif part == "alt":
            mods |= MOD_ALT
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part in ("win", "super"):
            mods |= MOD_WIN
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit():
            vk = 0x70 + int(part[1:]) - 1
        elif part in _NAMED_VK:
            vk = _NAMED_VK[part]
        else:
            raise ValueError(f"unknown key in hotkey {spec!r}: {part}")
    if not vk:
        raise ValueError(f"hotkey {spec!r} has no key")
    return mods, vk


WM_APP_REBIND = 0x8001


class GlobalHotkeys:
    """bindings: {"ctrl+d": callback}. Callbacks are called in the hotkey thread; pass them to the GUI through a Qt
    signal.

    Hotkeys are registered only while the game is focused (set_enabled from the pipeline): F5 or Alt+W must not be
    intercepted in a browser or Discord. rebind() changes the set on the fly (settings window)."""

    def __init__(self, bindings: dict[str, Callable[[], None]]):
        self.bindings = dict(bindings)
        self.enabled = True
        self.on_taken: Callable[[str], None] | None = None   # the hotkey is taken by another program
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._lock = threading.Lock()

    def start(self) -> None:
        if not IS_WINDOWS:
            log.warning("global hotkeys are Windows-only")
            return
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), name="hotkeys", daemon=True)
        self._thread.start()
        ready.wait(2)

    def rebind(self, bindings: dict[str, Callable[[], None]]) -> None:
        with self._lock:
            self.bindings = dict(bindings)
        self._poke()

    def set_enabled(self, enabled: bool) -> None:
        if enabled != self.enabled:
            self.enabled = enabled
            self._poke()

    def _poke(self) -> None:
        if self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_APP_REBIND, 0, 0)

    def _register(self, user32, ids: dict[int, Callable[[], None]]) -> None:
        for i in list(ids):
            user32.UnregisterHotKey(None, i)
        ids.clear()
        if not self.enabled:
            return
        with self._lock:
            items = list(self.bindings.items())
        for i, (spec, cb) in enumerate(items, start=1):
            try:
                mods, vk = parse_hotkey(spec)
            except ValueError as exc:
                log.error("%s", exc)
                continue
            if user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
                ids[i] = cb
            else:
                log.error("hotkey %s is taken by another program", spec)
                if self.on_taken is not None:
                    self.on_taken(spec)

    def _run(self, ready: threading.Event) -> None:
        user32 = ctypes.windll.user32
        self._tid = ctypes.windll.kernel32.GetCurrentThreadId()
        ids: dict[int, Callable[[], None]] = {}
        # create the thread's message queue before anyone calls PostThreadMessage
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._register(user32, ids)
        log.info("hotkeys: %s", ", ".join(self.bindings))
        ready.set()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_APP_REBIND:
                self._register(user32, ids)
            elif msg.message == WM_HOTKEY and msg.wParam in ids:
                cb = ids[msg.wParam]
                # the handler runs in a separate thread: copying an item (up to 300 ms) must not delay the next hotkeys
                threading.Thread(target=self._safe, args=(cb,), daemon=True).start()
        for i in ids:
            user32.UnregisterHotKey(None, i)

    @staticmethod
    def _safe(cb: Callable[[], None]) -> None:
        try:
            cb()
        except Exception:
            log.exception("hotkey handler failed")

    def stop(self) -> None:
        if self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)


# --- clipboard ---------------------------------------------------------------
class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("padding", ctypes.c_byte * 32)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _key(vk: int, up: bool) -> _INPUT:
    scan = ctypes.windll.user32.MapVirtualKeyW(vk, 0)
    return _INPUT(INPUT_KEYBOARD, _INPUTUNION(ki=_KEYBDINPUT(vk, scan, KEYEVENTF_KEYUP if up else 0, 0, 0)))


def _send_keys(seq: list[_INPUT]) -> None:
    arr = (_INPUT * len(seq))(*seq)
    if ctypes.windll.user32.SendInput(len(seq), arr, ctypes.sizeof(_INPUT)) != len(seq):
        log.error("SendInput was blocked (is the game running as administrator?)")


def send_ctrl_c() -> None:
    """Alt/Shift from the hotkey itself are released: with Alt held, the game would get Ctrl+Alt+C (the extended
    description). Ctrl is pressed earlier so that a lone Alt does not open the window menu."""
    user32 = ctypes.windll.user32
    down = lambda vk: bool(user32.GetAsyncKeyState(vk) & 0x8000)  # noqa: E731
    ctrl_held = down(VK_CONTROL)
    seq = [] if ctrl_held else [_key(VK_CONTROL, False)]
    seq += [_key(vk, True) for vk in (VK_MENU, VK_SHIFT) if down(vk)]
    _send_keys(seq + [_key(VK_C, False)])
    time.sleep(0.03)                     # the game must see the combination in at least one frame
    _send_keys([_key(VK_C, True)] + ([] if ctrl_held else [_key(VK_CONTROL, True)]))


def _open_clipboard(retries: int = 20) -> bool:
    user32 = ctypes.windll.user32
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.005)
    return False


def get_clipboard_text() -> str | None:
    user32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    k32.GlobalLock.restype = ctypes.c_void_p
    user32.GetClipboardData.restype = ctypes.c_void_p
    if not _open_clipboard():
        return None
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = k32.GlobalLock(ctypes.c_void_p(h))
        try:
            return ctypes.wstring_at(p) if p else None
        finally:
            k32.GlobalUnlock(ctypes.c_void_p(h))
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> None:
    user32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.restype = ctypes.c_void_p
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    if not _open_clipboard():
        return
    try:
        user32.EmptyClipboard()
        h = k32.GlobalAlloc(0x0002, size)        # GMEM_MOVEABLE
        p = k32.GlobalLock(ctypes.c_void_p(h))
        ctypes.memmove(p, data, size)
        k32.GlobalUnlock(ctypes.c_void_p(h))
        user32.SetClipboardData(CF_UNICODETEXT, ctypes.c_void_p(h))
    finally:
        user32.CloseClipboard()


# Formats whose data is not an HGLOBAL (GDI objects): they cannot be copied as bytes. Windows restores
# CF_BITMAP/CF_ENHMETAFILE itself from CF_DIB/CF_DIBV5.
_GDI_FORMATS = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}
_MAX_SAVE_BYTES = 64 * 1024 * 1024

_own_copy_until = 0.0
last_copy_failure = ""           # why the last copy_item_text returned None (for the log and hints)


def own_copy_active() -> bool:
    """The overlay itself is changing the clipboard right now; this is not a manual Ctrl+C by the user."""
    return time.monotonic() < _own_copy_until


class own_clipboard:
    """While the overlay itself changes the clipboard (Ctrl+C on an item, pasting into chat), its changes do not
    count as a manual Ctrl+C: otherwise clipboard_fallback would open the price window."""

    def __init__(self, seconds: float = 2.0):
        self.seconds = seconds

    def __enter__(self):
        global _own_copy_until
        _own_copy_until = max(_own_copy_until, time.monotonic() + self.seconds)
        return self

    def __exit__(self, *exc):
        global _own_copy_until
        _own_copy_until = time.monotonic() + 0.3      # Qt reports a clipboard change with a delay
        return False


def _clip_api():
    user32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.EnumClipboardFormats.argtypes, user32.EnumClipboardFormats.restype = [wintypes.UINT], wintypes.UINT
    user32.GetClipboardData.argtypes, user32.GetClipboardData.restype = [wintypes.UINT], ctypes.c_void_p
    user32.SetClipboardData.argtypes, user32.SetClipboardData.restype = [wintypes.UINT, ctypes.c_void_p], ctypes.c_void_p
    k32.GlobalSize.argtypes, k32.GlobalSize.restype = [ctypes.c_void_p], ctypes.c_size_t
    k32.GlobalLock.argtypes, k32.GlobalLock.restype = [ctypes.c_void_p], ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    k32.GlobalAlloc.argtypes, k32.GlobalAlloc.restype = [wintypes.UINT, ctypes.c_size_t], ctypes.c_void_p
    return user32, k32


def save_clipboard() -> list[tuple[int, bytes]] | None:
    """A snapshot of the clipboard in all formats (text, image, files from Explorer…). None: the clipboard could not
    be opened; []: the clipboard is empty."""
    user32, k32 = _clip_api()
    if not _open_clipboard():
        return None
    out: list[tuple[int, bytes]] = []
    total = 0
    try:
        fmt = user32.EnumClipboardFormats(0)
        while fmt:
            if fmt not in _GDI_FORMATS and not 0x300 <= fmt <= 0x3FF:
                h = user32.GetClipboardData(fmt)
                size = k32.GlobalSize(h) if h else 0
                if size and total + size <= _MAX_SAVE_BYTES:
                    p = k32.GlobalLock(h)
                    if p:
                        try:
                            out.append((fmt, ctypes.string_at(p, size)))
                            total += size
                        finally:
                            k32.GlobalUnlock(h)
            fmt = user32.EnumClipboardFormats(fmt)
    finally:
        user32.CloseClipboard()
    return out


def restore_clipboard(saved: list[tuple[int, bytes]] | None) -> None:
    if saved is None:
        return
    user32, k32 = _clip_api()
    if not _open_clipboard():
        return
    try:
        user32.EmptyClipboard()
        for fmt, data in saved:
            h = k32.GlobalAlloc(0x0002, len(data))        # GMEM_MOVEABLE
            p = k32.GlobalLock(h) if h else None
            if not p:
                continue
            ctypes.memmove(p, data, len(data))
            k32.GlobalUnlock(h)
            if not user32.SetClipboardData(fmt, h):
                k32.GlobalFree(ctypes.c_void_p(h))
    finally:
        user32.CloseClipboard()


def item_text_problem(text: str | None) -> str:
    """Why the clipboard text is not an item the overlay understands. Empty: everything is fine."""
    if not text:
        return "no_item"
    if "Rarity:" in text:
        return ""
    if ru_client.is_russian(text):
        if ru_client.tables() is not None:
            return ""
        failed = ru_client.failed
        ru_client.request()           # only the Russian client needs the name tables: download them on the first item
        return "ru_failed" if failed else "ru_loading"
    if "--------" in text:
        return "other_language"       # the game returned an item, but neither in English nor in Russian
    return "no_item"


def copy_item_text(timeout: float = 0.5, restore: bool = True) -> str | None:
    """Ctrl+C to the game -> wait for the clipboard sequence number to change -> text. The game usually answers
    within 15–40 ms. The previous clipboard contents (in any format) are put back. The reason for a failure is in
    ``last_copy_failure``."""
    global last_copy_failure
    if not IS_WINDOWS:
        return None
    user32 = ctypes.windll.user32
    with own_clipboard(timeout + 1.0):
        previous = save_clipboard() if restore else None
        before_seq = user32.GetClipboardSequenceNumber()
        for _attempt in range(2):            # the game sometimes misses the first press
            send_ctrl_c()
            deadline = time.perf_counter() + timeout / 2
            while user32.GetClipboardSequenceNumber() == before_seq and time.perf_counter() < deadline:
                time.sleep(0.003)
            if user32.GetClipboardSequenceNumber() != before_seq:
                break
        else:
            last_copy_failure = "no_response"    # the game did not answer Ctrl+C: there is no item under the cursor
            return None
        text = get_clipboard_text()
        if restore:
            restore_clipboard(previous)
    last_copy_failure = item_text_problem(text)
    return None if last_copy_failure else text


def key_down(vk: int) -> bool:
    return IS_WINDOWS and bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
