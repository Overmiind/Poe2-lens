"""Ping of the game server and the router, like ``ping -t``, without administrator rights.

The game writes the server address to ``Client.txt`` on every zone change. The router is pinged as well: if both spiked,
the problem is Wi-Fi or tethering; if only the server did, it is the provider or GGG.
"""
from __future__ import annotations

import ctypes
import logging
import socket
import struct
import threading
import time
from ctypes import wintypes

log = logging.getLogger(__name__)
TIMEOUT_MS = 1000


def _dword(ip: str) -> int:
    return struct.unpack("<I", socket.inet_aton(ip))[0]


def gateway(ip: str) -> str | None:
    """The first hop on the way to ``ip``; None: the server is in the same network or there is no route."""
    row = (wintypes.DWORD * 14)()                    # MIB_IPFORWARDROW: [3] is the next hop
    if ctypes.WinDLL("iphlpapi").GetBestRoute(_dword(ip), 0, row) or not row[3]:
        return None
    hop = socket.inet_ntoa(struct.pack("<I", row[3]))
    return hop if hop != ip else None


class Pinger:
    """Pings ``address`` once a second; results accumulate until ``take()``."""

    def __init__(self, name: str):
        self.address: str | None = None
        self._results: list[float | None] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"ping-{name}", daemon=True)
        self._thread.start()

    def take(self) -> tuple[float | None, int]:
        """(worst answer, number lost) since the last call."""
        with self._lock:
            got, self._results = self._results, []
        return max((r for r in got if r is not None), default=None), sum(r is None for r in got)

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        icmp = ctypes.WinDLL("iphlpapi")
        icmp.IcmpCreateFile.restype = wintypes.HANDLE
        icmp.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
        icmp.IcmpSendEcho.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_char_p, wintypes.WORD, ctypes.c_void_p,
                                      ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        handle, reply = icmp.IcmpCreateFile(), ctypes.create_string_buffer(256)
        # an address that has answered at least once: one that is always silent is not a loss
        answered = ""
        while not self._stop.is_set():
            t0, ip = time.monotonic(), self.address
            if ip:
                ok = icmp.IcmpSendEcho(handle, _dword(ip), b"poe-lens" * 4, 32, None, reply, len(reply), TIMEOUT_MS)
                status, rtt = struct.unpack_from("<II", reply, 4)
                got = float(rtt) if ok and status == 0 else None
                if got is not None:
                    answered = ip
                if (got is not None or answered == ip) and ip == self.address:
                    with self._lock:
                        self._results.append(got)
            self._stop.wait(max(0.05, 1.0 - (time.monotonic() - t0)))
        icmp.IcmpCloseHandle(handle)
