"""Ways to get the wanted item and the price of each: from a white base, from a half-made item on trade, from your own
item.

The solver (``craft_solver``) finds the best strategy for one set of options; this module decides which sets to compare.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field, replace
from typing import Callable

from pricing.craft_data import PREFIX, SUFFIX, CraftClass
from pricing.craft_item import Start
from pricing.craft_market import EXCEPTIONAL_ILVL, TYPICAL_MIN, Offer, Search, min_ilvl, typical_price
from pricing.craft_quality import Finish, finish
from pricing.craft_solver import (ALL, CORE, HIT, MISSING, NEW_BASE, NORMAL, NORMAL_LIMITS, NOWHERE, RARE, Buy, Plan, Solver, State,
                                  TooBig, Unreachable, Want)

# from the full set to a simple one: if there are too many states, give up what changes the price least
FEATURES = (ALL, ALL - {"block"}, CORE | {"flux"}, CORE, CORE - {"forge"}, CORE - {"forge", "fracture"}, frozenset({"crafted", "catalyst"}), frozenset())


@dataclass(slots=True)
class Route:
    kind: str                                    # ready | half | base | own | keep
    cost: float                                  # Ex, including the purchase of the starting item
    plan: Plan | None = None
    median: float = 0.0
    p90: float = 0.0
    offers: list[Offer] = field(default_factory=list)
    url: str = ""
    count: int = 0                               # how many of them are on trade
    reduced: bool = False                        # calculated without some of the options
    finish: Finish | None = None                 # the last step: raise the quality (already included in cost)


@dataclass(slots=True)
class Job:
    """Everything the solver needs except the way itself."""

    cls: CraftClass
    wants: list[Want]
    ilvl: int
    price: Callable[[str], float | None]
    base_cost: float
    effort: float
    limits: tuple[int, int] = NORMAL_LIMITS      # how many prefixes and suffixes the base has

    def solver(self, features: frozenset[str], **kw) -> Solver:
        return Solver(self.cls, self.wants, self.ilvl, self.price, base_cost=self.base_cost, effort=self.effort,
                      features=features, limits=self.limits, **kw)

    @property
    def white(self) -> State:
        return State(NORMAL, (MISSING,) * len(self.wants), (0, 0))

    @property
    def goals(self) -> list[Want]:
        return [w for w in self.wants if not w.optional]

    def finished(self, r: Route) -> Route:
        """Add to the price of a way the catalysts that are applied at the very end."""
        f = finish(self.wants, self.ilvl, self.price)
        if f:
            r.finish = f
            r.cost, r.median, r.p90 = r.cost + f.cost, r.median + f.cost, r.p90 + f.cost
        return r


def richest(job: Job, **kw) -> tuple[Solver, bool]:
    """A solver with the largest set of options that can still be calculated within seconds. -> (solver, whether it
    was cut down)."""
    for features in FEATURES:
        try:
            return job.solver(features, **kw), not CORE <= features
        except TooBig:
            continue
    raise TooBig


def ceiling(job: Job) -> float | None:
    """No single action is worth more than this: it is cheaper to take a new base and start over."""
    try:
        return job.solver(frozenset()).solve(job.white, runs=1).total + job.base_cost + job.effort
    except Unreachable:
        return None


def _own(job: Job, solver: Solver, mine: State | None, reduced: bool) -> list[Route]:
    """Continue with your own item and, if it fails, drop it and start over. Empty: it is better to start over right
    away."""
    if mine is None:
        return []
    plan = solver.solve(mine)
    if plan.action in {NEW_BASE, *(b.name for b in solver.buys)}:
        return []
    return [job.finished(Route("own", plan.cost, plan, plan.median, plan.p90, reduced=reduced))]


def from_base(job: Job, start: Start | None = None) -> tuple[list[Route], Solver]:
    """From a white base and, if there is something to start from, from your own item."""
    mine = start.state if start else None
    solver, reduced = richest(job, max_cost=ceiling(job), start=mine)
    own = _own(job, solver, mine, reduced)
    plan = solver.solve(job.white)               # last: the prices of intermediate items are taken from this solution
    first = job.base_cost
    base = Route("base", plan.cost + first, plan, plan.median + first, plan.p90 + first, reduced=reduced)
    return [job.finished(base), *own], solver


def keep_item(job: Job, start: Start) -> Route:
    """Finish your own item no matter what, without throwing it away."""
    solver, reduced = richest(job, start=start.state, can_restart=False)
    plan = solver.solve(start.state)
    return job.finished(Route("keep", plan.cost, plan, plan.median, plan.p90, reduced=reduced))


# ============================================================================ half-made items
# the "price" of a white base that cannot be bought: such a step never pays off
NO_WHITE = 1e7
RARE_BASE = "Rare base"                          # any rare item on the wanted base: these are not sold white


def half_state(wants: list[Want], have: tuple[int, ...], fractured: bool = False,
               limits: tuple[int, int] = NORMAL_LIMITS) -> State:
    """What the item will be like in the worst case: there is room for the wanted modifiers, and the rest is taken by
    junk."""
    junk = [limits[sd - 1] - sum(w.line.side == sd and not w.optional for w in wants) for sd in (PREFIX, SUFFIX)]
    status = tuple(HIT if k in have else MISSING for k in range(len(wants)))
    return State(RARE, status, (junk[0], junk[1]), fractured=have[0] + 1 if fractured else ())


def subsets(solver: Solver, limit: int = 4) -> list[tuple[int, ...]]:
    """Which sets of wanted modifiers to look for ready-made: the ones that leave the cheapest finish. solver is
    already solved: it holds the price of every intermediate item."""
    n = len(solver.goals)
    out = []
    for size in (n - 1, n - 2):
        if size < 1:
            continue
        rated = []
        for have in itertools.combinations(range(n), size):
            v = solver.value(half_state(solver.wants, have, limits=solver.limits))
            rated.append((v if v is not None else math.inf, have))
        out += [have for _, have in sorted(rated)[:limit - 1 if size == n - 1 and n > 2 else 1 if size < n - 1 else limit]]
    return out[:limit]


def rarest(solver: Solver) -> int | None:
    """The wanted modifier that is hardest to roll at random: that is the one to look for fractured."""
    pool = solver.pool(35)
    can = [k for k, w in enumerate(solver.wants) if not w.optional and not w.line.guaranteed_only and pool["hit"][k] > 0]
    return min(can, key=lambda k: pool["hit"][k] / (pool["junk"][solver.wants[k].line.side][0] or 1), default=None)


def from_offers(job: Job, found: list[tuple[Search, list[Offer]]], known: float | None = None,
                start: Start | None = None) -> list[Route]:
    """Buy a half-made item and finish it. If it fails, buy another one: the price and looks of "another one" follow
    a typical listing. known is the price of another way including the player's time: more expensive actions are not
    considered."""
    buys: list[Buy] = []
    usable: list[Offer] = []
    for search, offers in found:
        good = [o for o in offers if o.state is not None and o.limits == job.limits and _missing(job.wants, o.state) and min_ilvl(_missing(job.wants, o.state)) <= o.ilvl]
        usable += good
        if len(good) >= TYPICAL_MIN:
            junk = sorted(good, key=lambda o: (len(job.goals) - len(_missing(job.wants, o.state)), -sum(o.state.junk), -(o.state.crafted != NOWHERE)))
            names = "» «".join(job.wants[k].line.template.replace("\n", " / ") for k in search.have)
            buys.append(Buy(f"«{names}»" if names else RARE_BASE, typical_price(good), junk[len(junk) // 2].state))
    if not usable:
        raise Unreachable
    top = ceiling(job) if known is None else known + job.base_cost + job.effort
    buys = buys[:6]
    starts = {o.state for o in usable}
    mine = start.state if start else None
    solver, reduced = richest(job, max_cost=top, buys=buys, start=mine, extra=starts)
    own = _own(job, solver, mine, reduced)
    solver.solve(job.white, runs=1)
    rated = sorted(((o.price + v, o) for o in usable if (v := solver.value(o.state)) is not None), key=lambda x: x[0])
    if not rated:
        raise Unreachable
    best = rated[0][1]
    plan = solver.solve(best.state)
    if plan.cost >= NO_WHITE / 100:              # the plan relies on a white base that is not on sale
        raise Unreachable
    offers = [o for _, o in rated[:5]]
    half = Route("half", plan.cost + best.price, plan, plan.median + best.price, plan.p90 + best.price, offers,
                 best.url, len(usable), reduced)
    return [job.finished(half), *own]


def ready(offers: list[Offer], count: int, url: str) -> Route | None:
    """Buy a finished one: the cheapest listing, leaving out those much cheaper than the rest."""
    middle = typical_price(offers)
    if middle is None:
        return None
    least = min(o.price for o in offers if o.price >= middle * 0.6)
    return Route("ready", least, median=middle, offers=offers, url=url, count=count)


def _missing(wants: list[Want], s: State) -> list[Want]:
    return [w for w, st in zip(wants, s.status) if st != HIT and not w.optional]


# ============================================================================ base level
@dataclass(frozen=True, slots=True)
class Level:
    low: int                                     # bases from low to high have the same modifier pool
    high: int
    saving: float                                # how much cheaper it is than with a level 82 base (a share)


TOP = 82


def _marks(cls: CraftClass) -> list[int]:
    return sorted({t.level for l in cls.lines if not l.guaranteed_only for t in l.tiers if t.weight > 0 and t.level <= TOP})


def same_pool(cls: CraftClass, ilvl: int) -> tuple[int, int]:
    """Item levels at which the same modifiers roll as at ilvl."""
    marks = _marks(cls)
    return max((m for m in marks if m <= ilvl), default=1), min((m - 1 for m in marks if m > ilvl), default=100)


def best_level(job: Job, exceptional: bool = False, known: float | None = None) -> Level:
    """Level 82 is not always the best: a lower base does not roll the top tiers of junk modifiers. known is the
    price already calculated for crafting from a base of level job.ilvl."""
    need = max(min_ilvl(job.wants), EXCEPTIONAL_ILVL if exceptional else 1)
    marks = _marks(job.cls)
    options = [m - 1 for m in marks if m > need] + [100]          # 100 is "82 and above": there are no higher tiers

    def difficulty(level: int) -> float:
        probe = Solver.__new__(Solver)
        probe.cls, probe.wants, probe.ilvl, probe._pools = job.cls, job.wants, level, {}
        pool = probe.pool(35)
        out = 0.0
        for k, w in enumerate(job.wants):
            if not w.line.guaranteed_only and not w.optional:
                side = [i for i, x in enumerate(job.wants) if x.line.side == w.line.side]
                total = pool["junk"][w.line.side][0] + sum(pool["hit"][i] + pool["low"][i] for i in side)
                out += math.log(total / pool["hit"][k]) if pool["hit"][k] else math.inf
        return out
    level = min(options, key=lambda o: (round(difficulty(o), 9), -o))
    low = max([m for m in marks if m <= level and m > need] + [need])
    if level == 100:
        return Level(low, 100, 0.0)
    usual = Level(max(TOP, need), 100, 0.0)
    if known is None or same_pool(job.cls, job.ilvl) != same_pool(job.cls, TOP):
        known = None
    try:
        # first an estimate with a simple calculation, and only if it makes sense, with all the steps
        rough = [replace(job, ilvl=x).solver(frozenset()).solve(job.white, runs=1).total for x in (level, TOP)]
        if rough[0] > 0.97 * rough[1]:
            return usual
        costs = [from_base(replace(job, ilvl=level))[0][0].cost, known or from_base(replace(job, ilvl=TOP))[0][0].cost]
    except (Unreachable, TooBig):
        return usual
    saving = 1 - costs[0] / costs[1]
    return Level(low, level, saving) if saving > 0.03 else usual


def lower_level(job: Job, solver: Solver, offers: list[Offer]) -> tuple[Job, list[Route], Solver] | None:
    """White bases of a lower level that can still roll the wanted modifiers: they often cost several times less. The
    calculation uses the highest one found: it has more junk top tiers."""
    price, known = typical_price(offers), solver.value(job.white)
    if not price or price >= job.base_cost or known is None:
        return None
    new = replace(job, ilvl=max(o.ilvl for o in offers), base_cost=price)
    try:
        routes, own = from_base(new)
    except (Unreachable, TooBig, ValueError):
        return None
    cost = own.value(new.white)
    return (new, routes, own) if cost is not None and cost < 0.95 * known else None


@dataclass(frozen=True, slots=True)
class BaseHint:
    """Crafting is cheaper on a base with a different number of prefixes and suffixes."""

    name: str
    limits: tuple[int, int]
    saving: float                                # Ex: such a base may cost this much more than a regular one


def better_base(job: Job, known: float) -> BaseHint | None:
    """An extra slot on the wanted side means more attempts on one item. known is the price of crafting on a base
    with job.limits."""
    if job.limits != NORMAL_LIMITS:
        return None
    try:
        usual = replace(job).solver(frozenset()).solve(job.white, runs=1).total
    except (Unreachable, TooBig, ValueError):
        usual = math.inf
    rough = []
    for limits in {b.limits for b in job.cls.special_bases}:
        try:
            rough.append((replace(job, limits=limits).solver(frozenset()).solve(job.white, runs=1).total, limits))
        except (Unreachable, TooBig, ValueError):
            continue
    if not rough or min(rough)[0] > 0.9 * usual:
        return None
    limits = min(rough)[1]
    try:
        cost = from_base(replace(job, limits=limits))[0][0].cost
    except (Unreachable, TooBig, ValueError):
        return None
    if cost > 0.9 * known:
        return None
    return BaseHint(next(b.name for b in job.cls.special_bases if b.limits == limits), limits, known - cost)


# ============================================================================ what to do with your own item
def advice(routes: list[Route]) -> Route | None:
    """A way that clearly pays off more than investing further into your own item (None: it is worth finishing)."""
    mine = [r.cost for r in routes if r.kind in ("own", "keep")]
    best = min((r for r in routes if r.kind not in ("own", "keep")), key=lambda r: r.cost, default=None)
    return best if mine and best and best.cost < min(mine) * 0.8 else None


__all__ = ["Job", "Route", "Level", "BaseHint", "better_base", "RARE_BASE", "NO_WHITE", "NEW_BASE", "from_base", "keep_item", "from_offers", "ready", "subsets", "rarest", "best_level",
           "same_pool", "advice", "half_state", "richest"]
