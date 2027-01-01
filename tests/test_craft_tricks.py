"""Tricks of experienced crafters: fracture several modifiers, erase a modifier with an alloy, a 5+1 base, "+4" through
quality.

The examples come from players' videos and live trade listings (2026-12-24). An independent simulator checks their
prices.
"""
from __future__ import annotations

import numpy as np
import pytest

from pricing import craft_data as cd
from pricing import craft_market as cm
from pricing import craft_quality as cq
from pricing import craft_routes as cr
from pricing.craft_goals import GOALS, targets
from pricing.craft_item import FoundMod, start_state
from pricing.craft_solver import (ALL, CORE, CRAFT_RUNE, DIRTY_P, HIT, JUNK_P, LOCKED_JUNK, LOW, MISSING, NORMAL, RARE, Solver, State,
                                  Want, blockers, flux_source)
from tests.craft_sim import average
from tests.test_craft import EXTRA, SIM, _line, _listing, _mod, _page, _trade_item

BREACH, ALLOY = "Essence of the Breach", "Runic Alloy"
SPECIAL = [_mod(1, "MaxQuality", 72, 0, "+20% to Maximum Quality", Removes=True, Name=BREACH),
           _mod(1, "Ward", 13, 0, "+40 to maximum Runic Ward", Removes=True, Name=ALLOY)]
RINGS = "".join(f'<div class="flex-grow-1 ms-2"><a class="whiteitem Ring" href="x">{n}</a><div>{x}</div></div></div></div><div class="col">'
                for n, x in (("Ruby Ring", '<div class="implicitMod">+(20—30)% to Fire Resistance</div>'),
                             ("Penumbra Ring", '<div class="implicitMod"><span><span class="mod-value">+2</span> Prefix Modifiers allowed</span>'
                                               '<br><span>-2 Suffix Modifiers allowed</span></div>')))


@pytest.fixture
def ring(monkeypatch):
    monkeypatch.setattr(cd, "MIN_MODS", 0)
    c = cd.build("Rings", cd.extract(_page(n_fill=6, perfect=SPECIAL) + RINGS))
    for l in c.lines:
        l.tags = frozenset({"life"}) if "maximum Life" in l.template else frozenset()
    return c


def _wants(c):
    return [Want(_line(c, "maximum Life"), 61), Want(_line(c, "Fire Resistance"), 61)]


def _agrees(s, plan, runs=700):
    mean, error, used = average(s, runs)
    assert abs(mean - plan.cost) < 4 * error + 0.02 * plan.cost, (mean, error, plan.cost)
    return used


def _after(s, title, state):
    a = next(a for a in s.actions if a.title == title)
    _, js, ps = s._rows(a, np.array([s.find(state)]))
    return {s.state(j): p for j, p in zip(js, ps)}


# ---------------------------------------------------------------- fracturing
def test_breach_goes_on_top_of_a_fractured_modifier(ring):
    """Video 1: spirit is fractured, Essence of the Breach adds a second fractured modifier and leaves the first
    alone."""
    wants = [*_wants(ring), Want(_line(ring, "Maximum Quality"), 72)]
    start = State(RARE, (HIT, MISSING, MISSING), (0, 1), fractured=1)
    s = Solver(ring, wants, 82, {**SIM, BREACH: 5.0}.get, start=start)
    assert _after(s, BREACH, start) == {State(RARE, (HIT, MISSING, HIT), (0, 0), crafted=3, fractured=(1, 3)): 1.0}


def test_two_forgemarks_lock_two_places_at_once(ring):
    """Video 3: both junk prefixes are fractured, one is open; a third one like that would spoil the item."""
    wants = _wants(ring)
    start = State(RARE, (MISSING, HIT), (3, 0))
    s = Solver(ring, wants, 82, {**SIM, "Auric Gold": 2.0}.get, start=start, can_restart=False)
    after = _after(s, "2 × Auric Gold", start)
    assert sum(after.values()) == pytest.approx(1)
    assert State(RARE, (MISSING, HIT), (3, 0), fractured=(JUNK_P, JUNK_P)) in after
    assert State(RARE, (HIT, HIT), (2, 0), fractured=(JUNK_P, 1)) in after
    row = s._spoils(s._decode(np.array([s.encode(State(RARE, (MISSING, HIT), (3, 0), fractured=(JUNK_P, JUNK_P)))])), 1)
    assert row.all()


def test_alloy_erases_a_failed_desecration(ring):
    """Video 3, part two: two prefixes are fractured, a bone and an alloy in a loop, without Omen of Light."""
    start = State(RARE, (MISSING, HIT), (3, 1), desecrated=JUNK_P, fractured=(JUNK_P, JUNK_P))
    prices = {ALLOY: 0.5, "Preserved Collarbone": 1.0, "Omen of Sinistral Necromancy": 0.2, "Omen of Light": 50.0, "Orb of Annulment": 50.0}
    s = Solver(ring, _wants(ring), 82, prices.get, start=start, can_restart=False)
    plan = s.solve(start)
    assert plan.action == ALLOY and "Omen of Light" not in {n for n, *_ in plan.usage}
    assert [x.title for x in plan.path] == [ALLOY, "Preserved Collarbone + Omen of Sinistral Necromancy"]
    assert ("eraser",) in plan.path[0].why and ("one_slot", 1, 2) in plan.path[1].why
    assert plan.path[1].after.status == (HIT, HIT) and plan.path[1].after.fractured == (JUNK_P, JUNK_P)
    without = Solver(ring, _wants(ring), 82, {**prices, ALLOY: None}.get, start=start, can_restart=False).solve(start)
    assert plan.cost < without.cost / 3


@pytest.mark.parametrize("name", ["pairs", "eraser", "breach", "five_prefixes", "blockers"])
def test_tricks_agree_with_an_independent_simulation(ring, name):
    wants, limits, base = _wants(ring), (3, 3), 3.0
    prices = {**SIM, **EXTRA["bones"]}
    if name == "pairs":
        prices |= {"Auric Gold": 0.3, ALLOY: 0.3}
    elif name == "eraser":
        prices |= {ALLOY: 0.1, "Omen of Light": 80.0, "Fracturing Orb": 0.3}
    elif name == "breach":
        wants, prices = [*wants, Want(_line(ring, "Maximum Quality"), 72)], {**SIM, BREACH: 5.0, "Fracturing Orb": 0.5}
    elif name == "five_prefixes":
        wants, limits = wants[:1] + [Want(_line(ring, "Filler A#", 1), 60), Want(_line(ring, "Filler B#", 1), 60)], (5, 1)
    else:
        wants += blockers(ring, wants, 82)
        prices |= {"Auric Gold": 0.5}
        assert len(wants) > 2 and all(w.optional for w in wants[2:])
    s = Solver(ring, wants, 82, prices.get, base_cost=base, limits=limits)
    used = _agrees(s, s.solve(State(NORMAL, (MISSING,) * len(wants), (0, 0))))
    seen = {"eraser": ALLOY, "breach": BREACH}.get(name)
    assert seen is None or seen in used, used


def test_unwanted_breach_modifier_blocks_the_crafted_place(ring):
    """A listing with Essence of the Breach when quality is not needed: the modifier is junk, crafted and cannot be
    removed."""
    lot = _trade_item(("+45 to maximum Life", "Virile", "P1", 61, ""), ("+20% to Maximum [Quality]", "Breach", "P1", 72, "fractured"))
    lot["explicitMods"][1]["flags"] = {"fractured": True, "crafted": True}
    o = cm.read_offer(lot, _listing(5.0), ring, _wants(ring))
    assert o.state == State(RARE, (HIT, MISSING), (1, 0), crafted=LOCKED_JUNK, fractured=JUNK_P)
    s = Solver(ring, _wants(ring), 82, {**SIM, "Essence of the Body": 1.0}.get, start=o.state, can_restart=False)
    assert all(x.crafted == LOCKED_JUNK and x.junk[0] >= 1 for x in s.states) and s.solve(o.state).cost > 0


def test_shifted_labels_of_fractured_modifiers(ring):
    """Next to the Breach modifier trade shifts the labels of fractured ones: a resistance gets "P1" from quality
    (2026-12-30)."""
    lot = _trade_item(("+45 to maximum Life", "Virile", "P1", 61, ""), ("+45% to [Resistances|Fire Resistance]", "Breachlord's", "P1", 72, "fractured"),
                      ("+20% to Maximum [Quality]", "of A", "S1", 61, "fractured"))
    lot["explicitMods"][2]["flags"] = {"fractured": True, "crafted": True}
    o = cm.read_offer(lot, _listing(5.0), ring, _wants(ring))
    assert o.state == State(RARE, (HIT, HIT), (1, 0), crafted=LOCKED_JUNK, fractured=(2, JUNK_P))
    assert [m.side for m in o.mods] == [1, 2, 1]


# ---------------------------------------------------------------- frequent junk modifiers
def test_a_common_modifier_is_worth_keeping(ring):
    life = _line(ring, "maximum Life")
    _line(ring, "Filler A#", 1).tiers[:] = [cd.Tier(60, 60_000.0, "+(1—5) to Filler A1")]
    wants = [Want(life, 61), Want(_line(ring, "Fire Resistance"), 61)]
    extra = blockers(ring, wants, 82)
    assert extra[0].line.template == "+# to Filler A#" and extra[0].optional
    start = State(RARE, (MISSING, HIT, HIT), (0, 0), fractured=2)
    s = Solver(ring, [*wants, extra[0]], 82, SIM.get, start=start, can_restart=False)
    empty = State(RARE, (MISSING, HIT, MISSING), (0, 0), fractured=2)
    chance = {x: sum(p for st, p in _after(s, "Exalted Orb + Omen of Sinistral Exaltation", x).items() if st.status[0]) for x in (start, empty)}
    assert chance[start] > 4 * chance[empty]                      # while it is on the item, life comes up more often
    plan = s.solve(start)
    assert any(w[0] == "block" and w[1] == 2 and w[2] > 3 for x in plan.path for w in x.why)


def test_a_simpler_solver_understands_the_same_item(ring):
    """If there are too many states, frequent modifiers are not tracked: they become plain junk."""
    wants = [*_wants(ring), Want(_line(ring, "Filler A#", 1), 1, optional=True)]
    full = State(RARE, (HIT, MISSING, HIT), (1, 0), desecrated=3, fractured=(1, 3))
    s = Solver(ring, wants, 82, SIM.get, features=CORE, start=full, can_restart=False)
    assert s.state(s.find(full)) == State(RARE, (HIT, MISSING), (2, 0), desecrated=JUNK_P, fractured=(1, JUNK_P))
    assert "block" in ALL and s.solve(full).cost > 0


# ---------------------------------------------------------------- bases
def test_special_base_is_found_and_used(ring):
    assert ring.limits("Penumbra Ring") == (5, 1) and ring.limits("Ruby Ring") == ring.limits("?") == (3, 3)
    assert ring.limits("Healthy Penumbra Ring of the Drake") == (5, 1)
    four = [Want(_line(ring, "maximum Life"), 61)] + [Want(_line(ring, f"Filler {x}#", 1), 60) for x in "ABC"]
    with pytest.raises(ValueError, match="at most 3"):
        Solver(ring, four, 82, SIM.get)
    choice = cm.base_choice(ring, four, cm.ANY)                   # this many do not fit on a regular ring
    assert (choice.name, choice.limits) == ("Penumbra Ring", (5, 1))
    assert cm.base_choice(ring, four[:2], cm.ANY).limits == (3, 3)
    q = cm.base_search("Rings", (75, 100), choice, "securable", rarity="rare")
    assert q.kind == "rare" and q.body["query"]["type"] == "Penumbra Ring"


def test_offers_on_another_base_are_not_used(ring):
    job = cr.Job(ring, _wants(ring), 82, SIM.get, 3.0, 0.0)
    offers = [cm.Offer("Ring", 2.0, _listing(2.0), 82, "", State(RARE, (HIT, MISSING), (1, 1)), limits=x) for x in [(5, 1)] * 4]
    with pytest.raises(cr.Unreachable):
        cr.from_offers(job, [(cm.Search("half", {}, (0,)), offers)])
    job.limits = (5, 1)
    route = cr.from_offers(job, [(cm.Search("rare", {}), offers)])[0]
    assert route.kind == "half" and all(n != "«»" for n, *_ in route.plan.usage)
    # white ones are not on sale: starting over is only possible from a listing like this
    job.base_cost = cr.NO_WHITE
    bad = [cm.Offer("Ring", 2.0 + i, _listing(2.0), 82, "", State(RARE, (MISSING, MISSING), (5, 1)), limits=(5, 1)) for i in range(4)]
    route = cr.from_offers(job, [(cm.Search("rare", {}), bad)])[0]
    assert "New base" not in {n for n, *_ in route.plan.usage} and route.cost < 10_000


# ---------------------------------------------------------------- quality
def test_plus_four_is_plus_three_and_quality():
    text = [_mod(2, "Melee", lv, w, f"+{n} to Level of all Melee Skills", fossil_no=["attack"]) for n, lv, w in ((1, 5, 500), (2, 41, 250), (3, 75, 100))]
    data = cd.extract(_page(perfect=SPECIAL))
    data["mods"] += [[2, ["Melee"], int(m["Level"]), float(m["DropChance"]), m["str"], m["fossil_no"]] for m in text]
    c = cd.build("Amulets", data)
    melee = _line(c, "Melee")
    ((quality, tier),) = cq.options(c, melee)
    assert (quality, tier.level) == (34, 75) and cq.scaled(3, 34) == 4 and cq.scaled(3, 33) == 3
    wants = cq.wants_of(c, [[melee.key, cq.pack(75, 34)]])
    assert [(w.line.template, w.quality) for w in wants] == [(melee.template, 34), ("+#% to Maximum Quality", 0)]
    done = cq.finish(wants, 82, {"Reaver Catalyst": 0.5}.get)
    assert (done.catalyst, done.count, done.cost) == ("Reaver Catalyst", 34, 17.0)
    with pytest.raises(ValueError, match="No price"):
        cq.finish(wants, 82, {}.get)
    life = _line(c, "maximum Life")
    life.tags = frozenset({"life"})
    assert [q for q, _ in cq.options(c, life)] == [20, 40]
    with pytest.raises(ValueError, match="different catalysts"):
        cq.wants_of(c, [[melee.key, cq.pack(75, 34)], [life.key, cq.pack(61, 40)]])
    assert cm.target_item("Amulets", wants[:1]).mods[0].text == "+4 to Level of all Melee Skills"
    # old settings can still be read
    assert cq.unpack(61) == (61, 0) and not cq.options(c, _line(c, "Maximum Quality"))
    job = cr.Job(c, wants, 82, {**SIM, BREACH: 5.0, "Reaver Catalyst": 0.5}.get, 3.0, 0.0)
    route = cr.from_base(job)[0][0]
    assert route.finish.count == 34 and route.cost == pytest.approx(route.plan.cost + 3.0 + 17.0)


def test_four_damage_goal_needs_the_special_base(ring):
    goal = next(g for g in GOALS if g.title.startswith("Four"))
    assert targets(goal, ring) is None                            # this page has no such modifiers
    assert start_state(RARE, [], _wants(ring), (5, 1)).limits == (5, 1)


# ---------------------------------------------------------------- tricks from the 1.0 guides (Unstoppablebtw, mwExile)
@pytest.fixture
def elements(ring):
    """A ring that can have resistances of all three elements."""
    fire = _line(ring, "Fire Resistance")
    ring.lines += [cd.Line(2, frozenset({x}), f"+#% to {x} Resistance", list(fire.tiers)) for x in ("Cold", "Lightning")]
    return ring


FLUXES = {"Blazing Flux": 0.5, "Chilling Flux": 0.5, "Crackling Flux": 0.5}


def test_flux_turns_another_resistance_into_the_wanted_one(elements):
    fire, cold = Want(_line(elements, "Fire Resistance"), 61), Want(_line(elements, "Cold Resistance"), 41)
    spare = flux_source(elements, [fire, cold])
    assert [(w.line.template, w.level, w.optional) for w in spare] == [("+#% to Lightning Resistance", 61, True)]
    assert not flux_source(elements, [Want(_line(elements, "maximum Life"), 61)])
    both = State(RARE, (MISSING, HIT, HIT), (1, 0), crafted=3)
    s = Solver(elements, [fire, cold, *spare], 82, {**SIM, **FLUXES}.get, extra=[both])
    assert _after(s, "Blazing Flux", State(RARE, (MISSING, MISSING, HIT), (1, 0))) == {State(RARE, (HIT, MISSING, MISSING), (1, 0)): 1.0}
    assert _after(s, "Blazing Flux", State(RARE, (MISSING, MISSING, LOW), (1, 0))) == {State(RARE, (LOW, MISSING, MISSING), (1, 0)): 1.0}
    two = _after(s, "Blazing Flux", both)                          # which of the two is up to chance
    assert two[State(RARE, (HIT, HIT, MISSING), (1, 0), crafted=1)] == pytest.approx(0.5)
    assert sum(two.values()) == pytest.approx(1) and all(x.status[1] == MISSING or x.status[2] == MISSING for x in two)
    small = Solver(elements, [fire, cold, *spare, Want(_line(elements, "Filler A#", 2), 1, optional=True)], 82, {**SIM, **FLUXES}.get,
                   # simplification drops the frequent modifier but keeps the resistance
                   features=ALL - {"block"})
    assert [w.line.template for w in small.dropped] == ["+# to Filler A#"] and small.n == 3
    # the wanted resistance is already there: the flux does nothing
    op = s._ops["flux", "Blazing Flux"]
    assert not op.valid[s.find(State(RARE, (HIT, MISSING, HIT), (1, 0)))]


def test_bone_can_be_used_again_after_reforging_its_modifier(ring):
    prices = {**SIM, **EXTRA["bones"], "Auric Gold": 1.0}
    start = State(RARE, (MISSING, HIT), (2, 2), desecrated=JUNK_P)
    s = Solver(ring, _wants(ring), 82, prices.get, start=start, can_restart=False)
    act = next(a for a in s.actions if a.items[0][0] == "Auric Gold" and a.targets == (DIRTY_P,))
    _, js, _ = s._rows(act, np.array([s.find(start)]))
    after = [s.state(j) for j in js]
    assert State(RARE, (MISSING, HIT), (2, 2), fractured=JUNK_P) in after and all(not x.desecrated for x in after)
    assert ("bone_again",) in s._why(act, start)


def test_bad_desecration_takes_a_common_modifier(ring):
    """The well offers nothing wanted: take a frequent junk modifier, it will not roll a second time."""
    _line(ring, "Filler A#", 1).tiers[:] = [cd.Tier(60, 60_000.0, "+(1—5) to Filler A1")]
    wants = [*_wants(ring), *blockers(ring, _wants(ring), 82)]
    k = next(i for i, w in enumerate(wants) if w.line.template == "+# to Filler A#")
    s = Solver(ring, wants, 82, {**SIM, **EXTRA["bones"]}.get)
    empty = State(RARE, (MISSING,) * len(wants), (1, 3))
    got = _after(s, "Preserved Collarbone", empty)
    assert sum(p for x, p in got.items() if x.status[k] == HIT) > 0.4
    assert all(x.desecrated == k + 1 for x in got if x.status[k] == HIT)


def _gear(monkeypatch):
    """A weapon on which only essences give the two wanted modifiers."""
    monkeypatch.setattr(cd, "MIN_MODS", 0)
    two = [_mod(1, "ManaPct", 72, 0, "5% increased maximum Mana", Removes=True, Name="Perfect Essence of the Mind"),
           _mod(2, "Haste", 72, 0, "9% increased Attack Speed", Removes=True, Name="Perfect Essence of Haste")]
    c = cd.build("Bows", cd.extract(_page(n_fill=6, perfect=two)))
    return c, [Want(_line(c, "maximum Mana"), 72), Want(_line(c, "Attack Speed"), 72)]


def test_rune_allows_a_second_crafted_modifier(monkeypatch):
    c, wants = _gear(monkeypatch)
    prices = {**SIM, "Perfect Essence of the Mind": 1.0, "Perfect Essence of Haste": 1.0, CRAFT_RUNE: 4.0}
    s = Solver(c, wants, 82, prices.get)
    plan = s.solve(State(NORMAL, (MISSING, MISSING), (0, 0)))
    assert CRAFT_RUNE in {n for n, *_ in plan.usage} and any(w == ("rune",) for x in plan.path for w in x.why)
    assert not any(a.items[0][0] == CRAFT_RUNE and s.state(i).rune for i in range(len(s.codes)) if s.policy[i] >= 0
                   for a in [s.used[s.policy[i]]])                # a second rune like that cannot be socketed
    with pytest.raises(ValueError, match="only one crafted"):
        Solver(c, wants, 82, prices.get, features=CORE)
    found = [FoundMod(w.line.side, w.line.families, w.line.template, 72, crafted=True) for w in wants]
    assert start_state(RARE, found, wants).state.rune             # two crafted modifiers mean the rune is already there
    one = start_state(RARE, found[:1], wants, rune=True).state
    assert one.rune and not one.crafted


@pytest.mark.parametrize("name", ["flux", "dirty", "spare", "rune"])
def test_guide_tricks_agree_with_an_independent_simulation(elements, name, monkeypatch):
    c, limits = elements, (3, 3)
    wants, prices, must = _wants(c), {**SIM}, None
    if name == "flux":
        wants = [Want(_line(c, "Fire Resistance"), 61), Want(_line(c, "Cold Resistance"), 41)]
        wants += flux_source(c, wants)
        prices, must = {**SIM, **FLUXES}, "Flux"
    elif name == "dirty":
        prices, must = {**SIM, **EXTRA["bones"], "Omen of Light": 80.0, "Auric Gold": 0.3}, "Auric Gold"
    elif name == "spare":
        _line(c, "Filler A#", 1).tiers[:] = [cd.Tier(60, 9_000.0, "+(1—5) to Filler A1")]
        wants += blockers(c, wants, 82)
        prices, must = {**SIM, **EXTRA["bones"], "Preserved Collarbone": 0.2}, "Collarbone"
    else:
        c, wants = _gear(monkeypatch)
        prices, must = {**SIM, "Perfect Essence of the Mind": 1.0, "Perfect Essence of Haste": 1.0, CRAFT_RUNE: 4.0}, CRAFT_RUNE
    s = Solver(c, wants, 82, prices.get, base_cost=3.0, limits=limits)
    used = _agrees(s, s.solve(State(NORMAL, (MISSING,) * len(wants), (0, 0))))
    assert any(must in n for n in used), used


def test_guide_goals_fit_their_items(elements):
    three = next(g for g in GOALS if g.title == "Life and three resistances")
    assert len(targets(three, elements)) == 4
