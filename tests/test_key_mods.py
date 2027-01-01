"""Relaxed search: a valuable modifier is required, and the window and the listings show what did not match."""
import asyncio

import pytest

from pricing.item_text import parse_item
from pricing.trade_api import QueryState, StatIndex, TradeClient, missing_stats, named_filters

GLOVES = """Item Class: Gloves
Rarity: Rare
Soul Claw
Gleaming Cuffs
--------
Item Level: 80
--------
+138 to maximum Life
39% increased Armour and Energy Shield
+49 to maximum Life
Adds 1 to 27 Lightning damage to Attacks
+2 to Level of all Melee Skills
Leech 6.39% of Physical Attack Damage as Mana
Leech 9.12% of Physical Attack Damage as Life"""
TEXTS = {"life": "# to maximum Life", "def": "#% increased Armour and Energy Shield",
         "light": "Adds # to # Lightning damage to Attacks", "melee": "# to Level of all Melee Skills",
         "lm": "Leech #% of Physical Attack Damage as Mana", "ll": "Leech #% of Physical Attack Damage as Life"}
STATS = StatIndex({"result": [{"entries": [{"id": f"explicit.{k}", "text": t, "type": "explicit"} for k, t in TEXTS.items()]}]})


def lot(**mods):
    return {"typeLine": "Gleaming Cuffs", "rarity": "Rare",
            "explicitMods": [{"description": t, "hash": f"stat.explicit.{k}"} for k, t in mods.items()]}


CHEAP = lot(**{"def": "42% increased [Armour] and [EnergyShield|Energy Shield]", "light": "Adds 1 to 28 [Lightning] damage to [Attack|Attacks]",
               "life": "+194 to maximum Life", "ll": "Leech 8% of Physical Attack Damage as Life"})


def search(tmp_path, monkeypatch, totals, item=None):
    c, sent = TradeClient(tmp_path), []
    c._stats = STATS

    async def fake(_lim, method, url, **kw):
        if method == "GET":
            return {"result": [{"listing": {"price": {"amount": 1, "currency": "exalted"}}, "item": CHEAP}]}
        sent.append(kw["json"]["query"]["stats"])
        n = totals[len(sent) - 1]
        return {"id": "s", "result": ["a"] * min(n, 1), "total": n}
    monkeypatch.setattr(c, "_request", fake)
    it = item or parse_item(GLOVES)
    q = QueryState.default_for(it)
    return it, q, asyncio.run(c.search(it, q, lambda _: 1.0)), sent


@pytest.mark.parametrize("totals, matched", [([5], (6, 6)), ([1, 2], (5, 6)), ([0, 0, 9], (4, 6)), ([0, 0, 0, 9], (3, 6))])
def test_skill_level_is_never_dropped(tmp_path, monkeypatch, totals, matched):
    _, _, r, sent = search(tmp_path, monkeypatch, totals)
    assert r.matched == matched and len(sent) == len(totals)
    for s in sent:
        assert s[1] == {"type": "and", "filters": [{"id": "explicit.melee", "value": {"min": 2}}]}
        assert "explicit.melee" not in {f["id"] for f in s[0]["filters"]}
    # 5 of 6 means the +2 and four more
    assert [s[0]["value"]["min"] for s in sent[1:]] == [4, 3, 2][:len(sent) - 1]


def test_missing_stats():
    it = parse_item(GLOVES)
    wanted = named_filters(it, QueryState.default_for(it), STATS)
    gone = dict(missing_stats(CHEAP, wanted, STATS))
    assert gone == {"+2 to Level of all Melee Skills": None, "Leech 6.39% of Physical Attack Damage as Mana": None,
                    "Leech 9.12% of Physical Attack Damage as Life": 8.0}
    strong = lot(life="+150 to maximum Life", str="+20 to [Strength|Strength]")      # 150 + 2·20 = 190 ≥ 187
    assert "Σ Total maximum Life: +187" not in dict(missing_stats(strong, wanted, STATS))
    assert missing_stats({"explicitMods": ["+150 to maximum Life"]}, wanted, STATS) is None


def test_missing_stats_when_trade_shifts_labels():
    """The stat of fractured life is recorded under the skill level and the other way round: the listing has both
    modifiers."""
    wanted = [("life", [{"id": "explicit.life", "value": {"min": 100}}]), ("melee", [{"id": "explicit.melee", "value": {"min": 3}}])]
    odd = lot(melee="+120 to maximum Life", life="+3 to Level of all [Melee|Melee] Skills")
    for line in odd["explicitMods"]:
        line["flags"] = {"fractured": True}
    assert missing_stats(odd, wanted, STATS) == ()


def test_lots_that_do_not_add_up_are_not_marked(tmp_path, monkeypatch):
    _, _, r, _ = search(tmp_path, monkeypatch, [0, 0, 9])      # 3 matched, while trade promised 4
    assert r.listings[0].missing is None
    _, _, r, _ = search(tmp_path, monkeypatch, [0, 0, 0, 9])
    assert len(r.listings[0].missing) == 3


def test_window_shows_which_stats_are_not_guaranteed():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from pricing.market_service import MarketService
    from pricing.providers import MockProvider
    from ui.evaluate.dialog import EvaluateDialog
    it = parse_item(GLOVES)
    q = QueryState.default_for(it)
    d = EvaluateDialog(0.8)
    d.build(it, q, None, MarketService(MockProvider(), None, "Mock"), "exalted", True, ["Mock"], [20])
    d.show_matched((4, 6))
    loose = {w.key for w in d._rows if w.loose}
    assert loose == {"mod:1", "mod:3", "mod:5", "mod:6", "pseudo:pseudo.pseudo_total_life"}
    d._toggle_mod(q, 3, False)                                 # the user chose it: the search is strict again
    assert not any(w.loose for w in d._rows)
