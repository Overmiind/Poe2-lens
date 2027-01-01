"""Performance monitor: drops with known causes in an artificial session, recording, the game log, frames."""
import io
import os
import random
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("win32pdh", reason="Windows only")

from PySide6.QtCore import Qt

from core import log_watcher as lw
from perf import diagnose, frames, monitor, network, sensors
from perf.session import KEEP, Mark, Sample, Session, Writer, load, saved

T0 = 1_798_000_000.0


def usual(i: int, rnd: random.Random, **changes) -> Sample:
    """Half a second of a normal game: 160 FPS, nothing is overloaded."""
    s = Sample(t=T0 + 0.5 * i, ms=[6.25 + rnd.uniform(-0.6, 0.6) for _ in range(80)], worst_gpu=0.6, gpu_share=0.6,
               mode="Hardware: Independent Flip", cpu=30 + rnd.uniform(-3, 3), thread=60.0, game=4.0, ours=0.02,
               top=[["chrome.exe", 0.4]], mhz=4200.0, cpu_temp=84.0, dpc=0.4, gpu=72.0, gpu_temp=74.0, gpu_mhz=2400.0,
               gpu_w=110.0, gpu_max_w=140.0, vram=8.0, vram_all=11.9, ram_free=10.0, commit=60.0, faults=0.0, disk_ms=0.3,
               disk=2.0, read=0.1, ssd_temp=56.0, ping=62.0 + rnd.uniform(-8, 8) if i % 2 else None,
               router=6.0 if i % 2 else None)
    for k, v in changes.items():
        setattr(s, k, v)
    return s


def session(events: dict[int, dict], n: int = 400) -> list[Sample]:
    rnd = random.Random(1)
    return [usual(i, rnd, **events.get(i, {})) for i in range(n)]


def slow(fps: float, **changes) -> dict:
    return {"ms": [1000 / fps] * max(1, round(fps / 2)), **changes}


def freeze(ms: float, **changes) -> dict:
    return {"ms": [6.25] * 60 + [ms], "worst_gpu": 0.1, **changes}


def reasons(events: dict, marks=(), n: int = 400) -> list[list[str]]:
    return [[c.key for c in d.causes] for d in diagnose.find_dips(session(events, n), list(marks))]


def during(a: int, b: int, **what) -> dict:
    return {i: what for i in range(a, b)}


def test_calm_game_has_no_drops():
    assert reasons({}) == [] and diagnose.find_lags(session({}), []) == []


@pytest.mark.parametrize("what, expected", [
    (slow(60, gpu_share=0.97, worst_gpu=0.97, gpu=99.0), "gpu_load"),
    (slow(60, gpu_share=0.97, gpu=99.0, gpu_mhz=1500.0, gpu_temp=87.0, gpu_why=0x20), "gpu_hot"),
    (slow(60, gpu_share=0.97, gpu=99.0, gpu_mhz=1500.0, gpu_temp=70.0, gpu_why=0x4), "gpu_power"),
    # some laptop drivers raise the power and heat flags together: the temperature decides
    (slow(60, gpu_share=0.97, gpu=99.0, gpu_mhz=1500.0, gpu_temp=70.0, gpu_why=0x24), "gpu_power"),
    (slow(60, gpu_share=0.4, thread=99.0), "thread"),
    (slow(60, gpu_share=0.4, thread=95.0, mhz=2600.0, cpu_temp=97.0), "cpu_hot"),
    (slow(60, gpu_share=0.4, thread=95.0, mhz=2600.0), "cpu_slow"),
    (slow(60, gpu_share=0.4, cpu=97.0, top=[["python.exe", 14.0]]), "programs"),
    (slow(60, gpu_share=0.4, game=14.0), "shaders"),
    (slow(60, gpu_share=0.4, disk_ms=80.0, disk=95.0), "disk"),
    (slow(60, gpu_share=0.4, ram_free=0.4), "ram"),
    (slow(60, gpu_share=0.4, dpc=5.0), "drivers"),
    (slow(60, gpu_share=0.4, vram=11.8), "vram"),
    (slow(60, gpu_share=0.4, battery=True), "battery"),
    (slow(60, gpu_share=0.4), "unknown"),
])
def test_reason_of_a_drop(what, expected):
    dips = diagnose.find_dips(session(during(200, 206, **what)), [])
    assert len(dips) == 1 and dips[0].kind == "drop"
    d = dips[0]
    assert d.causes[0].key == expected
    assert 155 < d.before < 165 and round(d.low) == 60 and 2.5 <= d.seconds <= 3.5


def test_busy_video_card_is_not_blamed_on_background_programs():
    """The GPU is fully loaded: background programs may have been busy, but it was the GPU that held the FPS."""
    what = slow(60, gpu_share=0.97, gpu=99.0, cpu=90.0, top=[["python.exe", 14.0]], thread=99.0)
    assert reasons(during(200, 206, **what)) == [["gpu_load"]]


def test_single_long_frame():
    dips = diagnose.find_dips(session({200: freeze(180, thread=30.0)}), [])
    assert [(d.kind, d.worst_ms, [c.key for c in d.causes]) for d in dips] == [("stutter", 180, ["waiting"])]
    assert reasons({200: freeze(20)}) == []                                  # 20 ms at 160 FPS is not noticeable
    assert reasons({200: freeze(180, worst_gpu=0.95)}) == [["gpu_load"]]


def test_own_scan_is_reported_honestly():
    scan = Mark(T0 + 99.6, "overlay", 0.9, "stash")
    assert reasons({200: freeze(90)}, [scan]) == [["overlay"]]
    assert reasons({200: freeze(90)}, [Mark(T0 + 80, "overlay", 0.9, "stash")]) == [["unknown"]]     # that was earlier


def test_zone_loading_is_not_a_drop():
    """The line "LOADING SCREEN … Duration" appears at the end of loading."""
    marks = [Mark(T0 + 103, "loading", 2.0, "Hive")]
    dips = diagnose.find_dips(session({203: freeze(700), 206: freeze(300), 300: freeze(120)}), marks)
    assert [d.kind for d in dips] == ["loading", "stutter"]
    s = diagnose.summarize(session({203: freeze(700), 206: freeze(300)}), marks, {})
    assert s.tally == [] and s.loads == 1 and s.load_s == 2.0


def test_heavier_map_becomes_the_new_normal():
    """After 20 seconds 90 FPS is the usual FPS, not one drop until the end of the session."""
    dips = diagnose.find_dips(session(during(150, 400, **slow(90, gpu_share=0.97, gpu=99.0))), [])
    assert len(dips) == 1 and dips[0].seconds < 22


def test_minimized_game_is_ignored():
    assert reasons(during(200, 230, **slow(20, focused=False))) == []


def test_ping_reason_depends_on_the_router():
    def lag(**what):
        return [d.causes[0].key for d in diagnose.find_lags(session(during(201, 208, **what)), [])]
    assert lag(ping=400.0, router=250.0) == ["ping_local"]
    assert lag(ping=400.0, router=6.0) == ["ping_remote"]
    assert lag(ping=None, lost=1, router=6.0) == ["ping_remote"]
    assert lag(ping=None, lost=1, router=None, router_lost=1) == ["ping_local"]
    silent = session({i: {"router": None, **({"ping": 400.0} if 201 <= i < 208 else {})} for i in range(400)})
    assert [d.causes[0].key for d in diagnose.find_lags(silent, [])] == ["ping"]                # the router never answers
    assert [d for d in diagnose.find_lags(session({201: {"ping": 400.0}}), [])] == []       # one answer is no problem
    assert [d.kind for d in diagnose.find_lags(session({}), [Mark(T0 + 50, "disconnect")])] == ["disconnect"]


def test_summary():
    events = {**during(200, 206, **slow(60, gpu_share=0.97, gpu=99.0)), **during(300, 310, **slow(60, gpu_share=0.97, gpu=99.0)),
              250: freeze(150, thread=95.0)}
    s = diagnose.summarize(session(events), [Mark(T0 + 5, "vram")], {"fps_limit": 160})
    assert [(k, n) for k, n, _, _ in s.tally] == [("gpu_load", 2), ("thread", 1)]
    assert 120 < s.fps < 160 and s.low < 61 and s.peaks["gpu_temp"] == 74
    assert {n.key for n in s.notes} == {"cap", "vram_log"}
    assert 55 < s.ping < 70 and s.lost == 0
    empty = diagnose.summarize([], [], {})
    assert empty.fps is None and empty.dips == []


def test_without_frames_only_sensors():
    data = session(during(0, 400, ms=[], battery=True))
    s = diagnose.summarize(data, [], {"fps_limit": 160})
    assert s.fps is None and [d for d in s.dips] == [] and [n.key for n in s.notes] == ["battery"]


def test_every_cause_has_values():
    from ui.perf_text import cause_text, note_text, report
    data = session({**during(200, 206, **slow(60, gpu_share=0.4, thread=95.0, mhz=2600.0, cpu_temp=97.0)),
                    **during(301, 308, ping=400.0, router=250.0)})
    s = diagnose.summarize(data, [], {"fps_limit": 160})
    assert s.dips and all(cause_text(c) for d in s.dips for c in d.causes) and all(note_text(c) for c in s.notes)
    assert "97°" in report(s, {"cpu": "X", "gpu": "Y", "fps_limit": 160}, "today")


def test_session_file(tmp_path):
    w = Writer(tmp_path, "2026-12-25_19-00-00", {"cpu": "X"})
    data = session({3: {"lost": 1, "battery": True}}, 12)
    for s in data:
        w.sample(s)
    w.mark(Mark(T0 + 1, "loading", 2.25, "Убежище"))
    w.close()
    with open(w.path, "a", encoding="utf-8") as fh:
        fh.write('{"t":17980')                                               # the computer hung in the middle of a line
    back = load(w.path)
    assert back.info == {"cpu": "X"} and back.marks == [Mark(T0 + 1, "loading", 2.25, "Убежище")]
    assert len(back.samples) == 12 and back.samples[3].lost == 1 and back.samples[3].battery
    assert back.samples[5].fps == pytest.approx(data[5].fps, rel=0.01) and back.samples[5].top == [["chrome.exe", 0.4]]


def test_old_and_empty_sessions_are_removed(tmp_path):
    for i in range(KEEP + 5):
        (tmp_path / f"2026-01-01_00-00-{i:02d}.jsonl").write_text("{}")
    (tmp_path / "notes.jsonl").write_text("{}")                              # someone else's file is left alone
    w = Writer(tmp_path, "2026-12-25_19-00-00", {})
    assert len(saved(tmp_path)) == KEEP
    w.close()                                                               # not a single sample
    assert len(saved(tmp_path)) == KEEP - 1 and (tmp_path / "notes.jsonl").exists()


def test_game_log_lines():
    line = "2026/12/25 14:29:57 374058093 e0a4afdb [{} Client 30700] {}"
    parse = lambda level, text: lw.parse_line(line.format(level, text))  # noqa: E731
    assert parse("INFO", "Connecting to instance server at 192.0.2.7:21360 ") == lw.ServerConnect("192.0.2.7")
    assert parse("INFO", "[LOADING SCREEN] (Shoreline Hideout) Duration = 2.25407 seconds") == lw.LoadingScreen("Shoreline Hideout", 2.25407)
    assert parse("WARN", "[TEXTURE] Insufficient VRAM") == lw.LowVideoMemory()
    assert isinstance(parse("INFO", "Abnormal disconnect: An unexpected disconnection occurred."), lw.Disconnected)
    assert parse("INFO", "Renly: Hello there") == lw.NpcSpoke("Renly")


CSV = """Application,ProcessID,SwapChainAddress,PresentMode,MsBetweenPresents,CPUStartQPCTimeInMs,MsCPUBusy,MsGPUBusy
PathOfExileSteam.exe,1,0x1,Hardware: Independent Flip,NA,1000.0,5.0,3.0
PathOfExileSteam.exe,1,0x1,Hardware: Independent Flip,6.2500,1006.0,5.0,5.0
PathOfExileSteam.exe,1,0x1,Hardware: Independent Flip,50.0,1056.0,5.0,NA
PathOfExileSteam.exe,1,0x1,Hardw"""


def test_presentmon_rows():
    rows = list(frames.read_rows(io.StringIO(CSV), 100.0))
    assert rows == [(pytest.approx(101.011), 6.25, 0.8, "Hardware: Independent Flip"),
                    (pytest.approx(101.061), 50.0, None, "Hardware: Independent Flip")]


def test_wrong_presentmon_is_not_used(tmp_path, monkeypatch):
    import httpx

    class Reply:
        content = b"not a program"

        def raise_for_status(self):
            return self
    monkeypatch.setattr(httpx, "get", lambda *a, **k: Reply())
    assert frames.fetch(tmp_path) is None and list(tmp_path.iterdir()) == []


def test_frames_are_split_between_samples():
    from collections import deque
    q = deque([(10.1, 6.0, 0.5, "A"), (10.4, 40.0, 0.9, "A"), (10.6, 7.0, 0.2, "B")])
    a, b = Sample(t=10.5), Sample(t=11.0)
    monitor.PerfMonitor._attach(a, q)
    monitor.PerfMonitor._attach(b, q)
    assert (a.ms, a.worst_gpu, a.mode) == ([6.0, 40.0], 0.9, "A") and a.gpu_share == pytest.approx(39 / 46)
    assert b.ms == [7.0] and not q


def test_game_settings(tmp_path):
    p = tmp_path / "c.ini"
    p.write_text("[DISPLAY]\nframerate_limit=160\nframerate_limit_enabled=true\nresolution_width=1920\nresolution_height=1200\n"
                 "upscale=DLSS\nupscale_quality=Balanced\ntexture_quality=High\naccount_name=secret\n", encoding="utf-8")
    assert monitor.game_settings(p) == {"fps_limit": 160, "screen": "1920×1200", "upscale": "DLSS Balanced", "textures": "High"}
    assert monitor.game_settings(tmp_path / "no.ini") == {}


def test_real_sensors():
    """On any machine: the values exist and are plausible, our own process is visible as the game."""
    s = sensors.Sensors()
    try:
        s.read(os.getpid(), set())
        end = time.perf_counter() + 0.3
        while time.perf_counter() < end:
            pass
        r = s.read(os.getpid(), set())
    finally:
        s.close()
    assert 0 <= r["cpu"] <= 100 and r["ram_free"] > 0 and 0 < r["commit"] <= 100
    assert 0.5 < r["game"] < 2.5 and 50 < r["thread"] <= 100
    assert set(r) <= {f for f in Sample.__slots__}


def test_board_sensor_that_never_changes_is_hidden():
    s = object.__new__(sensors.Sensors)
    s._zones = {}
    assert s._cpu_temp({"a": 3010.0}) is None and s._cpu_temp({"a": 3010.0}) is None
    assert s._cpu_temp({"a": 3610.0}) == pytest.approx(87.85)
    assert s._cpu_temp({"a": 3610.0, "b": 0.0}) == pytest.approx(87.85)


def test_ping_localhost():
    p = network.Pinger("test")
    p.address = "127.0.0.1"
    try:
        end = time.time() + 5
        got = (None, 0)
        while got == (None, 0) and time.time() < end:
            time.sleep(0.05)
            got = p.take()
    finally:
        p.stop()
    assert got[0] is not None and got[0] < 100 and got[1] == 0


def test_monitor_records_a_session(tmp_path, monkeypatch):
    """The whole path without the game: this process stands in for it, and ready-made frames stand in for PresentMon."""
    monkeypatch.setattr(frames, "rights", lambda: "no")
    monkeypatch.setattr(monitor, "STEP_S", 0.1)
    monkeypatch.setattr(monitor, "HOLD_S", 0.2)
    playing = [os.getpid()]
    m = monitor.PerfMonitor(lambda: (playing[0], True), tmp_path / "perf", tmp_path / "tools", tmp_path / "no.ini")
    monkeypatch.setattr(m.frames, "drain", lambda: [(time.time(), 6.0, 0.5, "A")])
    seen = []
    m.updated.connect(seen.append, Qt.DirectConnection)
    m.start()
    end = time.time() + 20
    while len([x for x in seen if x.playing]) < 15 and time.time() < end:
        m.on_scan("stash", 0.3)
        time.sleep(0.05)
    m.on_log_event(lw.LoadingScreen("Hive", 1.5), False, time.time())
    time.sleep(0.3)
    playing[0] = 0
    end = time.time() + 5
    while seen[-1].playing and time.time() < end:
        time.sleep(0.05)
    m.stop()
    assert not seen[-1].playing and not m.running
    path, = saved(tmp_path / "perf")
    s = load(path)
    assert len(s.samples) >= 12 and {x.kind for x in s.marks} == {"overlay", "loading"}
    assert any(x.ms for x in s.samples) and s.samples[-1].cpu is not None
    assert s.info["cores"] == sensors.CORES and sys.platform == "win32"


# --- windows -------------------------------------------------------------------------------------------
@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_panel_states(app):
    from ui.perf_panel import H, H_WAITING, PerfPanel
    p = PerfPanel((0, 0))
    assert p.height() == H_WAITING
    dip = diagnose.find_dips(session(during(200, 206, **slow(60, gpu_share=0.97, gpu=99.0))), [])[0]
    full = usual(1, random.Random(1))
    for live in (monitor.Live(True, "ok", full, 160.0, 120.0, [6.0] * 50 + [90.0] + [6.0] * 50, 60.0, 5.0, dip, 1),
                 monitor.Live(True, "no", Sample(t=T0)), monitor.Live(True, "ok", None), monitor.Live(True, "error", full)):
        p.apply(live)
        assert p.height() == H and not p.grab().isNull()
    p.apply(monitor.Live())
    assert p.height() == H_WAITING and not p.grab().isNull()


def test_report_window(app, tmp_path):
    from ui.perf_window import PerfWindow
    marks = [Mark(T0 + 51, "loading", 1.8, "Hive")]
    data = session({**during(200, 206, **slow(60, gpu_share=0.97, gpu=99.0)), 100: freeze(500), 300: freeze(150)})
    w = PerfWindow(tmp_path)
    w._show_rights("no")
    w._open()                                                    # there are no recordings yet
    assert w.table.rowCount() == 0 and not w.grab().isNull()
    assert w.ask.isVisibleTo(w) and w.ask_btn.isVisibleTo(w)
    w._show_rights("relogin")
    assert w.ask.isVisibleTo(w) and not w.ask_btn.isVisibleTo(w)
    w._show_rights("ok")
    assert not w.ask.isVisibleTo(w)
    s = Session(tmp_path / "x", {}, data, marks)
    w._show(s, diagnose.summarize(data, marks, {}))
    assert w.table.rowCount() == 2                               # zone loading is hidden
    w.loads.setChecked(True)
    assert w.table.rowCount() == 3
    w.table.selectRow(1)
    assert w.timeline.b - w.timeline.a < 60 and w.timeline.a < T0 + 100 < w.timeline.b
    w.timeline._hover = T0 + 100
    assert not w.grab().isNull()
    w.timeline.show_all()
    assert w.timeline.a == data[0].t and w.timeline.b == data[-1].t


def test_hotkey_and_settings():
    import config
    from modules.actions import OverlayActions
    from ui.settings_window import PAGES
    s = config.Settings()
    assert s.enable_perf is False and s.hotkey_perf == "alt+p"            # a diagnostic mode: it does not turn itself on
    assert {f[0] for _, fields in PAGES for f in fields} >= {"enable_perf", "hotkey_perf"}
    me = type("A", (), {"s": s, **{n: type("S", (), {"emit": None})() for n in ("_show_settings", "_show_regexes")}, "wiki": None, "poedb": None, "map_info": None,
                        "stash_search": None})()
    pressed = []
    b = OverlayActions.bindings(me, lambda: None, perf=lambda: pressed.append(1))
    b["alt+p"]()
    assert pressed == [1] and "alt+p" not in OverlayActions.bindings(me, lambda: None)
    keys = [s.price_check_hotkey, s.hotkey_scan, s.hotkey_craft, s.hotkey_wiki, s.hotkey_poedb, s.hotkey_map_info, s.hotkey_perf]
    assert len(set(keys)) == len(keys)
