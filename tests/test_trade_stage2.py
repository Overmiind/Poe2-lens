"""Reliable trade search."""
import asyncio
import time

import httpx
import pytest

from pricing import trade_api as T
from pricing.item_text import ItemMod, parse_item

STATS = T.StatIndex({"result": [{"entries": [
    {"id": "e.as10", "text": "#% increased Attack Speed per 10 Dexterity", "type": "explicit"},
    {"id": "e.as20", "text": "#% increased Attack Speed per 20 Dexterity", "type": "explicit"},
    {"id": "e.decomp", "text": "Trigger Decompose every 1.2 metres travelled", "type": "explicit"},
    {"id": "e.req", "text": "#% increased Attribute Requirements", "type": "explicit"},
    {"id": "e.life", "text": "+# to maximum Life", "type": "explicit"}]}]})

RING = "Item Class: Rings\nRarity: Rare\nA\nSapphire Ring\n--------\nRequires: Level 40\n--------\nItem Level: 79\n--------\n"


def _query(text, **kw):
    it = parse_item(text)
    q = T.QueryState.default_for(it)
    for k, v in kw.items():
        setattr(q, k, v)
    return T.build_query(it, q, STATS)["query"]


def test_constant_numbers_stay_in_template():                     # № 8
    m = STATS.match(ItemMod("8% increased Attack Speed per 20 Dexterity"))
    assert m.id == "e.as20" and m.values == (8.0,)
    assert STATS.match(ItemMod("5% increased Attack Speed per 10 Dexterity")).id == "e.as10"
    m = STATS.match(ItemMod("Trigger Decompose every 1.2 metres travelled"))
    assert m.id == "e.decomp" and m.value is None
    f = _query(RING + "8% increased Attack Speed per 20 Dexterity")["stats"][0]["filters"]
    assert f == [{"id": "e.as20", "value": {"min": 8}}]


def test_reduced_uses_max():                                       # № 14
    f = _query(RING + "20% reduced Attribute Requirements")["stats"][0]["filters"]
    assert f == [{"id": "e.req", "value": {"max": -20}}]


def test_unidentified_unique_searches_by_base():                   # № 9
    text = "Item Class: Rings\nRarity: Unique\nSapphire Ring\n--------\nItem Level: 80\n--------\nUnidentified"
    q = _query(text)
    assert "name" not in q and q["type"] == "Sapphire Ring"
    assert q["filters"]["type_filters"]["filters"]["rarity"] == {"option": "unique"}
    assert q["filters"]["misc_filters"]["filters"]["identified"] == {"option": "false"}


def test_rate_limit_fails_fast():                                  # № 10
    lim = T.RateLimiter([(5, 10)])
    lim.on_429("60")
    t0 = time.monotonic()
    with pytest.raises(T.RateLimited) as e:
        asyncio.run(lim.acquire())
    assert time.monotonic() - t0 < 0.5 and 59 < e.value.seconds <= 60


def test_states_and_filters():                                     # item states
    misc = _query(RING + "+50 to maximum Life")["filters"]["misc_filters"]["filters"]
    assert misc["corrupted"] == {"option": "false"} and misc["mirrored"] == {"option": "false"}
    q = _query(RING + "+50 to maximum Life\n--------\nMirrored", corrupted="any")
    assert "corrupted" not in q["filters"]["misc_filters"]["filters"]
    assert q["filters"]["misc_filters"]["filters"]["mirrored"] == {"option": "true"}
    magic = "Item Class: Rings\nRarity: Magic\nSapphire Ring of Life\n--------\nRequires: Level 12\n--------\n+50 to maximum Life"
    q = _query(magic, max_level=True)
    assert q["filters"]["type_filters"]["filters"]["rarity"] == {"option": "magic"}
    assert q["filters"]["req_filters"]["filters"]["lvl"] == {"max": 12}


@pytest.mark.parametrize("mode,bound", [("-10%", {"min": 78.3}), ("exact", {"min": 87}), ("rounded", {"min": 85}),
                                        ("any", None)])
def test_value_modes(mode, bound):                                 # value modes
    f = _query(RING + "+87 to maximum Life", value_mode=mode)["stats"][0]["filters"][0]
    assert f.get("value") == bound


def test_identical_search_is_cached(tmp_path, monkeypatch):        # № 11
    c = T.TradeClient(tmp_path)
    c._stats = STATS
    calls = []

    async def fake(_lim, method, url, **kw):
        calls.append(method)
        return {"id": "s", "result": [], "total": 9}
    monkeypatch.setattr(c, "_request", fake)
    it = parse_item(RING + "+50 to maximum Life\n+5% increased Attack Speed per 10 Dexterity")
    q = T.QueryState.default_for(it)
    for _ in range(3):
        asyncio.run(c.search(it, q, lambda _c: 1.0))
    assert calls == ["POST"]

    def age(seconds):
        c._cache = {k: (t - seconds, r) for k, (t, r) in c._cache.items()}
    age(20 * 60)                                                    # the same item 20 minutes later
    asyncio.run(c.search(it, q, lambda _c: 1.0))
    assert calls == ["POST"]
    asyncio.run(c.search(it, q, lambda _c: 1.0, fresh=True))        # "Refresh?"
    asyncio.run(c.search(it, q, lambda _c: 1.0))
    assert calls == ["POST"] * 2
    age(c.CACHE_S)
    asyncio.run(c.search(it, q, lambda _c: 1.0))
    assert calls == ["POST"] * 3


def test_failed_refresh_does_not_bring_old_result_back(tmp_path, monkeypatch):
    c = T.TradeClient(tmp_path)
    c._stats = STATS
    limited = []

    async def fake(_lim, method, url, **kw):
        if limited:
            raise T.RateLimited("", 5)
        return {"id": "s", "result": [], "total": 9}
    monkeypatch.setattr(c, "_request", fake)
    it = parse_item(RING + "+50 to maximum Life")
    q = T.QueryState.default_for(it)
    asyncio.run(c.search(it, q, lambda _c: 1.0))
    limited.append(1)
    # the second one is an automatic retry after the countdown
    for fresh in (True, False):
        with pytest.raises(T.RateLimited):
            asyncio.run(c.search(it, q, lambda _c: 1.0, fresh=fresh))


def test_unknown_mod_is_reported(tmp_path, monkeypatch):           # unknown modifiers
    c = T.TradeClient(tmp_path)
    c._stats = STATS

    async def fake(_lim, method, url, **kw):
        return {"id": "s", "result": [], "total": 0}
    monkeypatch.setattr(c, "_request", fake)
    it = parse_item(RING + "+50 to maximum Life\nGrants a Weird Thing")
    r = asyncio.run(c.search(it, T.QueryState.default_for(it), lambda _c: 1.0))
    assert r.notes == ["Not on trade, ignored: Grants a Weird Thing"]


def test_pseudo_resistances_replace_single_mods():                 # pseudo stats
    it = parse_item(RING + "+30% to Fire Resistance\n+25% to Cold and Lightning Resistances\n"
                           "+12% to Chaos Resistance\n+20 to Strength\n+10 to all Attributes\n+50 to maximum Life")
    ps = {p.id: p.value for p in T.pseudo_stats(it)}
    assert ps["pseudo.pseudo_total_elemental_resistance"] == 80
    assert ps["pseudo.pseudo_total_resistance"] == 92
    assert ps["pseudo.pseudo_total_attributes"] == 50
    assert "pseudo.pseudo_total_life" not in ps                     # one modifier: the sum adds nothing
    q = T.QueryState.default_for(it)
    assert q.pseudo == {"pseudo.pseudo_total_elemental_resistance", "pseudo.pseudo_total_attributes"}
    assert q.mods == {2, 5}                                          # chaos resistance and life stay as they are
    f = T.build_query(it, q, STATS)["query"]["stats"][0]["filters"]
    assert {"id": "pseudo.pseudo_total_elemental_resistance", "value": {"min": 80}} in f


def test_mod_impact(tmp_path, monkeypatch):                         # which stats drive the price
    c = T.TradeClient(tmp_path)
    c._stats = STATS
    prices = {"e.life": 10.0, "e.as10": 100.0}          # this is the median without stat X

    async def fake(_lim, method, url, max_wait=None, **kw):
        assert max_wait == 60                            # a batch waits for the limit instead of failing
        if method == "POST":
            ids = {f["id"] for f in kw["json"]["query"]["stats"][0]["filters"]}
            missing = ({"e.life", "e.as10"} - ids).pop()
            return {"id": missing, "result": ["a", "b"], "total": 50}
        return {"result": [{"listing": {"price": {"amount": prices[kw["params"]["query"]], "currency": "exalted"}}}]}
    monkeypatch.setattr(c, "_request", fake)
    it = parse_item(RING + "+50 to maximum Life\n5% increased Attack Speed per 10 Dexterity")
    q = T.QueryState.default_for(it)
    rows = asyncio.run(c.mod_impact(it, q, lambda cur: 1.0, base_ex=100.0))
    share = {r.label: r.share for r in rows}
    assert share["+50 to maximum Life"] == pytest.approx(0.9)       # without life the price falls by 90%
    assert share["5% increased Attack Speed per 10 Dexterity"] == 0


def test_old_server_hits_do_not_block_short_window():
    """"5 requests in 6 hours" is not "5 requests in the last 10 seconds"."""
    rules = "5:10:60,15:60:300,30:300:1800,600:21600:3600"

    def headers(state):
        return httpx.Headers({"x-rate-limit-rules": "Ip", "x-rate-limit-ip": rules, "x-rate-limit-ip-state": state})
    lim = T.RateLimiter([(5, 10)])
    lim.hits.append(time.monotonic())
    lim.update(headers("1:10:0,1:60:0,2:300:0,5:21600:0"))
    assert lim.wait_s() == 0 and len(lim.hits) == 5
    lim.update(headers("4:10:0,4:60:0,5:300:0,8:21600:0"))            # and here the short window really is full
    assert 9 < lim.wait_s() <= 10.1


def test_unique_is_searched_with_its_rolls_then_as_any_copy(tmp_path, monkeypatch):
    c = T.TradeClient(tmp_path)
    c._stats = STATS
    sent = []

    async def fake(_lim, method, url, **kw):
        sent.append(kw["json"]["query"])
        return {"id": "s", "result": [], "total": 0 if sent[-1]["stats"][0]["filters"] else 7}
    monkeypatch.setattr(c, "_request", fake)
    it = parse_item("Item Class: Rings\nRarity: Unique\nTest\nSapphire Ring\n--------\nItem Level: 80\n--------\n"
                    "+20% to Cold Resistance (implicit)\n--------\n+50 to maximum Life\n+10 to maximum Life (rune)")
    q = T.QueryState.default_for(it)
    assert q.auto and [it.mods[i].text for i in q.mods] == ["+50 to maximum Life"]
    r = asyncio.run(c.search(it, q, lambda _c: 1.0))
    assert [len(b["stats"][0]["filters"]) for b in sent] == [1, 0] and r.matched == (0, 1)
    assert all(b["name"] == "Test" for b in sent)
    q.auto = False                                                   # ticked by the user: strictly what is ticked
    sent.clear()
    assert asyncio.run(c.search(it, q, lambda _c: 1.0)).total == 0 and len(sent) == 1


REAL = T.StatIndex({"result": [{"id": "explicit", "entries": [
    {"id": "explicit.stat_1", "text": "+# to Spirit", "type": "explicit"},
    {"id": "explicit.stat_2", "text": "+# to Spirit", "type": "explicit"},
    {"id": "explicit.stat_3", "text": "# to Accuracy Rating", "type": "explicit"},
    {"id": "explicit.stat_4", "text": "# to Accuracy Rating (Local)", "type": "explicit"},
    {"id": "explicit.stat_5", "text": "Ignites you inflict spread to other Enemies that\nstay within # metres", "type": "explicit"},
    {"id": "explicit.stat_6", "text": "#% reduced Charm Charges used", "type": "explicit"},
    {"id": "explicit.stat_7", "text": "#% increased Rarity of Items found", "type": "explicit"}]},
    {"id": "crafted", "entries": [{"id": "crafted.stat_7", "text": "#% increased Rarity of Items found", "type": "crafted"}]}]})


def _real(mods):
    it = parse_item(RING + mods)
    it.mods = REAL.merge_lines(it.mods)
    return T.build_query(it, T.QueryState.default_for(it), REAL)["query"]["stats"][0]


def test_stats_with_the_same_text_are_all_searched():
    g = _real("+49 to Spirit\n+100 to Accuracy Rating")
    assert g["type"] == "count" and g["value"] == {"min": 2}         # both modifiers, each under any id
    assert {f["id"]: f["value"]["min"] for f in g["filters"]} == {
        "explicit.stat_1": 49, "explicit.stat_2": 49, "explicit.stat_3": 100, "explicit.stat_4": 100}


@pytest.mark.parametrize("mark", ["", " (crafted)", " (desecrated)", " (fractured)"])
def test_modifier_is_searched_once_whatever_its_origin(mark):
    """On trade explicit.X also finds fractured, crafted and desecrated modifiers (checked on 2026-12-23:
    "desecrated" and "desecrated + explicit" give the same number of listings). Listing them side by side would count
    the modifier twice."""
    g = _real("15% increased Rarity of Items found" + mark)
    assert g["type"] == "and" and [f["id"] for f in g["filters"]] == ["explicit.stat_7"]


def test_modifier_of_two_lines_is_one_stat():
    g = _real("Ignites you inflict spread to other Enemies that\nstay within 1.5 metres")
    assert g == {"type": "and", "filters": [{"id": "explicit.stat_5", "value": {"min": 1.5}}]}


def test_drawbacks_are_searched_as_same_or_smaller():
    assert _real("18% reduced Rarity of Items found")["filters"][0]["value"] == {"min": -18}
    assert _real("4% increased Charm Charges used")["filters"][0]["value"] == {"min": -4}       # no more than 4%
    assert _real("4% reduced Charm Charges used")["filters"][0]["value"] == {"min": 4}
    for text, bad in (("20% reduced Attribute Requirements", False), ("10% increased Attribute Requirements", True),
                      ("-12% to Fire Resistance", True), ("20% reduced Slowing Potency of Debuffs on You", False),
                      ("25% of Damage taken Recouped as Life", False), ("10% increased Mana Cost Efficiency", False)):
        assert T.is_drawback(text) is bad, text


@pytest.mark.parametrize("quality,state,armour,dps", [("", "", 407, 120.0), ("Quality: +9%\n", "", 373, 110.1),
                                                      ("Quality: +20%\n", "", 339, 100.0), ("", "\n--------\nCorrupted", 339, 100.0)])
def test_defence_and_dps_are_compared_at_20_quality(quality, state, armour, dps):
    """The numbers were checked against the site: armour 339 without quality -> 407 in the search, unchanged for
    corrupted items."""
    head = "Item Class: X\nRarity: Rare\nA\nB\n--------\n" + quality
    it = parse_item(head + "Armour: 339" + state)
    assert [p.value for p in T.prop_filters(it) if p.id != "quality"] == [armour]
    it = parse_item(head + "Physical Damage: 50-150\nAttacks per Second: 1.00" + state)
    assert T.prop_filters(it)[0].value == dps


def test_weapon_search_includes_what_dps_does_not_show():
    it = parse_item("Item Class: Bows\nRarity: Rare\nA\nB\n--------\nPhysical Damage: 50-150\nAttacks per Second: 1.00\n--------\n"
                    "Item Level: 80\n--------\n50% increased Physical Damage\n+5 to Level of all Projectile Skills\n+10 to Dexterity")
    q = T.QueryState.default_for(it)
    assert q.props == {"dps"} and [it.mods[i].text for i in q.mods] == ["+5 to Level of all Projectile Skills"]


@pytest.mark.parametrize("head,rarity,want", [
    ("Quality: +21%\nEnergy Shield: 132", "Normal", {"quality": 21}), ("Quality: +20%\nEnergy Shield: 131", "Normal", {}),
    ("Energy Shield: 109\nSockets: S S", "Normal", {"rune_sockets": 2}), ("Energy Shield: 109\nSockets: S", "Normal", {}),
    ("Quality: +21%\nEnergy Shield: 132", "Rare", {})])
def test_exceptional_base_is_searched_as_exceptional(head, rarity, want):
    """An Exceptional Ancestral Tiara with 21% quality was valued like any white tiara."""
    name = "Exceptional Ancestral Tiara" if rarity == "Normal" else "Doom Crown\nAncestral Tiara"
    it = parse_item(f"Item Class: Helmets\nRarity: {rarity}\n{name}\n--------\n{head}\n--------\nItem Level: 81\n")
    q = T.QueryState.default_for(it)
    f = T.build_query(it, q, None)["query"]
    got = {**f["filters"].get("type_filters", {}).get("filters", {}), **f["filters"].get("equipment_filters", {}).get("filters", {})}
    assert f["type"] == "Ancestral Tiara" and got.pop("rarity", None) == ({"option": "normal"} if rarity == "Normal" else None)
    # for an exceptional base, level 81 instead of 79 doubles the price
    assert got.pop("ilvl", None) == ({"min": 81} if want else None)
    assert got == {k: {"min": v} for k, v in want.items()}
    # the row is always there and can be ticked
    assert ("quality" in {p.id for p in T.prop_filters(it)}) == ("Quality" in head)


@pytest.mark.parametrize("rarity, head, option", [("Normal", "Heavy Belt", "normal"), ("Magic", "Heavy Belt of the Bear", "magic"),
                                                  ("Rare", "Doom Clasp\nHeavy Belt", None), ("Quest", "Heavy Belt", None)])
def test_white_base_is_compared_with_white_bases(rarity, head, option):
    """A white base for an Orb of Chance was valued together with magic and rare items on the same base."""
    it = parse_item(f"Item Class: Belts\nRarity: {rarity}\n{head}\n--------\nItem Level: 80")
    types = T.build_query(it, T.QueryState.default_for(it), None)["query"]["filters"].get("type_filters", {"filters": {}})
    assert types["filters"].get("rarity") == ({"option": option} if option else None)
