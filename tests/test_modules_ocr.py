"""E2E: synthetic screenshots -> modules -> real OCR (RapidOCR/winocr). Skipped if no OCR backend is installed. Slow
(the models have to load)."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

import config
from modules.base import ModuleContext, Tick
from modules.expedition import ExpeditionModule
from modules.hover_checker import HoverChecker
from modules.ritual import RitualModule
from pricing.market_service import MarketService
from pricing.providers import MockProvider
from tools import make_test_screens as mts
from ui.draw_items import Badge, FrameBox
from vision.capture import ImageFileSource
from vision.cyrillic_ocr import CyrillicOcrBackend, model_file
from vision.ocr_engine import OcrEngine, create_ocr_backend
from vision.templates import IconMatcher, IconMemory

try:
    BACKEND = create_ocr_backend("auto")
except RuntimeError:
    BACKEND = None
WINDOWS_OCR = BACKEND is not None and BACKEND.name in ("winrt", "winocr")
# on Windows, PP-OCR reads the Expedition rows, as in main.py; the model is downloaded on the overlay's first start
ROW_BACKEND = CyrillicOcrBackend(model_file(config.CACHE_DIR)) if WINDOWS_OCR and model_file(config.CACHE_DIR).exists() else None
needs_rows = pytest.mark.skipif(BACKEND is None or WINDOWS_OCR and ROW_BACKEND is None,
                                reason="the PP-OCR model is downloaded on first use")

pytestmark = pytest.mark.skipif(BACKEND is None, reason="no OCR backend")


@pytest.fixture(scope="module")
def shots(tmp_path_factory) -> Path:
    import cv2
    d = tmp_path_factory.mktemp("shots")
    cv2.imwrite(str(d / "exp.png"), mts.expedition(2560, 1440))
    img, cur = mts.tooltip()
    cv2.imwrite(str(d / "tip.png"), img)
    (d / "cur.txt").write_text(f"{cur[0]},{cur[1]}")
    cv2.imwrite(str(d / "rit.png"), mts.ritual(d / "icons"))
    return d


@pytest.fixture(scope="module")
def ctx(shots, tmp_path_factory) -> ModuleContext:
    m = MarketService(MockProvider(), None, "Mock")
    asyncio.run(m.refresh_async())
    return ModuleContext(ocr=OcrEngine(BACKEND), market=m, settings=config.Settings(),
                         row_ocr=OcrEngine(ROW_BACKEND) if ROW_BACKEND else None,
                         icon_matcher=IconMatcher(shots / "icons"),
                         icon_memory=IconMemory(tmp_path_factory.mktemp("mem") / "m.json"))


def _tick(src: ImageFileSource, cursor=None) -> Tick:
    return Tick(time.monotonic() + 10, src.rect, src.scaler, src.grab, cursor, cursor is not None, 1)


@needs_rows
def test_expedition_1440p(shots, ctx):
    src = ImageFileSource(shots / "exp.png")
    out = ExpeditionModule(ctx).process(_tick(src))
    badges = [i for i in out.items if isinstance(i, Badge)]
    assert [b.text for b in badges] == ["1.08 Chaos", "1.00 Div", "3.00 Chaos", "18.5 Chaos (0.8 Div)", "3.03 Ex", "1.15 Chaos"]
    assert [b.highlight for b in badges].index(True) == 1          # Divine Orb is the most expensive
    assert sum(isinstance(i, FrameBox) for i in out.items) == 1


def test_hover_tooltip(shots, ctx):
    cur = tuple(int(v) for v in (shots / "cur.txt").read_text().split(","))
    src = ImageFileSource(shots / "tip.png", cursor=cur)
    out = HoverChecker(ctx).process(_tick(src, cur))
    badges = [i for i in out.items if isinstance(i, Badge)]
    assert badges and badges[0].text.startswith("3.00 Div")


def test_ritual_altar(shots, ctx):
    src = ImageFileSource(shots / "rit.png")
    out = RitualModule(ctx).process(_tick(src))
    texts = sorted(i.text for i in out.items if isinstance(i, Badge))
    assert texts == sorted(["2.00 Div", "9.23 Chaos", "7.00 Chaos"])


@pytest.mark.parametrize("dx,dy", [(-337, 0), (0, 41)])          # the inventory is open; gamepad
def test_ritual_window_moves(ctx, tmp_path, dx, dy):
    import cv2
    cv2.imwrite(str(tmp_path / "r.png"), mts.ritual(tmp_path / "icons", dx, dy))
    mod = RitualModule(ctx)
    mod.process(_tick(ImageFileSource(tmp_path / "r.png")))
    got = {i.name: (i.count, round(i.rect.x - (960 + dx - 6 * 52.63)), round(i.rect.y - 267 - dy)) for i in mod._items}
    assert got.keys() == {"Divine Orb", "Omen of Light", "Chaos Orb"} and got["Chaos Orb"][0] == 7
    assert abs(got["Chaos Orb"][1] - 316) <= 2 and abs(got["Chaos Orb"][2] - 210) <= 2


def test_ritual_closed_on_other_screens(shots, ctx):
    for name in ("exp.png", "tip.png"):
        mod = RitualModule(ctx)
        mod.process(_tick(ImageFileSource(shots / name)))
        assert not mod.active


def test_matcher_refuses_guesses(tmp_path):
    """"Greater"/"Perfect" share one picture: the digit in the corner gives the tier, and someone else's twin is a
    guess."""
    import cv2
    import numpy as np
    icon = np.zeros((52, 52, 4), np.uint8)
    cv2.circle(icon, (26, 26), 18, (40, 90, 220, 255), -1)
    cv2.circle(icon, (30, 22), 7, (230, 230, 90, 255), -1)
    cell = np.full((52, 52, 3), (50, 10, 8), np.uint8)
    a = icon[:, :, 3:4] / 255
    cell = (cell * (1 - a) + icon[:, :, :3] * a).astype(np.uint8)
    cv2.imwrite(str(tmp_path / "Chaos Orb.png"), icon)
    assert IconMatcher(tmp_path).match(cell)[0] == "Chaos Orb"
    cv2.imwrite(str(tmp_path / "Perfect Chaos Orb.png"), icon)
    assert IconMatcher(tmp_path).match(cell)[0] == "Chaos Orb"
    for x in (41, 46):
        cv2.rectangle(cell, (x, 38), (x + 1, 46), (255, 255, 255), -1)
    # II, but there is no "Greater Chaos Orb" among the templates
    assert IconMatcher(tmp_path).match(cell) is None
    cv2.imwrite(str(tmp_path / "Greater Chaos Orb.png"), icon)
    assert IconMatcher(tmp_path).match(cell)[0] == "Greater Chaos Orb"
    cv2.imwrite(str(tmp_path / "Other Orb.png"), icon)
    assert IconMatcher(tmp_path).match(cell) is None
