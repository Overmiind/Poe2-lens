"""Catching up from ``Client.txt`` at start: the last character level and the zones after a given time.

The log watcher re-reads only the tail (64 KB). The level may have changed hours ago, so the log is read from the end in
4 MB chunks (up to 256 MB) until an "is now level" line is found.
"""
from __future__ import annotations

import os
from pathlib import Path

from core.log_watcher import RE_GENERATING, RE_LEVEL, line_time

CHUNK = 4 << 20
LIMIT = 256 << 20


def _chunks_backwards(path: Path, limit: int = LIMIT):
    """Log lines from the end to the start, in chunks (each chunk in direct order)."""
    size = os.path.getsize(path)
    end, carry = size, b""
    with open(path, "rb") as fh:
        while end > 0 and size - end < limit:
            start = max(0, end - CHUNK)
            fh.seek(start)
            data = fh.read(end - start) + carry
            cut = data.find(b"\n") if start > 0 else -1
            carry, body = (data[:cut + 1], data[cut + 1:]) if cut >= 0 else (b"", data)
            end = start
            yield body.decode("utf-8", errors="replace").splitlines()


def last_level(path: str | Path) -> tuple[str, str, int] | None:
    """(character, class, level) from the last line "X (Class) is now level N"."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        for lines in _chunks_backwards(p):
            for line in reversed(lines):
                m = RE_LEVEL.match(line)
                if m:
                    return m.group(1), m.group(2), int(m.group(3))
    except OSError:
        return None
    return None


def areas_since(path: str | Path, since_s: float, limit: int = 64 << 20) -> list[tuple[float, str, int]]:
    """[(time, area id, level)]: zone generations after ``since_s``, in order."""
    p = Path(path)
    out: list[tuple[float, str, int]] = []
    if not p.exists():
        return out
    try:
        for lines in _chunks_backwards(p, limit):
            chunk, older = [], False
            for line in lines:
                m = RE_GENERATING.match(line)
                if not m:
                    continue
                t = line_time(line)
                if t <= since_s:
                    older = True
                    continue
                chunk.append((t, m.group(2), int(m.group(1))))
            out = chunk + out
            if older:
                break
    except OSError:
        pass
    return out
