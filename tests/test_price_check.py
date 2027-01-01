"""Price check: item text parser, trade request, analysis, rate limiter, hotkeys, window."""
from __future__ import annotations

import asyncio
import os
import random
import statistics

import httpx
import pytest

from core.hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse_hotkey
from pricing.item_text import parse_item
from pricing.market_service import MarketService
from pricing.providers import MockProvider
from pricing.trade_api import QueryState, RateLimiter, StatIndex, analyze, build_query, from_now
from tools.render_evaluate import CURRENCY, RARE, UNIQUE, fake_result


@pytest.fixture(scope="module")
def market():
    m = MarketService(MockProvider(), None, "Mock")
    asyncio.run(m.refresh_async())
    return m


def test_parse_rare():
    it = parse_item(RARE)
    assert (it.rarity_key, it.name, it.base_type, it.item_level) == ("rare", "Grim Coil", "Sapphire Ring", 79)
    assert it.requirements == "Requires Level 40" and it.corrupted and it.double_header
    assert [m.kind for m in it.mods] == ["implicit"] + ["explicit"] * 5
    assert it.mods[0].text == "+19% to Cold Resistance"
    assert it.mods[1].template == "+# to maximum Life" and it.mods[1].value == 82
    assert it.mods[4].value == 5            # Adds 3 to 7 -> the average


def test_parse_unique_drops_flavour():
    it = parse_item(UNIQUE)
    assert it.rarity_key == "unique" and len(it.mods) == 4
    assert all("heart of a god" not in m.text for m in it.mods)


def test_parse_currency():
    it = parse_item(CURRENCY)
    assert it.rarity_key == "currency" and it.count == 3 and not it.mods
    assert ("Stack Size", "3/20") in it.properties


def test_build_query():
    it = parse_item(RARE)
    stats = StatIndex({"result": [{"entries": [
        {"id": "explicit.stat_life", "text": "+# to maximum Life", "type": "explicit"},
        {"id": "explicit.stat_fire", "text": "+#% to Fire Resistance", "type": "explicit"}]}]})
    q = QueryState.default_for(it)
    q.mods = {1, 2}
    q.item_level = True
    body = build_query(it, q, stats)
    qq = body["query"]
    assert qq["type"] == "Sapphire Ring" and "name" not in qq
    assert qq["filters"]["type_filters"]["filters"] == {"ilvl": {"min": 79}}         # ilvl goes to type_filters
    assert qq["filters"]["misc_filters"]["filters"] == {"corrupted": {"option": "true"}, "mirrored": {"option": "false"},
                                                        "sanctified": {"option": "false"}}
    f = qq["stats"][0]["filters"]
    assert f[0] == {"id": "explicit.stat_life", "value": {"min": 82}}
    assert f[1]["id"] == "explicit.stat_fire"
    assert body["sort"] == {"price": "asc"}


def test_unique_query_uses_name():
    it = parse_item(UNIQUE)
    q = QueryState.default_for(it)
    assert q.name and build_query(it, q, None)["query"]["name"] == "Ming's Heart"


def test_analyze(market):
    res = analyze(fake_result(random.Random(1), 60, 20, 99), market.currency_ex, "exalted")
    vals = sorted(round(l.amount_ex, 2) for l in res.listings)
    # below 60% of the median they are hidden, except for instant buyout
    low = statistics.median(vals) * 0.6
    kept = sorted(round(l.amount_ex, 2) for l in res.listings if l.instant or l.amount_ex >= low)
    assert res.min == kept[0] and res.max == vals[-1] and res.outliers == 20 - len(kept)
    assert sum(g.count for g in res.groups) == len(kept) and len(res.groups) <= 15
    assert sum(r.count for r in res.rows) == len(kept)
    div = analyze(res, market.currency_ex, "divine")
    assert div.currency == "divine" and div.max == pytest.approx(vals[-1] / 300, abs=0.01)


def test_rate_limiter_headers():
    rl = RateLimiter([(5, 10)])
    rl.update(httpx.Headers({"X-Rate-Limit-Rules": "Ip", "X-Rate-Limit-Ip": "8:10:60,15:60:120",
                             "X-Rate-Limit-Ip-State": "3:10:0,3:60:0"}))
    assert rl.rules == [(8, 10), (15, 60)] and len(rl.hits) == 3

    async def burst():
        for _ in range(4):
            await rl.acquire()
    asyncio.run(asyncio.wait_for(burst(), 2))   # 3 + 4 = 7 <= 8-1: no waiting


def test_hotkey_and_age():
    assert parse_hotkey("ctrl+d") == (MOD_CONTROL, ord("D"))
    assert parse_hotkey("Alt+Shift+F2") == (MOD_ALT | MOD_SHIFT, 0x71)
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    assert from_now(now - timedelta(seconds=5)) == "a few seconds ago"
    assert from_now(now - timedelta(minutes=5)) == "5 minutes ago"
    assert from_now(now - timedelta(hours=3)) == "3 hours ago"


@pytest.mark.skipif(not __import__("importlib").util.find_spec("PySide6"), reason="PySide6 not installed")
def test_dialog_builds_offscreen(market):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.evaluate.dialog import EvaluateDialog
    from ui.evaluate.style import load_fonts
    app = QApplication.instance() or QApplication([])
    load_fonts()
    it = parse_item(CURRENCY)
    d = EvaluateDialog()
    d.build(it, QueryState(league="Mock"), market.get_price(it.name, it.count), market, "exalted", False, [], [20])
    d.refit()
    assert d.rate is not None and d.width() >= 396
    it = parse_item(RARE)
    d.build(it, QueryState.default_for(it), None, market, "exalted", True, [], [20])
    h0 = (d.refit(), d.height())[1]
    d.search.set_result(analyze(fake_result(random.Random(2), 300, 20, 50), market.currency_ex, "exalted"))
    d.refit()
    assert d.height() > h0 + 150            # a 200px histogram was added
    app.processEvents()


def test_listings_keep_the_sellers_currency():
    from modules.price_check import PriceCheckController
    from pricing.trade_api import Listing, SearchResult
    ex = {"chaos": 10.73, "divine": 300.0, "exalted": 1.0}.get
    ls = [Listing(a, c, a * ex(c), s, None, True) for a, c, s in
          ((5, "chaos", "a"), (5, "chaos", "b"), (60, "exalted", "c"), (6, "chaos", "d"))]
    res = SearchResult("s", 4, ls)
    main = PriceCheckController._listed_currency(res)
    analyze(res, ex, main)
    assert main == "chaos" and res.median == pytest.approx(5.29, abs=0.02)
    assert [(r.price, r.currency) for r in res.rows] == [(5, "chaos"), (5, "chaos"), (60, "exalted"), (6, "chaos")]


@pytest.mark.parametrize("chaos,currency,median", [(8, "chaos", 8), (16, "chaos", 16), (30, "divine", 1.3)])
def test_results_over_a_divine_are_shown_in_divines(market, chaos, currency, median):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel
    import config
    from modules.price_check import PriceCheckController
    from pricing.trade_api import Listing, SearchResult
    app = QApplication.instance() or QApplication([])
    assert app is not None
    c = PriceCheckController(market, config.Settings(trade_auto_search=False), None, None)
    c.trade, c.runner = type("T", (), {"mod_value": lambda *_: None})(), object()
    c.evaluate(RARE)
    ls = [Listing(chaos, "chaos", chaos * 13.0, f"s{i}", None, True) for i in range(6)]
    c._on_done(c._token, SearchResult("s", 6, ls))
    assert (c.search_currency, c.result.median) == (currency, median)
    # the listings are as the seller priced them
    assert {(r.price, r.currency) for r in c.result.rows} == {(chaos, "chaos")}
    hints = [w.text().strip() for w in c.dialog.search.findChildren(QLabel) if "Div)" in w.text()]
    assert hints == (["(0.7 Div)"] if chaos == 16 else [])
    c.dialog.close_dialog()


PRIZED = """Item Class: Rings
Rarity: Unique
Prized Pain
Iron Ring
--------
Requires: Level 48
--------
Item Level: 79
--------
Adds 1 to 4 Physical Damage to Attacks{mark}
--------
+28 to Strength
25% chance to deal your Thorns Damage to Enemies you Hit with Melee Attacks
--------
Agony brings clarity to those of pure mind."""


@pytest.mark.parametrize("mark", ["", " (implicit)"])
def test_implicit_is_found_without_its_mark(mark):
    it = parse_item(PRIZED.format(mark=mark))
    assert [m.kind for m in it.mods] == ["implicit", "explicit", "explicit"]
    assert QueryState.default_for(it).mods == {1, 2}


def test_help_text_does_not_turn_modifiers_into_implicits():
    it = parse_item("Item Class: Jewels\nRarity: Rare\nA\nRuby\n--------\nItem Level: 80\n--------\n"
                    "10% increased Fire Damage\n5% increased Armour\n--------\nPlace into an allocated Jewel Socket on the Tree.")
    assert [(m.kind, m.text) for m in it.mods] == [("explicit", "10% increased Fire Damage"), ("explicit", "5% increased Armour")]


def _listings(prices, instant):
    from pricing.trade_api import Listing, SearchResult
    return SearchResult("x", len(prices), [Listing(p, "exalted", p, f"S{i}", None, instant) for i, p in enumerate(prices)])


def test_cheap_instant_buyout_is_a_real_price(market):
    """Ventor's Gamble: five cheap listings out of eleven were hidden as fakes, and the median rose from 1 to 6.5
    Div."""
    prices = [1, 2, 3, 4, 5, 300, 300, 1800, 2100, 6000, 6000]
    res = analyze(_listings(prices, True), market.currency_ex, "exalted")
    assert (res.outliers, res.min, res.median) == (0, 1, 300)
    res = analyze(_listings(prices, False), market.currency_ex, "exalted")
    # almost half of them are cheap: this is the market
    assert (res.outliers, res.median) == (0, 300)
    res = analyze(_listings([1, 100, 100, 110, 120, 120], False), market.currency_ex, "exalted")
    assert (res.outliers, res.min) == (1, 100)                             # a single fake without instant buyout


def test_roll_range_with_signs():
    text = ("Item Class: Rings\nRarity: Unique\nVentor's Gamble\nGold Ring\n--------\nItem Level: 79\n--------\n"
            "+72(0-80) to maximum Life\n+27(-40-+40)% to Fire Resistance\n-40(-40-+40)% to Cold Resistance\n"
            "-7(-10--5)% to Chaos Resistance")
    assert [m.text for m in parse_item(text).mods] == ["+72 to maximum Life", "+27% to Fire Resistance",
                                                       "-40% to Cold Resistance", "-7% to Chaos Resistance"]
    from pricing.ru_client import _ADV_RANGE
    assert _ADV_RANGE.sub("", "+27(-40-+40)% к сопротивлению огню") == "+27% к сопротивлению огню"


def test_wide_prices_do_not_headline_the_median(market):
    """Corrupted Ventor's Gamble: 12 listings from 4 chaos to 55 divines; a median of 5 Div is not a selling price."""
    ring = [48, 72, 169, 311, 311, 1554, 1554, 1865, 2176, 6218, 8705, 17099]
    for cur in ("exalted", "divine", "chaos"):
        assert analyze(_listings(ring, True), market.currency_ex, cur).wide
    assert analyze(_listings([121, 622, 6218, 15545, 31090], True), market.currency_ex, "chaos").wide      # few listings
    assert not analyze(_listings([24, 24, 36], True), market.currency_ex, "chaos").wide
    waystones = [640, 640, 700, 700, 724, 724, 724, 760, 772]
    assert not analyze(_listings(waystones, True), market.currency_ex, "divine").wide


def test_negative_resistance_is_subtracted():
    from pricing.trade_api import pseudo_stats
    def total(*mods):
        text = "Item Class: Rings\nRarity: Unique\nVentor's Gamble\nGold Ring\n--------\nItem Level: 79\n--------\n" + "\n".join(mods)
        return {p.id.split("total_")[1]: p.value for p in pseudo_stats(parse_item(text))}
    assert total("+27% to Fire Resistance", "-40% to Cold Resistance", "+32% to Lightning Resistance") == {"elemental_resistance": 19}
    assert total("+7% to Fire Resistance", "-40% to Cold Resistance") == {}            # below zero: nothing to search for


GREENTUSK = """Item Class: One Hand Swords
Rarity: Unique
Greentusk
Sanctuary Sword
--------
Physical Damage: 17-33
Attacks per Second: 1.61 (augmented)
--------
Item Level: 80
--------
Adds 2 to 39 Lightning Damage
--------
Parried lasts for an additional +1 second
--------
Adds 8 to 15 Physical Damage
11% increased Attack Speed
+19 to Dexterity
--------
Corrupted
"""


def test_vaal_property_without_marker_is_an_enchant():
    """A property from a Vaal Orb used to be lost ("Not on trade"), and a 7+ chaos sword was valued at 2."""
    stats = StatIndex({"result": [{"entries": [
        {"id": "enchant.stat_3336890334", "type": "enchant", "text": "Adds # to # Lightning Damage"},
        {"id": "implicit.stat_2427429583", "type": "implicit", "text": "Parried lasts for an additional +# second"}]}]})
    it = parse_item(GREENTUSK)
    assert [m.kind for m in it.mods] == ["enchant", "implicit", "explicit", "explicit", "explicit"]
    assert QueryState.default_for(it).mods == {0, 2, 3, 4}
    assert stats.match(it.mods[0], True).id == "enchant.stat_3336890334"
    assert stats.match(it.mods[1], True).id == "implicit.stat_2427429583"
    # the base has no modifier of its own: the kind was guessed wrong, the reference data saves the day
    alone = parse_item(GREENTUSK.replace("Parried lasts for an additional +1 second\n--------\n", ""))
    assert alone.mods[0].kind == "implicit" and stats.match(alone.mods[0], True).id == "enchant.stat_3336890334"
    # not corrupted: nothing is made up
    assert parse_item(GREENTUSK.replace("Corrupted\n", "")).mods[0].kind == "implicit"
