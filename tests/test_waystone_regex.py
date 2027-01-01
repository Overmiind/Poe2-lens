"""The "hide dangerous waystones" regex and the corrected list of dangerous modifiers."""
import json
import re

import config
from modules.waystone_regex import danger_regex, map_mod_texts, shortest_tokens

CORPUS = ["players are periodically cursed with temporal chains", "players are cursed with enfeeble",
          "players gain #% reduced flask charges", "monsters have #% increased critical hit chance",
          "players have #% increased critical hit chance", "monsters have #% increased attack speed",
          "area has #% increased chance to contain shrines", "#% maximum player resistances"]


def _matches(regex: str, text: str) -> bool:
    """Like the stash search: "!a|b" hides an item if it contains a or b."""
    return re.search(regex.strip('"').lstrip("!"), text.lower()) is not None


def test_tokens_catch_danger_and_spare_safe():
    patterns = ["Cursed with", "reduced Flask Charges", "Monsters have #% increased Critical Hit Chance",
                "maximum Player Resistances"]
    rx = danger_regex(patterns, CORPUS)
    assert rx.startswith('"!') and rx.endswith('"')
    for bad in ("Players are periodically Cursed with Temporal Chains", "Players gain 30% reduced Flask Charges",
                "Monsters have 40% increased Critical Hit Chance", "-10% maximum Player Resistances"):
        assert _matches(rx, bad), bad
    for good in ("Players have 40% increased Critical Hit Chance", "Monsters have 20% increased Attack Speed",
                 "Area has 50% increased chance to contain Shrines", "Waystone Drop Chance: +120%", "Pack Size: +15%"):
        assert not _matches(rx, good), good


def test_no_duplicate_tokens():
    assert len(shortest_tokens(["Cursed with", "periodically Cursed with"], CORPUS)) == 1


def test_corpus_from_trade_stats(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"result": [{"id": "explicit", "entries": [
        {"text": "Players have #% more Cooldown Recovery Rate"}, {"text": "+# to maximum Life"}]}]}))
    texts = map_mod_texts(p)
    assert "players have #% less cooldown recovery rate" in texts and "+# to maximum life" not in texts


def test_old_default_danger_list_migrated(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"map_danger_mods": config._OLD_DEFAULT_DANGER}))
    s = config.Settings.load(p)
    assert s.map_danger_mods == config._DEFAULT_DANGER
    assert any(re.search("cursed with", m.lower()) for m in s.map_danger_mods)


# the real text of a tablet from issue 1068 of Exiled Exchange 2
TABLET = """Item Class: Tablet
Rarity: Rare
Empyrean Rite
Expedition Tablet
--------
Item Level: 81
--------
{ Implicit Modifier }
Adds a Kalguuran Expedition to a Map
10 uses remaining
--------
{ Prefix Modifier "Brimming" (Tier: 1) }
Map has 32(25-35)% increased number of Rare Monsters
{ Prefix Modifier "Abounding" (Tier: 1) }
Map has 20(15-20)% increased Monster Rarity
{ Prefix Modifier "Challenger's" (Tier: 1) }
Monsters have 15(10-15)% increased Effectiveness
--------
Can be used in a personal Map Device to add modifiers to a Map.
"""
TABLET_CORPUS = ["adds a kalguuran expedition to a map # use remaining", "map has #% increased number of rare monsters",
                 "map has #% increased monster rarity", "map has #% increased magic monsters",
                 "monsters have #% increased effectiveness", "#% increased effectiveness of rare breach monsters in map"]


def test_wanted_tablet_mods():
    from modules.waystone_regex import wanted_regex
    rx = wanted_regex(["Map has #% increased Monster Rarity", "Monsters have #% increased Effectiveness"], TABLET_CORPUS)
    assert rx.startswith('"') and "!" not in rx and len(rx) <= 250
    hit = lambda t: re.search(rx.strip('"'), t.lower()) is not None  # noqa: E731
    assert hit("Map has 20% increased Monster Rarity") and hit("Monsters have 15% increased Effectiveness")
    for other in ("Map has 32% increased number of Rare Monsters", "Map has 30% increased Magic Monsters", "Rarity: Rare",
                  "12% increased Effectiveness of Rare Breach Monsters in Map", "Expedition Tablet", "10 uses remaining"):
        assert not hit(other), other
    assert wanted_regex([], TABLET_CORPUS) == ""


def test_clicking_tablet_mods_builds_the_regex(tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from modules.actions import OverlayActions
    from pricing.item_text import parse_item
    from ui.evaluate.dialog import ClickLabel
    from ui.evaluate.widgets import QueryLine
    from ui.map_dialog import is_tablet, is_waystone
    app = QApplication.instance() or QApplication([])
    assert app is not None
    (tmp_path / "trade_stats.json").write_text(json.dumps({"result": [{"id": "explicit", "entries": [
        {"text": t} for t in TABLET_CORPUS]}]}))
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(config, "USER_SETTINGS_FILE", tmp_path / "s.json")
    s = config.Settings()
    a = OverlayActions(s, lambda: 0, lambda: None)
    item = parse_item(TABLET)
    assert is_tablet(item) and not is_waystone(item)
    a._map(TABLET)
    line = next(w for w in a.map_dialog.findChildren(QueryLine) if "Monster Rarity" in w.segments[0][0])
    line.clicked.emit()
    assert s.tablet_wanted_mods == ["Map has #% increased Monster Rarity"]
    assert config.Settings.load(tmp_path / "s.json").tablet_wanted_mods == s.tablet_wanted_mods
    assert {w.segments[0][0] for w in a.map_dialog.findChildren(QueryLine) if w.active} == {"Map has 20% increased Monster Rarity"}
    assert any("show tablets" in w.text for w in a.map_dialog.findChildren(ClickLabel))
    a.map_dialog.close_dialog()
