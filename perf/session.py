"""Game session recording: two samples a second and events, one JSON line each, in ``.cache/perf``.

The file is appended to at once, so after the game or the computer hangs you can see what came before.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, fields
from pathlib import Path

log = logging.getLogger(__name__)
KEEP = 30                      # how many recent sessions to keep


@dataclass(slots=True)
class Sample:
    """A sample covering ``dt`` seconds that ended at ``t``. None: there is no sensor or it was silent."""

    t: float
    dt: float = 0.5
    focused: bool = True
    # frames (PresentMon)
    ms: list = field(default_factory=list)      # time of every frame
    mode: str = ""                              # how frames reach the screen
    worst_gpu: float | None = None              # what share of the longest frame the GPU was working
    gpu_share: float | None = None              # the same, averaged over the sample
    # CPU
    cpu: float | None = None                    # the whole CPU, %
    thread: float | None = None                 # the busiest game thread, % of one core
    game: float | None = None                   # the game, cores
    ours: float | None = None                   # the overlay itself, cores
    top: list = field(default_factory=list)     # [[program, cores], …] without the game and the overlay
    mhz: float | None = None
    cpu_temp: float | None = None
    dpc: float | None = None                    # drivers: interrupts and DPC, % of the whole CPU
    # GPU
    gpu: float | None = None
    gpu_temp: float | None = None
    gpu_mhz: float | None = None
    gpu_w: float | None = None
    gpu_max_w: float | None = None
    gpu_why: int = 0                            # why the clocks were lowered, NVML bits
    vram: float | None = None                   # used, GB
    vram_all: float | None = None
    # memory and disk
    ram_free: float | None = None               # GB
    commit: float | None = None                 # % of the limit (RAM + page file)
    faults: float | None = None                 # the game: pages per second from disk
    disk_ms: float | None = None                # time of one request
    disk: float | None = None                   # disk load, %
    read: float | None = None                   # the game reads, MB/s
    ssd_temp: float | None = None
    # network
    ping: float | None = None                   # game server, ms
    lost: int = 0
    router: float | None = None
    router_lost: int = 0
    battery: bool = False

    @property
    def fps(self) -> float | None:
        total = sum(self.ms)
        return 1000.0 * len(self.ms) / total if total else None

    @property
    def worst(self) -> float:
        return max(self.ms, default=0.0)


@dataclass(slots=True)
class Mark:
    """An event: loading (v is seconds, x is the zone), vram, disconnect, overlay (v is seconds, x is the module)."""

    t: float
    kind: str
    v: float = 0.0
    x: str = ""


@dataclass
class Session:
    path: Path | None = None
    info: dict = field(default_factory=dict)            # hardware and the game's graphics settings
    samples: list[Sample] = field(default_factory=list)
    marks: list[Mark] = field(default_factory=list)


_DEFAULTS = {f.name: ([] if f.name in ("ms", "top") else f.default) for f in fields(Sample) if f.name != "t"}


def _short(v):
    return round(v, 2) if isinstance(v, float) else v


class Writer:
    def __init__(self, folder: Path, name: str, info: dict):
        folder.mkdir(parents=True, exist_ok=True)
        old = sorted(folder.glob("????-??-??_??-??-??.jsonl"))
        for p in old[:max(0, len(old) - KEEP + 1)]:
            p.unlink(missing_ok=True)
        self.path = folder / f"{name}.jsonl"
        self.count = 0
        self._fh = open(self.path, "w", encoding="utf-8")
        self._put({"info": info})

    def _put(self, row: dict) -> None:
        self._fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        self._fh.flush()

    def sample(self, s: Sample) -> None:
        row = {"t": round(s.t, 3)}
        for name, default in _DEFAULTS.items():
            v = getattr(s, name)
            if v != default:
                row[name] = [round(x, 1) for x in v] if name == "ms" else _short(v)
        self._put(row)
        self.count += 1

    def mark(self, m: Mark) -> None:
        self._put({"mark": m.kind, "t": round(m.t, 2), "v": round(m.v, 2), "x": m.x})

    def close(self) -> None:
        self._fh.close()
        if self.count < 10:                       # turned on and off again right away
            self.path.unlink(missing_ok=True)


def load(path: Path) -> Session:
    out = Session(path)
    names = set(_DEFAULTS) | {"t"}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:          # the last line was cut off together with the computer
                continue
            if "info" in row:
                out.info = row["info"]
            elif "mark" in row:
                out.marks.append(Mark(row["t"], row["mark"], row.get("v", 0.0), row.get("x", "")))
            elif "t" in row:
                out.samples.append(Sample(**{k: v for k, v in row.items() if k in names}))
    return out


def saved(folder: Path) -> list[Path]:
    """Recorded sessions, newest first."""
    return sorted(folder.glob("????-??-??_??-??-??.jsonl"), reverse=True)
