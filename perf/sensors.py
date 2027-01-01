"""Sensors without administrator rights and without touching the game process.

* CPU, memory, disk, board sensor (ACPI): Windows performance counters (PDH);
* processes and threads: ``NtQuerySystemInformation``, one call for the whole system, the game process is not opened;
* GPU: NVML from the NVIDIA driver; for others, load and memory from Windows counters, without temperature;
* SSD temperature: a request to the disk driver.

The exact core temperature requires a driver in the Windows kernel, so the board sensor is used. In laptops it usually
sits next to the CPU; a sensor whose readings never change is not shown.
"""
from __future__ import annotations

import ctypes
import logging
import os
import struct
import time
from ctypes import wintypes

import win32pdh

log = logging.getLogger(__name__)
CORES = os.cpu_count() or 1
GB = 1024 ** 3

# why the GPU lowered its clocks (nvmlClocksEventReason…)
WHY_POWER = 0x4 | 0x80                 # power limit, power brake
WHY_HOT = 0x8 | 0x20 | 0x40            # overheating

_COUNTERS = {
    "cpu": r"\Processor Information(_Total)\% Processor Time",
    "perf": r"\Processor Information(_Total)\% Processor Performance",
    "base": r"\Processor Information(_Total)\Processor Frequency",
    "dpc": r"\Processor Information(_Total)\% DPC Time",
    "irq": r"\Processor Information(_Total)\% Interrupt Time",
    "ram": r"\Memory\Available Bytes",
    "commit": r"\Memory\% Committed Bytes In Use",
    "disk_s": r"\PhysicalDisk(_Total)\Avg. Disk sec/Transfer",
    "idle": r"\PhysicalDisk(_Total)\% Idle Time",
    "zones": r"\Thermal Zone Information(*)\High Precision Temperature",
}
_GPU_COUNTERS = {
    "engines": r"\GPU Engine(*engtype_3D)\Utilization Percentage",
    "vram": r"\GPU Adapter Memory(*)\Dedicated Usage",
}


class Counters:
    def __init__(self, names: dict[str, str]):
        self._query = win32pdh.OpenQuery()
        self._handles = {}
        for key, path in names.items():
            try:
                self._handles[key] = ("*" in path, win32pdh.AddEnglishCounter(self._query, path))
            except win32pdh.error as exc:
                log.info("no counter %s: %s", path, exc)
        self.read()                                # rates are calculated from the previous reading

    def read(self) -> dict:
        out = {}
        try:
            win32pdh.CollectQueryData(self._query)
        except win32pdh.error:
            return out
        for key, (many, h) in self._handles.items():
            try:
                out[key] = (win32pdh.GetFormattedCounterArray(h, win32pdh.PDH_FMT_DOUBLE) if many
                            else win32pdh.GetFormattedCounterValue(h, win32pdh.PDH_FMT_DOUBLE)[1])
            except win32pdh.error:                 # first reading, or the counter disappeared for a moment
                pass
        return out

    def close(self) -> None:
        win32pdh.CloseQuery(self._query)


class Nvidia:
    def __init__(self):
        self._lib = ctypes.WinDLL("nvml.dll")      # OSError: no NVIDIA driver
        if self._lib.nvmlInit_v2():
            raise OSError("NVML init failed")
        self._dev = ctypes.c_void_p()
        if self._lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self._dev)):
            self._lib.nvmlShutdown()
            raise OSError("no NVIDIA device")
        name = ctypes.create_string_buffer(96)
        self._lib.nvmlDeviceGetName(self._dev, name, 96)
        self.name = name.value.decode(errors="replace")

    def _uint(self, fn: str, *args) -> float | None:
        v = ctypes.c_uint()
        return float(v.value) if getattr(self._lib, fn)(self._dev, *args, ctypes.byref(v)) == 0 else None

    def read(self) -> dict:
        rates, mem, why = (ctypes.c_uint * 2)(), (ctypes.c_ulonglong * 3)(), ctypes.c_ulonglong()
        out = {"gpu_temp": self._uint("nvmlDeviceGetTemperature", 0), "gpu_mhz": self._uint("nvmlDeviceGetClockInfo", 0)}
        if self._lib.nvmlDeviceGetUtilizationRates(self._dev, rates) == 0:
            out["gpu"] = float(rates[0])
        if self._lib.nvmlDeviceGetMemoryInfo(self._dev, mem) == 0:          # total, free, used
            out["vram"], out["vram_all"] = mem[2] / GB, mem[0] / GB
        if self._lib.nvmlDeviceGetCurrentClocksThrottleReasons(self._dev, ctypes.byref(why)) == 0:
            out["gpu_why"] = why.value
        for key, fn in (("gpu_w", "nvmlDeviceGetPowerUsage"), ("gpu_max_w", "nvmlDeviceGetEnforcedPowerLimit")):
            mw = self._uint(fn)
            out[key] = mw / 1000 if mw is not None else None
        return out

    def close(self) -> None:
        self._lib.nvmlShutdown()


class AnyGpu:
    """Not an NVIDIA GPU: load is the busiest 3D engine, memory is the fullest card."""

    name = ""

    def __init__(self):
        self._counters = Counters(_GPU_COUNTERS)

    def read(self) -> dict:
        r = self._counters.read()
        engines: dict[str, float] = {}
        for inst, v in (r.get("engines") or {}).items():     # pid_1_luid_…_phys_0_eng_0_engtype_3D
            key = inst.partition("_luid_")[2]
            engines[key] = engines.get(key, 0.0) + v
        used = max((r.get("vram") or {}).values(), default=None)
        return {"gpu": min(100.0, max(engines.values())) if engines else None,
                "vram": used / GB if used is not None else None}

    def close(self) -> None:
        self._counters.close()


class Processes:
    """Who is using the CPU. Parses the SystemProcessInformation response (x64)."""

    def __init__(self):
        self._nt = ctypes.WinDLL("ntdll")
        self._buf = ctypes.create_string_buffer(1 << 20)
        self._at = 0.0
        self._cpu: dict[tuple[int, int], int] = {}            # (pid, created) -> kernel and user time, 100 ns
        self._threads: dict[int, int] = {}
        self._game = (0, 0, 0)                                # pid, pages from disk, bytes read

    def _query(self) -> bool:
        need = wintypes.ULONG()
        for _ in range(4):
            status = self._nt.NtQuerySystemInformation(5, self._buf, len(self._buf), ctypes.byref(need)) & 0xFFFFFFFF
            if status != 0xC0000004:                          # STATUS_INFO_LENGTH_MISMATCH
                return status == 0
            self._buf = ctypes.create_string_buffer(need.value + (1 << 18))
        return False

    def read(self, game_pid: int, ours: set[int]) -> dict:
        if not self._query():
            return {}
        now, buf, base = time.perf_counter(), self._buf, ctypes.addressof(self._buf)
        dt, self._at = now - self._at, now
        first, prev, self._cpu = not self._cpu, self._cpu, {}
        spent: dict[str, float] = {}
        out = {"game": None, "thread": None, "ours": 0.0}
        pos = 0
        while True:
            step, count = struct.unpack_from("<II", buf, pos)
            faults, = struct.unpack_from("<I", buf, pos + 16)
            created, user, kernel = struct.unpack_from("<qqq", buf, pos + 32)
            length, _, name_ptr = struct.unpack_from("<HH4xQ", buf, pos + 56)
            pid, = struct.unpack_from("<Q", buf, pos + 80)
            self._cpu[(pid, created)] = user + kernel
            cores = max(0, user + kernel - prev.get((pid, created), 0 if not first else user + kernel)) / 1e7 / dt
            if pid == game_pid:
                read, = struct.unpack_from("<q", buf, pos + 232)
                threads = {}
                for i in range(count):
                    p = pos + 256 + 80 * i
                    k, u = struct.unpack_from("<qq", buf, p)
                    threads[struct.unpack_from("<Q", buf, p + 48)[0]] = k + u
                if self._game[0] == pid:
                    busiest = max((v - self._threads.get(t, v) for t, v in threads.items()), default=0)
                    out.update(game=cores, thread=min(100.0, busiest / 1e5 / dt),
                               faults=max(0, faults - self._game[1]) / dt, read=max(0, read - self._game[2]) / dt / 2 ** 20)
                self._threads, self._game = threads, (pid, faults, read)
            elif pid in ours:
                out["ours"] += cores
            elif pid and cores > 0.05:                        # pid 0 is the idle process
                off = name_ptr - base
                name = buf[off:off + length].decode("utf-16-le", "replace") if name_ptr else "?"
                spent[name] = spent.get(name, 0.0) + cores
            if not step:
                break
            pos += step
        if first:
            return {}
        out["top"] = [[n, round(c, 2)] for n, c in sorted(spent.items(), key=lambda x: -x[1])[:4]]
        return out


class Drives:
    """Disk temperature: StorageDeviceTemperatureProperty, the hottest one."""

    def __init__(self):
        k = self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                  wintypes.DWORD, wintypes.HANDLE]
        k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                      wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        self._handles = [h for n in range(8) if (h := k.CreateFileW(rf"\\.\PhysicalDrive{n}", 0, 3, None, 3, 0, None))
                         not in (None, wintypes.HANDLE(-1).value)]

    def read(self) -> float | None:
        temps, query, out, got = [], struct.pack("<II4x", 52, 0), ctypes.create_string_buffer(512), wintypes.DWORD()
        for h in self._handles:
            if self._k.DeviceIoControl(h, 0x2D1400, query, len(query), out, 512, ctypes.byref(got), None) and got.value >= 40:
                t, = struct.unpack_from("<h", out, 26)        # first sensor: number, temperature, thresholds
                if 0 < t < 125:
                    temps.append(float(t))
        return max(temps, default=None)

    def close(self) -> None:
        for h in self._handles:
            self._k.CloseHandle(h)


class Sensors:
    """All sensors together. A broken source does not get in the way of the others."""

    def __init__(self):
        self._counters = Counters(_COUNTERS)
        self._processes = Processes()
        self._drives = Drives()
        self._ssd: float | None = None
        self._ssd_at = 0.0
        self._zones: dict[str, set[float]] = {}
        try:
            self._gpu: Nvidia | AnyGpu = Nvidia()
        except (OSError, AttributeError) as exc:
            log.info("NVML is not available (%s): GPU load from Windows counters, no temperature", exc)
            self._gpu = AnyGpu()

    @property
    def gpu_name(self) -> str:
        return self._gpu.name

    def _cpu_temp(self, zones: dict[str, float]) -> float | None:
        live = []
        for name, v in zones.items():
            c = v / 10 - 273.15
            if 5 < c < 125:
                seen = self._zones.setdefault(name, set())
                if len(seen) < 2:
                    seen.add(v)
                # the reading has changed at least once: the sensor is alive
                if len(seen) > 1:
                    live.append(c)
        return max(live, default=None)

    def read(self, game_pid: int, ours: set[int]) -> dict:
        """``Sample`` fields; what is missing stays missing."""
        c = self._counters.read()
        out = {"cpu": c.get("cpu"), "commit": c.get("commit"), "cpu_temp": self._cpu_temp(c.get("zones") or {})}
        if "perf" in c and "base" in c:
            out["mhz"] = c["base"] * c["perf"] / 100
        if "dpc" in c:
            out["dpc"] = c["dpc"] + c.get("irq", 0.0)
        if "ram" in c:
            out["ram_free"] = c["ram"] / GB
        if "disk_s" in c:
            out["disk_ms"] = c["disk_s"] * 1000
        if "idle" in c:
            out["disk"] = min(100.0, max(0.0, 100 - c["idle"]))
        out.update(self._gpu.read())
        out.update(self._processes.read(game_pid, ours))
        if time.monotonic() - self._ssd_at > 5:
            self._ssd, self._ssd_at = self._drives.read(), time.monotonic()
        out["ssd_temp"] = self._ssd
        out["battery"] = on_battery()
        return out

    def close(self) -> None:
        for part in (self._counters, self._gpu, self._drives):
            part.close()


def on_battery() -> bool:
    status = (ctypes.c_ubyte * 12)()                           # SYSTEM_POWER_STATUS: the first byte is AC power
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(status)) and status[0] == 0


def cpu_name() -> str:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except OSError:
        return ""
