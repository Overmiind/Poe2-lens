"""Why the game dropped frames: finding the drops in a session recording and their likely causes.

The comparison is not with an "ideal" but with how the game ran during the last minute: 90 FPS is a problem after 160
and normal after 95. The cause is a conclusion from sensors, not a proof: ``explain`` lists everything that was unusual
at that moment, the most significant first. If nothing was unusual, it says so.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from statistics import median

from perf.sensors import WHY_HOT, WHY_POWER
from perf.session import Mark, Sample

USUAL = 120                    # number of samples that define the usual FPS (a minute)
ENOUGH = 10                    # before that there is nothing to compare with
SETTLE_S = 20.0                # a drop longer than this is the new normal (another map)

# cause -> (what happened, what to do); the translations are in ui/i18n.py
CAUSES: dict[str, tuple[str, str]] = {
    "loading": ("Zone loading", ""),
    "overlay": ("This overlay was reading the screen ({what}, {ms} ms)", "Scan with the hotkey when nothing is going on."),
    "vram": ("Video memory ran out ({used} of {all} GB)",
             "Lower the texture quality; close the browser and other programs that use the video card."),
    "gpu_hot": ("The video card slowed down from heat ({temp}°, {mhz} MHz)",
                "Clean the fans, raise the laptop, choose the performance cooling mode or limit FPS."),
    "gpu_power": ("The video card hit its power limit ({w} W, {mhz} MHz)",
                  "Choose the performance mode in the laptop utility, use the original charger or limit FPS."),
    "gpu_load": ("The video card could not keep up ({gpu}% load)",
                 "Lower shadows and lighting or choose a faster upscaling (DLSS) mode."),
    "battery": ("The laptop was running on battery", "Plug in the charger: on battery Windows and the video card save power."),
    "programs": ("Other programs took the processor: {names}", "Close them while playing."),
    "cpu_hot": ("The processor slowed down from heat ({temp}°, frequency {drop}% lower)",
                "Clean the fans, raise the laptop or choose the performance cooling mode."),
    "cpu_slow": ("The processor lowered its frequency by {drop}%", "Choose the performance mode in Windows and in the laptop utility."),
    "ram": ("Memory ran out ({free} GB free)", "Close the browser and other heavy programs."),
    "disk": ("The disk answered slowly ({ms} ms per request)", "Pause downloads and updates; keep free space on the disk."),
    "drivers": ("Drivers held the processor ({pct}% of all its time)",
                "Update the Wi-Fi, sound and video drivers; LatencyMon shows which one it is."),
    "shaders": ("The game itself loaded the processor much more than usual ({cores} cores): it was probably building shaders or loading the area",
                "It passes by itself: next time the same place goes smoother."),
    "thread": ("One thread of the game was the limit ({pct}% of a core): many monsters and effects",
               "The video card will not help here; limiting FPS makes the drops less visible."),
    "waiting": ("Neither the processor nor the video card was busy: the game was waiting for something", ""),
    "unknown": ("The sensors show nothing unusual", ""),
    "ping_local": ("Ping {ms} ms, and the router is slow too ({router} ms): Wi-Fi or phone hotspot",
                   "Use a cable or move closer to the router."),
    "ping_remote": ("Ping {ms} ms while the router answers quickly: the provider or the game server",
                    "Try another gateway on the login screen."),
    "ping": ("Ping {ms} ms", ""),
    "disconnect": ("Connection to the server was lost", ""),
}

# remarks about the whole session
NOTES: dict[str, str] = {
    "cap": "FPS is held by the limit {limit} from the game settings: this is not a drop.",
    "cpu_hot": "The processor was hotter than 95° for {pct}% of the time.",
    "gpu_hot": "The video card was slowed down by heat for {pct}% of the time.",
    "vram": "Video memory was almost full for {pct}% of the time.",
    "battery": "The laptop ran on battery for {pct}% of the time.",
    "programs": "Took the processor all the time: {names}.",
    "vram_log": "The game reported a lack of video memory {n} times while loading zones.",
    "composed": "Frames go through the Windows compositor: some program draws over the game. It adds a little latency.",
}


@dataclass
class Cause:
    key: str
    values: dict = field(default_factory=dict)


@dataclass
class Dip:
    """kind: loading | stutter (a single long frame) | drop (FPS fell) | lag (ping) | disconnect."""

    start: float
    end: float
    kind: str
    worst_ms: float = 0.0          # the longest frame; for lag, the highest ping
    before: float = 0.0            # usual FPS; for lag, the usual ping
    low: float = 0.0               # the worst FPS over half a second
    causes: list[Cause] = field(default_factory=list)

    @property
    def seconds(self) -> float:
        return self.worst_ms / 1000 if self.kind == "stutter" else self.end - self.start


def _values(samples, name: str) -> list[float]:
    return [v for s in samples if (v := getattr(s, name)) is not None]


def _usual(samples, name: str) -> float | None:
    v = _values(samples, name)
    return median(v) if v else None


def _loads(marks: list[Mark]) -> list[tuple[float, float]]:
    """Loading windows: the log line is written at the end, with one-second precision; after it the game is still
    loading the area."""
    return [(m.t - m.v - 1.5, m.t + 2.5) for m in marks if m.kind == "loading"]


def find_dips(samples: list[Sample], marks: list[Mark]) -> list[Dip]:
    loads = _loads(marks)
    calm: deque[float] = deque(maxlen=USUAL)
    before: deque[Sample] = deque(maxlen=USUAL)
    found: list[tuple[Dip, list[Sample], list[Sample]]] = []
    current: tuple[Dip, list[Sample], list[Sample]] | None = None
    unfocused = 0.0
    for s in samples:
        if not s.focused:
            unfocused = s.t
        fps = s.fps
        if fps is None or s.t - unfocused < 1.5:                 # the game is minimized or was just opened
            continue
        loading = any(a <= s.t and s.t - s.dt - s.worst / 1000 <= b for a, b in loads)
        usual = median(calm) if len(calm) >= ENOUGH else None
        stutter = drop = False
        if usual is not None:
            ms = 1000 / usual
            stutter, drop = s.worst >= max(2.5 * ms, ms + 20), fps < 0.7 * usual
        if current is not None and s.t - current[0].end > 1.5:
            found.append(current)
            current = None
        if stutter or drop:
            if current is None:
                current = (Dip(s.t - s.dt, s.t, "stutter", before=usual, low=fps), [], list(before))
            d, during, _ = current
            d.end, d.low, d.worst_ms = s.t, min(d.low, fps), max(d.worst_ms, s.worst)
            during.append(s)
            if d.end - d.start > SETTLE_S:
                found.append(current)
                current = None
                calm.clear()
                calm.extend(x.fps for x in during[-USUAL:])
        elif not loading:
            calm.append(fps)
            before.append(s)
    if current is not None:
        found.append(current)
    out = []
    for d, during, usual_s in found:
        slow = sum(s.fps < 0.7 * d.before for s in during)
        if any(a <= d.end and d.start - d.worst_ms / 1000 <= b for a, b in loads):
            d.kind, d.causes = "loading", [Cause("loading")]
        elif slow == 1 and d.worst_ms < max(2.5 * 1000 / d.before, 1000 / d.before + 20):
            continue                                             # one uneven sample is not a drop
        else:
            d.kind = "drop" if slow >= 2 else "stutter"
            d.causes = explain(d, during, usual_s[-60:], marks)
        out.append(d)
    return out


def explain(d: Dip, during: list[Sample], before: list[Sample], marks: list[Mark]) -> list[Cause]:
    out: list[Cause] = []

    def add(key: str, **values) -> None:
        out.append(Cause(key, values))

    def top(name: str) -> float:
        return max(_values(during, name), default=0.0)

    def usual(name: str) -> float:
        return _usual(before, name) or 0.0

    near = [m for m in marks if d.start - 1 <= m.t + m.v and m.t <= d.end + 0.3 and m.kind == "overlay" and m.v >= 0.15]
    if near:
        worst = max(near, key=lambda m: m.v)
        add("overlay", what=worst.x, ms=round(worst.v * 1000))
    full = [s for s in during if s.vram and s.vram_all and s.vram >= 0.97 * s.vram_all]
    if full or any(m.kind == "vram" and d.start - 3 <= m.t <= d.end + 3 for m in marks):
        add("vram", used=round(top("vram"), 1), all=round(top("vram_all"), 1))

    worst = max(during, key=lambda s: s.worst)
    share = (worst.worst_gpu if d.kind == "stutter" else _usual(during, "gpu_share")) or 0.0
    load = _usual(during, "gpu") or 0.0
    gpu_bound = share >= 0.8 or (d.kind == "drop" and load >= 96)
    if any(s.battery for s in during):
        add("battery")
    if gpu_bound:
        why = 0
        for s in during:
            why |= s.gpu_why
        mhz = min(_values(during, "gpu_mhz"), default=0.0)
        slower = mhz and mhz <= 0.92 * usual("gpu_mhz")
        if slower and why & WHY_HOT and top("gpu_temp") >= 80:
            add("gpu_hot", temp=round(top("gpu_temp")), mhz=round(mhz))
        elif slower and why & (WHY_POWER | WHY_HOT):
            add("gpu_power", w=round(top("gpu_w")), mhz=round(mhz))
        else:
            add("gpu_load", gpu=round(max(load, 100 * share)))
        return out

    names = {n: c for n, c in _programs(during, before).items() if c >= 1.0}
    if names and top("cpu") >= 80:
        add("programs", names=", ".join(f"{n} ({c:.0f})" for n, c in names.items()))
    mhz = min(_values(during, "mhz"), default=0.0)
    busy = top("thread") >= 60
    if busy and mhz and mhz <= 0.85 * usual("mhz"):
        drop = round(100 - 100 * mhz / usual("mhz"))
        if top("cpu_temp") >= 90:
            add("cpu_hot", temp=round(top("cpu_temp")), drop=drop)
        else:
            add("cpu_slow", drop=drop)
    free = min(_values(during, "ram_free"), default=99.0)
    if free < 1.0 or top("commit") >= 97:
        add("ram", free=round(free, 1))
    if top("disk_ms") >= max(25.0, 3 * usual("disk_ms")) and (top("disk") >= 50 or top("faults") >= 300 or top("read") >= 20):
        add("disk", ms=round(top("disk_ms")))
    if top("dpc") >= max(2.0, 3 * usual("dpc")):
        add("drivers", pct=round(top("dpc"), 1))
    if top("game") >= max(1.6 * usual("game"), usual("game") + 2):
        add("shaders", cores=round(top("game"), 1))
    if top("thread") >= 85:
        add("thread", pct=round(top("thread")))
    if not out:
        known = bool(_values(during, "thread"))
        add("waiting" if known and top("thread") < 60 and d.worst_ms >= 100 else "unknown")
    return out


def _programs(during: list[Sample], before: list[Sample]) -> dict[str, float]:
    """Other programs that took noticeably more CPU than usual: name -> cores."""
    was: dict[str, float] = {}
    for s in before:
        for n, c in s.top:
            was[n] = was.get(n, 0.0) + c / len(before)
    now: dict[str, float] = {}
    for s in during:
        for n, c in s.top:
            now[n] = max(now.get(n, 0.0), c)
    grown = {n: c for n, c in now.items() if c >= was.get(n, 0.0) + 1.0}
    return dict(sorted(grown.items(), key=lambda x: -x[1])[:3])


def find_lags(samples: list[Sample], marks: list[Mark]) -> list[Dip]:
    """Ping spikes and losses. There are half as many ping samples as others: once a second."""
    pings: deque[float] = deque(maxlen=60)
    routers: deque[float] = deque(maxlen=60)
    groups: list[tuple[Dip, list[Sample], float]] = []
    for i, s in enumerate(samples):
        base = median(pings) if len(pings) >= ENOUGH else None
        high = base is not None and (s.lost > 0 or s.ping is not None and s.ping >= max(2 * base, base + 60))
        if high:
            around = samples[max(0, i - 2):i + 3]                 # the router does not answer in the same sample
            if groups and s.t - groups[-1][0].end <= 4:
                groups[-1][0].end = s.t
                groups[-1][1].extend(around)
            else:
                usual_router = median(routers) if len(routers) >= ENOUGH else 0.0
                groups.append((Dip(s.t - s.dt, s.t, "lag", before=base), list(around), usual_router))
            d = groups[-1][0]
            d.worst_ms = max(d.worst_ms, 1000.0 if s.lost else s.ping)
        elif s.ping is not None:
            pings.append(s.ping)
            if s.router is not None:
                routers.append(s.router)
    out = []
    for d, around, usual_router in groups:
        if sum(s.lost > 0 or s.ping is not None and s.ping >= max(2 * d.before, d.before + 60) for s in {id(x): x for x in around}.values()) < 2:
            continue                                             # one slow answer is not noticeable in the game
        router = max(_values(around, "router"), default=None)
        lost = any(s.router_lost for s in around)
        ms = round(d.worst_ms)
        if lost or router is not None and router >= max(30.0, 3 * usual_router):
            d.causes = [Cause("ping_local", {"ms": ms, "router": "—" if lost else round(router)})]
        elif router is not None:
            d.causes = [Cause("ping_remote", {"ms": ms})]
        else:
            d.causes = [Cause("ping", {"ms": ms})]
        out.append(d)
    out += [Dip(m.t, m.t, "disconnect", causes=[Cause("disconnect")]) for m in marks if m.kind == "disconnect"]
    return sorted(out, key=lambda d: d.start)


def low_fps(ms: list[float], share: float = 0.01) -> float | None:
    """"1% low": the average FPS of the longest frames."""
    if len(ms) < 100:
        return None
    worst = sorted(ms, reverse=True)[:max(1, int(len(ms) * share))]
    return 1000 * len(worst) / sum(worst)


@dataclass
class Summary:
    seconds: float = 0.0
    fps: float | None = None
    low: float | None = None
    dips: list[Dip] = field(default_factory=list)             # everything by time, including ping and loading
    tally: list[tuple[str, int, float, Cause]] = field(default_factory=list)      # cause, times, seconds, worst example
    loads: int = 0
    load_s: float = 0.0
    peaks: dict[str, float] = field(default_factory=dict)     # the highest readings
    ping: float | None = None
    ping_bad: float | None = None                             # 95% of the answers are faster
    lost: float = 0.0                                         # lost, %
    notes: list[Cause] = field(default_factory=list)


def summarize(samples: list[Sample], marks: list[Mark], info: dict) -> Summary:
    out = Summary()
    if not samples:
        return out
    out.seconds = samples[-1].t - samples[0].t
    dips = find_dips(samples, marks)
    out.dips = sorted(dips + find_lags(samples, marks), key=lambda d: d.start)
    loads = _loads(marks)
    play = [s for s in samples if s.focused and not any(a <= s.t <= b for a, b in loads)]
    ms = [x for s in play for x in s.ms]
    if ms:
        out.fps, out.low = 1000 * len(ms) / sum(ms), low_fps(ms)
    groups: dict[str, list[Dip]] = {}
    for d in out.dips:
        if d.kind != "loading":
            groups.setdefault(d.causes[0].key, []).append(d)
    out.tally = sorted(((k, len(v), sum(d.seconds for d in v), max(v, key=lambda d: d.worst_ms).causes[0])
                        for k, v in groups.items()), key=lambda x: -x[2])
    times = [m.v for m in marks if m.kind == "loading"]
    out.loads, out.load_s = len(times), sum(times) / len(times) if times else 0.0
    for name in ("cpu_temp", "gpu_temp", "ssd_temp", "vram", "gpu_w"):
        if v := _values(samples, name):
            out.peaks[name] = max(v)
    pings = sorted(_values(samples, "ping"))
    lost = sum(s.lost for s in samples)
    if pings:
        out.ping, out.ping_bad = median(pings), pings[int(0.95 * (len(pings) - 1))]
        out.lost = 100 * lost / (len(pings) + lost)
    out.notes = _notes(samples, play, marks, info)
    return out


def _notes(samples: list[Sample], play: list[Sample], marks: list[Mark], info: dict) -> list[Cause]:
    out = []

    def share(test) -> int:
        return round(100 * sum(map(test, samples)) / len(samples))

    fps, limit = [f for s in play if (f := s.fps)], info.get("fps_limit")
    if fps and limit and abs(median(fps) - limit) <= 0.03 * limit:
        out.append(Cause("cap", {"limit": limit}))
    for key, test in (("cpu_hot", lambda s: (s.cpu_temp or 0) >= 95),
                      ("gpu_hot", lambda s: s.gpu_why & WHY_HOT and (s.gpu_temp or 0) >= 80),
                      ("vram", lambda s: s.vram and s.vram_all and s.vram >= 0.95 * s.vram_all),
                      ("battery", lambda s: s.battery)):
        if (pct := share(lambda s, t=test: bool(t(s)))) >= 5:
            out.append(Cause(key, {"pct": pct}))
    if n := sum(m.kind == "vram" for m in marks):
        out.append(Cause("vram_log", {"n": n}))
    spent: dict[str, float] = {}
    for s in samples:
        for name, cores in s.top:
            spent[name] = spent.get(name, 0.0) + cores / len(samples)
    heavy = sorted(((c, n) for n, c in spent.items() if c >= 0.7), reverse=True)
    if heavy:
        out.append(Cause("programs", {"names": ", ".join(f"{n} ({c:.1f})" for c, n in heavy)}))
    modes = [s.mode for s in play if s.mode]
    if modes and sum(m.startswith("Composed") for m in modes) > 0.5 * len(modes):
        out.append(Cause("composed"))
    return out
