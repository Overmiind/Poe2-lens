"""Inventory for the Live HUD: whether it is open, gold, items, stacks and tiers; loot labels on the ground."""
import asyncio
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

import config
from core.geometry import Rect, UIScaler
from modules.base import ModuleContext, Tick
from modules.cells import CellReader
from modules.loot_hud import InventoryDiff, LabelWatcher, LootHudModule, LootLedger
from pricing.market_service import MarketService
from pricing.providers import MockProvider
from pricing.text_normalize import lost_count, parse_item_line
from tools.make_test_screens import inventory
from vision.capture import Frame
from vision.detectors import bar_fill_ratio, find_loot_labels, plate_text
from vision.digits import StackReader, read_tier
from vision.ocr_engine import OcrEngine, Prep, create_ocr_backend
from vision.templates import IconMatcher, IconMemory

try:
    BACKEND = create_ocr_backend("auto")
except RuntimeError:
    BACKEND = None
needs_ocr = pytest.mark.skipif(BACKEND is None, reason="no OCR backend")
WINDOWS_OCR = BACKEND is not None and BACKEND.name in ("winrt", "winocr")

ITEMS = [("Divine Orb", 0, 0, "2", 1), ("Exalted Orb", 1, 0, "13", 1), ("Greater Exalted Orb", 2, 0, "1", 2),
         ("Perfect Exalted Orb", 3, 0, "4", 3), ("Chaos Orb", 11, 4, "20", 1)]


@pytest.fixture(scope="module")
def market():
    m = MarketService(MockProvider(), None, "Mock")
    asyncio.run(m.refresh_async())
    return m


def _tick(img, now=None) -> Tick:
    h, w = img.shape[:2]
    client, sc = Rect(0, 0, w, h), UIScaler(w, h)

    def grab(r):
        r = client if r is None else r.clamp_to(w, h)
        return Frame(r.crop(img), r, client, sc)
    return Tick(now or time.monotonic(), client, sc, grab)


def _ctx(market, icons=None, ocr=None):
    return ModuleContext(ocr=ocr, market=market, settings=config.Settings(), icon_matcher=IconMatcher(icons) if icons else None)


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (2560, 1440), (3440, 1440), (3840, 2160)])
def test_open_inventory_and_its_items(market, tmp_path, size):
    img = inventory(tmp_path, ITEMS, size=size)
    inv = InventoryDiff(_ctx(market, tmp_path), LootLedger(market))
    t = _tick(img)
    assert inv.inventory_open(t)
    inv.scan(t, [], True)
    assert dict(inv.last_snapshot) == {"Divine Orb": 2, "Exalted Orb": 13, "Greater Exalted Orb": 1,
                                       "Perfect Exalted Orb": 4, "Chaos Orb": 20}
    assert not inv.unread


def test_plate_without_grid_is_another_window(market, tmp_path):
    img = inventory(tmp_path, [])
    cv2.rectangle(img, (1260, 580), (1915, 860), (20, 20, 20), -1)
    assert not InventoryDiff(_ctx(market), LootLedger(market)).inventory_open(_tick(img))
    assert not InventoryDiff(_ctx(market), LootLedger(market)).inventory_open(_tick(np.zeros((1080, 1920, 3), np.uint8)))


@needs_ocr
@pytest.mark.parametrize("gold", ["4,621,117", "36,343,155", "358 741", "9"])
def test_gold_keeps_repeated_digits(market, tmp_path, gold):
    if WINDOWS_OCR and gold == "9":
        pytest.xfail("Windows OCR does not read a single digit")
    mod = LootHudModule(_ctx(market, ocr=OcrEngine(BACKEND)), lambda s: None)
    mod._read_gold(_tick(inventory(tmp_path, [], gold, (3840, 2160))), [])
    assert mod.gold_now == int(gold.replace(",", "").replace(" ", ""))


def test_map_loot_is_the_difference(market, tmp_path):
    led = LootLedger(market)
    inv = InventoryDiff(_ctx(market, tmp_path), led)
    before = [("Divine Orb", 0, 0, "2", 1), ("Chaos Orb", 1, 0, "5", 1)]
    after = [("Divine Orb", 0, 0, "3", 1), ("Chaos Orb", 1, 0, "9", 1), ("Exalted Orb", 2, 0, "7", 1)]
    first, second = inventory(tmp_path, before), inventory(tmp_path, after)
    inv.ctx.icon_matcher.reload()
    inv.scan(_tick(first), [], True)
    inv.on_timer_event("map_start")
    inv.on_timer_event("map_pause")
    # after the map a white spot covers the chaos stack: the difference is unknown and does not count as loot
    second[592:606, 1271 + 53 + 6:1271 + 53 + 14] = 255
    inv.scan(_tick(second), [], True)
    assert {e.name: e.count for e in led.snapshot()} == {"Divine Orb": 1, "Exalted Orb": 7}


def test_stack_reader_prefers_unknown_to_wrong():
    reader = StackReader(config.TEMPLATES_DIR / "digits")
    empty = np.full((53, 53, 3), 12, np.uint8)
    assert reader.read(empty) == (1, True)
    other = empty.copy()
    cv2.putText(other, "36", (6, 16), cv2.FONT_HERSHEY_TRIPLEX, 0.4, (255, 255, 255), 1, cv2.LINE_AA)
    assert reader.read(other)[1] is False                       # a foreign font means "not read", not 1 piece


def test_tier_numeral():
    cell = np.full((53, 53, 3), 12, np.uint8)
    assert read_tier(cell, 53) == 1
    for bars in (1, 2, 3, 4):
        c = cell.copy()
        for i in range(bars):
            cv2.rectangle(c, (47 - 5 * i, 38), (48 - 5 * i, 47), (255, 255, 255), -1)
        assert read_tier(c, 53) == {2: 2, 3: 3}.get(bars)


def test_icon_memory_does_not_guess_the_tier(market, tmp_path):
    """The icon memory remembers "Greater", but the cell holds a regular orb with the same picture."""
    img = inventory(tmp_path / "i", ITEMS)
    ctx = _ctx(market, tmp_path / "i")
    ctx.icon_memory = IconMemory(tmp_path / "m.json")
    cell = lambda c: img[590:643, 1271 + int(c * 52.63):1271 + int((c + 1) * 52.63)]  # noqa: E731
    ctx.icon_memory.remember(cell(2), "Greater Exalted Orb")
    reader = CellReader(ctx)
    assert reader.read(cell(1)).name == "Exalted Orb" and reader.read(cell(2)).name == "Greater Exalted Orb"
    assert not reader.learnable("Greater Exalted Orb") and not reader.learnable("Uncut Skill Gem")
    assert reader.learnable("Divine Orb")


@pytest.mark.parametrize("size,x1,x2", [((1920, 1080), 577, 1343), ((3440, 1440), 769, 2670), ((3840, 2160), 1154, 2686)])
def test_xp_bar_follows_the_window_width(size, x1, x2):
    """On 21:9 the experience bar is longer, but the margins are the same."""
    r = UIScaler(*size).to_px(config.Settings().roi("xp_bar"))
    assert abs(r.x - x1) <= 2 and abs(r.x2 - x2) <= 2
    img = np.full((r.h, r.w, 3), 65, np.uint8)
    assert bar_fill_ratio(img) is None
    img[:, :int(r.w * 0.63)] = (140, 160, 175)
    for i in range(1, 20):
        img[:, int(r.w * i / 20):int(r.w * i / 20) + max(1, r.w // 250)] = 50       # scale marks
    assert bar_fill_ratio(img) == pytest.approx(0.63, abs=0.005)
    sc = UIScaler(*size)
    assert sc.to_px(sc.to_norm(r, "bottom")) == r


# --- loot labels ----------------------------------------------------------------
@pytest.fixture(scope="module")
def ground():
    return cv2.imread(str(Path(__file__).parent / "data" / "mrw" / "filter-ground.jpg"))


def test_labels_of_any_colour(ground):
    found = find_loot_labels(ground, 72, 25, 72)
    assert len(found) == 14                                     # all item labels; "Checkpoint" is not an item


@needs_ocr
def test_label_text(ground):
    ocr = OcrEngine(BACKEND)
    texts = [ocr.read_text(plate_text(r.crop(ground)), Prep.GRAY, scale=1.0, line=True) for r in find_loot_labels(ground, 72, 25, 72)]
    got = [parse_item_line(t) for t in texts]
    squash = lambda s: "".join(ch for ch in s.lower() if ch.isalnum())  # noqa: E731
    seen = sorted((squash(p.name), p.count, p.level) for p in got if "tier" not in squash(p.name))   # waystones
    assert seen == sorted([("vaalorb", 7, None), ("divineorb", 1, None), ("greaterchaosorb", 1, None), ("vaalorb", 6, None),
                           ("exceptionalwanderershoes", 1, None), ("exceptionalverisium", 7, None), ("sapphirering", 1, None),
                           ("uncutspiritgem", 1, 20), ("verisium", 1000, None), ("verisium", 1000, None),
                           ("exceptionalverisium", 8, None)])


@pytest.mark.parametrize("raw,name,lost", [("BXEXCEPTIONALVERISIUM", "Exceptional Verisium", True), ("X VAAL ORB", "Vaal Orb", True),
                                           ("VAAL ORB", "Vaal Orb", False), ("EXALTEDORB", "Exalted Orb", False),
                                           ("FOX IDOL", "Fox Idol", False)])
def test_lost_count(raw, name, lost):
    assert lost_count(raw, name) is lost


def test_unread_count_is_marked(market):
    class Ocr:
        def read_text(self, *a, **kw):
            return "X CHAOS ORB"
    img = np.full((1080, 1920, 3), 60, np.uint8)
    cv2.rectangle(img, (800, 400), (1000, 430), (0, 160, 60), -1)
    led = LootLedger(market)
    w = LabelWatcher(_ctx(market, ocr=Ocr()), led)
    w.scan(_tick(img), [])
    assert [(l.name, l.count_known) for l in w.visible] == [("Chaos Orb", False)]
    led.add("Chaos Orb", 1, None, count_known=False)
    assert led.snapshot()[0].at_least
