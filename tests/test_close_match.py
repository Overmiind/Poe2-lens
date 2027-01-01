"""The search is relaxed one stat at a time: distant cheap listings are not passed off as the price of a good item."""
import asyncio

import pytest

from pricing.item_text import parse_item
from pricing.trade_api import Listing, QueryState, SearchResult, StatIndex, TradeClient, analyze

RING = """Item Class: Rings
Rarity: Rare
Empyrean Grip
Prismatic Ring
--------
Item Level: 77
--------
+8% to all Elemental Resistances (implicit)
--------
+62 to maximum Life
Adds 13 to 32 Fire damage to Attacks
Adds 14 to 25 Physical Damage to Attacks
Leech 6.75% of Physical Attack Damage as Mana
+37% to Lightning Resistance
+18% to Fire Resistance"""
STATS = StatIndex({"result": [{"entries": [{"id": f"explicit.{k}", "text": t, "type": "explicit"} for k, t in {
    "life": "# to maximum Life", "fire": "Adds # to # Fire damage to Attacks",
    "phys": "Adds # to # Physical Damage to Attacks", "mana": "Leech #% of Physical Attack Damage as Mana"}.items()]}]})
RATES = {"chaos": 18.0, "divine": 360.0, "exalted": 1.0}


def search(tmp_path, monkeypatch, totals):
    """totals: how many listings each step has (5, 4 and 3 stats of 5). Close ones cost 14 divines, distant ones 1
    chaos."""
    c, needs = TradeClient(tmp_path), []
    c._stats = STATS

    async def fake(_lim, method, url, **kw):
        if method == "GET":
            amount, cur = (1, "chaos") if kw["params"]["query"] == "3" else (14, "divine")
            n = len(url.rsplit("/", 1)[1].split(","))
            return {"result": [{"listing": {"price": {"amount": amount + i, "currency": cur}}} for i in reversed(range(n))]}
        g = kw["json"]["query"]["stats"][0]
        needs.append(g.get("value", {}).get("min", len(g["filters"])))
        n = totals[needs[-1]]
        return {"id": str(needs[-1]), "result": [f"i{i}" for i in range(min(n, 100))], "total": n}
    monkeypatch.setattr(c, "_request", fake)
    it = parse_item(RING)
    q = QueryState.default_for(it)
    return it, q, asyncio.run(c.search(it, q, RATES.get)), needs


@pytest.mark.parametrize("totals, needs, closest", [
    ({5: 3}, [5], None),                                  # three exact matches are enough
    ({5: 0, 4: 45}, [5, 4], None),                        # the very ring: "4 of 5" used to be skipped
    ({5: 0, 4: 3}, [5, 4], None),
    ({5: 0, 4: 2, 3: 2589}, [5, 4, 3], (4, 2)),
    ({5: 1, 4: 2, 3: 2589}, [5, 4, 3], (5, 1)),           # the exact copy is the closest
    ({5: 0, 4: 0, 3: 2589}, [5, 4, 3], None),
    ({5: 0, 4: 2, 3: 2}, [5, 4, 3], None)])               # the very same listings are not shown a second time
def test_steps(tmp_path, monkeypatch, totals, needs, closest):
    _, _, r, sent = search(tmp_path, monkeypatch, totals)
    assert sent == needs and r.matched == (needs[-1], 5)
    assert (r.closest and r.closest[:2]) == closest
    if closest:
        assert (r.closest[2].amount, r.closest[2].currency) == (14, "divine")       # the cheapest of the close ones


def test_window_tells_that_the_item_is_worth_more(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from pricing.market_service import MarketService
    from pricing.providers import MockProvider
    from ui.evaluate.dialog import EvaluateDialog
    from ui.evaluate.widgets import CurrencyFrame

    def window(totals):
        it, q, r, _ = search(tmp_path, monkeypatch, totals)
        d = EvaluateDialog(0.8)
        d.build(it, q, None, MarketService(MockProvider(), None, "Mock"), "exalted", True, ["Mock"], [20])
        d.search.set_result(analyze(r, RATES.get, "chaos"))
        d.show_matched(r.matched)
        shown = ["".join(t for t, _ in w.parts) + str(w.currency) for w in d.search.findChildren(CurrencyFrame)]
        return d.hint.text(), [t for t in shown if t.startswith("Closer")]
    hint, closer = window({5: 0, 4: 2, 3: 2589})
    assert "at least 3 of 5" in hint and "Yours should cost more" in hint
    assert len(closer) == 1 and "4 of 5" in closer[0] and "14" in closer[0] and closer[0].endswith("divine")
    hint, closer = window({5: 0, 4: 45})
    assert "at least 4 of 5" in hint and "cost more" not in hint and not closer


PHYS, MANA, RES = "Adds 14 to 25 Physical Damage to Attacks", "Leech 6.75% of Physical Attack Damage as Mana", "Σ Resistance"


def lots(*pairs):
    """(price in divines, what is missing)"""
    return SearchResult("x", 46, [Listing(p, "divine", p * 360, f"S{i}", None, True, missing=((gone, None),) if gone else ())
                                  for i, (p, gone) in enumerate(pairs)], matched=(4, 5))


# the first 20 listings of that very ring on trade, 2026-12-28
REAL = [(2, PHYS), (4, MANA), (4, PHYS), (4.76, PHYS), (5, MANA), (14, ""), (15, MANA), (15, MANA), (15, MANA), (16, MANA), (30, MANA),
        (30, PHYS), (30, MANA), (30, MANA), (35, MANA), (35, MANA), (38, MANA), (45, MANA), (45, MANA), (45, MANA)]


def test_lots_without_the_valuable_stat_do_not_set_the_price():
    r = analyze(lots(*REAL), RATES.get, "divine")
    assert r.wide and r.similar[0].amount == 15 and r.similar[1] == (MANA,)
    r = analyze(lots(*REAL, (500, RES), (600, RES)), RATES.get, "divine")          # two listings are not a price yet
    assert r.similar[0].amount == 15
    # there is one set: the guide is the same as before
    r = analyze(lots(*((p, MANA) for p, _ in REAL)), RATES.get, "divine")
    assert r.wide and r.similar is None
    r = analyze(lots(*((14 + i, (PHYS, MANA)[i % 2]) for i in range(20))), RATES.get, "divine")
    # the prices are even: the median is enough
    assert not r.wide and r.similar is None


def test_window_shows_price_of_the_dearest_set():
    from PySide6.QtWidgets import QApplication, QLabel
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from ui.evaluate.dialog import SearchSection
    from ui.evaluate.widgets import CurrencyFrame
    box = SearchSection()
    box.set_result(analyze(lots(*REAL), RATES.get, "divine"))
    shown = ["".join(t for t, _ in w.parts).replace("\xa0", " ") for w in box.findChildren(CurrencyFrame)]
    assert shown[0].startswith("Similar from: 15") and not any(t.startswith("Cheapest") for t in shown)
    assert any(f"only missing {MANA}" in w.text() for w in box.findChildren(QLabel))
