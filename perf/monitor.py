"""Performance monitor: a thread that polls the sensors twice a second while the game is running.

    sensors ─┐
    frames ──┼─> Sample ─> session file (.cache/perf) and memory (last 10 minutes) ─> updated signal ─> panel
    ping   ──┘             events: Client.txt and the work of the overlay itself

Frames arrive from Windows with a delay, so a sample is closed after ``HOLD_S``.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from core.log_watcher import Disconnected, LoadingScreen, LogEvent, LowVideoMemory, ServerConnect
from perf import diagnose
from perf.frames import FrameReader
from perf.network import Pinger, gateway
from perf.sensors import CORES, Sensors, cpu_name
from perf.session import Mark, Sample, Writer

log = logging.getLogger(__name__)
STEP_S = 0.5
HOLD_S = 1.5


@dataclass
class Live:
    """What the panel shows."""

    playing: bool = False                 # the game is running, recording is on
    frames: str = "off"                   # FrameReader.state
    sample: Sample | None = None
    fps: float | None = None              # over the last second
    low: float | None = None              # 1% low over a minute
    recent: list[float] = field(default_factory=list)      # frames of the last 10 seconds, ms
    ping: float | None = None
    router: float | None = None
    last: diagnose.Dip | None = None
    dips: int = 0                         # number of drops in the last 10 minutes


def game_settings(path: Path) -> dict:
    """Graphics settings from poe2_production_Config.ini, so the report shows what the game was played with."""
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return {}
    v = dict(line.split("=", 1) for line in lines if "=" in line)
    out = {}
    if v.get("framerate_limit_enabled") == "true" and v.get("framerate_limit", "").isdigit():
        out["fps_limit"] = int(v["framerate_limit"])
    if "resolution_width" in v:
        out["screen"] = f"{v['resolution_width']}×{v.get('resolution_height', '?')}"
    for key, name in (("renderer_type", "renderer"), ("texture_quality", "textures"), ("vsync", "vsync"), ("hdr", "hdr")):
        if key in v:
            out[name] = v[key]
    if v.get("upscale", "Off") != "Off":
        out["upscale"] = f"{v['upscale']} {v.get('upscale_quality', '')}".strip()
    return out


class PerfMonitor(QObject):
    updated = Signal(object)              # Live, from the monitor thread

    def __init__(self, game: Callable[[], tuple[int, bool]], folder: Path, tools: Path, game_config: Path):
        """game: (game process or 0, whether its window is active)."""
        super().__init__()
        self.game, self.folder, self.game_config = game, folder, game_config
        self.frames = FrameReader(tools)
        self.server = ""                  # address from Client.txt
        self._marks: deque[Mark] = deque(maxlen=2000)
        self._new_marks: deque[Mark] = deque()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None

    def start(self) -> None:
        if self._thread is None:
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(self._stop,), name="perf", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        thread, self._thread = self._thread, None
        if thread is not None:
            self._stop.set()
            thread.join(15)

    # --- events (any thread) ---------------------------------------------------------------------
    def on_log_event(self, ev: LogEvent, replaying: bool, at: float) -> None:
        if isinstance(ev, ServerConnect):
            self.server = ev.ip
        elif replaying or self._thread is None:
            pass
        elif isinstance(ev, LoadingScreen):
            self._new_marks.append(Mark(at, "loading", ev.seconds, ev.area))
        elif isinstance(ev, LowVideoMemory):
            self._new_marks.append(Mark(at, "vram"))
        elif isinstance(ev, Disconnected):
            self._new_marks.append(Mark(at, "disconnect"))

    def on_scan(self, name: str, seconds: float) -> None:
        """An overlay module was reading the screen: from ``seconds`` ago until now."""
        if self._thread is not None and seconds >= 0.05:
            self._new_marks.append(Mark(time.time() - seconds, "overlay", seconds, name))

    # --- thread ----------------------------------------------------------------------------------
    def _run(self, stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                pid, _ = self.game()
                if pid:
                    self._record(pid, stop)
                self.updated.emit(Live())
                stop.wait(2.0)
        except Exception:
            log.exception("performance monitor stopped")

    def _record(self, pid: int, stop: threading.Event) -> None:
        sensors = Sensors()
        info = {"cpu": cpu_name(), "cores": CORES, "gpu": sensors.gpu_name, **game_settings(self.game_config)}
        writer = Writer(self.folder, time.strftime("%Y-%m-%d_%H-%M-%S"), info)
        server, router = Pinger("server"), Pinger("router")
        self._new_marks.clear()
        self._marks.clear()
        self.frames.start(pid)
        log.info("performance log: %s, frames: %s", writer.path.name, self.frames.state)
        done: deque[Sample] = deque(maxlen=int(600 / STEP_S))
        waiting: deque[Sample] = deque()
        frames: deque[tuple] = deque()
        recent: deque[tuple[float, float]] = deque()
        live = Live(playing=True)
        last = time.time()
        tick = 0
        try:
            while not stop.wait(max(0.05, last + STEP_S - time.time())):
                now_pid, focused = self.game()
                if now_pid != pid:
                    break
                if self.server and self.server != server.address:
                    server.address, router.address = self.server, gateway(self.server)
                values = sensors.read(pid, {os.getpid(), self.frames.pid})
                now = time.time()
                s = Sample(t=now, dt=now - last, focused=focused, **values)
                s.ping, s.lost = server.take()
                s.router, s.router_lost = router.take()
                last = now
                waiting.append(s)
                new = self.frames.drain()
                frames.extend(new)
                recent.extend((f[0], f[1]) for f in new)
                while recent and recent[0][0] < now - 11:
                    recent.popleft()
                while waiting and waiting[0].t < now - HOLD_S:
                    s = waiting.popleft()
                    self._attach(s, frames)
                    done.append(s)
                    writer.sample(s)
                while self._new_marks:
                    m = self._new_marks.popleft()
                    self._marks.append(m)
                    writer.mark(m)
                tick += 1
                self._fill(live, waiting[-1] if waiting else s, recent, done, tick)
                self.updated.emit(live)
                live = replace(live)                             # the window already has the previous one
        finally:
            for s in waiting:
                self._attach(s, frames)
                writer.sample(s)
            writer.close()
            for part in (server, router, self.frames):
                part.stop()
            sensors.close()

    @staticmethod
    def _attach(s: Sample, frames: deque) -> None:
        """Frames shown before the end of the sample."""
        gpu_ms = known = 0.0
        while frames and frames[0][0] <= s.t:
            _, ms, gpu, mode = frames.popleft()
            if gpu is not None:
                gpu_ms, known = gpu_ms + gpu * ms, known + ms
            if ms >= max(s.ms, default=0.0):
                s.worst_gpu = gpu
            s.ms.append(ms)
            s.mode = mode
        s.gpu_share = gpu_ms / known if known else None

    def _fill(self, live: Live, s: Sample, recent: deque, done: deque, tick: int) -> None:
        live.frames, live.sample = self.frames.state, s
        live.recent = [ms for _, ms in recent]
        live.fps = None
        # otherwise the game is standing still or there are no frames
        if recent and recent[-1][0] > time.time() - 3:
            fresh = [ms for t, ms in recent if t > recent[-1][0] - 1]
            live.fps = 1000 * len(fresh) / sum(fresh)
        live.ping = s.ping if s.ping is not None else live.ping
        live.router = s.router if s.router is not None else live.router
        if tick % 4 == 0 and done:                               # every two seconds
            minute = [x for x in done if x.t > s.t - 60 and x.focused]
            live.low = diagnose.low_fps([ms for x in minute for ms in x.ms])
            samples, marks = list(done), list(self._marks)
            dips = [d for d in diagnose.find_dips(samples, marks) + diagnose.find_lags(samples, marks)
                    if d.kind != "loading" and d.end < samples[-1].t - 1.5]
            live.dips = len(dips)
            live.last = max(dips, key=lambda d: d.end, default=None)
