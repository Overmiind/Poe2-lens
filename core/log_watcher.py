"""Watches PoE2's ``Client.txt``: zone changes, map generation, levels, deaths, NPC lines and campaign rewards (passive
books, Spirit) for the campaign guide.

watchdog gives an instant reaction; in addition, the file size is checked once a second (on some systems the game writes
without file system notifications). Only the new bytes since the last offset are read; if the file was rotated or
truncated, it is read from the start.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from pricing import ru_client

log = logging.getLogger(__name__)

# 2025/01/01 12:00:00 123456789 abcdef [INFO Client 1234] ...
_PREFIX = r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} \S+ \S+ \[\w+ Client \d+\]\s*"
RE_GENERATING = re.compile(_PREFIX + r'Generating level (\d+) area "([^"]+)"(?: with seed (\d+))?')
RE_SCENE = re.compile(_PREFIX + r"\[SCENE\] Set Source \[([^\]]+)\]")
RE_ENTERED = re.compile(_PREFIX + r": You have entered (.+?)\.?$")
RE_LEVEL = re.compile(_PREFIX + r": (\S+) \(([^)]+)\) is now level (\d+)")
RE_LEVEL_RU = re.compile(_PREFIX + r": (\S+) \(([^)]+)\) достигает (\d+) уровня")
# Russian client; the text may be preceded by the markup "<<set:MS>><<set:M>>"
RE_ENTERED_RU = re.compile(_PREFIX + r": Вы вошли в область (.+?)\.?$")
RE_SLAIN_RU = re.compile(_PREFIX + r": (\S+) был повержен\.")
_SET_TAGS = re.compile(r"<<set:\w+>>")
RE_SLAIN = re.compile(_PREFIX + r": (\S+) has been slain\.")
# @From <GUILD> Name: text   /   @To Name: text
RE_WHISPER = re.compile(_PREFIX + r"@(From|To|От кого|Кому) (?:<[^>]*> )?([^:]+): (.*)$")
RE_JOINED = re.compile(_PREFIX + r": (\S+) has joined the area\.")
RE_LEFT = re.compile(_PREFIX + r": (\S+) has left the area\.")
# rewards the game writes to the log: passive skill books and Spirit
RE_PASSIVE = re.compile(_PREFIX + r": You have received (\d+) Passive Skill Points?\.")
RE_SPIRIT = re.compile(_PREFIX + r": .+ has received \+(\d+) to \[Spirit")
# "[INFO Client 123] Renly: text" is an NPC or a boss speaking. System lines look like "] : text"; player chat starts
# with #, $, %, &, @
RE_NPC = re.compile(_PREFIX + r"([^#$%&@:<\[\] ][^:\r\n]{0,48}?): \S")
# for the performance monitor (perf/): server address, loading screen, lack of video memory, lost connection
RE_SERVER = re.compile(_PREFIX + r"Connecting to instance server at (\d+\.\d+\.\d+\.\d+):\d+")
RE_LOADING = re.compile(_PREFIX + r"\[LOADING SCREEN\] \((.*)\) Duration = ([\d.]+) seconds")
RE_LOW_VRAM = re.compile(_PREFIX + r"\[TEXTURE\] Insufficient VRAM")
RE_DISCONNECT = re.compile(_PREFIX + r"Abnormal disconnect: (.+)$")
RE_STAMP = re.compile(r"^(\d{4})/(\d\d)/(\d\d) (\d\d):(\d\d):(\d\d)")


@dataclass(frozen=True, slots=True)
class AreaGenerated:
    area_level: int
    area_id: str
    seed: int | None

    @property
    def is_map(self) -> bool:
        a = self.area_id.lower()
        return a.startswith("map") and "hideout" not in a

    @property
    def is_safe(self) -> bool:
        a = self.area_id.lower()
        return "hideout" in a or "town" in a


@dataclass(frozen=True, slots=True)
class ZoneEntered:
    name: str


@dataclass(frozen=True, slots=True)
class LevelUp:
    character: str
    char_class: str
    level: int


@dataclass(frozen=True, slots=True)
class Died:
    character: str


@dataclass(frozen=True, slots=True)
class Whisper:
    incoming: bool
    player: str
    text: str


@dataclass(frozen=True, slots=True)
class PlayerArea:
    player: str
    joined: bool


@dataclass(frozen=True, slots=True)
class NpcSpoke:
    name: str


@dataclass(frozen=True, slots=True)
class RewardReceived:
    kind: str          # passive | spirit
    amount: int


@dataclass(frozen=True, slots=True)
class ServerConnect:
    ip: str


@dataclass(frozen=True, slots=True)
class LoadingScreen:
    """Loading has finished."""

    area: str
    seconds: float


@dataclass(frozen=True, slots=True)
class LowVideoMemory:
    pass


@dataclass(frozen=True, slots=True)
class Disconnected:
    reason: str


LogEvent = AreaGenerated | ZoneEntered | LevelUp | Died | Whisper | PlayerArea | NpcSpoke | RewardReceived \
    | ServerConnect | LoadingScreen | LowVideoMemory | Disconnected


def line_time(line: str) -> float:
    """Time of a log line (local, epoch seconds); 0 if there is no prefix."""
    m = RE_STAMP.match(line)
    if not m:
        return 0.0
    y, mo, d, h, mi, sec = (int(x) for x in m.groups())
    try:
        return time.mktime((y, mo, d, h, mi, sec, 0, 0, -1))
    except (OverflowError, ValueError):
        return 0.0


def parse_line(line: str) -> LogEvent | None:
    if "<<set:" in line:
        line = _SET_TAGS.sub("", line)
    if m := RE_GENERATING.match(line):
        return AreaGenerated(int(m.group(1)), m.group(2), int(m.group(3)) if m.group(3) else None)
    if m := RE_SCENE.match(line):
        name = m.group(1)
        return ZoneEntered(ru_client.zone(name)) if name != "(null)" else None
    if m := RE_ENTERED.match(line):
        return ZoneEntered(m.group(1))
    if m := RE_ENTERED_RU.match(line):
        return ZoneEntered(ru_client.zone(m.group(1)))
    if m := RE_LEVEL.match(line) or RE_LEVEL_RU.match(line):
        return LevelUp(m.group(1), m.group(2), int(m.group(3)))
    if m := RE_SLAIN.match(line) or RE_SLAIN_RU.match(line):
        return Died(m.group(1))
    if m := RE_WHISPER.match(line):
        return Whisper(m.group(1) in ("From", "От кого"), m.group(2).strip(), m.group(3).strip())
    if m := RE_JOINED.match(line):
        return PlayerArea(m.group(1), True)
    if m := RE_LEFT.match(line):
        return PlayerArea(m.group(1), False)
    if m := RE_PASSIVE.match(line):
        return RewardReceived("passive", int(m.group(1)))
    if m := RE_SPIRIT.match(line):
        return RewardReceived("spirit", int(m.group(1)))
    if m := RE_SERVER.match(line):
        return ServerConnect(m.group(1))
    if m := RE_LOADING.match(line):
        return LoadingScreen(m.group(1), float(m.group(2)))
    if RE_LOW_VRAM.match(line):
        return LowVideoMemory()
    if m := RE_DISCONNECT.match(line):
        return Disconnected(m.group(1))
    if m := RE_NPC.match(line):
        return NpcSpoke(m.group(1).strip())
    return None


class ClientLogWatcher:
    def __init__(self, path: str | Path, on_event: Callable[[LogEvent], None], poll_s: float = 1.0):
        self.path = Path(path)
        self.listeners: list[Callable[[LogEvent], None]] = [on_event]
        self.replaying = False
        self.last_time = 0.0            # time of the line whose event is being handled now
        self.poll_s = poll_s
        self._offset = 0
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._observer = None
        self._thread: threading.Thread | None = None

    def start(self, replay_tail_bytes: int = 64_000) -> None:
        """replay_tail_bytes: read the tail of the log at start to learn the current zone and level (if the overlay
        is started in the middle of a map)."""
        if self.path.exists():
            size = self.path.stat().st_size
            self._offset = max(0, size - replay_tail_bytes)
            # the log tail is read only for the zone and level: old trades are not shown
            self.replaying = True
            self._read_new(skip_partial=self._offset > 0)
            self.replaying = False
        else:
            log.warning("Client.txt not found: %s (map timer disabled until it appears)", self.path)
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer

            watcher = self

            class _Handler(FileSystemEventHandler):
                def on_modified(self, event):
                    if Path(event.src_path).name.lower() == watcher.path.name.lower():
                        watcher._read_new()

            if self.path.parent.exists():
                self._observer = Observer()
                self._observer.schedule(_Handler(), str(self.path.parent), recursive=False)
                self._observer.daemon = True
                self._observer.start()
        except ImportError:
            log.warning("watchdog not installed, using polling only")
        self._thread = threading.Thread(target=self._poll, name="client-log-poll", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._observer:
            self._observer.stop()

    def _poll(self) -> None:
        while not self._stop.wait(self.poll_s):
            self._read_new()

    def _read_new(self, skip_partial: bool = False) -> None:
        # reading and dispatching share one lock: watchdog and poll read the file from different threads, and without it
        # a batch of lines could reach the subscribers before the previous one
        with self._lock:
            self._read_locked(skip_partial)

    def _read_locked(self, skip_partial: bool) -> None:
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return
        if size < self._offset:          # the file was truncated or recreated
            self._offset = 0
        if size == self._offset:
            return
        with open(self.path, "rb") as fh:
            fh.seek(self._offset)
            data = fh.read(size - self._offset)
        # read only up to the last line break
        cut = data.rfind(b"\n")
        if cut < 0:
            return
        self._offset += cut + 1
        chunk = data[:cut].decode("utf-8", errors="replace")
        lines = chunk.splitlines()
        if skip_partial and lines:
            lines = lines[1:]
        for line in lines:
            line = line.rstrip("\r")
            ev = parse_line(line)
            if ev is None or (self.replaying and isinstance(ev, (Whisper, PlayerArea))):
                continue
            self.last_time = line_time(line)
            for cb in self.listeners:
                try:
                    cb(ev)
                except Exception:
                    log.exception("log event handler failed")
