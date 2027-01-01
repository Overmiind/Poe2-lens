"""The item card shown when hovering a listing: parsing the trade response and the table's behaviour."""
import pytest

from pricing.trade_api import Listing, SearchResult, _parse_listing, analyze
from pricing.trade_item import read_item

MACE = {
    "name": "Viper Smasher", "typeLine": "Molten Hammer", "baseType": "Molten Hammer", "rarity": "Rare", "ilvl": 78,
    "identified": True, "corrupted": True, "frameTypeId": "Rare", "sockets": [{"type": "rune"}, {"type": "rune"}],
    "properties": [{"name": "[Mace|One Hand Mace]", "values": [], "displayMode": 0},
                   {"name": "[ElementalDamage|Elemental] Damage", "values": [["37-61", 4], ["7-128", 6]], "displayMode": 0},
                   {"name": "Stores {0} of {1}", "values": [["3", 0], ["10", 0]], "displayMode": 3}],
    "requirements": [{"name": "Level", "values": [["77", 0]], "displayMode": 0},
                     {"name": "[Strength|Str]", "values": [["163", 0]], "displayMode": 1}],
    "runeMods": ["Adds 1 to 40 [Lightning|Lightning] Damage"],
    "explicitMods": [
        {"description": "156% increased [Physical] Damage", "hash": "stat.explicit.stat_1509134228",
         "mods": [{"tier": "P2", "magnitudes": [{"min": "155", "max": "169"}]}]},
        {"description": "First line\n Second line", "hash": "stat.explicit.stat_2",
         "mods": [{"tier": "S1", "flags": {"fractured": True}, "magnitudes": [{"min": "1", "max": "1"}]}]}],
    "extended": {"dps": 522.48, "pdps": 252.84}}


def test_read_item():
    it = read_item(MACE, frozenset({"stat_1509134228"}))
    assert (it.name, it.base, it.item_level, it.sockets) == ("Viper Smasher", "Molten Hammer", 78, 2)
    assert it.properties == [("One Hand Mace", []), ("Elemental Damage", [("37-61", "fire"), ("7-128", "lightning")]),
                             ("Stores 3 of 10", [])]
    assert it.requirements == "Level 77, 163 Str" and it.states == ["Corrupted"]
    assert it.dps == [("DPS", 522.48), ("Physical DPS", 252.84)]
    rune, explicit = it.groups
    assert (rune[0].text, rune[0].kind) == ("Adds 1 to 40 Lightning Damage", "rune")
    assert [(m.text, m.kind, m.tier, m.ranges, m.wanted) for m in explicit] == [
        ("156% increased Physical Damage", "explicit", "P2", "155–169", True),
        ("First line", "fractured", "S1", "", False), ("Second line", "fractured", "", "", False)]


def test_shifted_labels_go_back_to_their_modifiers():
    """A listing of 2026-12-30: the labels of three fractured modifiers are shifted in a circle, the last modifier is
    regular."""
    def mod(text, stat, tier, lo, hi, *flags):
        return {"description": text, "hash": f"stat.fractured.{stat}", "flags": dict.fromkeys(flags, True),
                "mods": [{"tier": tier, "magnitudes": [{"min": lo, "max": hi}]}]}
    lines = [mod("+115 to maximum Mana", "quality", "P1", "20", "20", "fractured", "forgemarked"),
             mod("+3 to Level of all [Melee|Melee] Skills", "mana", "P5", "105", "124", "fractured", "forgemarked"),
             mod("+20% to Maximum [Quality]", "melee", "S1", "3", "3", "fractured", "crafted"),
             mod("+19 to all Attributes", "attributes", "S3", "17", "18")]
    rows = read_item({"typeLine": "Gold Amulet", "explicitMods": lines}, frozenset({"melee"})).groups[0]
    assert [(m.text, m.tier, m.ranges, m.wanted) for m in rows] == [
        ("+115 to maximum Mana", "P5", "105–124", False), ("+3 to Level of all Melee Skills", "S1", "", True),
        ("+20% to Maximum Quality", "P1", "", False), ("+19 to all Attributes", "S3", "17–18", False)]
    assert [m.kind for m in rows] == ["fractured", "fractured", "crafted", "explicit"]
    assert lines[0]["hash"].endswith("quality")                # the trade response itself is not changed


def test_read_item_survives_odd_answers():
    assert read_item({}) is None
    gem = read_item({"name": "", "typeLine": "Fireball", "frameTypeId": "Gem", "extended": [], "gemSockets": ["W"], "ilvl": 0})
    assert (gem.name, gem.rarity, gem.sockets, gem.groups) == ("Fireball", "Gem", 1, [])
    assert read_item({"typeLine": "Gold Ring", "identified": False}).states == ["Unidentified"]


def test_listing_keeps_its_item():
    l = _parse_listing({"listing": {"price": {"amount": 1, "currency": "exalted"}}, "item": MACE}, lambda c: 1.0)
    assert l.item is MACE
    res = analyze(SearchResult("x", 1, [l]), lambda c: 1.0, "exalted")
    assert res.rows[0].item is MACE


@pytest.fixture
def table():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from ui.evaluate.dialog import SearchTable
    ls = [Listing(p, "exalted", p, f"S{p}", None, True, MACE if p != 3 else {}) for p in (1, 2, 3)]
    t = SearchTable(analyze(SearchResult("x", 3, ls), lambda c: 1.0, "exalted"))
    t.HOVER_MS = 0
    t.show()
    yield t
    t.hide()


def test_card_follows_the_cursor(table):
    table._set_hover(0)
    assert table.card is None and table._delay.isActive()      # not at once: the cursor may be just passing by
    table._show_card()
    first = table.card
    assert first is not None and first.isVisible()
    # the second one comes without waiting, the first one is removed
    table._set_hover(1)
    assert table.card is not first and table.card.isVisible() and not first.isVisible()
    table._set_hover(2)                                        # trade did not send the item
    assert table.card is None
    table._set_hover(0)
    table._show_card()
    table.hide()                                               # the window was closed or a new search was made
    assert table.card is None and table.hover == -1


def test_card_stays_on_screen():
    from PySide6.QtCore import QRect
    from ui.evaluate.preview import beside
    screen = QRect(0, 0, 1920, 1200)
    right = beside(QRect(400, 100, 420, 800), 430, 400, 300, screen)
    left = beside(QRect(1450, 100, 420, 800), 430, 400, 1100, screen)
    assert right.x() > 820 and left.x() + 430 < 1450
    assert left.y() + 400 <= 1200 and right.y() >= 0
