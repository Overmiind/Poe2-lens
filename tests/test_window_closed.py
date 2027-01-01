"""Alt+S price tags go out by themselves: a quarter of a second after the game window is closed, or when the time is
up."""
import time

import cv2
import numpy as np
import pytest

pytest.importorskip("PySide6")

import config  # noqa: E402
from core.geometry import Rect, UIScaler  # noqa: E402
from core.pipeline import VisionPipeline  # noqa: E402
from modules.base import ModuleContext  # noqa: E402
from modules.expedition import ExpeditionModule  # noqa: E402
from modules.ritual import RitualModule  # noqa: E402
from modules.stash_value import StashValueModule  # noqa: E402
from modules.well_of_souls import WellOfSoulsModule  # noqa: E402
from pricing.market_service import MarketService, PriceResult  # noqa: E402
from pricing.providers import create_provider  # noqa: E402
from tests.test_expedition_real import screen as expedition_screen  # noqa: E402
from tests.test_modules_ocr import BACKEND  # noqa: E402
from tests.test_stash_value import _matcher, _shot  # noqa: E402
from tests.test_well_of_souls import CLASSES  # noqa: E402
from tools.make_test_screens import ritual  # noqa: E402
from ui.draw_items import Badge, FrameBox, ModuleOutput  # noqa: E402
from ui.overlay_window import OverlayWindow  # noqa: E402
from vision.capture import Frame, FrameSource  # noqa: E402
from vision.ocr_engine import OcrEngine  # noqa: E402
from vision.templates import IconMatcher  # noqa: E402

MRW = config.BASE_DIR / "tests" / "data" / "mrw"


@pytest.fixture(scope="module", autouse=True)
def app():
    from PySide6.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


class Screen(FrameSource):
    """A screen whose picture can be changed."""

    ui_scale = 1.0

    def __init__(self, img):
        self.img = img

    def client_rect(self):
        return Rect(0, 0, self.img.shape[1], self.img.shape[0])

    def grab(self, sub=None):
        client = self.client_rect()
        r = client if sub is None else sub.clamp_to(client.w, client.h)
        return Frame(r.crop(self.img), r, client, UIScaler(client.w, client.h))


def _market():
    m = MarketService(create_provider("mock"), None, "Mock")
    m.get_price = lambda name, count=1, level=None, fuzzy=True: PriceResult(
        query=name, found=True, name=name, count=count, unit_ex=1.0, total_ex=float(count))
    return m


def _window(name, tmp_path):
    """(screenshot with the window open, module)"""
    ctx = ModuleContext(ocr=OcrEngine(BACKEND) if BACKEND else None, market=_market(), settings=config.Settings())
    if name == "stash":
        if _matcher() is None:
            pytest.skip("no icons")
        ctx.icon_matcher, shot = _matcher(), _shot("regular-tab-live")
        h = shot.shape[0] * 1440 // 1130
        img = np.zeros((h, h * 16 // 9, 3), np.uint8)
        img[:shot.shape[0], :shot.shape[1]] = shot
        return img, StashValueModule(ctx)
    if BACKEND is None:
        pytest.skip("no OCR backend")
    if name == "expedition":
        return expedition_screen("1920_test03")[0], ExpeditionModule(ctx)
    if name == "ritual":
        img = ritual(tmp_path)
        ctx.icon_matcher = IconMatcher(tmp_path)
        return img, RitualModule(ctx)
    shot = cv2.resize(cv2.imread(str(MRW / "well-of-souls.jpg")), None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    img, x, y = np.zeros((1080, 1920, 3), np.uint8), (1920 - shot.shape[1]) // 2, 1080 // 20
    img[y:y + shot.shape[0], x:x + shot.shape[1]] = shot
    return img, WellOfSoulsModule(ctx, lambda: CLASSES)


class Run:
    """The pipeline without its own thread: we turn it by hand and watch what stays on the screen."""

    def __init__(self, img, module):
        self.src, self.module, self.shown = Screen(img), module, False
        self.p = VisionPipeline(self.src, [module], on_demand=lambda: True, scan_ttl=lambda: 60)
        self.p.output_ready.connect(lambda out: setattr(self, "shown", bool(out.items)))

    def spin(self, until, timeout):
        from PySide6.QtWidgets import QApplication
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            self.p._iteration(time.monotonic())
            QApplication.processEvents()
            if until():
                return True
            time.sleep(0.01)
        return False

    def scan(self):
        self.p.request_scan()
        assert self.spin(lambda: self.shown, 20), "no prices"

    def gone(self, timeout=1.0):
        return self.spin(lambda: not self.shown, timeout)


@pytest.mark.parametrize("name", ["expedition", "ritual", "stash", "well"])
def test_prices_leave_with_the_window(name, tmp_path):
    img, module = _window(name, tmp_path)
    run = Run(img, module)
    try:
        run.scan()
        # the window is open, the picture is only brighter
        run.src.img = np.clip(img * 1.2 + 8, 0, 255).astype(np.uint8)
        assert not run.gone(0.8)
        ground = cv2.imread(str(MRW / "filter-ground.jpg"))
        run.src.img = cv2.resize(ground, (img.shape[1], img.shape[0]))      # closed: the scene is in its place
        assert run.gone() and not module.active and not run.p._shown
        run.src.img = img                                                   # opened again: the hotkey works as before
        assert not run.spin(lambda: run.shown, 0.5)
        run.scan()
    finally:
        run.p.pool.shutdown(wait=True)


def test_game_tooltip_over_the_list_does_not_remove_prices():
    img, module = _window("expedition", None)
    run = Run(img, module)
    try:
        run.scan()
        rects = [r for r, _ in run.p._shown[module].marks]
        covered = img.copy()
        covered[rects[1].y - 10:, :] = 12                                   # only the top row is visible
        run.src.img = covered
        assert not run.gone(0.8)
        # scrolled: the prices are no longer next to their rows
        run.src.img = np.roll(img, -40, axis=0)
        assert run.gone()
    finally:
        run.p.pool.shutdown(wait=True)


def test_late_check_does_not_remove_new_prices():
    """The hotkey was pressed again while the old signs were being checked: the new price tags stay."""
    img, module = _window("expedition", None)
    run = Run(img, module)
    try:
        run.scan()
        fresh = ModuleOutput("expedition", [Badge(0, 0, "X")], 60, marks=run.p._shown[module].marks)

        def rescanned(_marks):
            run.p._shown[module] = fresh
            return False
        run.p._on_screen = rescanned
        run.p._watch()
        assert run.p._shown == {module: fresh}
    finally:
        run.p.pool.shutdown(wait=True)


@pytest.mark.parametrize("items", [[Badge(50, 50, "1 Ex")], [Badge(50, 50, "1 Ex"), FrameBox(Rect(10, 10, 50, 20))]],
                         ids=["badge", "gold frame"])
def test_layer_goes_out_on_time_and_leaves_no_timer(app, items):
    """Without a gold frame the layer stayed until something else redrew the window, and with one the redrawing went
    on afterwards."""
    w = OverlayWindow()
    w.apply_output(ModuleOutput("expedition", items, 0.2))
    assert w._layers
    t0 = time.monotonic()
    while w._layers and time.monotonic() - t0 < 2:
        app.processEvents()
        time.sleep(0.005)
    assert 0.15 < time.monotonic() - t0 < 1
    assert not w._pulse_timer.isActive() and not w._ttl_timer.isActive()
