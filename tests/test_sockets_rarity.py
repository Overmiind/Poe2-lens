"""Search by sockets, rarity and item level."""
import asyncio
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from pricing import trade_api as T
from pricing.item_text import parse_item
from pricing.market_service import MarketService
from pricing.providers import MockProvider
from ui.evaluate.dialog import EvaluateDialog, _bound_text

WAND = """Item Class: Wands
Rarity: {rarity}
{name}
--------
Requires: Level 61, 108 (unmet) Int
--------
{sockets}Item Level: {level}
--------
Grants Skill: Level 18 Spellslinger
"""
GEM = """Rarity: Gem
Mirage Archer
--------
Buff, Persistent, Trigger, Duration, Meta
Level: 14
Reservation: 60 Spirit
Quality: +12% (augmented)
--------
Requires: Level 58, 103 Dex
Requires: Spear, Bow, Crossbow
--------
Sockets: G G G G
--------
Mirages deal 30% less Damage
--------
Mirage duration is 5.7 seconds
"""


def wand(sockets=2, level=81, rarity="Normal", name="Exceptional Dueling Wand"):
    return parse_item(WAND.format(rarity=rarity, name=name, level=level,
                                  sockets=f"Sockets: {'S ' * sockets}\n--------\n" if sockets else ""))


def filters(it, q=None):
    f = T.build_query(it, q or T.QueryState.default_for(it), None)["query"]["filters"]
    return {k: v for g in f.values() for k, v in g["filters"].items() if k not in ("corrupted", "mirrored", "sanctified")}


def test_exceptional_wand_is_not_priced_as_a_plain_one():
    """A white level 81 Dueling Wand with two sockets (from 13 divines) was valued at 2 exalted: a wand has neither
    armour nor attacks per second, so its sockets did not get into the search."""
    assert filters(wand()) == {"rarity": {"option": "normal"}, "rune_sockets": {"min": 2}, "ilvl": {"min": 81}}
    assert filters(wand(level=85))["ilvl"] == {"min": 82}                       # there are no new modifiers above 82
    assert filters(wand(1, name="Dueling Wand")) == {"rarity": {"option": "normal"}}      # a regular wand works as before


@pytest.mark.parametrize("cls, sockets, value", [("Sceptres", 1, 1), ("Staves", 3, 3), ("Foci", 0, 0), ("Body Armours", 0, 0),
                                                 ("Belts", 2, 2), ("Belts", 0, None), ("Rings", 0, None), ("Jewels", 0, None)])
@pytest.mark.parametrize("rarity", ["Rare", "Magic", "Unique"])
def test_sockets_can_be_searched_wherever_they_exist(cls, sockets, value, rarity):
    text = f"Item Class: {cls}\nRarity: {rarity}\nA\nB\n--------\n" + (f"Sockets: {'S ' * sockets}\n--------\n" if sockets else "")
    it = parse_item(text + "Item Level: 80\n--------\n+30 to maximum Life")
    found = {p.id: (p.value, p.auto) for p in T.prop_filters(it)}
    assert found.get("rune_sockets") == (None if value is None else (value, False))
    if value is not None:                        # there are no sockets but the row was turned on: search with a socket
        assert filters(it, T.QueryState(props={"rune_sockets"}))["rune_sockets"] == {"min": max(1, value)}


def test_gem_level_quality_and_sockets():
    """A gem's level shares a block with the line of tags and was not read before: gems of any level were searched
    for."""
    it = parse_item(GEM)
    assert (it.gem_level, it.quality, it.mods) == (14, 12, [])
    assert filters(it) == {"gem_level": {"min": 14}}
    q = T.QueryState.default_for(it)
    q.props = {"quality", "gem_sockets"}
    query = T.build_query(it, q, None)["query"]
    assert filters(it, q) == {"gem_level": {"min": 14}, "quality": {"min": 12}, "gem_sockets": {"min": 4}}
    assert query["filters"]["misc_filters"]["filters"]["corrupted"] == {"option": "false"}


@pytest.mark.parametrize("found, searches, noted", [({True: 0, False: 30}, [True, False], True), ({True: 1}, [True], False),
                                                    ({True: 0, False: 0}, [True, False], False)])
def test_level_is_dropped_only_when_nobody_sells_it(tmp_path, monkeypatch, found, searches, noted):
    c, seen = T.TradeClient(tmp_path), []

    async def fake(_lim, method, url, max_wait=None, **kw):
        if method == "GET":
            return {"result": []}
        seen.append("ilvl" in kw["json"]["query"]["filters"]["type_filters"]["filters"])
        return {"id": "x", "result": ["a"] if found[seen[-1]] else [], "total": found[seen[-1]]}

    monkeypatch.setattr(c, "_request", fake)
    it = wand()
    res = asyncio.run(c.search(it, T.QueryState.default_for(it), lambda _: 1.0))
    assert seen == searches and bool(res.notes) == noted
    q = T.QueryState.default_for(it)
    q.auto_level = False                         # the user chose the level: follow it strictly
    seen.clear()
    asyncio.run(c.search(it, q, lambda _: 1.0))
    assert seen == [True]


# ---------------------------------------------------------------- window
@pytest.fixture
def dialog():
    QApplication.instance() or QApplication([])
    d = EvaluateDialog()

    def build(it):
        q = T.QueryState.default_for(it)
        d.build(it, q, None, MarketService(MockProvider(), None, "Mock"), "exalted", True, ["L"], [20])
        d.show()
        return d, q, {w.key: w for w in d._rows}
    yield build
    d.hide()


def wheel(w, d):
    p = QPointF(w.width() - 5, 5)
    QApplication.sendEvent(w, QWheelEvent(p, QPointF(w.mapToGlobal(p.toPoint())), QPoint(), QPoint(0, 120 * d), Qt.NoButton,
                                          Qt.NoModifier, Qt.NoScrollPhase, False))


def test_rarity_row(dialog):
    d, q, rows = dialog(wand(0, rarity="Rare", name="Doom Song\nDueling Wand"))
    row, changes = rows["rarity"], []
    d.query_changed.connect(lambda: changes.append(q.rarity))
    assert not row.active and row.bound() == "any"
    row.clicked.emit()
    assert q.rarity == "rare" and row.active and row.bound() == "Rare"
    wheel(row, 1)
    assert q.rarity == "magic" and row.active
    wheel(row, 1), wheel(row, 1)
    assert q.rarity == "" and not row.active
    wheel(row, 1)
    assert q.rarity == "unique"
    row.bound_reset.emit()                       # as it was when opened: a rare item is searched among all rarities
    assert q.rarity == "" and not row.active and changes == ["rare", "magic", "normal", "", "unique", ""]


def test_rarity_row_and_options_show_the_same(dialog):
    d, q, rows = dialog(wand())
    assert rows["rarity"].active and rows["ilvl"].active and rows["prop:rune_sockets"].active
    detail = rows["rarity"].window()
    d._toggle_popover(detail, rows["ilvl"], q, ["L"], [20])
    d.popover._cycle("rarity", {"": "", "normal": ""}, 1)
    assert q.rarity == "" and not rows["rarity"].active
    rows["rarity"].clicked.emit()
    assert q.rarity == "normal" and d.popover is None
    assert q.auto_level
    rows["ilvl"].clicked.emit()
    assert not q.item_level and not q.auto_level


def test_empty_item_can_be_searched_with_sockets(dialog):
    d, q, rows = dialog(wand(0, rarity="Rare", name="Doom Song\nDueling Wand"))
    row = rows["prop:rune_sockets"]
    assert not row.active and row.bound() == _bound_text(1, None)
    wheel(row, 1)
    assert row.active and q.props == {"rune_sockets"} and q.bounds["prop:rune_sockets"] == (2, None)


@pytest.mark.parametrize("text, has", [(GEM, False), ("Item Class: Waystones\nRarity: Rare\nA\nWaystone (Tier 15)\n--------\nItem Level: 80", True),
                                       ("Item Class: Rings\nRarity: Unique\nRuby Ring\n--------\nItem Level: 80\n--------\nUnidentified", True)])
def test_rarity_row_is_there_for_every_item_with_rarity(dialog, text, has):
    d, q, rows = dialog(parse_item(text))
    assert ("rarity" in rows) == has
    if "Unidentified" in text:                   # an unidentified unique has no name: search by base and rarity
        assert rows["rarity"].active and filters(d.item, q)["rarity"] == {"option": "unique"}
