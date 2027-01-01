"""Fast unit tests without OCR: geometry, line parsing, MarketService, Client.txt.

    python -m pytest -q tests
"""
from __future__ import annotations

import asyncio

import pytest

from core.geometry import NormRect, Rect, UIScaler
from core.log_watcher import AreaGenerated, LevelUp, ZoneEntered, parse_line
from modules.hover_checker import HoverInfo
from modules.loot_hud import MapTimer
from pricing.market_service import MarketService
from pricing.providers import MockProvider, split_level
from pricing.text_normalize import parse_amount, parse_item_line, parse_stack_size


# --- geometry --------------------------------------------------------------------
@pytest.mark.parametrize("w,h", [(1920, 1080), (2560, 1440), (3840, 2160)])
def test_scaler_16x9(w, h):
    sc = UIScaler(w, h)
    r = sc.to_px(NormRect.from_ref_px(700, 170, 520, 640))
    k = h / 1080
    assert abs(r.x - 700 * k) <= 1 and abs(r.w - 520 * k) <= 1 and abs(r.y - 170 * k) <= 1


def test_scaler_ultrawide_anchors():
    sc = UIScaler(3440, 1440)
    center = sc.to_px(NormRect(0.5, 0.5, 0.0, 0.0))
    assert center.x == 1720                      # centre of the canvas = centre of the window
    right = sc.to_px(NormRect(1.0, 0.0, 0.0, 0.0, "right"))
    assert right.x == 3440                       # the right anchor sticks to the edge
    left = sc.to_px(NormRect(0.0, 0.0, 0.0, 0.0, "left"))
    assert left.x == 0


def test_scaler_roundtrip():
    sc = UIScaler(2560, 1440)
    r = Rect(1000, 300, 400, 200)
    assert sc.to_px(sc.to_norm(r, "right")) == r


# --- parsing --------------------------------------------------------------------------
@pytest.mark.parametrize("text,name,count,level", [
    ("14x Exalted Orb", "Exalted Orb", 14, None),
    ("lx Divine Orb", "Divine Orb", 1, None),
    ("Ix Divine Orb", "Divine Orb", 1, None),
    ("1Ox Chaos Orb", "Chaos Orb", 10, None),
    ("3 × Chaos Orb", "Chaos Orb", 3, None),
    ("Chaos Orb x3", "Chaos Orb", 3, None),
    ("Uncut Skill Gem (Level 16)", "Uncut Skill Gem", 1, 16),
    ("2x Uncut Spirit Gem (Level l9)", "Uncut Spirit Gem", 2, 19),
    ("Box Orb", "Box Orb", 1, None),
])
def test_parse_item_line(text, name, count, level):
    p = parse_item_line(text)
    assert p is not None and p.name == name and p.count == count and p.level == level


def test_stack_and_amount():
    assert parse_stack_size("Stack Size: 3/20") == (3, 20)
    assert parse_stack_size("Stack Size: l,2OO/5,000") == (1200, 5000)
    assert parse_amount("1,234,567") == 1234567
    assert parse_amount("42.4k") == 42400
    assert parse_amount("1.2M") == 1200000


# --- market ----------------------------------------------------------------------------
@pytest.fixture(scope="module")
def market():
    m = MarketService(MockProvider(), None, "Mock")
    asyncio.run(m.refresh_async())
    return m


def test_exact_and_count(market):
    r = market.get_price("14x Exalted Orb")
    assert r.found and r.count == 14 and r.total_ex == pytest.approx(14.0)
    assert r.total_div == pytest.approx(14 / 300)


def test_ocr_artifacts(market):
    for q in ("lx Divine 0rb", "Dlvine Orb", "Divine 0rbs", "|x Divine Orb"):
        r = market.get_price(q)
        assert r.found and r.name == "Divine Orb", q
    assert market.get_price("Omen of Dextral Annulment").unit_ex == pytest.approx(28.2)


def test_fuzzy_rejects_garbage(market):
    assert not market.get_price("Orb").found
    assert not market.get_price("Strength Requirement").found


def test_levels(market):
    r16 = market.get_price("Uncut Skill Gem", level=16)
    r = market.get_price("Uncut Skill Gem (Level 16)")
    assert r.found and r.level == 16 and r.unit_ex == pytest.approx(r16.unit_ex)
    assert market.get_price("Uncut Skill Gem", level=25).level == 20    # the nearest lower one


def test_labels(market):
    assert market.label(market.get_price("14x Exalted Orb")) == "1.08 Chaos"
    assert market.label(market.get_price("2x Divine Orb")) == "2.00 Div"
    assert market.label(market.get_price("Gemcutter's Prism")) == "2.10 Ex"


@pytest.mark.parametrize("ex,text", [
    (149, "11.5 Chaos"), (150, "11.5 Chaos (0.5 Div)"), (180, "13.8 Chaos (0.6 Div)"),
    (299, "23.0 Chaos (1.0 Div)"), (300, "1.00 Div"), (4500, "15.0 Div")])
def test_divine_from_half_and_from_one(market, ex, text):
    assert market.div_in_ex == 300 and market.format_ex(ex) == text
    assert "(" not in market.format_ex(ex, hint=False)


def test_split_level():
    assert split_level("Uncut Skill Gem (Level 16)") == ("Uncut Skill Gem", 16)
    assert split_level("Divine Orb") == ("Divine Orb", None)


# --- hover / clipboard -------------------------------------------------------------------
def test_hover_info(market):
    info = HoverInfo.from_ocr(["Uncut Skill Gem (Level 16)"], "Stack Size: 1/1")
    r = info.lookup(market)
    assert r.found and r.level == 16
    info = HoverInfo.from_ocr(["Divine Orb"], "Stack Size: 7/20\nSomething")
    assert info.lookup(market).count == 7


# --- Client.txt ----------------------------------------------------------------------
LOG = [
    '2025/01/01 12:00:00 123456 abcdef [DEBUG Client 1234] Generating level 79 area "MapCrypt" with seed 4242',
    "2025/01/01 12:00:01 123457 abcdef [INFO Client 1234] [SCENE] Set Source [Crypt]",
    "2025/01/01 12:05:00 123458 abcdef [INFO Client 1234] : Hero (Monk) is now level 91",
    '2025/01/01 12:06:00 123459 abcdef [DEBUG Client 1234] Generating level 1 area "HideoutFelled" with seed 1',
]


def test_log_parse_and_timer():
    evs = [parse_line(l) for l in LOG]
    assert isinstance(evs[0], AreaGenerated) and evs[0].is_map and evs[0].seed == 4242
    assert isinstance(evs[1], ZoneEntered) and evs[1].name == "Crypt"
    assert isinstance(evs[2], LevelUp) and evs[2].level == 91
    assert evs[3].is_safe
    t = MapTimer()
    seen = []
    t.listeners.append(seen.append)
    t.on_area(evs[0])
    t.on_area(evs[3])
    t.on_area(evs[0])           # the same seed -> the map continues
    t.on_area(AreaGenerated(79, "MapCrypt", 777))   # a new seed -> a new map
    assert seen == ["map_start", "map_pause", "map_resume", "map_start"]
    assert t.maps_done == 1
