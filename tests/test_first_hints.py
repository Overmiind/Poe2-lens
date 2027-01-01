"""The "press Alt+S" hint when a window is opened for the first time: once, and only in hotkey mode."""
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

pytest.importorskip("PySide6")

import config  # noqa: E402
from core.geometry import Rect, UIScaler  # noqa: E402
from modules.base import ModuleContext, Tick  # noqa: E402
from modules.expedition import ExpeditionModule  # noqa: E402
from modules.first_hints import FirstUseHints, key_label  # noqa: E402
from modules.ritual import RitualModule  # noqa: E402
from modules.well_of_souls import WellOfSoulsModule  # noqa: E402
from tests.test_expedition_real import TRUTH, _NoMarket, screen  # noqa: E402
from tests.test_modules_ocr import BACKEND  # noqa: E402
from tools.make_test_screens import ritual  # noqa: E402
from ui import i18n  # noqa: E402
from vision.capture import Frame  # noqa: E402
from vision.ocr_engine import OcrEngine  # noqa: E402
from vision.templates import IconMatcher  # noqa: E402

needs_ocr = pytest.mark.skipif(BACKEND is None, reason="no OCR backend")


@pytest.fixture(autouse=True)
def english(monkeypatch):
    monkeypatch.setattr(i18n, "_lang", "en")


def _tick(img, now=None):
    h, w = img.shape[:2]
    sc, client = UIScaler(w, h), Rect(0, 0, w, h)

    def grab(r):
        r = client if r is None else r.clamp_to(w, h)
        return Frame(r.crop(img), r, client, sc)
    return Tick(time.monotonic() if now is None else now, client, sc, grab)


def _window(name="ritual", place=(100, 50, "center-top")):
    w = SimpleNamespace(name=name, enabled=True, busy=False, active=False, hint_text="Press {key} to see the prices", looks=0)

    def hint_place(_t):
        w.looks += 1
        return place
    w.hint_place = hint_place
    return w


def _hints(*windows, saved=None, **settings):
    s = config.Settings(**settings)
    ctx = ModuleContext(ocr=OcrEngine(BACKEND), market=_NoMarket(), settings=s)
    return FirstUseHints(ctx, list(windows), lambda: saved is not None and saved.append(list(s.hints_seen))), s


BLACK = np.zeros((1080, 1920, 3), np.uint8)


def test_shown_once_and_then_the_screen_is_left_alone():
    w, saved = _window(), []
    h, s = _hints(w, saved=saved)
    out = h.process(_tick(BLACK))
    assert [b.text for b in out.items] == ["Press Alt+S to see the prices"] and out.ttl_s == h.SHOW_S
    # enabled: otherwise the pipeline would put the hint out at once
    assert saved == [["ritual"]] and h.enabled
    assert not h.due(_tick(BLACK, time.monotonic() + 99)) and h.process(_tick(BLACK)) is None and w.looks == 1
    s.hints_seen = []                                           # "show again" in the settings
    assert h.due(_tick(BLACK, time.monotonic() + 99))


def test_hotkey_already_used_in_the_window():
    w = _window()
    w.active = True
    h, s = _hints(w)
    assert h.process(_tick(BLACK)) is None and s.hints_seen == ["ritual"] and w.looks == 0


def test_hotkey_pressed_while_looking():
    h, s = _hints(_window())
    t = _tick(BLACK)
    h._pressed = t.now + 0.01
    assert h.process(t) is None and s.hints_seen == []


@pytest.mark.parametrize("settings", [{"show_first_hints": False}, {"scan_mode": "auto"}, {"hotkey_scan": ""}])
def test_disabled(settings):
    assert not _hints(_window(), **settings)[0].enabled


def test_module_turned_off_is_not_looked_for():
    w = _window()
    w.enabled = False
    assert not _hints(w)[0].due(_tick(BLACK, time.monotonic() + 99))


def test_key_label():
    assert key_label("ctrl+shift+h") == "Ctrl+Shift+H" and key_label("f7") == "F7"


@needs_ocr
def test_ritual_window_is_found(tmp_path):
    ctx = ModuleContext(ocr=OcrEngine(BACKEND), market=_NoMarket(), settings=config.Settings(), icon_matcher=IconMatcher(tmp_path))
    x, y, align = RitualModule(ctx).hint_place(_tick(ritual(tmp_path)))
    assert abs(x - 960) <= 6 and 175 <= y <= 200 and align == "center-top"
    assert RitualModule(ctx).hint_place(_tick(BLACK)) is None


@needs_ocr
@pytest.mark.parametrize("name", TRUTH)
def test_real_expedition_window_is_found(name):
    img, sc = screen(name)
    mod = ExpeditionModule(ModuleContext(ocr=OcrEngine(BACKEND), market=_NoMarket(), settings=config.Settings()))
    x, _y, _ = mod.hint_place(_tick(img))
    assert x > sc.to_px(config.DEFAULT_ROIS["expedition_list"]).x2


@needs_ocr
def test_other_real_screens_are_not_these_windows(tmp_path):
    """The stash, ground loot and the Well of Souls itself must not use up the Expedition or Ritual hint."""
    ctx = ModuleContext(ocr=OcrEngine(BACKEND), market=_NoMarket(), settings=config.Settings(), icon_matcher=IconMatcher(tmp_path))
    data = config.BASE_DIR / "tests" / "data" / "mrw"
    for f in ("filter-ground.jpg", "well-of-souls.jpg"):
        img = cv2.resize(cv2.imread(str(data / f)), (1920, 1080))
        assert ExpeditionModule(ctx).hint_place(_tick(img)) is None, f
        assert RitualModule(ctx).hint_place(_tick(img)) is None, f
    ground = cv2.resize(cv2.imread(str(data / "filter-ground.jpg")), (1920, 1080))
    assert WellOfSoulsModule(ctx, lambda: {}).hint_place(_tick(ground)) is None
