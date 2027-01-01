"""Input into the game on an explicit user action (hotkey or button click).

As in PoE Overlay: one key press or click by the user -> one action in the game (send a chat command, open the stash
search, switch a tab). No loops, timers or game actions without a human.

Chat: the text goes to the clipboard and is pasted with Ctrl+V, which is faster and more reliable than typing it
character by character (keyboard layout, Unicode in names); then the clipboard is restored.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time

from core.hotkeys import _INPUT, _INPUTUNION, INPUT_KEYBOARD, KEYEVENTF_KEYUP, _KEYBDINPUT, own_clipboard, \
    restore_clipboard, save_clipboard, set_clipboard_text

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

VK = {"enter": 0x0D, "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "lwin": 0x5B, "a": 0x41, "f": 0x46,
      "v": 0x56, "left": 0x25, "right": 0x27, "backspace": 0x08, "delete": 0x2E, "home": 0x24}
KEYEVENTF_EXTENDEDKEY = 0x0001
_EXTENDED = {0x25, 0x26, 0x27, 0x28, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x2D}
_lock = threading.Lock()          # actions do not get mixed up if the user presses keys quickly


def _ev(vk: int, up: bool) -> _INPUT:
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED else 0)
    scan = ctypes.windll.user32.MapVirtualKeyW(vk, 0) if IS_WINDOWS else 0
    return _INPUT(INPUT_KEYBOARD, _INPUTUNION(ki=_KEYBDINPUT(vk, scan, flags, 0, 0)))


def _send(events: list[_INPUT]) -> None:
    arr = (_INPUT * len(events))(*events)
    ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))


def tap(*keys: str) -> None:
    """tap("ctrl", "v"): press together and release in reverse order."""
    vks = [VK[k] for k in keys]
    _send([_ev(v, False) for v in vks] + [_ev(v, True) for v in reversed(vks)])


def release_modifiers() -> None:
    """The user is still holding Alt/Ctrl/Shift from the hotkey; without this Ctrl+F would become Ctrl+Alt+F."""
    u = ctypes.windll.user32
    held = [VK[k] for k in ("alt", "ctrl", "shift") if u.GetAsyncKeyState(VK[k]) & 0x8000]
    if held:
        _send([_ev(v, True) for v in held])
        time.sleep(0.01)


def game_foreground(hwnd: int) -> bool:
    return IS_WINDOWS and bool(hwnd) and ctypes.windll.user32.GetForegroundWindow() == hwnd


def _with_clipboard(text: str, keys_after_paste: list[tuple[str, ...]], before: list[tuple[str, ...]]) -> None:
    # own_clipboard: restoring the previous clipboard (often a copied item) must not open the price window when
    # clipboard_fallback is on
    with own_clipboard():
        previous = save_clipboard()
        set_clipboard_text(text)
        try:
            release_modifiers()
            for k in before:
                tap(*k)
                time.sleep(0.015)
            tap("ctrl", "v")
            time.sleep(0.015)
            for k in keys_after_paste:
                tap(*k)
                time.sleep(0.01)
        finally:
            time.sleep(0.06)                     # the game needs time to read the clipboard
            restore_clipboard(previous)


def send_chat(hwnd: int, text: str, submit: bool = True) -> bool:
    """Open the chat (Enter), clear the line, paste text, send (Enter). submit=False leaves the message in the chat
    line ("@Name ", for example)."""
    if not IS_WINDOWS or not game_foreground(hwnd):
        log.info("chat skipped: game is not in foreground")
        return False
    with _lock:
        _with_clipboard(text, [("enter",)] if submit else [], before=[("enter",), ("ctrl", "a")])
    log.info("chat: %s", text)
    return True


def stash_search(hwnd: int, query: str) -> bool:
    """Alt+F: Ctrl+F in the open stash -> paste "Name" in quotes -> Enter (the game highlights it)."""
    if not IS_WINDOWS or not game_foreground(hwnd):
        return False
    with _lock:
        _with_clipboard(f'"{query}"', [("enter",)], before=[("ctrl", "f"), ("ctrl", "a")])
    return True


def stash_tab(direction: int) -> None:
    """Ctrl+wheel: neighbouring stash tab (left/right arrow)."""
    with _lock:
        u = ctypes.windll.user32
        ctrl = bool(u.GetAsyncKeyState(VK["ctrl"]) & 0x8000)
        ev = [_ev(VK["ctrl"], True)] if ctrl else []
        k = VK["right"] if direction > 0 else VK["left"]
        ev += [_ev(k, False), _ev(k, True)]
        if ctrl:
            ev.append(_ev(VK["ctrl"], False))   # put Ctrl back the way it was: the user is holding it
        _send(ev)
