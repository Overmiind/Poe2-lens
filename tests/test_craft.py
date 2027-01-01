"""Craft calculator: poe2db data, update on a league change, solver, recognition, trade, ways, window."""
from __future__ import annotations

import json
import os
import time

import httpx
import numpy as np
import pytest

from pricing import craft_data as cd
from pricing.craft_item import recognize, start_state, why_not
from pricing import craft_market as cm
from pricing import craft_routes as cr
from pricing.craft_goals import GOALS, goals_for, targets
from pricing.craft_solver import (CATALYSTS, HIT, JUNK_P, JUNK_S, LOW, MAGIC, MARK_S, MISSING, NEW_BASE, NORMAL, RARE, SCRAP,
                                  Buy, Solver, State, Unreachable, Want, allowed)
from pricing.item_text import parse_item
from pricing.trade_api import Listing, RateLimited, StatIndex
from tests.craft_sim import average

SPAN = '<span class="mod-value">({}<span class="ndash">—</span>{})</span>'


def _mod(side, fam, level, weight, text, **kw):
    return {"Name": "x", "Level": str(level), "ModGenerationTypeID": str(side), "ModFamilyList": [fam],
            "DropChance": weight, "str": text, **kw}


def _page(scale: int = 1, n_fill: int = 24, weights: bool = True, perfect: list | None = None) -> str:
    """A page in the poe2db format: nested spans, a hybrid modifier through a div, weights as strings."""
    r = lambda a, b: SPAN.format(a, b)  # noqa: E731
    w = lambda v: str(v * scale) if weights else 1  # noqa: E731
    normal = []
    for i, (a, b) in enumerate([(10, 19), (20, 29), (30, 39), (40, 49)]):
        normal.append(_mod(1, "Life", 1 + i * 20, w(1000), f"+{r(a, b)} to maximum Life"))
        normal.append(_mod(2, "Fire", 1 + i * 20, w(1000), f"+{r(a, b)}% to Fire Resistance"))
    normal.append(_mod(1, "RarityP", 10, w(500), f"{r(8, 11)}% increased Rarity of Items found"))
    normal.append(_mod(2, "RarityS", 10, w(500), f"{r(6, 10)}% increased Rarity of Items found"))
    normal.append(_mod(2, "Hybrid", 8, w(500), f"<div>{r(8, 12)}% increased Mana Regeneration Rate</div>"
                                                "<div>5% increased Light Radius</div>"))
    normal.append(_mod(2, "Cast", 1, 1, f"{r(9, 12)}% increased Cast Speed"))
    for i in range(n_fill):
        for side in (1, 2):
            normal.append(_mod(side, f"F{side}{i}", 60, w(1000), f"+{r(1, 5)} to Filler {'ABCDEFGHIJKLMNOPQRSTUVWXYZ'[i]}{side}"))
    ess = [_mod(1, "Life", 41, 0, f"+{r(30, 39)} to maximum Life", Removes=False, Name="<a>Essence of the Body</a>"),
           *[_mod(2, a, 11, 0, f"+{r(9, 12)} to Strength, Dexterity or Intelligence", Removes=False,
                  Name="<a>Essence of the Infinite</a>") for a in ("Strength", "Dexterity", "Intelligence")]]
    perfect = perfect or [_mod(1, "ManaPct", 72, 0, f"{r(4, 6)}% increased maximum Mana", Removes=True,
                    Name="<a>Perfect Essence of the Mind</a>")]
    data = {"normal": normal, "essence": ess, "perfect_essence": perfect,
            "desecrated": [_mod(1, "Rem", 65, 1, f"Remnants have {r(8, 15)}% increased effect")]}
    return f"<html>new ModsView({json.dumps(data)}); $(function(){{}})</html>"


@pytest.fixture(scope="module")
def cls():
    return cd.build("Rings", cd.extract(_page()))


def _line(cls, text, side=None):
    return next(l for l in cls.lines if text in l.template and side in (None, l.side))


PRICES = {"Orb of Transmutation": 0.1, "Orb of Augmentation": 0.1, "Regal Orb": 0.5, "Exalted Orb": 1.0,
          "Chaos Orb": 10.0, "Orb of Annulment": 50.0, "Perfect Exalted Orb": 300.0}


def _solver(cls, wants, prices=PRICES, **kw):
    return Solver(cls, wants, 82, prices.get, **{"base_cost": 1.0, **kw})


def _start(n, rarity=NORMAL, status=None, junk=(0, 0)):
    return State(rarity, status or (MISSING,) * n, junk)


# ---------------------------------------------------------------- data
def test_page_is_parsed(cls):
    life = _line(cls, "maximum Life")
    assert life.template == "+# to maximum Life" and [t.level for t in life.tiers] == [1, 21, 41, 61]
    assert life.tiers[0].weight == 1000 and life.tiers[0].ranges == [(10, 19)]
    assert _line(cls, "Cast Speed").estimated and not life.estimated
    assert _line(cls, "Light Radius").tiers[0].text == "(8—12)% increased Mana Regeneration Rate\n5% increased Light Radius"
    assert _line(cls, "maximum Mana").guaranteed_only
    # attribute essence: three outcomes, each with its own modifier
    inf = next(g for g in cls.guarantees if "Infinite" in g.name)
    assert sorted(o[2] for o in inf.outcomes) == ["+# to Dexterity", "+# to Intelligence", "+# to Strength"]


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    """No pauses between pages and only a few classes: parsing 51 pages would take seconds."""
    monkeypatch.setattr(cd.CraftData, "PAUSE_S", 0)
    keep = ("Rings", "Amulets", "Belts", "Bows", "Claws", "Tower Shields", "Quarterstaves", "Gloves: Evasion",
            "Body Armours: Armour + Energy Shield")
    for name in set(cd.CLASSES) - set(keep):
        monkeypatch.delitem(cd.CLASSES, name)


@pytest.mark.parametrize("page", ["<html>maintenance</html>", _page(n_fill=1)])
def test_broken_page_is_rejected(page):
    with pytest.raises(ValueError):
        cd.extract(page)


def test_new_league_updates_weights(tmp_path):
    scale, calls = [1], []

    def fetch(page):
        calls.append(page)
        return _page(scale[0])
    d = cd.CraftData(tmp_path, fetch)
    t0 = 1_000_000_000.0
    d.priority = "Bows"
    assert len(d.pending("League A", t0)) == len(cd.CLASSES) and d.refresh("League A", t0)
    assert calls[0] == "Bows"                                     # the class open in the window comes first
    assert not d.pending("League A", t0 + 3600)                   # fresh
    scale[0] = 2
    assert d.pending("League B", t0 + 3600)                       # a new league: at once
    assert d.refresh("League B", t0 + 3600)
    assert _line(d.classes["Rings"], "maximum Life").tiers[0].weight == 2000
    assert d.meta["league"] == "League B"
    assert d.pending("League B", t0 + 3600 + 1.1 * cd.DAY)        # the first two weeks: once a day
    again = cd.CraftData(tmp_path, fetch)                         # restart: everything comes from the cache
    n = len(calls)
    assert _line(again.classes["Rings"], "maximum Life").tiers[0].weight == 2000 and len(calls) == n
    late = t0 + 30 * cd.DAY
    again.meta["seen"] = {n: ["League B", late] for n in cd.CLASSES}
    assert not again.pending("League B", late + 6 * cd.DAY) and again.pending("League B", late + 8 * cd.DAY)


@pytest.mark.parametrize("bad", ["<html></html>", _page(n_fill=9), _page(weights=False), httpx.ConnectError("offline")])
def test_failed_update_keeps_old_data_and_retries(tmp_path, bad):
    d = cd.CraftData(tmp_path, lambda p: _page())
    d.refresh("A")

    def fetch(page):
        if isinstance(bad, Exception):
            raise bad
        return bad
    d._fetch = fetch
    assert not d.refresh("B") and len(d.errors) == len(cd.CLASSES)
    assert set(d.classes) == set(cd.CLASSES) and _line(d.classes["Rings"], "maximum Life")
    assert len(d.pending("B")) == len(cd.CLASSES)                 # not downloaded: we will try again


def test_one_failed_page_does_not_block_others(tmp_path):
    calls = []

    def fetch(page):
        calls.append(page)
        if page == "Claws" and len(calls) <= len(cd.CLASSES):
            raise httpx.ConnectError("timeout")
        return _page()
    d = cd.CraftData(tmp_path, fetch)
    assert not d.refresh("A") and d.pending("A") == ["Claws"] and "Bows" in d.classes
    assert d.refresh("A") and calls[len(cd.CLASSES):] == ["Claws"] and not d.errors


def test_unknown_weights_come_from_other_classes():
    raw = {"Rings": cd.extract(_page(3)), "Tower Shields": cd.extract(_page(weights=False))}
    shield = cd.build("Tower Shields", raw["Tower Shields"], cd.references(raw))
    assert _line(shield, "maximum Life").tiers[0].weight == 3000 and _line(shield, "maximum Life").estimated
    assert shield.guessed == 1 and cd.build("Rings", raw["Rings"], cd.references(raw)).guessed < 0.1


def test_item_class_is_found():
    armour, es = ("Armour", "10"), ("Energy Shield", "10")
    assert cd.class_of("Body Armours", [armour, es]) == "Body Armours: Armour + Energy Shield"
    assert cd.class_of("Gloves", [("Quality", "+20%"), ("Evasion Rating", "5")]) == "Gloves: Evasion"
    assert cd.class_of("Shields", [("Block chance", "25%"), armour]) == "Tower Shields"
    assert cd.class_of("Quarterstaves", []) == "Quarterstaves" and cd.class_of("Waystones", []) is None

def test_background_thread_reacts_to_league(tmp_path):
    d = cd.CraftData(tmp_path, lambda p: _page())
    d.start()
    try:
        for league in ("A", "B"):
            d.on_league(league)
            end = time.time() + 10
            while d.pending(league) and time.time() < end:
                time.sleep(0.02)
            assert not d.pending(league)
    finally:
        d.stop()


# ---------------------------------------------------------------- solver
def test_min_level_keeps_best_tier(cls):
    tiers = _line(cls, "maximum Life").tiers
    assert [t.level for t in allowed(tiers, 35, 82)] == [41, 61]
    assert [t.level for t in allowed(tiers, 70, 82)] == [61]      # the top tier is never cut off
    assert [t.level for t in allowed(tiers, 70, 50)] == [41]      # but it cannot be above the item level


def test_cost_matches_hand_calculation(cls):
    """Only transmutation and a new base: the average price = attempts × (orb + base), except for the first base."""
    life = _line(cls, "maximum Life")
    s = _solver(cls, [Want(life, 61)], {"Orb of Transmutation": 0.1})
    total = sum(t.weight for l in cls.lines if not l.guaranteed_only for t in l.tiers)
    p = 1000 / total
    plan = s.solve(_start(1))
    assert plan.cost == pytest.approx(0.1 / p + 1.0 * (1 / p - 1), rel=1e-6)
    assert plan.action == "Orb of Transmutation" and plan.chance == pytest.approx(p)
    assert dict((n, c) for n, c, _ in plan.usage)[NEW_BASE] == pytest.approx(1 / p - 1, rel=1e-6)


def test_essence_is_used_and_probabilities_sum_to_one(cls):
    want = [Want(_line(cls, "maximum Life"), 41)]
    s = _solver(cls, want, {**PRICES, "Essence of the Body": 2.0})
    plan = s.solve(_start(1, MAGIC, junk=(0, 1)))
    assert plan.action == "Essence of the Body" and plan.chance == 1 and plan.cost == pytest.approx(2.0)
    for op in s._ops.values():
        total = np.bincount(op.i, op.p, op.n)
        assert np.allclose(total[op.valid], 1) and not total[~op.valid].any()


def test_effort_reduces_number_of_actions(cls):
    want = [Want(_line(cls, "maximum Life"), 61), Want(_line(cls, "Fire Resistance"), 61)]
    cheap, lazy = (_solver(cls, want, effort=e).solve(_start(2)) for e in (0.0, 20.0))
    assert lazy.steps < cheap.steps and lazy.cost > cheap.cost


def test_fractured_mod_is_never_removed(cls):
    want = [Want(_line(cls, "maximum Life"), 61), Want(_line(cls, "Fire Resistance"), 61)]
    start = State(RARE, (HIT, MISSING), (1, 1), fractured=1)
    s = _solver(cls, want, start=start, can_restart=False)
    assert all(st.status[0] == HIT for st in s.states) and s.solve(start).cost > 0
    # both a wanted modifier and a junk prefix are fractured
    many = State(RARE, (HIT, MISSING), (1, 1), fractured=(1, JUNK_P))
    s = _solver(cls, want, start=many, can_restart=False)
    assert s.solve(many).cost > 0 and all(st.status[0] == HIT and st.junk[0] >= 1 for st in s.states)


def test_keep_item_plan_has_no_new_base(cls):
    start = _start(1, RARE, junk=(3, 3))
    s = _solver(cls, [Want(_line(cls, "maximum Life"), 61)], start=start)
    assert s.solve(start).action == NEW_BASE
    keep = s.solve(start, restart=False)
    assert NEW_BASE not in [n for n, *_ in keep.usage] and keep.cost > s.solve(start).cost


def test_strong_orbs_do_not_work_on_low_items(cls):
    names = lambda ilvl: {i for a in Solver(cls, [Want(_line(cls, "maximum Life"), 21)], ilvl, lambda _n: 1.0).actions  # noqa: E731
                          for i, _ in a.items}
    assert {"Greater Exalted Orb", "Ancient Collarbone"} <= names(45) and not {"Perfect Exalted Orb", "Perfect Orb of Augmentation"} & names(45)
    assert "Gnawed Collarbone" in names(45) and "Gnawed Collarbone" not in names(82)


def test_impossible_targets(cls):
    life = _line(cls, "maximum Life")
    with pytest.raises(ValueError):
        Solver(cls, [Want(life, 61)], 50, PRICES.get)             # the tier is above the item level
    with pytest.raises(ValueError):
        _solver(cls, [Want(life, 61), Want(life, 41)])
    with pytest.raises(Unreachable):
        _solver(cls, [Want(life, 61)], {}, can_restart=False).solve(_start(1))
    done = _solver(cls, [Want(life, 61)], start=_start(1, RARE, (HIT,))).solve(_start(1, RARE, (HIT,)))
    assert done.cost == 0 and not done.action


# ---------------------------------------------------------------- item
ITEM = """Item Class: Rings
Rarity: Rare
Grim Coil
Sapphire Ring
--------
Item Level: 80
--------
+25% to Cold Resistance (implicit)
--------
+45 to maximum Life (fractured)
+12% to Fire Resistance
10% increased Mana Regeneration Rate
5% increased Light Radius
9% increased Rarity of Items found
"""


def test_item_is_recognized(cls):
    item = parse_item(ITEM)
    assert not why_not(item)
    found = recognize(item, cls)
    assert sorted((m.side, m.level, m.fractured) for m in found.mods) == \
        [(1, 10, False), (1, 61, True), (2, 1, False), (2, 8, False)]
    assert any("prefix or a suffix" in n for n in found.notes)
    wants = [Want(_line(cls, "maximum Life"), 41), Want(_line(cls, "Fire Resistance"), 41)]
    st = start_state(RARE, found.mods, wants)
    assert st.state == State(RARE, (HIT, LOW), (1, 1), fractured=1)
    more = recognize(parse_item(ITEM.replace("+12% to Fire Resistance", "+12% to Fire Resistance (fractured)")
                                .replace("9% increased Rarity of Items found", "9% increased Rarity of Items found (desecrated)")), cls)
    st = start_state(RARE, more.mods, wants)                      # two modifiers are fractured at once
    assert st.state.fractured == (1, 2) and st.state.desecrated == JUNK_P


def test_plain_and_hybrid_modifiers_added_together():
    """"70% increased Armour" = 42% of the life hybrid + 28% of the regular one; life is also added to the regular
    one."""
    t, l = cd.Tier, cd.Line
    pure = l(1, frozenset({"Pct"}), "#% increased Armour", [t(1, 100, "(15—26)% increased Armour"), t(60, 100, "(80—91)% increased Armour")])
    hybrid = l(1, frozenset({"Hyb"}), "#% increased Armour +# to maximum Life",
               [t(78, 100, "(39—42)% increased Armour\n+(42—49) to maximum Life")])
    life = l(1, frozenset({"Life"}), "+# to maximum Life", [t(50, 100, "+(100—119) to maximum Life")])
    armour = cd.CraftClass("Body Armours: Armour", [pure, hybrid, life], [])
    text = "Item Class: Body Armours\nRarity: Rare\nA\nB\n--------\nItem Level: 80\n--------\n{}% increased Armour\n+{} to maximum Life"
    keys = lambda a, b: sorted(m.template for m in recognize(parse_item(text.format(a, b)), armour).mods)  # noqa: E731
    assert keys(65, 155) == sorted([pure.template, hybrid.template, life.template])
    assert keys(41, 45) == [hybrid.template]
    assert keys(85, 110) == sorted([pure.template, life.template])


def test_item_that_cannot_be_crafted():
    assert "Corrupted" in why_not(parse_item(ITEM + "--------\nCorrupted\n"))
    assert "Unique" in why_not(parse_item(ITEM.replace("Rarity: Rare", "Rarity: Unique")))


def test_unknown_mod_takes_a_slot(cls):
    found = recognize(parse_item(ITEM + "+7 to Something New\n"), cls)
    assert len(found.mods) == 5 and any("Unknown" in n for n in found.notes)


# ---------------------------------------------------------------- rules 0.5 – 1.0
def test_only_one_crafted_modifier():
    """Two essences on one item are impossible, so the second modifier has to be rolled at random."""
    ess = [_mod(1, "ManaPct", 72, 0, "5% increased maximum Mana", Removes=True, Name="Perfect Essence of the Mind"),
           _mod(2, "Haste", 72, 0, "9% increased Attack Speed", Removes=True, Name="Swift Alloy")]
    c = cd.build("Rings", cd.extract(_page(perfect=ess)))
    mana, speed, life = _line(c, "maximum Mana"), _line(c, "Attack Speed"), _line(c, "maximum Life")
    prices = {**PRICES, "Orb of Alchemy": 1.0, "Perfect Essence of the Mind": 1.0, "Swift Alloy": 1.0, "Essence of the Body": 1.0}
    with pytest.raises(ValueError, match="only one crafted"):
        _solver(c, [Want(mana, 72), Want(speed, 72)], prices)
    s = _solver(c, [Want(mana, 72), Want(life, 41)], prices)
    s.solve(_start(2))
    both = [a.items for a in s.used if any("Essence" in n for n, _ in a.items)]
    assert len(both) >= 2                                         # both essences exist, but not on one item
    for i in range(len(s.codes)):
        if s.state(i).crafted and s.policy[i] >= 0:
            assert not any("Essence" in n for n, _ in s.used[s.policy[i]].items)


def test_desecrated_modifier_blocks_another_bone(cls):
    life = Want(_line(cls, "maximum Life"), 41)
    s = _solver(cls, [life], {**PRICES, "Preserved Collarbone": 1.0, "Omen of Light": 5.0}, start=_start(1, RARE))
    s.solve(_start(1, RARE))
    for i in range(len(s.codes)):
        if s.state(i).desecrated and s.policy[i] >= 0:
            assert not any("Collarbone" in n for n, _ in s.used[s.policy[i]].items)
    row = s._rows(next(a for a in s.actions if a.items[0][0] == "Orb of Annulment" and len(a.items) == 2),
                  np.array([s.find(State(RARE, (MISSING,), (1, 0), desecrated=JUNK_P))]))
    assert [s.state(j) for j in row[1]] == [State(RARE, (MISSING,), (0, 0))]


def test_fracturing_needs_four_modifiers_without_desecrated(cls):
    want = [Want(_line(cls, "maximum Life"), 61), Want(_line(cls, "Fire Resistance"), 61)]
    s = _solver(cls, want, {**PRICES, "Fracturing Orb": 1.0, "Preserved Collarbone": 1.0})
    orb = s._ops["fracture",]
    ok = {s.state(i) for i in np.flatnonzero(orb.valid & ~s.goal)}
    assert ok and all(sum(map(bool, x.status)) + sum(x.junk) - bool(x.desecrated) >= 4 and not x.fractured for x in ok)
    i = s.find(State(RARE, (HIT, MISSING), (1, 2)))
    row = {s.state(j).fractured: p for j, p in zip(orb.j[orb.ptr[i]:orb.ptr[i + 1]], orb.p[orb.ptr[i]:orb.ptr[i + 1]])}
    assert row == {(1,): 0.25, (JUNK_P,): 0.25, (JUNK_S,): 0.5}


def test_mark_is_replaced_by_desecration():
    """Essence of the Abyss with a side omen + a bone: a cheap replacement of a junk modifier."""
    mark = [_mod(sd, "EssenceAbyss", 1, 0, "Bears the Mark of the Abyssal Lord", Removes=True, Name="Essence of the Abyss") for sd in (1, 2)]
    c = cd.build("Rings", cd.extract(_page(perfect=mark)))
    s = _solver(c, [Want(_line(c, "Fire Resistance"), 61)],
                {**PRICES, "Essence of the Abyss": 1.0, "Preserved Collarbone": 1.0, "Omen of Dextral Crystallisation": 1.0})
    marked = State(RARE, (MISSING,), (1, 2), crafted=MARK_S)
    after = {s.state(j) for j in s._rows(next(a for a in s.actions if a.title == "Preserved Collarbone"), np.array([s.find(marked)]))[1]}
    assert after == {State(RARE, (HIT,), (1, 1), desecrated=1), State(RARE, (MISSING,), (1, 2), desecrated=JUNK_S)}


def test_forgemark_replaces_the_chosen_modifier(cls):
    want = [Want(_line(cls, "maximum Life"), 61), Want(_line(cls, "Fire Resistance"), 61)]
    s = _solver(cls, want, {**PRICES, "Auric Gold": 5.0, "Vermilion Gold": 1.0})
    marks = [a for a in s.actions if a.items[0][0] in ("Auric Gold", "Vermilion Gold")]
    assert {a.items[0][0] for a in marks} == {"Auric Gold"}       # Vermilion Gold is only for items up to level 64
    low = next(a for a in marks if a.targets == (2,))
    after = [s.state(j) for j in s._rows(low, np.array([s.find(State(RARE, (HIT, LOW), (1, 1)))]))[1]]
    assert State(RARE, (HIT, HIT), (1, 1), fractured=2) in after and any(x.rarity == SCRAP for x in after)
    assert all(x.rarity == SCRAP or x.status[0] == HIT for x in after)


def test_catalyst_makes_its_tag_likelier():
    c = cd.build("Rings", cd.extract(_page()))
    for l in c.lines:
        l.tags = frozenset({"life"}) if "maximum Life" in l.template else frozenset()
    prices = {**PRICES, "Omen of Sinistral Exaltation": 1.0, "Omen of Catalysing Exaltation": 1.0, "Flesh Catalyst": 0.1}
    s = _solver(c, [Want(_line(c, "maximum Life"), 61)], prices)
    plain, boosted = s.pool(35), s.pool(35, "life")
    assert boosted["hit"][0] == 5 * plain["hit"][0] and boosted["junk"] == plain["junk"]
    act = next(a for a in s.actions if any(n in CATALYSTS for n, _ in a.items))
    assert act.cost == pytest.approx(1 + 1 + 1 + 20 * 0.1) and "20 × Flesh Catalyst" in act.title


SIM = {**PRICES, "Orb of Alchemy": 0.4, "Omen of Dextral Exaltation": 2.0, "Omen of Sinistral Exaltation": 2.0,
       "Omen of Greater Exaltation": 1.0, "Greater Exalted Orb": 3.0, "Greater Regal Orb": 1.0, "Greater Chaos Orb": 6.0}
EXTRA = {"bones": {"Preserved Collarbone": 1.0, "Ancient Collarbone": 6.0, "Omen of Light": 8.0, "Omen of Abyssal Echoes": 1.0,
                   "Omen of Dextral Necromancy": 0.5},
         "fracture": {"Fracturing Orb": 0.5}, "forge": {"Auric Gold": 2.0},
         "essence": {"Essence of the Body": 1.0, "Perfect Essence of the Mind": 1.0},
         "catalyst": {"Omen of Catalysing Exaltation": 0.5, "Flesh Catalyst": 0.01}}


@pytest.mark.parametrize("extra,item", [("", "Exalted Orb"), ("bones", "Collarbone"), ("fracture", "Fracturing Orb"),
                                        ("forge", "Auric Gold"), ("essence", "Essence"), ("catalyst", "Flesh Catalyst")])
def test_solver_agrees_with_an_independent_simulation(extra, item, monkeypatch):
    """Crafts hundreds of items by the solver's strategy; the rules are written separately (tests/craft_sim.py)."""
    monkeypatch.setattr(cd, "MIN_MODS", 0)
    c = cd.build("Rings", cd.extract(_page(n_fill=6)))
    for l in c.lines:
        l.tags = frozenset({"life"}) if "maximum Life" in l.template else frozenset()
    want = [Want(_line(c, "maximum Life"), 61), Want(_line(c, "Fire Resistance"), 61)]
    if extra == "essence":
        want[0] = Want(_line(c, "maximum Mana"), 72)
    s = _solver(c, want, {**SIM, **EXTRA.get(extra, {})}, base_cost=3.0)
    plan = s.solve(_start(2))
    mean, error, used = average(s, 700)
    assert any(item in n for n in used), used
    assert abs(mean - plan.cost) < 4 * error + 0.02 * plan.cost, (mean, error, plan.cost)


def test_large_systems_are_solved_as_precisely_as_small_ones():
    from pricing import craft_solver as cs
    rng, n = np.random.default_rng(0), 2600
    i = np.repeat(np.arange(n), 3)
    j = np.concatenate([np.column_stack((np.zeros(n, int), np.minimum(np.arange(n) + 1, n - 1), rng.integers(0, n, n)))]).ravel()
    p = np.tile([0.55, 0.3, 0.149], n)
    rhs = rng.random(n)
    x = cs.linear_solve(n, i, j, p, rhs)
    assert np.abs(x - np.bincount(i, p * x[j], n) - rhs).max() < 1e-6
    assert np.allclose(cs.evaluate(n, i, j, p, rhs, 0), x)


# ---------------------------------------------------------------- market
STATS = StatIndex({"result": [{"entries": [
    {"id": f"{t}.{i}", "text": x, "type": t} for t in ("explicit", "fractured", "crafted", "desecrated")
    for i, x in (("life", "# to maximum Life"), ("fire", "#% to Fire Resistance"), ("regen", "#% increased Mana Regeneration Rate"))]}]})


def _trade_item(*mods, **kw):
    """A listing as trade returns it (2026-12-23): sides and tiers are in mods[].tier, a hybrid is two lines with one
    name."""
    lines = [{"description": text, "domain": flag or "explicit", "mods": [{"name": name, "tier": tier, "level": level}],
              **({"flags": {flag: True}} if flag else {})} for text, name, tier, level, flag in mods]
    return {"name": "Grim Coil", "typeLine": "Sapphire Ring", "baseType": "Sapphire Ring", "rarity": "Rare", "ilvl": 80,
            "explicitMods": lines, **kw}


def _listing(ex):
    return Listing(ex, "exalted", ex, "x", None, True)


LOT = _trade_item(("+45 to maximum Life", "Virile", "P1", 61, "fractured"), ("+12% to [Resistances|Fire Resistance]", "of A", "S4", None, ""),
                  ("10% increased [Mana] Regeneration Rate", "of B", "S1", 8, "crafted"), ("5% increased Light Radius", "of B", "S1", 8, "crafted"),
                  ("+3 to [Filler] A1", "F", "P1", 60, "desecrated"))


def test_listing_gives_the_exact_state(cls):
    wants = [Want(_line(cls, "maximum Life"), 41), Want(_line(cls, "Fire Resistance"), 41)]
    o = cm.read_offer(LOT, _listing(5.0), cls, wants, "url")
    assert o.state == State(RARE, (HIT, LOW), (1, 1), crafted=JUNK_S, desecrated=JUNK_P, fractured=1)
    assert (o.price, o.base, o.name) == (5.0, "Sapphire Ring", "Grim Coil Sapphire Ring")
    for flag in ({"corrupted": True}, {"veiledMods": ["x"]}):     # what is behind an unrevealed modifier is unknown
        assert cm.read_offer({**LOT, **flag}, _listing(5.0), cls, wants).state is None


def test_half_made_search_asks_for_free_slots(cls):
    wants = [Want(_line(cls, "maximum Life"), 41), Want(_line(cls, "Fire Resistance"), 61)]
    q = cm.half_search("Rings", wants, (0,), STATS, cm.BaseChoice(), "securable").body["query"]
    assert q["stats"] == [{"type": "and", "filters": [{"id": "explicit.life", "value": {"min": 30}}]},
                          {"type": "and", "filters": [{"id": cm.EMPTY[2], "value": {"min": 1}}]}]
    types = q["filters"]["type_filters"]["filters"]
    # the level fits the missing modifier
    assert types["ilvl"] == {"min": 61} and types["rarity"] == {"option": "rare"}
    q = cm.half_search("Rings", wants, (0,), STATS, cm.BaseChoice(), "securable", fractured=True).body["query"]
    assert q["stats"][0]["filters"][0]["id"] == "fractured.life"
    assert q["filters"]["misc_filters"]["filters"]["fractured_item"] == {"option": "true"}


BASES = "".join(f'<div class="flex-grow-1 ms-2"><a class="whiteitem BodyArmour" href="x">{n}</a><div><div class="property">'
                f'<span class="K">Energy Shield</span>: <span>{es}</span></div><div class="requirements">Requires: <span>Level {lv}</span>'
                f'</div></div></div></div></div><div class="col">'
                for n, es, lv in (("Vile Robe", 171, 65), ("Sacramental Robe", 153, 80), ("Tattered Robe", 20, 1), ("Unique Robe", 900, 43),
                                  ("Runemastered Vile Robe", 200, 65)))


def test_bases_are_read_and_the_strong_ones_are_chosen():
    c = cd.build("Body Armours: Armour + Energy Shield", cd.extract(_page() + BASES))
    assert [(b.name, b.level) for b in c.bases][:2] == [("Vile Robe", 65), ("Sacramental Robe", 80)] and len(c.bases) == 4
    # not the unique's base
    assert [b.name for b in cm.best_bases(c)] == ["Vile Robe", "Sacramental Robe", "Tattered Robe"]
    strong = cm.base_choice(c, [], cm.STRONG)
    assert strong.floors == (("es", 174),) and strong.fits("Sacramental Robe") and not strong.fits("Tattered Robe")
    q = cm.base_search(c.name, (82, 100), strong, "securable").body["query"]
    assert q["filters"]["equipment_filters"]["filters"] == {"es": {"min": 174}, "rune_sockets": {"min": 3}}
    assert "equipment_filters" not in cm.base_search("Rings", (82, 100), cm.BaseChoice(), "securable").body["query"]["filters"]
    assert cm.base_search(c.name, (82, 100), cm.base_choice(c, [], "Vile Robe"), "securable").body["query"]["type"] == "Vile Robe"


def test_typical_price_ignores_bait():
    offers = [cm.Offer("", p, _listing(p), 80) for p in (1, 40, 50, 55, 60)]
    assert cm.typical_price(offers) == 52.5 and cr.ready(offers, 5, "u").cost == 40 and cm.typical_price([]) is None


# ---------------------------------------------------------------- ways
def _job(cls, wants, **kw):
    return cr.Job(cls, wants, 82, {**SIM, **EXTRA["bones"]}.get, **{"base_cost": 3.0, "effort": 0.0, **kw})


def _offer(state, price, ilvl=82):
    return cm.Offer("Ring", price, _listing(price), ilvl, "", state)


def test_half_made_item_is_cheaper_than_a_white_base(cls):
    wants = [Want(_line(cls, "maximum Life"), 61), Want(_line(cls, "Fire Resistance"), 61)]
    job = _job(cls, wants)
    (base,), solver = cr.from_base(job)
    assert set(cr.subsets(solver)) == {(0,), (1,)} and cr.rarest(solver) in (0, 1)
    half, ready = State(RARE, (HIT, MISSING), (1, 1)), State(RARE, (HIT, HIT), (1, 1))
    offers = [_offer(half, 2.0 + i / 10) for i in range(4)] + [_offer(ready, 1.0), _offer(half, 0.5, ilvl=20), _offer(None, 0.1)]
    found = [(cm.Search("half", {}, (0,)), offers)]
    route = cr.from_offers(job, found)[0]
    assert route.kind == "half" and route.cost < base.cost / 2
    # the finished one, the too low one and the unclear one do not count
    assert route.offers[0].price == 2.0 and route.plan.start == half
    assert cr.advice([route, cr.Route("own", route.cost * 2)]) is route and cr.advice([route]) is None
    with pytest.raises(Unreachable):
        cr.from_offers(job, [(cm.Search("half", {}, (0,)), [_offer(None, 1.0)])])


def test_own_item_may_be_given_up_or_finished_at_any_cost(cls):
    wants = [Want(_line(cls, "maximum Life"), 61), Want(_line(cls, "Fire Resistance"), 61)]
    good = cr.Start(State(RARE, (HIT, MISSING), (0, 1)))
    routes, _ = cr.from_base(_job(cls, wants), good)
    base, own = routes
    keep = cr.keep_item(_job(cls, wants), good)
    assert (base.kind, own.kind, keep.kind) == ("base", "own", "keep") and own.cost < base.cost and own.cost <= keep.cost + 1e-6
    junk = cr.Start(State(RARE, (MISSING, MISSING), (3, 3)))
    # it is better to start over right away
    assert [r.kind for r in cr.from_base(_job(cls, wants), junk)[0]] == ["base"]


def test_expensive_actions_are_dropped_without_changing_the_answer(cls):
    wants = [Want(_line(cls, "maximum Life"), 61)]
    job = _job(cls, wants)
    routes, solver = cr.from_base(job)
    assert solver.max_cost is not None and len(solver.actions) < len(job.solver(cr.ALL).actions)
    assert routes[0].plan.cost == pytest.approx(job.solver(cr.ALL).solve(job.white).cost)


def test_lower_item_level_can_be_better():
    """Level 80 junk modifiers do not roll on a level 79 base, so the wanted one comes up more often."""
    data = cd.extract(_page(n_fill=20))
    for m in data["mods"]:
        if "Filler" in m[4]:
            m[2], m[3] = 80, 3000.0
    c = cd.build("Rings", data)
    level = cr.best_level(_job(c, [Want(_line(c, "maximum Life"), 61)]))
    assert (level.low, level.high) == (61, 79) and level.saving > 0.5
    assert cr.same_pool(c, 79) == (61, 79) and cr.same_pool(c, 82) == (80, 100)
    low = cm.base_search("Rings", cr.same_pool(c, 70), cm.BaseChoice(), "securable").body["query"]
    # a higher base already has a different pool
    assert low["filters"]["type_filters"]["filters"]["ilvl"] == {"min": 61, "max": 79}
    plain = cr.best_level(_job(cd.build("Rings", cd.extract(_page())), [Want(_line(c, "maximum Life"), 61)]))
    assert plain.high == 100 and not plain.saving


def test_a_cheaper_base_of_a_lower_level_is_used(cls):
    """The calculation used a 12 Ex glove base although the same one of a lower level cost 1 Ex."""
    import config
    assert not config.Settings().craft_extra_socket               # a base with an extra socket only on request
    job = _job(cls, [Want(_line(cls, "maximum Life"), 41)])
    job.base_cost = 12.0
    solver = cr.from_base(job)[1]
    offers = lambda price: [cm.Offer("Ring", price, None, lv) for lv in (45, 50, 47)]  # noqa: E731
    new, routes, own = cr.lower_level(job, solver, offers(1.0))
    assert (new.ilvl, new.base_cost) == (50, 1.0) and routes[0].kind == "base" and own.value(new.white) < solver.value(job.white)
    assert cr.lower_level(job, solver, offers(12.0)) is None and cr.lower_level(job, solver, []) is None


def test_buying_again_is_a_way_to_start_over(cls):
    want = [Want(_line(cls, "maximum Life"), 61), Want(_line(cls, "Fire Resistance"), 61)]
    s = _solver(cls, want, buys=[Buy("«Life»", 0.5, State(RARE, (HIT, MISSING), (2, 1)))])
    plan = s.solve(_start(2))
    assert plan.action == "«Life»" and any(n == "«Life»" and k > 1 for n, k, _ in plan.usage)
    assert "«Life»" not in [n for n, *_ in s.solve(_start(2), buy=False).usage]


def test_goals_tick_real_modifiers(cls):
    goal = next(g for g in GOALS if g.title == "Item rarity, life")
    assert goal in goals_for(cls)
    got = {k.split("|")[2]: lv for k, lv in targets(goal, cls)}
    assert got == {"#% increased Rarity of Items found": 10, "+# to maximum Life": 41}
    assert not any(g.title.startswith("Movement") for g in goals_for(cls))


# ---------------------------------------------------------------- window
def test_trade_query_for_ready_item(cls):
    wants = [Want(_line(cls, "maximum Life"), 41), Want(_line(cls, "Light Radius"), 8)]
    assert [m.text for m in cm.target_item("Rings", wants).mods] == ["+30 to maximum Life", "8% increased Mana Regeneration Rate",
                                                                    "5% increased Light Radius"]
    q = cm.ready_search("Rings", wants[:1], STATS, cm.BaseChoice(), "securable").body["query"]
    assert "type" not in q and q["stats"][0]["filters"] == [{"id": "explicit.life", "value": {"min": 30}}]
    assert q["filters"]["type_filters"]["filters"] == {"rarity": {"option": "nonunique"},
                                                        "category": {"option": "accessory.ring"}}


class FakeTrade:
    """White bases, two kinds of half-made items and finished rings; remembers what was searched for."""

    def __init__(self):
        self.asked, self.limit = [], 99

    async def stats(self):
        return STATS

    async def offers(self, league, body, to_ex, count=10, max_wait=60):
        if len(self.asked) >= self.limit:
            raise RateLimited("Limit reached", 42)
        q = body["query"]
        types, groups = q["filters"]["type_filters"]["filters"], q["stats"]
        life = ("+45 to maximum Life", "Virile", "P1", 61, "")
        fire = ("+45% to [Resistances|Fire Resistance]", "of Z", "S1", 61, "")
        if types["rarity"]["option"] == "normal":
            what, mods, kw = "white", (), {"rarity": "Normal"}
        elif "fractured_item" in q["filters"]["misc_filters"]["filters"]:
            self.asked.append("fractured")
            return 0, "u", []
        elif len(groups) == 2:
            have = groups[0]["filters"][0]["id"]
            what, mods, kw = "half " + have, (life if have.endswith("life") else fire,), {}
        else:
            what, mods, kw = "ready", (life, fire), {}
        self.asked.append(what)
        price = {"white": 2.0, "ready": 90.0}.get(what, 3.0)
        return 7, "https://trade/" + what.split()[0], [(_trade_item(*mods, **{"ilvl": 82, **kw}), _listing(price + i / 100)) for i in range(7)]


def test_controller_end_to_end(tmp_path, monkeypatch, cls):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import asyncio

    from PySide6.QtCore import QUrl
    from PySide6.QtWidgets import QApplication

    import config
    from modules.craft import CraftController
    from pricing.market_service import MarketService
    from pricing.providers import MockProvider
    from pricing.trade_api import AsyncRunner
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(config, "USER_SETTINGS_FILE", tmp_path / "user_settings.json")
    data = cd.CraftData(tmp_path, lambda p: _page())
    data.refresh("A")
    market = MarketService(MockProvider(), None, "Mock")
    asyncio.run(market.refresh_async())
    s = config.Settings()
    life, fire = _line(cls, "maximum Life"), _line(cls, "Fire Resistance")
    s.craft_targets = {"Rings": [[life.key, 61], [fire.key, 61]]}
    trade, runner = FakeTrade(), AsyncRunner("test-trade")
    c = CraftController(data, market, s, trade, runner)
    w = c.window

    def until(done):
        end = time.time() + 30
        while not done() and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        assert done(), (c._routes, w.result.toPlainText())
    try:
        # the window is closed: nothing is calculated or searched
        assert c._token and not c._busy and not trade.asked
        c.open_item(ITEM.replace("+45 to maximum Life (fractured)", "+45 to maximum Life"))
        until(lambda: not c._busy and {"base", "keep", "ready"} <= set(c._routes))
        text = w.result.toPlainText()
        assert "Next step:" in text and "Spent on average" in text and "7 on sale" in text and trade.asked == ["ready"]
        assert sorted(w.targets()) == sorted([[life.key, 61], [fire.key, 61]]) and w.ilvl.value() == 80
        c.find()
        until(lambda: "half" in c._routes and w.search_button.isEnabled())
        assert trade.asked[1:] == ["white", "half explicit.life", "half explicit.fire", "fractured"] or \
            trade.asked[1:] == ["white", "half explicit.fire", "half explicit.life", "fractured"]
        assert c._routes["half"].cost < c._routes["base"].cost and "Buy one of these" in w.result.toPlainText()
        assert w.base.value() == pytest.approx(2.03 / market.currency_ex("chaos"), abs=0.01)
        trade.asked.clear()
        # the trade limit in the middle of a search: calculate from what was found
        trade.limit = 2
        c.find()
        until(w.search_button.isEnabled)
        assert "Trade limit: 1 of 3" in w.result.toPlainText() and "Buy one of these" in w.result.toPlainText()
        w._link(QUrl("route:base"))
        assert "Buy one of these" not in w.result.toPlainText()
        goal = next(i for i in range(w.goal.count()) if w.goal.itemText(i) == "Item rarity, life")
        w._goal_picked(goal)
        assert len(w.targets()) == 3 and len(s.craft_targets["Rings"]) == 3
        c.open_item(ITEM.replace("Item Class: Rings", "Item Class: Waystones"))
        assert "supported" in w.item_label.text() and not w.result.toPlainText()
    finally:
        w.hide()
        c.stop()
        runner.stop()
