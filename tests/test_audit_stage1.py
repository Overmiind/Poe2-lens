"""Regressions found by the code audit: capture, the hover race, unique prices, a category failure."""
from __future__ import annotations

from types import SimpleNamespace
import asyncio
import os
import threading
import time

import httpx
import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from core.geometry import Rect  # noqa: E402
from core.pipeline import VisionPipeline  # noqa: E402
from modules.base import VisionModule  # noqa: E402
from pricing import providers  # noqa: E402
from pricing.cache import PriceCache  # noqa: E402
from pricing.market_service import MarketService  # noqa: E402
from pricing.providers import MarketProvider, MarketSnapshot, PoeNinjaProvider, PriceEntry  # noqa: E402
from ui.draw_items import Badge, ModuleOutput  # noqa: E402
from vision.capture import DxcamBackend, FrameSource, _Worker  # noqa: E402


# --- capture --------------------------------------------------------------------------------
class FakeCam:
    """Like dxcam: one new frame means one successful grab, then None until the next frame."""

    def __init__(self):
        self.value, self.fresh = 0, False

    def draw(self, value):
        self.value, self.fresh = value, True

    def grab(self, region=None):
        if not self.fresh:
            return None
        self.fresh = False
        img = np.full((100, 200, 3), self.value, np.uint8)
        return img if region is None else img[region[1]:region[3], region[0]:region[2]]


def test_second_region_sees_current_frame():
    b = object.__new__(DxcamBackend)
    cam = FakeCam()
    b._cams, b._last, b._lock, b.REUSE_S = {0: (cam, Rect(0, 0, 200, 100))}, {}, threading.Lock(), 0.0
    b._worker, b._stuck = _Worker("test"), None
    title, rows = Rect(0, 0, 50, 10), Rect(20, 30, 60, 40)
    assert b.grab(title) is None                       # there have been no frames yet
    for value in (10, 20):
        cam.draw(value)
        for r in (title, rows, title):
            img = b.grab(r)
            assert img.shape == (r.h, r.w, 3) and (img == value).all()


def test_screen_replaced_by_driver_update():
    """The display driver was updated on the fly and the screen was recreated: dxcam.grab() never returned, and
    neither Alt+S nor exit worked."""
    gate, calls, released = threading.Event(), [], []

    class Cam(FakeCam):
        def grab(self, region=None):
            calls.append(threading.current_thread())
            if not gate.is_set():
                gate.wait(30)
                return None
            return super().grab(region)

        def release(self):
            released.append(1)

    class Spare:
        def grab(self, region):
            return np.full((region.h, region.w, 3), 7, np.uint8)

    b, cam = object.__new__(DxcamBackend), Cam()
    b._cams, b._last, b._lock, b.REUSE_S = {0: (cam, Rect(0, 0, 200, 100))}, {}, threading.Lock(), 0.0
    b._worker, b._stuck, b._spare, b.WAIT_S = _Worker("test"), None, Spare(), 0.1
    r = Rect(0, 0, 50, 10)
    for _ in range(5):
        assert (b.grab(r) == 7).all()
    assert len(calls) == 1 and calls[0].daemon                   # one hung call, and it does not block the exit
    b.close()
    assert released == []
    gate.set()
    b._stuck.result(5)
    cam.draw(20)
    assert (b.grab(r) == 20).all()                               # the screen is back: dxcam again
    b.close()
    assert released == [1]


# --- hover ----------------------------------------------------------------------------------
class Source(FrameSource):
    pos, ui_scale = (500, 500), 1.0

    def client_rect(self):
        return Rect(0, 0, 1920, 1080)

    def grab(self, sub=None):
        return None

    def cursor_client(self):
        return self.pos


class SlowHover(VisionModule):
    name, cursor_bound, seen = "hover", True, -1

    def due(self, t):
        return t.resting and t.rest_serial != self.seen

    def process(self, t):
        self.seen = t.rest_serial
        time.sleep(0.15)
        return ModuleOutput("hover", [Badge(0, 0, "PRICE")], 30.0)


@pytest.mark.parametrize("move", [True, False])
def test_hover_price_dropped_if_cursor_left(move):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    src = Source()
    p = VisionPipeline(src, [SlowHover(None)], hover_debounce_ms=50)
    shown = []
    p.output_ready.connect(lambda o: shown.append(len(o.items)))
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.5:
        if move and time.monotonic() - t0 > 0.12:       # the cursor left while the "OCR" was running
            src.pos = (500 + int((time.monotonic() - t0) * 2000), 500)
        p._iteration(time.monotonic())
        app.processEvents()
        time.sleep(0.01)
    p.stop()
    app.processEvents()
    assert shown and (shown[-1] == 0) is move


# --- unique items ---------------------------------------------------------------------------
CORE = {"primary": "divine", "rates": {"exalted": 300.0, "chaos": 30.0}}


def _handler(broken=()):
    def h(req: httpx.Request) -> httpx.Response:
        cat = req.url.params.get("type")
        if cat in broken:
            return httpx.Response(500)
        if cat == "Currency":
            return httpx.Response(200, json={"core": CORE, "items": [{"id": "alch", "name": "Orb of Alchemy"}],
                                             "lines": [{"id": "alch", "primaryValue": 0.01}]})
        if cat == "UniqueWeapons" and "/stash/" in req.url.path:
            return httpx.Response(200, json={"core": CORE, "lines": [
                {"name": "Rampart Raptor", "baseType": "Runemastered Tense Crossbow", "primaryValue": 1.0,
                 "listingCount": 149, "sparkLine": {"totalChange": 5, "data": [0, 5]}},
                {"name": "Rampart Raptor", "baseType": "Tense Crossbow", "primaryValue": 0.01,
                 "listingCount": 5646}]})
        return httpx.Response(200, json={"core": CORE, "lines": [], "items": []})
    return h


@pytest.fixture
def ninja(monkeypatch):
    real = httpx.AsyncClient

    def use(broken=()):
        monkeypatch.setattr(providers.httpx, "AsyncClient",
                            lambda **kw: real(transport=httpx.MockTransport(_handler(broken)), **kw))
    use()
    return use


def test_unique_price_depends_on_base(ninja, tmp_path):
    cache = PriceCache(tmp_path / "p.sqlite")
    m = MarketService(PoeNinjaProvider(), cache, "L")
    asyncio.run(m.refresh_async())
    for svc in (m, MarketService(PoeNinjaProvider(), cache, "L")):           # the second one comes from SQLite
        assert svc.get_unique("Rampart Raptor", "Tense Crossbow").unit_ex == pytest.approx(3)
        assert svc.get_unique("Rampart Raptor", "Runemastered Tense Crossbow").unit_ex == pytest.approx(300)
        assert not svc.get_unique("Rampart Raptor", "Other Crossbow").found
        assert not svc.get_price("Rampart Raptor").found          # the ordinary search does not see uniques
    assert m.get_unique("Rarnpart Raptor", "Tense Crossbow", fuzzy=True).unit_ex == pytest.approx(3)


def test_failed_category_keeps_old_prices(ninja):
    m = MarketService(PoeNinjaProvider(), None, "L")
    asyncio.run(m.refresh_async())
    ninja(broken=("Currency",))
    snap = asyncio.run(m.refresh_async())
    assert "Currency" in snap.failed and m.get_price("Orb of Alchemy").unit_ex == pytest.approx(3)


class _Static(MarketProvider):
    def __init__(self, volume):
        self.volume = volume

    async def fetch(self, league):
        return MarketSnapshot("L", [PriceEntry("Exalted Orb", 1, "Currency", item_id="exalted"),
                                    PriceEntry("Test Unique", 50, "UniqueArmours", volume=self.volume, base="Vest")], 300, 10)


@pytest.mark.parametrize("volume, mods, searched", [(500, "", False), (2, "", True),
                                                    (500, "\n--------\n+50 to maximum Life", True)])
def test_unique_with_modifiers_is_searched_on_trade(monkeypatch, volume, mods, searched):
    from PySide6.QtWidgets import QApplication
    import config
    from modules.price_check import PriceCheckController
    app = QApplication.instance() or QApplication([])
    assert app is not None
    m = MarketService(_Static(volume), None, "L")
    asyncio.run(m.refresh_async())
    c = PriceCheckController(m, config.Settings(), None, None)
    c.trade, c.runner = SimpleNamespace(mod_value=lambda *_: None), object()
    calls = []
    monkeypatch.setattr(c, "search", lambda: calls.append(1))
    c.evaluate("Item Class: Body Armours\nRarity: Unique\nTest Unique\nVest\n--------\nItem Level: 80" + mods)
    assert c.price.unit_ex == 50 and bool(calls) is searched
    c.dialog.close_dialog()


def test_kept_prices_remember_their_age(ninja, tmp_path):
    cache = PriceCache(tmp_path / "p.sqlite")
    m = MarketService(PoeNinjaProvider(), cache, "L")
    asyncio.run(m.refresh_async())
    m.snapshot.fetched_at -= 3 * 3600                       # the previous update was 3 h ago
    ninja(broken=("Currency",))
    asyncio.run(m.refresh_async())
    alch, unique = m.get_price("Orb of Alchemy"), m.get_unique("Rampart Raptor", "Tense Crossbow")
    assert m.is_stale(alch) and not m.is_stale(unique)
    assert time.time() - m.price_time(alch) == pytest.approx(3 * 3600, abs=60)
    again = MarketService(PoeNinjaProvider(), cache, "L")    # the age survives a restart
    assert again.is_stale(again.get_price("Orb of Alchemy"))
