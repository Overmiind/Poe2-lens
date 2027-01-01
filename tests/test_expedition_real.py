"""Real screenshots of the "Runeshape Combinations" window (tests/data/expedition/NOTICE.md)."""
import json
import re
from pathlib import Path

import cv2
import numpy as np
import pytest
from rapidfuzz import fuzz

import config
from core.geometry import Rect, UIScaler
from modules.base import ModuleContext, Tick
from modules.expedition import ExpeditionModule
from pricing.text_normalize import parse_item_line
from tests.test_modules_ocr import BACKEND, ROW_BACKEND, needs_rows
from vision.capture import Frame
from vision.detectors import segment_dark_rows
from vision.ocr_engine import OcrEngine

DATA = Path(__file__).parent / "data" / "expedition"
TRUTH = json.loads((DATA / "truth.json").read_text(encoding="utf-8"))


class _NoMarket:
    ready = True

    def get_price(self, *a, **kw):
        return None


def screen(name: str) -> tuple[np.ndarray, UIScaler]:
    """Puts a window screenshot where the game draws it on the screen."""
    im, h = cv2.imread(str(DATA / f"{name}.png")), TRUTH[name]["screen_height"]
    w = h * 16 // 9
    out, sc = np.full((h, w, 3), 30, np.uint8), UIScaler(w, h)
    r = sc.to_px(config.DEFAULT_ROIS["expedition_list"])
    im = im[:h - r.y, max(0, im.shape[1] - r.x2):]
    out[r.y:r.y + im.shape[0], r.x2 - im.shape[1]:r.x2] = im
    return out, sc


def scan(img, sc) -> ExpeditionModule:
    h, w = img.shape[:2]
    full = Rect(0, 0, w, h)
    frame = Frame(img, full, full, sc, 0, None)
    mod = ExpeditionModule(ModuleContext(ocr=OcrEngine(BACKEND), market=_NoMarket(), settings=config.Settings(),
                                        row_ocr=OcrEngine(ROW_BACKEND) if ROW_BACKEND else None))
    mod.render = lambda *a: []
    mod.process(Tick(1, full, sc, frame.sub))
    return mod


@needs_rows
@pytest.mark.parametrize("name", TRUTH)
def test_rows_read(name):
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
    mod = scan(*screen(name))
    assert mod.active
    got = [(p.count, norm(p.name)) for r in mod._rows if (p := parse_item_line(r.text))]
    want = [(p.count, norm(p.name)) for t in TRUTH[name]["rows"] if (p := parse_item_line(t))]
    # PP-OCR occasionally gets a letter wrong ("Jleweller's"); the fuzzy price search still finds the name
    cutoff = 95 if ROW_BACKEND else 100
    assert [w for w in want if not any(w[0] == g[0] and fuzz.ratio(w[1], g[1]) >= cutoff for g in got)] == []


def test_light_text_on_dark_is_not_a_list():
    img = np.full((600, 500, 3), 20, np.uint8)
    for i in range(6):
        cv2.putText(img, "3x Exalted Orb of Light", (150, 60 + i * 60), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (220, 220, 220), 2)
    assert segment_dark_rows(img, 1.0) == []


def test_stray_glyph_before_count():
    p = parse_item_line("华1x Perfect Orb of Transmutation")
    assert (p.count, p.count_read, p.name) == (1, True, "Perfect Orb of Transmutation")
