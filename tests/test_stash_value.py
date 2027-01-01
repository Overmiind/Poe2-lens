"""Valuing a stash tab on real screenshots (tests/data/stash) and the rules of the total."""
import json
import time
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

import config
from core.geometry import Rect, UIScaler
from modules.base import Tick
from modules.stash_value import StashItem, StashTotals, StashValueModule, TabValue
from pricing.market_service import MarketService, PriceResult
from pricing.providers import create_provider
from ui.draw_items import Badge, PriceList
from vision.capture import Frame
from vision.stash import CELL, SlotDigits, find_items
from vision.templates import IconMatcher

DATA = Path(__file__).parent / "data" / "stash"
TRUTH = json.loads((DATA / "truth.json").read_text(encoding="utf-8"))
ICONS = config.TEMPLATES_DIR / "icons"
FOUND = {"currency-tab-live": 31, "essence-tab": 47, "regular-tab-live": 26}      # total 1x1 items on the screenshot
SCALES = (1.0, 1200 / 1440, 0.75)                                                # 1440p, 1200p, 1080p


def _shot(name, scale=1.0):
    img = cv2.imread(str(DATA / f"{name}.png"))
    return img if scale == 1.0 else cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def _module(matcher=None, prices=None):
    market = MarketService(create_provider("mock"), None, "Mock")
    if prices is not None:
        market.get_price = lambda name, count=1, level=None, fuzzy=True: PriceResult(
            query=name, found=name in prices, name=name, count=count, unit_ex=prices.get(name, 0.0),
            total_ex=prices.get(name, 0.0) * count)
    return StashValueModule(SimpleNamespace(settings=config.Settings(), market=market, icon_matcher=matcher, ocr=None,
                                            debug=False))


def _tick(img, cursor=None):
    h = img.shape[0] * 1440 // 1130                       # the screenshot is cropped to the panel
    screen = np.zeros((h, h * 16 // 9, 3), np.uint8)
    screen[:img.shape[0], :img.shape[1]] = img
    client = Rect(0, 0, screen.shape[1], h)
    sc = UIScaler(client.w, client.h)

    def grab(r=None):
        r = (r or client).clamp_to(client.w, client.h)
        return Frame(r.crop(screen), r, client, sc)
    return Tick(now=time.monotonic(), client=client, scaler=sc, grab=grab, cursor=cursor)


@lru_cache(maxsize=None)
def _matcher():
    return IconMatcher(ICONS) if ICONS.exists() and len(list(ICONS.glob("*.png"))) >= 600 else None


@lru_cache(maxsize=None)                                  # the screenshot is read once for both tests
def _scan(name, scale):
    img, m = _shot(name, scale), _module(_matcher())
    k = 4 / 3 * scale
    items, _ = m.scan(img, StashValueModule._px(m.AREA, k), k)
    return items


def _at(items, place, scale):
    x, y = (int(v) for v in place.split(","))
    near = [it for it in items if abs(it.rect.x / scale - x) < 20 and abs(it.rect.y / scale - y) < 20]
    return near[0] if near else None


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("name", list(TRUTH))
def test_every_item_is_found_and_no_stack_is_wrong(name, scale):
    items = _scan(name, scale)
    assert len(items) == FOUND[name]
    unread = 0
    for place, what in TRUTH[name].items():
        it = _at(items, place, scale)
        assert it is not None, what
        assert not it.count_known or it.count == int(what.split("x ")[0]), what
        unread += not it.count_known
    assert unread <= 1


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("name", list(TRUTH))
def test_names_on_real_tabs(name, scale):
    if _matcher() is None:
        pytest.skip("icon templates are not downloaded")
    items = _scan(name, scale)
    for place, what in TRUTH[name].items():
        item = what.split("x ", 1)[1]
        if (ICONS / f"{item}.png").exists():              # the set of icons depends on the league
            assert item in _at(items, place, scale).names, what


def test_only_the_stash_window_is_read():
    m = _module()
    img = _shot("regular-tab-live")
    assert m.process(_tick(img)).items and m.active
    img[70:115, 380:520] = 60                             # no word "Stash": another window
    assert m.process(_tick(img)).items == [] and not m.active


def test_pale_grid_line_does_not_merge_neighbours():
    """In a scaled-down interface the grid line is pale and broken in places: two cells are not one 2x1 item."""
    img = np.full((200, 300, 3), 12, np.uint8)
    img[50:107, 60:117] = img[50:107, 119:176] = (28, 1, 1)
    img[50:107, 117:119] = (32, 18, 22)
    img[70:73, 117:119] = (28, 1, 1)
    cells, big = find_items(img, 57)
    assert len(cells) == 2 and big == []
    img[50:107, 117:119] = (28, 1, 1)                     # there is no line at all: a 2x1 item
    cells, big = find_items(img, 57)
    assert cells == [] and len(big) == 1


def test_price_rules():
    m = _module(prices={"A": 3.0, "B": 5.0})
    def price(names, count=1):
        it = StashItem(Rect(0, 0, 50, 50), names, count)
        m.appraise(it)
        return it.value, it.at_least
    assert price(("A",), 4) == (12.0, False)
    assert price(("B", "A"), 2) == (6.0, True)            # a shared picture: not below the cheapest one
    assert price(("A", "C")) == (3.0, True)               # the second one has no price
    assert price(("C",)) == (0.0, False) and price(()) == (0.0, False)


def test_similar_name_is_not_priced():
    m = _module()
    known = PriceResult(query="", found=True, name="Charging Rune", count=1, unit_ex=1.0, total_ex=1.0)
    m.ctx.market.get_price = lambda name, count=1, level=None, fuzzy=True: known if fuzzy else PriceResult(query=name, found=False)
    assert m._price("Lesser Charging Rune", 1) is None
    known = replace(known, name="Zarokh's Reliquary Key: Temporalis")
    assert m._price("Zarokh's Reliquary Key Temporalis", 1) is known      # the file name lacks the colon


def test_badges_and_summary():
    m = _module(prices={"A": 3.0, "B": 5.0})
    items = [StashItem(Rect(100, 100, 50, 50), ("A",), 4), StashItem(Rect(160, 100, 50, 50), ("B",), 1, count_known=False),
             StashItem(Rect(220, 100, 50, 50), ())]
    for it in items:
        m.appraise(it)
    out = m.render(items, 2, TabValue(np.zeros((6, 48)), frozenset(), 17.0, True), 1.0, covered=True)
    badges, panel = [i for i in out if isinstance(i, Badge)], out[-1]
    assert len(badges) == 2 and badges[1].text.endswith("×?") and badges[1].dim and not badges[0].dim
    assert isinstance(panel, PriceList) and [r[0] for r in panel.rows] == ["4× A", "1× B"]
    assert panel.rows[1][1].startswith("≥") and "≥" in panel.title
    assert len(panel.notes) == 3                          # an unread stack, 3 without a price, the cursor over the stash


def test_totals():
    tab = lambda level, names, value: TabValue(np.full((6, 48), level, np.float32), frozenset(names), value, False)
    t = StashTotals()
    t.add(tab(10, "abc", 5.0), 1000.0)
    t.add(tab(20, "xyz", 7.0), 1010.0)
    assert t.value == 12.0
    t.add(tab(10.3, "ab", 4.0), 1020.0)                   # the same tab, one item was taken
    assert t.value == 11.0 and len(t.tabs) == 2
    t.add(tab(10, "klm", 2.0), 1030.0)                    # another page of the rune tab: the header is the same
    assert t.value == 13.0
    t.add(tab(10, "abc", 5.0), 1030.0 + t.KEEP_S + 1)     # came back later: the count starts over
    assert t.value == 5.0


def test_ui_scale_follows_height():
    """The game interface grows with the window height: at 1920x1200 it is 1.11 times larger than at 1920x1080."""
    assert UIScaler(1920, 1200).scale == pytest.approx(1200 / 1080)
    assert UIScaler(1920, 1080).scale == 1.0 and UIScaler(3440, 1440).scale == pytest.approx(4 / 3)


def test_icons_are_topped_up_weekly(tmp_path, monkeypatch):
    from tools import fetch_assets
    icons, calls = tmp_path / "icons", []
    icons.mkdir()
    cv2.imwrite(str(icons / "Divine Orb.png"), np.full((40, 40, 3), 99, np.uint8))
    monkeypatch.setattr(fetch_assets.config, "CACHE_DIR", tmp_path / "cache")

    async def fake_run(all_icons, league, say=print, only_missing=False):
        calls.append(only_missing)
        return 1
    monkeypatch.setattr(fetch_assets, "run", fake_run)
    matcher = IconMatcher(icons)
    fetch_assets.start_icon_templates(matcher, "L").join(5)
    assert calls == [True]                                # there are icons: only the missing ones
    assert fetch_assets.start_icon_templates(matcher, "L") is None


def test_cell_without_a_number_is_one_item():
    ground = np.full((80, 80, 3), (28, 4, 3), np.uint8)
    assert SlotDigits(config.TEMPLATES_DIR / "digits").read_at(ground, Rect(5, 5, 52, 52), CELL) == (1, True)
