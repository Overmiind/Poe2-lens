"""Tuning the process on Windows for minimum latency.

* ``timeBeginPeriod(1)``: timer precision of 1 ms instead of 15.6 ms. Without it ``Event.wait(0.016)`` in the scheduler
  loop sleeps ~31 ms, and the cursor debounce drifts by 15 ms.
* Power Throttling (EcoQoS) off. The overlay never has the focus (the game does), so Windows 11 treats it as a
  background process: it moves the threads to the efficient E-cores of 12th gen Intel and later and ignores
  timeBeginPeriod. The EXECUTION_SPEED and IGNORE_TIMER_RESOLUTION flags turn this off.
* ABOVE_NORMAL process priority (optional): OCR does not starve while the game loads all cores. The game still gets its
  boost as the foreground process.
* OpenCV: SIMD is on, the number of internal threads is limited; we parallelize at the task level (ThreadPoolExecutor),
  not inside every operation.
"""
from __future__ import annotations

import atexit
import ctypes
import logging
import os
import sys
from ctypes import wintypes

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION = 0x4
ProcessPowerThrottling = 4
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000


class _PowerThrottlingState(ctypes.Structure):
    _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]


def apply_windows_optimizations(above_normal_priority: bool = True) -> None:
    configure_opencv()
    if not IS_WINDOWS:
        return
    k32 = ctypes.windll.kernel32
    # Without types, ctypes passes the process pseudo handle (-1) as a 32-bit int: on x64 that is an invalid HANDLE, and
    # SetPriorityClass fails with error 6
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.SetPriorityClass.restype = wintypes.BOOL
    k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.SetProcessInformation.restype = wintypes.BOOL
    k32.GetPriorityClass.argtypes, k32.GetPriorityClass.restype = [wintypes.HANDLE], wintypes.DWORD
    done = []
    try:
        winmm = ctypes.windll.winmm
        if winmm.timeBeginPeriod(1) == 0:
            atexit.register(winmm.timeEndPeriod, 1)
            done.append("1 ms timer")
    except OSError:
        log.debug("timeBeginPeriod unavailable")
    try:
        st = _PowerThrottlingState(1, PROCESS_POWER_THROTTLING_EXECUTION_SPEED
                                   | PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION, 0)
        ok = k32.SetProcessInformation(k32.GetCurrentProcess(), ProcessPowerThrottling,
                                       ctypes.byref(st), ctypes.sizeof(st))
        if not ok:   # Windows 10 does not know IGNORE_TIMER_RESOLUTION: retry without it
            st = _PowerThrottlingState(1, PROCESS_POWER_THROTTLING_EXECUTION_SPEED, 0)
            ok = k32.SetProcessInformation(k32.GetCurrentProcess(), ProcessPowerThrottling,
                                           ctypes.byref(st), ctypes.sizeof(st))
        if ok:
            done.append("no EcoQoS")
        else:
            log.warning("EcoQoS not disabled: error %d", k32.GetLastError())
    except (AttributeError, OSError):
        log.debug("SetProcessInformation unavailable")
    if above_normal_priority:
        if k32.SetPriorityClass(k32.GetCurrentProcess(), ABOVE_NORMAL_PRIORITY_CLASS) \
                and k32.GetPriorityClass(k32.GetCurrentProcess()) == ABOVE_NORMAL_PRIORITY_CLASS:
            done.append("ABOVE_NORMAL")
        else:
            log.warning("process priority not changed: error %d", k32.GetLastError())
    log.info("Windows optimizations applied: %s", ", ".join(done) or "none")


def configure_opencv(threads: int = 2) -> None:
    import cv2
    cv2.setUseOptimized(True)
    cv2.setNumThreads(threads)
    # onnxruntime (RapidOCR) must not take all cores while the game is running
    os.environ.setdefault("OMP_NUM_THREADS", str(threads))
