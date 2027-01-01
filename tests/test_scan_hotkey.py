"""Hotkey mode: screen modules do not run in the background, and a key press runs them exactly once."""
import time

import pytest

pytest.importorskip("PySide6")

from core.geometry import Rect  # noqa: E402
from core.pipeline import VisionPipeline  # noqa: E402
from modules.base import VisionModule  # noqa: E402
from ui.draw_items import Badge, ModuleOutput  # noqa: E402
from vision.capture import FrameSource  # noqa: E402


class Source(FrameSource):
    pos, ui_scale = (500, 500), 1.0

    def client_rect(self):
        return Rect(0, 0, 1920, 1080)

    def grab(self, sub=None):
        return None

    def cursor_client(self):
        return self.pos


class Counting(VisionModule):
    on_demand = True

    def __init__(self, name, cursor_bound=False):
        super().__init__(None)
        self.name, self.cursor_bound, self.runs = name, cursor_bound, []

    def due(self, t):
        return t.resting if self.cursor_bound else True

    def process(self, t):
        self.runs.append(t.scan)
        return ModuleOutput(self.name, [Badge(0, 0, "X")], 1.0)


class Background(Counting):
    on_demand = False


def _spin(p, seconds, src=None, moving=False):
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        if moving:
            src.pos = (src.pos[0] + 7, 500)
        p._iteration(time.monotonic())
        time.sleep(0.01)
    p.pool.shutdown(wait=True)
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()          # signals from the workers arrive through the queue


def test_hotkey_mode_runs_once_per_press():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    ritual, hover, hud = Counting("ritual"), Counting("hover", cursor_bound=True), Background("hud")
    src = Source()
    p = VisionPipeline(src, [ritual, hover, hud], hover_debounce_ms=30, on_demand=lambda: True, scan_ttl=lambda: 9)
    ttls = []
    p.output_ready.connect(lambda o: ttls.append((o.module, o.ttl_s)))
    p._iteration(time.monotonic())
    time.sleep(0.05)
    p.request_scan()
    _spin(p, 0.3)
    assert ritual.runs == [True] and hover.runs == [True]      # once each, despite 30 iterations
    assert len(hud.runs) > 1                                  # background modules are not affected
    assert ("ritual", 9) in ttls                              # the result stays for scan_show_s


def test_hover_scan_waits_for_cursor_to_stop():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    hover, src = Counting("hover", cursor_bound=True), Source()
    p = VisionPipeline(src, [hover], hover_debounce_ms=30, on_demand=lambda: True)
    p.request_scan()
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.15:                       # the cursor is still moving
        src.pos = (src.pos[0] + 7, 500)
        p._iteration(time.monotonic())
        time.sleep(0.01)
    assert hover.runs == []
    _spin(p, 0.15)
    assert hover.runs == [True]


def test_auto_mode_unchanged():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    ritual = Counting("ritual")
    p = VisionPipeline(Source(), [ritual], on_demand=lambda: False)
    _spin(p, 0.1)
    assert len(ritual.runs) > 1 and not any(ritual.runs)


def test_hotkey_only_module_in_background_mode_and_click_clears_it():
    """Stash: only by hotkey even in background mode; a click puts the price tags out (the tab may have changed)."""
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from vision.capture import VK_LBUTTON
    stash, ritual, src = Counting("stash"), Counting("ritual"), Source()
    stash.hotkey_only = stash.clear_on_input = True
    pressed = set()
    src.key_down = lambda vk: vk in pressed
    p = VisionPipeline(src, [stash, ritual], on_demand=lambda: False, scan_ttl=lambda: 9)
    out = []
    p.output_ready.connect(lambda o: out.append((o.module, bool(o.items))))
    p._iteration(time.monotonic())
    time.sleep(0.05)
    assert stash.runs == [] and ritual.runs
    p.request_scan()
    p._iteration(time.monotonic())
    time.sleep(0.05)
    assert stash.runs == [True]
    QApplication.processEvents()
    stash.active = True
    pressed.add(VK_LBUTTON)
    p._iteration(time.monotonic())
    p.pool.shutdown(wait=True)
    QApplication.processEvents()
    assert [o for o in out if o[0] == "stash"] == [("stash", True), ("stash", False)] and not stash.active


def test_scan_hotkey_works_in_background_mode():
    import config
    from modules.actions import OverlayActions
    s = config.Settings()
    s.scan_mode = "auto"
    scan = lambda: None
    assert OverlayActions.bindings(type("A", (), {"s": s, **{n: type("S", (), {"emit": None})() for n in ("_show_settings", "_show_regexes")},
                                                  **{n: None for n in ("wiki", "poedb", "map_info", "stash_search")}})(),
                                   lambda: None, scan)[s.hotkey_scan] is scan
