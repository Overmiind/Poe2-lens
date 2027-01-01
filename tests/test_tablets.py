"""Tablets: search by the modifiers that matter; the remaining uses are required."""
import asyncio

import pytest

from pricing.item_text import ItemMod, parse_item
from pricing.trade_api import QueryState, StatIndex, TradeClient, build_query

TEXTS = [("implicit.uses", "implicit", "Adds Ritual Altars to a Map\n# use remaining"),
         ("explicit.reroll", "explicit", "Rerolling Favours at Ritual Altars in Map costs #% increased Tribute"),
         ("explicit.rare", "explicit", "Revived Monsters from Ritual Altars in Map have #% increased chance to be Rare"),
         ("explicit.omen", "explicit", "Ritual Favours in Map have #% increased chance to be Omens"),
         ("explicit.sacrifice", "explicit", "Monsters Sacrificed at Ritual Altars in Map grant #% increased Tribute"),
         ("explicit.eff", "explicit", "Monsters have #% increased Effectiveness"),
         ("explicit.essence", "explicit", "Map contains an additional Essence"),
         ("explicit.gold", "explicit", "#% increased Gold found in Map (Gold Piles)")]
STATS = StatIndex({"result": [{"entries": [{"id": i, "type": t, "text": x} for i, t, x in TEXTS]}]})
TABLET = """Item Class: Tablet
Rarity: Rare
Planar Liturgy
Ritual Tablet
--------
Item Level: 80
--------
Adds Ritual Altars to a Map
10 uses remaining
--------
Map contains an additional Essence
Monsters have 14% increased Effectiveness
Rerolling Favours at Ritual Altars in Map costs 30% reduced Tribute
Revived Monsters from Ritual Altars in Map have 33% increased chance to be Rare"""


def _item(text=TABLET):
    it = parse_item(text)
    it.mods = STATS.merge_lines(it.mods)
    return it


def test_only_useful_mods_and_remaining_uses():
    it = _item()
    q = QueryState.default_for(it)
    picked = {it.mods[i].text.split("\n")[-1].split(" at ")[0] for i in q.mods}
    assert picked == {"10 uses remaining", "Rerolling Favours",
                      "Revived Monsters from Ritual Altars in Map have 33% increased chance to be Rare"}
    main, fixed = build_query(it, q, STATS)["query"]["stats"]
    assert fixed == {"type": "and", "filters": [{"id": "implicit.uses", "value": {"min": 10}}]}
    assert {f["id"] for f in main["filters"]} == {"explicit.reroll", "explicit.rare"}
    q.mods -= q.must                                           # the user unticked it: do not insist
    assert len(build_query(it, q, STATS)["query"]["stats"]) == 1


@pytest.mark.parametrize("text, junk", [
    ("Map contains 2 additional Shrines", True), ("Map has 85% increased chance to contain Strongboxes", True),
    ("Map is inhabited by an additional Rogue Exile", True), ("28% increased Gold found in Map", True),
    ("Map has 34% increased Magic Monsters", True), ("35% increased Quantity of Waystones found in Map", True),
    ("Map has 30% increased number of Rare Monsters", False), ("7% increased Pack Size in Map", False),
    ("Revived Monsters from Ritual Altars in Map have 50% increased chance to be Magic", False),
    ("Expeditions contain 2 buried Strongboxes in Map", False), ("Map contains 1 additional Abysses", False)])
def test_junk(text, junk):
    from pricing.trade_api import _TABLET_JUNK
    assert bool(_TABLET_JUNK.search(text)) == junk


def test_uses_are_kept_when_search_is_loosened(tmp_path, monkeypatch):
    c, sent = TradeClient(tmp_path), []
    c._stats = STATS

    async def fake(limiter, method, url, **kw):
        sent.append(kw["json"]["query"]["stats"])
        return {"id": "s", "result": [], "total": 0}
    monkeypatch.setattr(c, "_request", fake)
    it = _item(TABLET.replace("Map contains an additional Essence", "Ritual Favours in Map have 50% increased chance to be Omens")
               .replace("Monsters have 14% increased Effectiveness", "Monsters Sacrificed at Ritual Altars in Map grant 20% increased Tribute"))
    r = asyncio.run(c.search(it, QueryState.default_for(it), lambda _: 1.0))
    assert len(sent) == 3 and r.matched == (2, 5)
    assert sent[2][0] == {"type": "and", "filters": []}        # the last attempt: only what is required
    assert sent[1][0]["type"] == "count" and sent[1][0]["value"] == {"min": 2}      # 2 of 3 ordinary modifiers…
    for s in sent:                                             # …but the remaining uses and Omens, always
        assert {f["id"]: f["value"] for f in s[1]["filters"]} == {"implicit.uses": {"min": 10}, "explicit.omen": {"min": 50}}


def test_stats_with_a_note_on_trade():
    assert STATS.match(ItemMod("25% increased Gold found in Map"), fuzzy=False).id == "explicit.gold"
    assert STATS.match(ItemMod("Adds Ritual Altars to a Map\n1 use remaining", "implicit"), fuzzy=False).values == (1.0,)


def test_common_mods_matter_when_there_is_nothing_else():
    it = _item("\n".join(TABLET.split("\n")[:-2]))              # only the essence and effectiveness
    q = QueryState.default_for(it)
    assert {it.mods[i].text for i in q.mods - q.must} == {"Monsters have 14% increased Effectiveness"}


ABYSS = """Item Class: Tablet
Rarity: Rare
Planar Liturgy
{} Tablet
--------
Item Level: 81
--------
Adds Abysses to a Map
10 uses remaining
--------
Map has 25% increased number of Rare Monsters
Monsters have 13% increased Effectiveness
Abysses in Map have 18% increased chance to lead to an Abyssal Depths
Map contains an additional Shrine"""


@pytest.mark.parametrize("kind, rare, eff", [("Abyss", True, True), ("Delirium", True, True), ("Expedition", False, True),
                                             ("Breach", False, True), ("Overseer", False, True),
                                             ("Ritual", False, False), ("Temple", False, False)])
def test_common_mods_that_drive_the_price_of_this_tablet(kind, rare, eff):
    it = parse_item(ABYSS.format(kind))
    q = QueryState.default_for(it)
    picked = " | ".join(it.mods[i].text for i in q.mods)
    assert ("Rare Monsters" in picked, "Effectiveness" in picked) == (rare, eff)
    assert "Abyssal Depths" in picked and "Shrine" not in picked
    assert any("Abyssal Depths" in it.mods[i].text for i in q.must)      # not dropped when the search is relaxed
