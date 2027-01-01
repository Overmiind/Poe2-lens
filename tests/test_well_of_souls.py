"""Well of Souls: whose modifier it is and its tier. The screenshot is real (tests/data/mrw), the modifiers are from
poe2db."""
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

import config
from core.geometry import Rect, UIScaler
from modules.base import ModuleContext, Tick
from modules.well_of_souls import WellOfSoulsModule, index, judge
from pricing.craft_data import build, extract
from ui.draw_items import Badge
from vision.capture import Frame
from vision.ocr_engine import OcrEngine, create_ocr_backend

try:
    BACKEND = create_ocr_backend("auto")
except RuntimeError:
    BACKEND = None

INT = [(1, "5—8"), (11, "9—12"), (22, "13—16"), (33, "17—20"), (44, "21—24"), (55, "25—27"), (66, "28—30"), (74, "31—33")]
WAND = {"mods": [[2, ["Intelligence"], lvl, 1000, f"+({r}) to Intelligence"] for lvl, r in INT]
        + [[2, ["IncreasedCastSpeed"], 1, 1000, "(9—12)% increased Cast Speed"]],
        "essences": [], "others": [],
        "desecrated": [[2, "Amanamu", "Spell Skills have (8—16)% increased Area of Effect"],
                       [2, "Ulaman", "Break Armour on Critical Hit with Spells equal to (11—18)% of Physical Damage dealt"]]}
RING = {"mods": [[2, ["Intelligence"], lvl, 1000, f"+({r}) to Intelligence"] for lvl, r in INT[:4]],
        "essences": [], "others": [], "desecrated": [[2, "Kurgal", "Recover (2—3)% of maximum Mana on Kill"]]}
CLASSES = {"Wands": build("Wands", WAND), "Rings": build("Rings", RING)}


def _texts(*texts):
    return [v and v.text for v in judge(list(texts), index(CLASSES))]


def test_lord_and_tier():
    assert _texts("SPELL SKILLS HAVE 11% INCREASEDAREA OF EFFECT", "+12 TO INTELLIGENCE") == ["Amanamu · 8–16", "T7 of 8 · 9–12"]
    good, weak = judge(["+32 to Intelligence", "+6 to Intelligence"], index(CLASSES))
    assert good.good and not good.weak and weak.weak


def test_item_class_is_narrowed_by_the_other_mods():
    # the same modifier is T7 of 8 on a wand and T3 of 4 on a ring
    assert _texts("+12 to Intelligence") == ["T3–7 · 9–12"]
    assert _texts("+12 to Intelligence", "Recover 2% of maximum Mana on Kill") == ["T3 of 4 · 9–12", "Kurgal · 2–3"]


def test_unread_is_not_guessed():
    # a number that fits no tier gives "?"; unfamiliar text gives nothing; "0F" is "OF", not a zero
    assert _texts("+72 to Intelligence", "Confirm", "") == ["?", None, None]
    assert _texts("BREAK ARMOUR ON CRITICAL HIT WITH SPELLS EQUALTO 17% 0F PHYSICAL DAMAGE DEALT") == ["Ulaman · 11–18"]


def test_lords_come_from_the_page():
    mod = {"ModGenerationTypeID": "2", "ModFamilyList": ["X"], "Level": "65", "DropChance": 1}
    import json
    page = "ModsView(" + json.dumps({"normal": [{**mod, "Name": "n", "str": f"(1—2)% a{i}"} for i in range(60)],
                                     "desecrated": [{**mod, "Name": "of Amanamu", "str": "<b>(8—16)</b>% increased Area"},
                                                    {**mod, "Name": "Kurgal's", "ModGenerationTypeID": "1", "str": "x"}]}) + ");"
    assert extract(page)["desecrated"] == [[2, "Amanamu", "(8—16)% increased Area"], [1, "Kurgal", "x"]]


@pytest.mark.skipif(BACKEND is None, reason="no OCR backend")
@pytest.mark.parametrize("size,k", [((3840, 2160), 1.0), ((2560, 1440), 2 / 3), ((1920, 1080), 0.5)])
def test_real_window(size, k):
    shot = cv2.imread(str(Path(__file__).parent / "data" / "mrw" / "well-of-souls.jpg"))
    shot = cv2.resize(shot, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    img = np.zeros((size[1], size[0], 3), np.uint8)
    x, y = (size[0] - shot.shape[1]) // 2, size[1] // 20
    img[y:y + shot.shape[0], x:x + shot.shape[1]] = shot
    sc, client = UIScaler(*size), Rect(0, 0, *size)

    def grab(r):
        r = r.clamp_to(*size)
        return Frame(r.crop(img), r, client, sc)
    mod = WellOfSoulsModule(ModuleContext(ocr=OcrEngine(BACKEND), market=None, settings=config.Settings()), lambda: CLASSES)
    out = mod.process(Tick(time.monotonic(), client, sc, grab))
    badges = [b for b in out.items if isinstance(b, Badge)]
    assert [b.text for b in badges] == ["Amanamu · 8–16", "T7 of 8 · 9–12", "Ulaman · 11–18"]
    assert [round((b.y - y) / shot.shape[0], 2) for b in badges] == pytest.approx([0.58, 0.71, 0.84], abs=0.02)
    assert all(b.x > x + 1170 * k for b in badges)                 # to the right of the panel, not over the text
