"""One copy of the overlay: a second one would get no hotkeys and would show its own HUD with old settings.

The running copy writes down its process id, so a new one can close it if it hangs or loses its tray icon.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger(__name__)
MUTEX = "Local\\PoE2OverlaySingleInstance"
_TERMINATE, _QUERY, _SYNCHRONIZE = 0x0001, 0x1000, 0x00100000


class SingleInstance:
    def __init__(self, pid_file: Path, mutex: str = MUTEX):
        self.pid_file, self.mutex = pid_file, mutex
        self._handle = None

    def acquire(self) -> bool:
        """False: another copy is already running."""
        if sys.platform != "win32":
            return True
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        handle = k32.CreateMutexW(None, False, self.mutex)
        if ctypes.get_last_error() == 183:             # ERROR_ALREADY_EXISTS
            k32.CloseHandle(ctypes.c_void_p(handle))
            return False
        self._handle = handle
        try:
            self.pid_file.parent.mkdir(parents=True, exist_ok=True)
            self.pid_file.write_text(f"{os.getpid()} {_created(os.getpid())}", encoding="ascii")
        except OSError as exc:
            log.warning("pid file not written: %s", exc)
        return True

    def close_other(self) -> bool:
        """Terminate the running copy. False: it is not known which process it is, or Windows refused."""
        import pywintypes
        import win32api
        import win32event
        try:
            pid, created = (int(x) for x in self.pid_file.read_text(encoding="ascii").split())
            if created != _created(pid):               # the id already belongs to another program
                return False
            process = win32api.OpenProcess(_TERMINATE | _SYNCHRONIZE, False, pid)
            win32api.TerminateProcess(process, 1)
            return win32event.WaitForSingleObject(process, 5000) == win32event.WAIT_OBJECT_0
        except (OSError, ValueError, pywintypes.error) as exc:
            log.warning("the other copy was not closed: %s", exc)
            return False


def _created(pid: int) -> int:
    """When the process was created, in milliseconds: tells it apart from a new one with the same id."""
    import win32api
    import win32process
    return int(win32process.GetProcessTimes(win32api.OpenProcess(_QUERY, False, pid))["CreationTime"].timestamp() * 1000)
