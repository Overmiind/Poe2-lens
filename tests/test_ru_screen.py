"""Russian client: reading the screen. The Expedition window screenshots are real
(tests/data/expedition_ru/NOTICE.md)."""
import json
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

import config
from core.geometry import Rect, UIScaler
from modules.base import ModuleContext, Tick
from modules.hover_checker import HoverInfo
from modules.ritual import RitualModule
from pricing import ru_client
from pricing.text_normalize import parse_item_line
from tools.make_test_screens import ritual
from vision.capture import Frame
from vision.cyrillic_ocr import CyrillicOcrBackend, SHA256, URL, model_path
from vision.detectors import segment_dark_rows
from vision.ocr_engine import OcrBackend, OcrEngine, OcrLine, Prep
from vision.templates import IconMatcher

DATA = Path(__file__).parent / "data" / "expedition_ru"
TRUTH = json.loads((DATA / "truth.json").read_text(encoding="utf-8"))
MODEL = config.CACHE_DIR / "models" / URL.rsplit("/", 1)[1]


@pytest.fixture
def tables(monkeypatch):
    t = ru_client.RuTables({
        "classes": {}, "zones": {}, "uniques": {"Астраментис": "Astramentis"},
        "bases": {**{k: v for k, v in TRUTH["names"].items() if v}, "Веризий": "Verisium", "Звёздный амулет": "Stellar Amulet",
                  "Чародейский расплав (Уровень 18)": "Thaumaturgic Flux (Level 18)",
                  "Неогранённый камень духа": "Uncut Spirit Gem"},
        "stats": [["{0} к интеллекту", "{0} to Intelligence", 0],
                  ["Умения чар имеют {0}% увеличение области действия", "Spell Skills have {0}% increased Area of Effect", 0]]})
    monkeypatch.setattr(ru_client, "_tables", t)
    return t


@pytest.mark.parametrize("text,want", [
    ("Сфера хаоса (3)", "3x Chaos Orb"), ("Сфера хаоса (З))", "3x Chaos Orb"), ("3x Сфера хаоса", "3x Chaos Orb"),
    ("CФЕРА ХAОСА", "Chaos Orb"),                                              # Latin C and A from OCR
    ("Чародейский расплав (Уровень 19) (1)", "1x Thaumaturgic Flux (Level 19)"),
    ("Неограненный камень духа (уровень 14)", "Uncut Spirit Gem (Level 14)"),
    ("Божествнная сфера (2)", "2x Divine Orb"),                                # a missing letter
    ("Chaos Orb", "Chaos Orb"), ("Уникальный пояс", "Уникальный пояс")])
def test_item_line(tables, text, want):
    assert ru_client.item_line(text) == want


def test_level_is_not_guessed(tables):
    # the tables have no "Уровень 13": neighbouring levels look alike but cost differently
    assert "Level 1" not in ru_client.item_line("Чародейский расплав (Уровень 13)")


def test_tooltip_and_mods(tables):
    info = HoverInfo.from_ocr([ru_client.item_line("СФЕРА ХАОСА")], ru_client.tooltip_text("Размер стопки: 7/20"))
    assert (info.name, info.count, info.stack_read) == ("Chaos Orb", 7, True)
    assert ru_client.mod_line("УМЕНИЯ ЧАР ИМЕЮТ 11% УВЕЛИЧЕНИЕ ОБЛАСТИ ДЕЙСТВИЯ") == "Spell Skills have 11% increased Area of Effect"
    assert ru_client.mod_line("+12 К ИНТЕЛЛЕКТУ") == "+12 to Intelligence"
    assert ru_client.mod_line("К ИНТЕЛЛЕКТУ") == "К ИНТЕЛЛЕКТУ"                # a number was lost


@pytest.mark.skipif(not MODEL.exists(), reason="the Cyrillic model is downloaded on first use")
@pytest.mark.parametrize("panel", TRUTH["panels"])
def test_real_panels(tables, panel):
    ocr = OcrEngine(CyrillicOcrBackend(MODEL))
    img, k = cv2.imread(str(DATA / f"{panel}.png")), TRUTH["panels"][panel]["scale"]
    got = []
    for b in segment_dark_rows(img, k):
        half, cy = round(13 * k), b.y + b.h // 2
        crop = Rect(b.x - round(12 * k), cy - half, b.w + round(24 * k), 2 * half).crop(img)
        p = parse_item_line(ru_client.item_line(ocr.read_text(crop, Prep.DARK, scale=48 / (2 * half), line=True)))
        if p:
            got.append((p.count, p.name if p.level is None else f"{p.name} (Level {p.level})"))
    want = [(q, TRUTH["names"][n]) for q, n in TRUTH["panels"][panel]["rows"] if TRUTH["names"][n]]
    assert want and [w for w in want if w not in got] == []


def test_model_is_verified(tmp_path, monkeypatch):
    class R:
        content = b"not a model"

        def raise_for_status(self):
            pass
    monkeypatch.setattr("vision.cyrillic_ocr.httpx.get", lambda *a, **kw: R())
    with pytest.raises(ValueError):
        model_path(tmp_path)
    assert not list(tmp_path.rglob("*.onnx")) and len(SHA256) == 64


def test_backend_changes_on_the_fly():
    class B(OcrBackend):
        def __init__(self, text):
            self.text = text

        def recognize(self, img):
            return [OcrLine(self.text, Rect(0, 0, 1, 1))]
    ocr, img = OcrEngine(B("Chaos")), np.zeros((20, 60, 3), np.uint8)
    assert ocr.read_text(img) == "Chaos"
    ocr.set_backend(B("Хаос"))
    assert ocr.read_text(img) == "Хаос"                                         # the old cached answer is forgotten


def test_ritual_window_is_known_by_its_grid(tmp_path):
    """The word on the plate differs in Russian: the window is recognized by the 12x10 grid below it."""
    class Ocr:
        def read_text(self, *a, **kw):
            return "милости"

    def locate(img):
        sc, client = UIScaler(1920, 1080), Rect(0, 0, 1920, 1080)

        def grab(r):
            r = r.clamp_to(1920, 1080)
            return Frame(r.crop(img), r, client, sc)
        ctx = ModuleContext(ocr=Ocr(), market=None, settings=config.Settings(), icon_matcher=IconMatcher(tmp_path))
        return RitualModule(ctx).locate(Tick(time.monotonic(), client, sc, grab))
    img = ritual(tmp_path)
    assert locate(img) is not None
    img[260:800, 600:1320] = 14                                                 # a plate without a grid is another window
    assert locate(img) is None
