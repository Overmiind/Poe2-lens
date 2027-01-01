"""The cheapest way to craft an item: an exact calculation, not trial and error.

An item is described by a state: rarity; for every wanted modifier "missing / present / present but a low tier"; the
number of junk prefixes and suffixes; which modifier is crafted and which is desecrated (at most one of each); and which
ones are fractured. Every currency moves a state to other states with known probabilities. This is a Markov decision
process; policy iteration finds the strategy with the lowest average price for every intermediate result, not only for
the start.

There can be tens of thousands of states, so they are encoded as numbers and currencies as sparse matrices: only
reachable states are explored (``_explore``), and the average price of a strategy is the solution of a linear system
(``linear_solve``).

The rules and their sources are in docs/CRAFTING.md. Simplifications (which is why the window says "≈" everywhere):
* weights are poe2db estimates;
* of the junk modifiers, only the most frequent ones are tracked by name (``blockers``: while such a modifier is on the
  item, it cannot roll again); the families of the rest are subtracted from the pool on average;
* the level of junk modifiers for Omen of Whittling comes from a distribution, not from the item;
* one or two Forgemarks at a time, and two only on junk modifiers;
* a flux knows only about the resistances being tracked: the wanted ones and one junk one (``flux_source``).
The minimum level rule (Greater / Perfect): the top available tier of a modifier is never cut off.
"""
from __future__ import annotations

import itertools
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Callable, Iterable

import numpy as np

from pricing.craft_data import MARK, PREFIX, SUFFIX, CraftClass, Line, Tier

NORMAL, MAGIC, RARE, SCRAP = 0, 1, 2, 3      # SCRAP: spoiled, a modifier that gets in the way of the target is fractured
NORMAL_LIMITS = (3, 3)           # how many prefixes and suffixes a rare item on a regular base can have
MISSING, HIT, LOW = 0, 1, 2
# where the crafted / desecrated / fractured modifier is: 0 is nowhere, k + 1 is wanted modifier number k, negative
# values are among the junk: prefix, suffix; the Essence of the Abyss mark: prefix, suffix; the last one is a crafted
# modifier that is both junk and fractured (Essence of the Breach when quality is not needed)
NOWHERE, JUNK_P, JUNK_S, MARK_P, MARK_S, LOCKED_JUNK = 0, -1, -2, -3, -4, -5
DIRTY_P, DIRTY_S = -6, -7        # Forgemark target: a junk desecrated prefix, suffix
BIG = 1e15
NEW_BASE = "New base"
BUY_WORK = 10                    # finding and buying another item on trade is like ten clicks with an orb
WHITTLE_POOL_LEVEL = 35          # junk modifiers when crafting with Greater currency and above

ORBS = {"transmute": [("Orb of Transmutation", 1), ("Greater Orb of Transmutation", 44), ("Perfect Orb of Transmutation", 70)],
        "augment": [("Orb of Augmentation", 1), ("Greater Orb of Augmentation", 44), ("Perfect Orb of Augmentation", 70)],
        "regal": [("Regal Orb", 1), ("Greater Regal Orb", 35), ("Perfect Regal Orb", 50)],
        "exalt": [("Exalted Orb", 1), ("Greater Exalted Orb", 35), ("Perfect Exalted Orb", 50)],
        "chaos": [("Chaos Orb", 1), ("Greater Chaos Orb", 35), ("Perfect Chaos Orb", 50)]}
SIDES = {0: "", PREFIX: "Sinistral", SUFFIX: "Dextral"}

# desecration: the bone depends on the kind of item; Gnawed is only for items up to level 64, Ancient gives modifiers
# from level 40
BONES = {"weapon": "Jawbone", "armour": "Rib", "jewellery": "Collarbone"}
GNAWED_MAX_ILVL, ANCIENT_LEVEL, EXCLUSIVE_ILVL = 64, 40, 65
# how many of the three options are special modifiers (Craft of Exile)
EXCLUSIVE_COUNT = ((1, 0.80), (2, 0.15), (3, 0.05))
LORD_OMENS = {"Amanamu": "Omen of the Liege", "Ulaman": "Omen of the Sovereign", "Kurgal": "Omen of the Blackblooded"}

# Forgemark: (name, minimum modifier level, maximum item level)
FORGE = {"weapon": (("Crimson Iron", 1, 64), ("Sanguine Iron", 35, 100), ("Sovereign Iron", 50, 100)),
         "armour": (("Scarlet Hide", 1, 64), ("Incurable Hide", 35, 100), ("Undying Hide", 50, 100)),
         "jewellery": (("Vermilion Gold", 1, 64), ("Auric Gold", 35, 100), ("Eternal Gold", 50, 100))}
BLOODVIAL_ILVL = 65

# catalyst -> tag of the modifiers it helps; Omen of Catalysing Exaltation consumes all the quality
CATALYSTS = {"Flesh Catalyst": "life", "Neural Catalyst": "mana", "Carapace Catalyst": "defences",
             "Uul-Netol's Catalyst": "physical", "Xoph's Catalyst": "fire", "Tul's Catalyst": "cold",
             "Esh's Catalyst": "lightning", "Chayula's Catalyst": "chaos", "Reaver Catalyst": "attack",
             "Sibilant Catalyst": "caster", "Skittering Catalyst": "speed", "Adaptive Catalyst": "attribute",
             "Necrotic Catalyst": "minion"}
# these no longer drop: if there is no price, there is no point in mentioning them
GONE = {f"Omen of {side} {what}" for side in ("Sinistral", "Dextral") for what in ("Alchemy", "Coronation")}
# a flux turns a random one of the two other resistances into its own; the tier stays the same
FLUX = {"Blazing Flux": "+#% to Fire Resistance", "Chilling Flux": "+#% to Cold Resistance", "Crackling Flux": "+#% to Lightning Resistance"}
CRAFT_RUNE = "Astrid's Creativity"               # a rune: the item may have one more crafted modifier
# how many times the weight of tagged modifiers grows at 20% quality (measured by Prohibited Library)
CATALYST_BOOST = 5.0


@dataclass(frozen=True, slots=True)
class Want:
    """A wanted modifier: a database line and the level of the lowest tier that will do."""

    line: Line
    level: int
    optional: bool = False                       # not a target but a junk modifier we track: it occupies its family
    quality: int = 0                             # the % to raise quality to with a catalyst at the very end


@dataclass(frozen=True, slots=True)
class State:
    rarity: int
    status: tuple[int, ...]                      # per wanted modifier: MISSING | HIT | LOW
    junk: tuple[int, int]                        # junk prefixes, suffixes
    crafted: int = NOWHERE
    desecrated: int = NOWHERE
    # places of all fractured modifiers; a single number may be passed as well
    fractured: tuple[int, ...] = ()
    # Astrid's Creativity is socketed: the first crafted modifier no longer counts
    rune: bool = False

    def __post_init__(self) -> None:
        f = self.fractured
        object.__setattr__(self, "fractured", ((f,) if f else ()) if isinstance(f, int) else tuple(sorted(f)))

    def locked(self, side: int, wants: list[Want]) -> int:
        """How many modifiers of this side are fractured."""
        return sum(p == -side or p > 0 and wants[p - 1].line.side == side for p in self.fractured)


@dataclass(frozen=True, slots=True)
class Buy:
    """A half-made item from trade: what another one like it costs and what it is."""

    name: str
    cost: float
    state: State


@dataclass(slots=True)
class Action:
    items: tuple[tuple[str, int], ...]           # what one use consumes: (currency, count)
    cost: float
    ops: tuple                                   # operators from left to right
    targets: tuple[int, ...] = ()                # Forgemark: which modifiers to mark
    work: int = 1                                # how many times longer it takes than an ordinary click
    eraser: bool = False                         # the alloy is used only to remove a modifier

    @property
    def title(self) -> str:
        return " + ".join(f"{n} × {i}" if n > 1 else i for i, n in self.items)


@dataclass(slots=True)
class Outcome:
    p: float
    state: State
    next: str                                    # what to do next ("" means done)


@dataclass(slots=True)
class Step:
    """A step of the "if everything goes well" path and why it is this one."""

    title: str
    targets: tuple[int, ...]
    before: State
    after: State
    tries: float                                 # how many times on average this step is repeated during the whole craft
    why: list[tuple] = field(default_factory=list)      # (reason, details…): the window puts them into words


@dataclass(slots=True)
class Plan:
    cost: float                                  # average, Ex
    median: float = 0.0
    p90: float = 0.0
    start: State | None = None
    action: str = ""                             # the next step
    targets: tuple[int, ...] = ()                # which modifiers to mark in it (Forgemark)
    chance: float = 0.0                          # that it adds the wanted modifier
    outcomes: list[Outcome] = field(default_factory=list)
    usage: list[tuple[str, float, float]] = field(default_factory=list)      # (currency, count, Ex)
    steps: float = 0.0
    path: list[Step] = field(default_factory=list)
    total: float = 0.0                           # including the price of the player's time: ways are compared by it


class Unreachable(Exception):
    """No chain of available currency leads to the target."""


class TooBig(Exception):
    """Too many states: the calculation has to leave out some of the options."""


# ============================================================================ sparse matrices
class Op:
    """The operator "state -> {state: probability}", row after row; rows without entries mean it cannot be applied."""

    __slots__ = ("n", "i", "j", "p", "ptr", "valid")

    def __init__(self, n: int, i: np.ndarray, j: np.ndarray, w: np.ndarray):
        order = np.argsort(i, kind="stable")
        self.n, self.i, self.j, w = n, i[order], j[order], w[order]
        total = np.bincount(self.i, w, n)
        self.valid = total > 0
        self.p = w / total[self.i] if len(w) else w
        self.ptr = np.concatenate(([0], np.cumsum(np.bincount(self.i, minlength=n)))).astype(np.int64)

    def __call__(self, v: np.ndarray) -> np.ndarray:
        out = np.bincount(self.i, self.p * v[self.j], self.n)
        out[~self.valid] = BIG
        return np.minimum(out, BIG)

    def expand(self, i: np.ndarray, j: np.ndarray, p: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Continue the entries (i -> j, p) with one more application of this operator."""
        size = self.ptr[j + 1] - self.ptr[j]
        rep = np.repeat(np.arange(len(j)), size)
        at = np.arange(len(rep)) - np.repeat(np.cumsum(size) - size, size) + self.ptr[j][rep]
        return i[rep], self.j[at], p[rep] * self.p[at]


def _merge(n: int, i: np.ndarray, j: np.ndarray, p: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    key, back = np.unique(i.astype(np.int64) * n + j, return_inverse=True)
    return key // n, key % n, np.bincount(back, p, len(key))


DENSE = 2000


def linear_solve(n: int, i: np.ndarray, j: np.ndarray, p: np.ndarray, rhs: np.ndarray, x0: np.ndarray | None = None,
                 tol: float = 1e-9) -> np.ndarray:
    """(I − P)·x = rhs. Small systems are solved directly, large ones with GMRES: the matrix has a few "slow"
    directions (starting over), and the method removes them in tens of steps."""
    if n <= DENSE:
        a = np.eye(n)
        np.subtract.at(a, (i, j), p)
        return np.linalg.solve(a, rhs)
    own = i == j
    diag = 1.0 - np.bincount(i[own], p[own], n)
    i, j, p = i[~own], j[~own], p[~own]
    p, rhs = p / diag[i], rhs / diag

    def mul(x):
        return x - np.bincount(i, p * x[j], n)
    x = rhs.copy() if x0 is None else x0.copy()
    goal = tol * max(np.linalg.norm(rhs), 1e-300)
    m = 60
    for _ in range(60):
        r = rhs - mul(x)
        beta = np.linalg.norm(r)
        if beta <= goal:
            return x
        q = np.zeros((m + 1, n))
        h = np.zeros((m + 1, m))
        q[0] = r / beta
        k = m
        for c in range(m):
            w = mul(q[c])
            for _twice in range(2):              # repeated orthogonalization: otherwise precision is lost
                d = q[:c + 1] @ w
                w -= d @ q[:c + 1]
                h[:c + 1, c] += d
            h[c + 1, c] = np.linalg.norm(w)
            if h[c + 1, c] <= 1e-14 * beta:
                k = c + 1
                break
            q[c + 1] = w / h[c + 1, c]
            if c % 10 == 9:
                e = np.zeros(c + 2)
                e[0] = beta
                y, res, *_ = np.linalg.lstsq(h[:c + 2, :c + 1], e, rcond=None)
                if np.linalg.norm(h[:c + 2, :c + 1] @ y - e) <= goal:
                    k = c + 1
                    break
        e = np.zeros(k + 1)
        e[0] = beta
        y = np.linalg.lstsq(h[:k + 1, :k], e, rcond=None)[0]
        x = x + y @ q[:k]
    return x


def _reach(n: int, i: np.ndarray, j: np.ndarray, start: int) -> np.ndarray:
    """States reachable from start (a mask); entries i -> j."""
    order = np.argsort(i, kind="stable")
    j = j[order]
    ptr = np.concatenate(([0], np.cumsum(np.bincount(i, minlength=n))))
    near, front = np.zeros(n, bool), np.array([start])
    near[start] = True
    while len(front):
        size = ptr[front + 1] - ptr[front]
        to = j[np.arange(size.sum()) - np.repeat(np.cumsum(size) - size, size) + np.repeat(ptr[front], size)]
        front = np.unique(to[~near[to]])
        near[front] = True
    return near


def evaluate(n: int, i: np.ndarray, j: np.ndarray, p: np.ndarray, rhs: np.ndarray, start: int,
             x0: np.ndarray | None = None, exact: bool = True, tol: float = 1e-9) -> np.ndarray:
    """The average price of a strategy from every state. Mostly the states it leads to from the start repeat: they
    are solved exactly, and the rest flow into them, so simple iterations are enough. exact=False: the rest are
    approximate; x0 from the previous, worse strategy is an upper bound, and it stays one."""
    core = _reach(n, i, j, start)
    x = np.zeros(n) if x0 is None else x0.copy()
    at = np.cumsum(core) - 1
    own = core[i]
    x[core] = linear_solve(int(core.sum()), at[i[own]], at[j[own]], p[own], rhs[core], x[core], tol)
    rest = np.flatnonzero(~core)
    if not len(rest):
        return x
    at = np.cumsum(~core) - 1
    out = ~own
    i, j, p = at[i[out]], j[out], p[out]
    into = core[j]
    fixed = rhs[rest] + np.bincount(i[into], p[into] * x[j[into]], len(rest))
    i, j, p = i[~into], at[j[~into]], p[~into]
    y = x[rest]
    for _ in range(400 if exact else 40):
        new = fixed + np.bincount(i, p * y[j], len(rest))
        moved = np.abs(new - y).max()
        y = new
        if moved <= 1e-9 * max(1.0, np.abs(y).max()):
            break
    else:
        if exact:
            y = linear_solve(len(rest), i, j, p, fixed, y, tol)
    x[rest] = y
    return x


def allowed(tiers: list[Tier], min_level: int, ilvl: int) -> list[Tier]:
    can = [t for t in tiers if t.level <= ilvl and t.weight > 0]
    return [t for t in can if t.level >= min_level] or can[-1:]


def blockers(cls: CraftClass, wants: list[Want], ilvl: int, limits: tuple[int, int] = NORMAL_LIMITS, share: float = 0.08) -> list[Want]:
    """The most frequent junk modifier of each side that has both something to roll for and a spare slot: while it is
    on the item, it cannot roll again, and the wanted modifiers come up more often. Not all of them can be tracked:
    there would be too many states."""
    out = []
    for sd in (PREFIX, SUFFIX):
        own = [w for w in wants if w.line.side == sd and not w.optional]
        if len(own) >= limits[sd - 1] or not any(not w.line.guaranteed_only for w in own):
            continue
        fams: dict[frozenset, float] = defaultdict(float)
        lines: dict[frozenset, Line] = {}
        for l in cls.lines:
            if l.side == sd and not l.guaranteed_only and not any(w.line.families & l.families for w in wants):
                fams[l.families] += sum(t.weight for t in allowed(l.tiers, WHITTLE_POOL_LEVEL, ilvl))
                lines.setdefault(l.families, l)
        best = max(fams, key=lambda f: fams[f], default=None)
        # a family that overlaps with another one would take two places in the calculation
        if best and fams[best] >= share * sum(fams.values()) and not any(f != best and f & best for f in fams):
            out.append(Want(lines[best], 1, optional=True))
    return out


def _rung(w: Want) -> int:
    """The number of the tier from which the modifier will do."""
    return next((i for i, t in enumerate(w.line.tiers) if t.level >= w.level), len(w.line.tiers) - 1)


def flux_source(cls: CraftClass, wants: list[Want]) -> list[Want]:
    """A resistance of an unwanted element: junk, but a flux turns it into a wanted one. Only one is tracked: two
    would make the calculation four times longer."""
    own = [w for w in wants if w.line.template in FLUX.values() and not w.line.source]
    rest = [l for l in cls.lines if l.template in FLUX.values() and not l.source and all(l is not w.line for w in own)]
    if not own or not rest:
        return []
    line = rest[0]
    return [Want(line, line.tiers[min(max(map(_rung, own)), len(line.tiers) - 1)].level, optional=True)]


def side_of(target: int, wants: list[Want]) -> int:
    """Which side the modifier being marked with a Forgemark is on."""
    return wants[target - 1].line.side if target > 0 else PREFIX if target in (JUNK_P, DIRTY_P) else SUFFIX


def kind_of(cls_name: str) -> str:
    """The kind of item for bones and Forgemarks. A quiver counts as a weapon, a belt is desecrated as jewellery."""
    if cls_name in ("Rings", "Amulets", "Belts"):
        return "jewellery"
    armour = ("Body Armours", "Helmets", "Gloves", "Boots", "Tower Shields", "Crest Shields", "Targes", "Bucklers", "Foci")
    return "armour" if cls_name.split(":")[0] in armour else "weapon"


CORE = frozenset({"crafted", "desecrate", "fracture", "forge", "catalyst"})
# two Forgemarks at once; frequent junk modifiers; a resistance for the flux; a second crafted modifier
ALL = CORE | {"pairs", "block", "flux", "rune"}
_Branch = tuple[np.ndarray, np.ndarray, np.ndarray]         # row numbers, codes of the new states, weights


class Solver:
    MAX_STATES = 40_000

    def __init__(self, cls: CraftClass, wants: list[Want], ilvl: int, price: Callable[[str], float | None],
                 base_cost: float = 1.0, can_restart: bool = True, effort: float = 0.0, start: State | None = None,
                 buys: Iterable[Buy] = (), extra: Iterable[State] = (), features: frozenset[str] = ALL, max_cost: float | None = None,
                 limits: tuple[int, int] = NORMAL_LIMITS):
        """wants: the targets first, then the ``optional`` ones. limits: how many prefixes and suffixes the base has.
        start: an item to start from besides a white base; extra: more items whose price is needed. effort: how many
        Ex one action is worth to the player; without it thousands of clicks with the cheapest currency always win.
        It affects the choice of strategy and is not part of the displayed price. max_cost: actions above it are
        certainly not needed (it is cheaper to start over)."""
        # only the end of the list can be dropped: frequent junk modifiers first, then the resistance for the flux
        self.dropped = [w for w in wants if w.optional and "block" not in features and not ("flux" in features and w.line.template in FLUX.values())]
        self.wants = wants = [w for w in wants if w not in self.dropped]
        self.cls, self.ilvl, self.price, self.limits = cls, ilvl, price, limits
        self.base_cost = max(base_cost, 0.01)
        self.effort = max(effort, 0.0)
        self.can_restart = can_restart
        self.features = features
        self.buys = tuple(buys)
        self.max_cost = max_cost
        self.kind = kind_of(cls.name)
        self.missing_prices: set[str] = set()
        self.sockets = self.kind != "jewellery" and cls.name not in ("Belts", "Quivers")
        self._check()
        n = self.n = len(wants)
        self.goals = [k for k, w in enumerate(wants) if not w.optional]
        self.C, self.D = n + 3, n + 4                    # columns: where the crafted and the desecrated modifier are
        # mask of fractured ones from wants; L + side is how many junk ones are fractured
        self.F, self.L = n + 5, n + 5
        self.R = n + 8                                   # whether the rune for a second crafted modifier is socketed
        self.on = {sd: [k for k, w in enumerate(wants) if w.line.side == sd] for sd in (PREFIX, SUFFIX)}
        self.need = {sd: sum(not wants[k].optional for k in self.on[sd]) for sd in (PREFIX, SUFFIX)}
        self.caps = {sd: np.array([0, max(0, limits[sd - 1] - 2), limits[sd - 1], 0]) for sd in (PREFIX, SUFFIX)}
        base = np.array([4] + [3] * n + [7, 7] + [n + 6] * 2 + [1 << n, 7, 7, 2], dtype=np.int64)
        self.base = base
        self.radix = np.concatenate(([1], np.cumprod(base[:-1]))).astype(np.int64)
        self._pools: dict[tuple, dict] = {}
        self._fns: dict[tuple, Callable] = {}
        self._ops: dict[tuple, Op] = {}
        self.actions = self._actions()
        starts = [State(NORMAL, (MISSING,) * n, (0, 0))] if self.can_restart or start is None else []
        self._explore([self.encode(s) for s in starts + ([start] if start else []) + [b.state for b in self.buys] + list(extra)])

    def _check(self) -> None:
        goals = [w for w in self.wants if not w.optional]
        for a, b in itertools.combinations(goals, 2):
            if a.line.families & b.line.families:
                raise ValueError(f"«{a.line.template}» and «{b.line.template}» cannot be on one item")
        for side, word in ((PREFIX, "prefixes"), (SUFFIX, "suffixes")):
            if sum(w.line.side == side for w in goals) > self.limits[side - 1]:
                raise ValueError(f"No room for these {word}: an item has at most {self.limits[side - 1]}")
        for source, word in (("essence", "crafted (essence or alloy)"), ("desecrated", "desecrated"),
                             ("bloodmark", "Bloodmark")):
            if sum(w.line.source == source for w in goals) > (2 if source == "essence" and self.sockets and "rune" in self.features else 1):
                raise ValueError(f"An item can have only one {word} modifier")
        for w in goals:
            if not w.line.guaranteed_only and w.level > self.ilvl:
                raise ValueError(f"«{w.line.template}»: this tier needs item level {w.level}")

    # --- state encoding --------------------------------------------------------------------
    def _pos(self, p: int) -> int:
        return p if p >= 0 else self.n - p

    def fit(self, s: State) -> State:
        """The state in terms of this solver's modifiers: it may not track the frequent junk ones."""
        n, extra = self.n, s.status[self.n:]
        if len(s.status) < n:
            return replace(s, status=s.status + (MISSING,) * (n - len(s.status)))
        if not extra:
            return s
        at = lambda p: -self.dropped[p - n - 1].line.side if p > n else p  # noqa: E731
        junk = [s.junk[sd - 1] + sum(x != MISSING and w.line.side == sd for w, x in zip(self.dropped, extra)) for sd in (PREFIX, SUFFIX)]
        crafted = LOCKED_JUNK if s.crafted > n and s.crafted in s.fractured else at(s.crafted)
        return State(s.rarity, s.status[:n], (junk[0], junk[1]), crafted, at(s.desecrated), tuple(at(p) for p in s.fractured), s.rune)

    def encode(self, s: State) -> int:
        s = self.fit(s)
        locks = [sum(1 << p - 1 for p in s.fractured if p > 0), *(s.fractured.count(-sd) for sd in (PREFIX, SUFFIX))]
        row = [s.rarity, *s.status, *s.junk, self._pos(s.crafted), self._pos(s.desecrated), *locks, int(s.rune)]
        return int(np.array(row, dtype=np.int64) @ self.radix)

    def _decode(self, codes: np.ndarray) -> np.ndarray:
        return (codes[:, None] // self.radix) % self.base

    def state(self, i: int) -> State:
        row = [int(x) for x in self._decode(self.codes[i:i + 1])[0]]
        n = self.n
        pos = [p if p <= n else n - p for p in row[n + 3:n + 5]]
        locks = [k + 1 for k in range(n) if row[self.F] >> k & 1] + [JUNK_P] * row[self.L + 1] + [JUNK_S] * row[self.L + 2]
        return State(row[0], tuple(row[1:n + 1]), (row[n + 1], row[n + 2]), *pos, tuple(locks), bool(row[self.R]))

    def find(self, s: State) -> int | None:
        code = self.encode(s)
        i = int(np.searchsorted(self.codes, code))
        return i if i < len(self.codes) and self.codes[i] == code else None

    def _is_goal(self, x: np.ndarray) -> np.ndarray:
        return ((x[:, 0] == MAGIC) | (x[:, 0] == RARE)) & (x[:, [k + 1 for k in self.goals]] == HIT).all(axis=1)

    def _used(self, x: np.ndarray, side: int) -> np.ndarray:
        return x[:, self.n + side] + (x[:, [k + 1 for k in self.on[side]]] != MISSING).sum(axis=1)

    def _room(self, x: np.ndarray, side: int) -> np.ndarray:
        return self._used(x, side) < self.caps[side][x[:, 0]]

    # --- fractured modifiers ---------------------------------------------------------------
    def _is_locked(self, x: np.ndarray, k: int) -> np.ndarray:
        return x[:, self.F] >> k & 1 == 1

    def _locks(self, x: np.ndarray) -> np.ndarray:
        """How many are fractured in total."""
        return sum((x[:, self.F] >> k & 1 for k in range(self.n)), x[:, self.L + 1] + x[:, self.L + 2])

    def _spoils(self, x: np.ndarray, sd: int) -> np.ndarray:
        """Fracture one more junk modifier on this side and there is no room left for the wanted ones."""
        idle = sum((x[:, self.F] >> k & 1 for k in self.on[sd] if self.wants[k].optional), x[:, self.L + sd])
        return self.need[sd] > self.limits[sd - 1] - idle - 1

    def _marked(self, x: np.ndarray) -> np.ndarray:
        """The item has the Essence of the Abyss mark."""
        return (x[:, self.C] == self.n + 3) | (x[:, self.C] == self.n + 4)

    # --- modifier pool ----------------------------------------------------------------
    def pool(self, min_level: int, boost: str = "") -> dict:
        """Weights at the given minimum level: for the wanted modifiers (hit, low tier) and for the junk ones. boost:
        a catalyst tag, such modifiers roll more often."""
        if (min_level, boost) in self._pools:
            return self._pools[min_level, boost]
        hit, low = [0.0] * len(self.wants), [0.0] * len(self.wants)
        fam: dict[int, dict] = {PREFIX: defaultdict(float), SUFFIX: defaultdict(float)}
        levels: list[tuple[int, float]] = []
        for l in self.cls.lines:
            if l.guaranteed_only:
                continue
            # a modifier of the same family on the other side is simply junk: it does not take the wanted one's place
            k = next((i for i, w in enumerate(self.wants) if w.line.families & l.families and w.line.side == l.side), None)
            for t in allowed(l.tiers, min_level, self.ilvl):
                w = t.weight * (CATALYST_BOOST if boost and boost in l.tags else 1.0)
                if k is None:
                    fam[l.side][l.families] += w
                    levels.append((t.level, w))
                elif self.wants[k].optional:
                    (hit if t.level >= self.wants[k].level else low)[k] += w
                elif l is self.wants[k].line:
                    if t.level >= self.wants[k].level:
                        hit[k] += w
                    else:
                        low[k] += w
                else:
                    low[k] += w                  # another modifier of the same family: takes the wanted one's place
        junk = {}
        for side, f in fam.items():
            total = sum(f.values())
            junk[side] = (total, sum(w * w for w in f.values()) / total if total else 0.0)
        self._pools[min_level, boost] = p = {"hit": hit, "low": low, "junk": junk, "levels": levels, "families": fam}
        return p

    # --- operators: which rows -> which new codes, with what weight ---------------------------
    @staticmethod
    def _branch(mask: np.ndarray, codes: np.ndarray, delta, weight) -> _Branch:
        rows = np.flatnonzero(mask)
        pick = lambda a: a[rows] if isinstance(a, np.ndarray) else np.full(len(rows), a)  # noqa: E731
        return rows, codes[rows] + pick(delta), pick(weight).astype(float)

    def _op(self, key: tuple, fn: Callable[[np.ndarray, np.ndarray], list[_Branch]]) -> tuple:
        self._fns.setdefault(key, fn)
        return key

    def add(self, min_level: int, side: int = 0, boost: str = "") -> tuple:
        """Add a random modifier (side: prefix only / suffix only)."""
        pool = self.pool(min_level, boost)

        def fn(x, codes):
            out = []
            for sd in (PREFIX, SUFFIX):
                if side in (0, sd):
                    out += self._draw(x, codes, self._room(x, sd), pool, sd)
            return out
        return self._op(("add", min_level, side, boost), fn)

    def _draw(self, x, codes, room, pool, sd, share=1.0) -> list[_Branch]:
        out = []
        for k in self.on[sd]:
            free = room & (x[:, k + 1] == MISSING)
            for value, weight in ((HIT, pool["hit"][k]), (LOW, pool["low"][k])):
                if weight:
                    out.append(self._branch(free, codes, value * self.radix[k + 1], weight * share))
        total, one = pool["junk"][sd]
        rest = total - one * x[:, self.n + sd]
        out.append(self._branch(room & (rest > 0), codes, self.radix[self.n + sd], rest * share))
        return out

    def _removable(self, x: np.ndarray, side: int = 0) -> list[tuple[np.ndarray, np.ndarray, np.ndarray, int]]:
        """What can be removed: (where it is possible, code change, how many such modifiers, number of the wanted
        modifier or -1)."""
        out = []
        n, rad = self.n, self.radix
        c, d = x[:, self.C], x[:, self.D]
        for k, w in enumerate(self.wants):
            if side not in (0, w.line.side):
                continue
            delta = -x[:, k + 1] * rad[k + 1] - np.where(c == k + 1, c * rad[self.C], 0) - np.where(d == k + 1, d * rad[self.D], 0)
            out.append(((x[:, k + 1] != MISSING) & ~self._is_locked(x, k), delta, np.ones(len(x)), k))
        for sd in (PREFIX, SUFFIX):
            if side not in (0, sd):
                continue
            j = x[:, n + sd] - x[:, self.L + sd]
            own_c = np.minimum(np.maximum(j, 0), (c == n + sd) | (c == n + 2 + sd))
            own_d = np.minimum(np.maximum(j - own_c, 0), d == n + sd)
            plain = j - own_c - own_d
            one = -rad[n + sd]
            out += [(own_c > 0, one - c * rad[self.C], own_c.astype(float), -1),
                    (own_d > 0, one - d * rad[self.D], own_d.astype(float), -1),
                    (plain > 0, np.full(len(x), one), plain.astype(float), -1)]
        return out

    def remove(self, side: int = 0) -> tuple:
        def fn(x, codes):
            live = (x[:, 0] == MAGIC) | (x[:, 0] == RARE)
            return [self._branch(live & m, codes, delta, w) for m, delta, w, _ in self._removable(x, side)]
        return self._op(("remove", side), fn)

    def cleanse(self) -> tuple:
        """Omen of Light: only the desecrated modifier is removed."""
        def fn(x, codes):
            d, n = x[:, self.D], self.n
            delta = -d * self.radix[self.D]
            out = [self._branch(d == k + 1, codes, delta - x[:, k + 1] * self.radix[k + 1], 1.0) for k in range(n)]
            return out + [self._branch(d == n + sd, codes, delta - self.radix[n + sd], 1.0) for sd in (PREFIX, SUFFIX)]
        return self._op(("cleanse",), fn)

    def whittle(self) -> tuple:
        """Omen of Whittling: the modifier with the lowest level is removed."""
        levels = self.pool(WHITTLE_POOL_LEVEL)["levels"]
        total = sum(w for _, w in levels) or 1.0
        below = np.array([sum(w for lv, w in levels if lv < want.level) / total for want in self.wants] + [1.0])

        def fn(x, codes):
            rare, n = x[:, 0] == RARE, self.n
            marked = self._marked(x)                                 # a mark without a level goes first
            # the level of a tracked junk modifier is unknown: it is the same as the other junk
            rem = [(m, delta, w, -1 if k >= 0 and self.wants[k].optional else k) for m, delta, w, k in self._removable(x)]
            hit = {k: m & (x[:, k + 1] == HIT) for m, _, _, k in rem if k >= 0}
            level = np.full((len(x), n + 1), 10_000.0)
            for k, m in hit.items():
                level[m, k] = self.wants[k].level
            # there are no wanted modifiers: a junk one will be removed
            level[:, n] = 9_999.0
            weakest = level.argmin(axis=1)
            bad = [(m & ~hit[k] if k >= 0 else m, delta, w, k) for m, delta, w, k in rem]
            count = sum(np.where(m, w, 0.0) for m, _, w, _ in bad)
            p_bad = np.where(count > 0, 1 - (1 - below[weakest]) ** count, 0.0)
            out = []
            for m, delta, w, k in bad:
                share = np.where(count > 0, w / np.maximum(count, 1) * p_bad, 0.0)
                out.append(self._branch(rare & m & ~marked & (share > 0), codes, delta, share))
            for m, delta, w, k in rem:
                if k in hit:
                    out.append(self._branch(rare & hit[k] & (weakest == k) & ~marked & (p_bad < 1), codes, delta, 1 - p_bad))
            for sd in (PREFIX, SUFFIX):
                here = rare & (x[:, self.C] == n + 2 + sd)
                out.append(self._branch(here, codes, -self.radix[n + sd] - x[:, self.C] * self.radix[self.C], 1.0))
            return out
        return self._op(("whittle",), fn)

    def become(self, src: tuple[int, ...], rarity: int, clear: bool = False) -> tuple:
        """Change the rarity (Regal, essence); clear: the modifiers disappear (Alchemy, a new base)."""
        def fn(x, codes):
            delta = -codes + rarity if clear else rarity - x[:, 0]
            return [self._branch(np.isin(x[:, 0], src), codes, delta, 1.0)]
        return self._op(("become", src, rarity, clear), fn)

    def goto(self, name: str, s: State) -> tuple:
        code = self.encode(s)
        return self._op(("goto", name), lambda x, codes: [self._branch(np.ones(len(x), bool), codes, code - codes, 1.0)])

    def _place(self, x, o) -> tuple[np.ndarray, int, int]:
        """A guaranteed modifier on an item: (where the family allows it, code change without the mark, position)."""
        sd, fam, tpl, level = o
        for k, w in enumerate(self.wants):
            if w.line.families & fam:
                if w.line.side != sd:
                    return np.zeros(len(x), bool), 0, 0
                good = (w.optional or w.line.template == tpl) and level >= w.level
                return x[:, k + 1] == MISSING, (HIT if good else LOW) * self.radix[k + 1], k + 1
        return np.ones(len(x), bool), int(self.radix[self.n + sd]), self.n + sd + (2 if MARK in tpl else 0)

    def guarantee(self, g, side: int = 0) -> tuple:
        """An essence or an alloy. The modifier is crafted, and an item can have only one of those. First the
        modifier is chosen, then an old one is removed: if there is no room on the needed side, it is removed from
        that side. Essence of the Breach adds a modifier that is already fractured; other fractured ones do not get
        in its way."""
        def fn(x, codes):
            ready = (x[:, 0] == RARE) & (x[:, self.C] == NOWHERE)
            if any(MARK in o[2] for o in g.outcomes):
                ready &= x[:, self.D] == NOWHERE
            out: list[_Branch] = []
            for o in g.outcomes:
                sd = o[0]
                fits, delta, pos = self._place(x, o)
                if g.fractures and pos > self.n:
                    delta, pos = delta + self.radix[self.L + sd], self._pos(LOCKED_JUNK)
                elif g.fractures and pos:
                    delta = delta + (self.radix[self.F] << pos - 1)
                delta = delta + pos * self.radix[self.C]
                room = self._room(x, sd)
                if not g.removes:
                    out.append(self._branch(ready & fits & room, codes, delta, 1.0))
                    continue
                for full in (False, True):
                    frm = sd if full else side
                    if full and side not in (0, sd):
                        continue
                    rem = self._removable(x, frm)
                    count = sum(np.where(m, w, 0.0) for m, _, w, _ in rem)
                    here = ready & fits & (~room if full else room) & (count > 0)
                    for m, d, w, _ in rem:
                        out.append(self._branch(here & m, codes, d + delta, w / np.maximum(count, 1)))
            return out
        return self._op(("guarantee", g.name, side), fn)

    # --- desecration -------------------------------------------------------------------------
    def make_room(self, side: int = 0) -> tuple:
        """A bone on a full item first removes a random modifier (with a side omen, from that side)."""
        def fn(x, codes):
            ready = (x[:, 0] == RARE) & (x[:, self.D] == NOWHERE)
            room = self._marked(x)
            for sd in (PREFIX, SUFFIX):
                if side in (0, sd):
                    room |= self._room(x, sd)
            out = [self._branch(ready & room, codes, 0, 1.0)]
            return out + [self._branch(ready & ~room & m, codes, delta, w) for m, delta, w, _ in self._removable(x, side)]
        return self._op(("room", side), fn)

    def _priority(self, level: int, sd: int, lord: str = "") -> list[int]:
        """What to take in the Well of Souls on this side: first the wanted modifiers that are harder to get
        otherwise; then, if nothing is wanted, the junk one being tracked: it either becomes a wanted resistance or
        cannot roll a second time."""
        hit = self.pool(level)["hit"]
        exclusive = [l for s, who, l in self.cls.exclusive if s == sd and who == (lord or who)]
        can = [k for k in self.on[sd] if (hit[k] or self.ilvl >= EXCLUSIVE_ILVL and any(self.wants[k].line is l for l in exclusive))]
        return sorted(can, key=lambda k: (self.wants[k].optional, k if self.wants[k].optional else self.wants[k].line.source != "desecrated", hit[k]))

    def _reveal_odds(self, level: int, sd: int, lord: str, taken: tuple[int, ...], junk: int) -> dict[int, float]:
        """The chance that of the three offered options the wanted modifier k is the one to take. The options come
        from different families, so the triples are enumerated exactly. taken: which wanted modifiers are already
        there; junk: how many junk ones are on this side."""
        key = ("odds", level, sd, lord, taken, junk)
        if key in self._pools:
            return self._pools[key]
        pool, order = self.pool(level), [k for k in self._priority(level, sd, lord) if k not in taken]
        total, one = pool["junk"][sd]
        free = [k for k in self.on[sd] if k not in taken and pool["hit"][k] + pool["low"][k] > 0]
        w = np.array([pool["hit"][k] + pool["low"][k] for k in free]
                     + [x * max(0.0, 1 - one * junk / total) for x in pool["families"][sd].values()])
        good = np.array([pool["hit"][k] / (pool["hit"][k] + pool["low"][k]) for k in free] + [0.0] * (len(w) - len(free)))
        exclusive = [(l, who) for s, who, l in self.cls.exclusive if s == sd] if self.ilvl >= EXCLUSIVE_ILVL else []
        own = sum(who == lord for _, who in exclusive)
        out = dict.fromkeys(order, 0.0)
        for count, chance in EXCLUSIVE_COUNT if exclusive else ((0, 1.0),):
            m = min(count, len(exclusive))
            left = 1.0                           # the chance that the special wanted modifier was not shown
            for k in order:
                who = next((x for l, x in exclusive if l is self.wants[k].line), None)
                if who is not None:
                    first = (1 / own if who == lord else 0.0) if lord and own else 1 / len(exclusive)
                    q = min(1.0, first + (1 - first) * (m - 1) / max(1, len(exclusive) - 1))
                    out[k] += chance * left * q
                    left *= 1 - q
            seen, bad = np.ones(1), []           # probability of every sequence of families
            for _ in range(min(3 - m, int((w > 0).sum()))):
                used = np.zeros(seen.shape + (len(w),))
                for ax in range(seen.ndim if bad else 0):
                    used += np.eye(len(w)).reshape([len(w) if d in (ax, seen.ndim) else 1 for d in range(seen.ndim + 1)])
                rest = np.where(used > 0, 0.0, w)
                norm = rest.sum(axis=-1, keepdims=True)
                step = seen[..., None] * np.divide(rest, norm, out=np.zeros_like(rest), where=norm > 0)
                seen, bad = (step if bad else step[0]), bad + [None]
            better = np.zeros(len(w))            # modifiers we would take earlier
            for k in order:
                if k not in free:
                    continue
                f = free.index(k)
                p = seen
                for ax in range(len(bad)):
                    p = p * (1 - better).reshape([len(w) if d == ax else 1 for d in range(seen.ndim)])
                shown = sum(float(p.take(f, axis=ax).sum()) for ax in range(len(bad)))
                out[k] += chance * left * shown * good[f]
                better[f] = good[f]
        self._pools[key] = out
        return out

    def reveal(self, level: int, side: int, lord: str = "", echoes: bool = False) -> tuple:
        """Well of Souls: choose one of three modifiers. If none is wanted, take a junk one (a low tier of the wanted
        one would take its place). echoes is Omen of Abyssal Echoes: if nothing wanted was shown, there is one more
        triple."""
        def fn(x, codes):
            n, c, rad = self.n, x[:, self.C], self.radix
            ready = (x[:, 0] == RARE) & (x[:, self.D] == NOWHERE)
            room = {sd: self._room(x, sd) for sd in (PREFIX, SUFFIX)}
            half = np.where(room[PREFIX] & room[SUFFIX] & (side == 0), 0.5, 1.0)
            out: list[_Branch] = []
            for sd in (PREFIX, SUFFIX):
                # the Essence of the Abyss mark gives its place to the desecrated modifier and frees the crafted slot
                here, there = n + 2 + sd, n + 5 - sd
                cases = []
                if side in (0, sd):
                    cases = [(ready & room[sd] & ~self._marked(x), 0, half),
                             (ready & (c == here), -rad[n + sd] - here * rad[self.C], np.ones(len(x)))]
                if side == sd:
                    cases.append((ready & (c == there) & room[sd], -rad[n + 3 - sd] - there * rad[self.C], np.ones(len(x))))
                if not any(m.any() for m, _, _ in cases):
                    continue
                own = [k + 1 for k in self.on[sd]]
                kinds = (x[:, own] != MISSING) @ (1 << np.arange(len(own))) * 8 + x[:, n + sd] - (c == here)
                odds = {k: np.zeros(len(x)) for k in self._priority(level, sd, lord)}
                for kind in np.unique(kinds):
                    taken = tuple(k for b, k in enumerate(self.on[sd]) if kind >> 3 + b & 1)
                    for k, p in self._reveal_odds(level, sd, lord, taken, int(kind & 7)).items():
                        odds[k][kinds == kind] = p
                # Omen of Abyssal Echoes is used when nothing wanted is offered; a junk modifier of choice is then taken
                # from the second triple
                left = 1 - sum((p for k, p in odds.items() if not self.wants[k].optional), np.zeros(len(x)))
                rest = 1 - sum(odds.values(), np.zeros(len(x)))
                for mask, delta, w in cases:
                    for k, p in odds.items():
                        again = 1.0 if not echoes else left if self.wants[k].optional else 1 + left
                        out.append(self._branch(mask & (p > 0), codes, delta + HIT * rad[k + 1] + (k + 1) * rad[self.D], w * p * again))
                    out.append(self._branch(mask, codes, delta + rad[n + sd] + (n + sd) * rad[self.D],
                                            w * np.maximum(rest, 0) * (left if echoes else 1.0)))
            return out
        return self._op(("reveal", level, side, lord, echoes), fn)

    # --- fracturing ----------------------------------------------------------------------------
    def _lock(self, x: np.ndarray, codes: np.ndarray, mask: np.ndarray, delta, weight, sd: int, k: int = -1) -> list[_Branch]:
        """Fracture a junk modifier (k is a tracked one): acceptable if there is enough room for the wanted ones on
        this side."""
        spoiled = self._spoils(x, sd)
        own = self.radix[self.F] << k if k >= 0 else self.radix[self.L + sd]
        return [self._branch(mask & spoiled, codes, SCRAP - codes, weight), self._branch(mask & ~spoiled, codes, delta + own, weight)]

    def fracture(self) -> tuple:
        """Fracturing Orb: a random one of the modifiers that can be fractured, at least four of them; the desecrated
        one does not count."""
        def fn(x, codes):
            n, c, d, rad = self.n, x[:, self.C], x[:, self.D], self.radix
            ready = (x[:, 0] == RARE) & (self._locks(x) == 0)
            wants = [(x[:, k + 1] != MISSING) & (d != k + 1) for k in range(n)]
            junk = {sd: x[:, n + sd] - (d == n + sd) for sd in (PREFIX, SUFFIX)}
            ready &= sum(m.astype(int) for m in wants) + junk[PREFIX] + junk[SUFFIX] >= 4
            out = []
            for k, m in enumerate(wants):
                if self.wants[k].optional:
                    out += self._lock(x, codes, ready & m, 0, 1.0, self.wants[k].line.side, k)
                    continue
                out.append(self._branch(ready & m & (x[:, k + 1] == HIT), codes, rad[self.F] << k, 1.0))
                out.append(self._branch(ready & m & (x[:, k + 1] == LOW), codes, SCRAP - codes, 1.0))
            for sd in (PREFIX, SUFFIX):
                crafted = (c == n + sd) | (c == n + 2 + sd)
                plain = junk[sd] - crafted
                out += self._lock(x, codes, ready & (plain > 0), 0, plain, sd)
                out += self._lock(x, codes, ready & crafted, (self._pos(LOCKED_JUNK) - c) * rad[self.C], 1.0, sd)
            return out
        return self._op(("fracture",), fn)

    def forge(self, level: int, target: int, vial: str = "", again: bool = False) -> tuple:
        """Forgemark: the chosen modifier turns into a random fractured one of the same side. target: JUNK_P / JUNK_S
        is junk, DIRTY_P / DIRTY_S is desecrated junk (after that a bone can be used again), k + 1 is a low tier of a
        wanted modifier or a tracked junk one. vial: Bloodvial, with its own list of modifiers. again: the second
        Forgemark of the same reforge."""
        sd = side_of(target, self.wants)

        def fn(x, codes):
            n, c, d, rad = self.n, x[:, self.C], x[:, self.D], self.radix
            ready = (x[:, 0] == RARE) & (self._locks(x) == (1 if again else 0))
            if target in (DIRTY_P, DIRTY_S):
                ready &= d == n + sd
                delta = -rad[n + sd] - d * rad[self.D]
                junk_left = x[:, n + sd] - 1
            elif target < 0:
                plain = x[:, n + sd] - x[:, self.L + sd] - ((c == n + sd) | (c == n + 2 + sd)) - (d == n + sd)
                ready &= plain > 0
                delta = -rad[n + sd]
                junk_left = x[:, n + sd] - 1
            else:
                bad = x[:, target] != MISSING if self.wants[target - 1].optional else x[:, target] == LOW
                ready &= bad & (c != target) & ~self._is_locked(x, target - 1)
                delta = -x[:, target] * rad[target] - np.where(d == target, d * rad[self.D], 0)
                junk_left = x[:, n + sd]
            out = [self._branch(x[:, 0] == SCRAP, codes, 0, 1.0)] if again else []
            if vial:
                own = [l for l in self.cls.lines if l.source == "bloodmark" and vial in l.lords]
                good = 0
                for k in self.on[sd]:
                    if any(l is self.wants[k].line for l in own):
                        good += 1
                        out.append(self._branch(ready & (x[:, k + 1] == MISSING), codes,
                                                delta + HIT * rad[k + 1] + (rad[self.F] << k), 1.0))
                rest = np.full(len(x), float(len(own) - good))
            else:
                pool = self.pool(level)
                for k in self.on[sd]:
                    free = ready & ((x[:, k + 1] == MISSING) | (target == k + 1))
                    if self.wants[k].optional:
                        for value, weight in ((HIT, pool["hit"][k]), (LOW, pool["low"][k])):
                            if weight:
                                out += self._lock(x, codes, free, delta + value * rad[k + 1], weight, sd, k)
                        continue
                    if pool["hit"][k]:
                        out.append(self._branch(free, codes, delta + HIT * rad[k + 1] + (rad[self.F] << k), pool["hit"][k]))
                    if pool["low"][k]:
                        out.append(self._branch(free, codes, SCRAP - codes, pool["low"][k]))
                total, one = pool["junk"][sd]
                rest = total - one * junk_left
            return out + self._lock(x, codes, ready & (rest > 0), delta + rad[n + sd], rest, sd)
        return self._op(("forge", level, target, vial, again), fn)

    # --- fluxes and the rune -------------------------------------------------------------------
    def flux(self, name: str) -> tuple:
        """A flux: a random one of the other elements' resistances becomes this one. An item never has two identical
        ones."""
        at = {t: k for k, w in enumerate(self.wants) for t in FLUX.values() if w.line.template == t and not w.line.source}
        dst = at[FLUX[name]]

        def fn(x, codes):
            rad, c, d = self.radix, x[:, self.C], x[:, self.D]
            ready = ((x[:, 0] == MAGIC) | (x[:, 0] == RARE)) & (x[:, dst + 1] == MISSING)
            out = []
            for src in at.values():
                if src == dst:
                    continue
                have, need = _rung(self.wants[src]), _rung(self.wants[dst])
                can = [(i, t.weight) for i, t in enumerate(self.wants[src].line.tiers) if i >= have and t.level <= self.ilvl]
                good = sum(w for i, w in can if i >= need) / (sum(w for _, w in can) or 1.0) if need > have else 1.0
                move = np.where(c == src + 1, (dst - src) * rad[self.C], 0) + np.where(d == src + 1, (dst - src) * rad[self.D], 0)
                delta = move - x[:, src + 1] * rad[src + 1]
                free = ready & ~self._is_locked(x, src)
                out += [self._branch(free & (x[:, src + 1] == HIT), codes, delta + HIT * rad[dst + 1], good),
                        self._branch(free & (x[:, src + 1] == LOW), codes, delta + LOW * rad[dst + 1], 1.0)]
                if good < 1:
                    out.append(self._branch(free & (x[:, src + 1] == HIT), codes, delta + LOW * rad[dst + 1], 1 - good))
            return out
        return self._op(("flux", name), fn)

    def craft_rune(self) -> tuple:
        """Astrid's Creativity: there may be two crafted modifiers. The first one no longer gets in the way, so we
        forget about it."""
        def fn(x, codes):
            c = x[:, self.C]
            ready = (x[:, 0] == RARE) & (x[:, self.R] == 0) & (c != NOWHERE) & (c <= self.n + 2)
            return [self._branch(ready, codes, self.radix[self.R] - c * self.radix[self.C], 1.0)]
        return self._op(("rune",), fn)

    # --- actions --------------------------------------------------------------------------
    def _actions(self) -> list[Action]:
        out: list[Action] = []
        feats = self.features

        def act(items, *ops: Callable[[], tuple], targets: tuple[int, ...] = (), eraser: bool = False) -> None:
            items = tuple((i, 1) if isinstance(i, str) else i for i in items if i)
            prices = [self.price(i) for i, _ in items]
            if any(p is None or p <= 0 for p in prices):
                self.missing_prices.update(i for (i, _), p in zip(items, prices) if (p is None or p <= 0) and i not in GONE)
                return
            cost = float(sum(p * n for p, (_, n) in zip(prices, items)))
            if self.max_cost is None or cost <= self.max_cost:
                out.append(Action(items, cost, tuple(op() for op in ops), targets, eraser=eraser))

        def omen(side: int, word: str) -> str:
            return f"Omen of {SIDES[side]} {word}" if side else ""

        # Greater and Perfect do not work on items below their minimum level
        orbs = {what: [(name, lv) for name, lv in group if lv <= self.ilvl] for what, group in ORBS.items()}
        magic, rare = lambda: self.become((MAGIC,), MAGIC), lambda: self.become((RARE,), RARE)
        up = lambda: self.become((MAGIC,), RARE)  # noqa: E731
        for name, lv in orbs["transmute"]:
            act((name,), lambda: self.become((NORMAL,), MAGIC, True), lambda: self.add(lv))
        for name, lv in orbs["augment"]:
            act((name,), magic, lambda: self.add(lv))
        for name, lv in orbs["regal"]:
            for sd in SIDES:
                act((name, omen(sd, "Coronation")), up, lambda: self.add(lv, sd))
        alch = lambda: self.become((NORMAL, MAGIC), RARE, True)  # noqa: E731
        act(("Orb of Alchemy",), alch, *[lambda: self.add(1)] * 4)
        for sd in (PREFIX, SUFFIX):
            act(("Orb of Alchemy", omen(sd, "Alchemy")), alch, *[lambda: self.add(1, sd)] * 3, lambda: self.add(1, 3 - sd))
        for name, lv in orbs["exalt"]:
            for sd in SIDES:
                act((name, omen(sd, "Exaltation")), rare, lambda: self.add(lv, sd))
                act((name, omen(sd, "Exaltation"), "Omen of Greater Exaltation"), rare,
                    lambda: self.add(lv, sd), lambda: self.add(lv, sd))
        if "catalyst" in feats and self.cls.name in ("Rings", "Amulets"):
            self._catalysing(act, rare, omen, orbs["exalt"])
        for name, lv in orbs["chaos"]:
            act((name,), rare, self.remove, lambda: self.add(lv))
            act((name, "Omen of Whittling"), self.whittle, lambda: self.add(lv))
            for sd in (PREFIX, SUFFIX):
                act((name, omen(sd, "Erasure")), rare, lambda: self.remove(sd), lambda: self.add(lv))
        act(("Orb of Annulment",), self.remove)
        for sd in (PREFIX, SUFFIX):
            act(("Orb of Annulment", omen(sd, "Annulment")), rare, lambda: self.remove(sd))
        for g in self.cls.guarantees if "crafted" in feats else ():
            mark = any(MARK in o[2] for o in g.outcomes) and "desecrate" in feats
            if not mark and not any(w.line.families & o[1] and w.line.template == o[2] and o[3] >= w.level
                                    for o in g.outcomes for w in self.wants if not w.optional):
                continue
            if g.removes:
                for sd in SIDES:
                    act((g.name, omen(sd, "Crystallisation")), lambda: self.guarantee(g, sd))
            else:
                act((g.name,), up, lambda: self.guarantee(g))
        if "crafted" in feats:
            made = {k for g in self.cls.guarantees for o in g.outcomes for k, w in enumerate(self.wants)
                    if not w.optional and w.line.families & o[1] and w.line.template == o[2] and o[3] >= w.level}
            if "rune" in feats and self.sockets and len(made) > 1:
                act((CRAFT_RUNE,), self.craft_rune)
            for name, template in FLUX.items():
                if any(w.line.template == template and not w.line.source and not w.optional for w in self.wants):
                    act((name,), lambda: self.flux(name))
        if "desecrate" in feats:
            self._desecration(act, rare, omen)
            if "crafted" in feats:
                self._erasers(act, omen)
        if "fracture" in feats:
            act(("Fracturing Orb",), self.fracture)
        if "forge" in feats:
            self._forging(act)
        if self.can_restart:
            out.append(Action(((NEW_BASE, 1),), self.base_cost, (self.become((MAGIC, RARE, SCRAP), NORMAL, True),)))
        for b in self.buys:
            out.append(Action(((b.name, 1),), b.cost, (self.goto(b.name, b.state),), work=BUY_WORK))
        return out

    def _catalysing(self, act, rare, omen, exalts) -> None:
        uses = self.catalysts_needed(self.ilvl)
        for name, tag in CATALYSTS.items():
            for sd in (PREFIX, SUFFIX):
                if any(tag in self.wants[k].line.tags for k in self.on[sd]):
                    for orb, lv in exalts:
                        items = (orb, omen(sd, "Exaltation"), "Omen of Catalysing Exaltation", (name, uses))
                        act(items, rare, lambda: self.add(lv, sd, tag))
                        act((*items, "Omen of Greater Exaltation"), rare, lambda: self.add(lv, sd, tag), lambda: self.add(lv, sd, tag))

    def _erasers(self, act, omen) -> None:
        """An alloy that is not wanted for itself: it removes a failed desecrated modifier, and the next bone removes
        the alloy's one. The cheapest one for each side is enough."""
        for sd in (PREFIX, SUFFIX):
            can = [(p, g.name, g) for g in self.cls.guarantees if g.removes and not g.fractures and (p := self.price(g.name))
                   and all(o[0] == sd and MARK not in o[2] and not any(w.line.families & o[1] for w in self.wants) for o in g.outcomes)]
            if can:
                g = min(can, key=lambda c: c[:2])[2]
                for side in (0, sd):
                    act((g.name, omen(side, "Crystallisation")), lambda: self.guarantee(g, side), eraser=True)

    @staticmethod
    def catalysts_needed(ilvl: int) -> int:
        """How many catalysts it takes to reach 20% quality. On a high item level one gives 1%."""
        return 20 if ilvl >= 60 else 10

    def _desecration(self, act, rare, omen) -> None:
        bone = BONES[self.kind]
        bones = [("Preserved", 1)] + ([("Ancient", ANCIENT_LEVEL)] if self.ilvl >= ANCIENT_LEVEL else []) + ([("Gnawed", 1)] if self.ilvl <= GNAWED_MAX_ILVL else [])
        lords = {who for _, who, l in self.cls.exclusive for w in self.wants if w.line is l}
        lords = [""] + [x for x in sorted(lords) if x in LORD_OMENS and self.kind != "armour"]
        for (grade, lv), sd, lord, echoes in itertools.product(bones, SIDES, lords, (False, True)):
            if any(not self.wants[k].optional for s in (PREFIX, SUFFIX) if sd in (0, s) for k in self._priority(lv, s, lord)):
                act((f"{grade} {bone}", omen(sd, "Necromancy"), LORD_OMENS.get(lord, ""),
                     "Omen of Abyssal Echoes" if echoes else ""),
                    lambda: self.make_room(sd), lambda: self.reveal(lv, sd, lord, echoes))
        act(("Orb of Annulment", "Omen of Light"), rare, self.cleanse)

    def _forging(self, act) -> None:
        kind = "armour" if self.cls.name == "Belts" else self.kind
        dirty = (DIRTY_P, DIRTY_S) if "desecrate" in self.features else ()
        targets = [JUNK_P, JUNK_S, *dirty] + [k + 1 for k in range(self.n)]
        for (name, lv, top), t in itertools.product(FORGE[kind], targets):
            sd = side_of(t, self.wants)
            if lv <= self.ilvl <= top and any(self.pool(lv)["hit"][k] for k in self.on[sd]):
                act((name,), lambda: self.forge(lv, t), targets=(t,))
        # two at once: the junk modifiers are fractured together and leave one open slot on the side
        pairs = ((JUNK_P, JUNK_P), (JUNK_S, JUNK_S), (JUNK_P, JUNK_S), *((t, -side_of(t, [])) for t in dirty)) if "pairs" in self.features else ()
        for (name, lv, top), (a, b) in itertools.product(FORGE[kind], pairs):
            if lv <= self.ilvl <= top and any(self.pool(lv)["hit"][k] for k in self.on[side_of(a, [])] + self.on[side_of(b, [])]):
                act(((name, 2),), lambda: self.forge(lv, a), lambda: self.forge(lv, b, again=True), targets=(a, b))
        vials = {v for w in self.wants if w.line.source == "bloodmark" for v in w.line.lords}
        for v, t in itertools.product(sorted(vials) if self.ilvl >= BLOODVIAL_ILVL else (), targets):
            if side_of(t, self.wants) == SUFFIX:
                act((f"Bloodvial of {v}",), lambda: self.forge(BLOODVIAL_ILVL, t, v), targets=(t,))

    # --- reachable states --------------------------------------------------------------------
    def _explore(self, starts: list[int]) -> None:
        used = dict.fromkeys(k for a in self.actions for k in a.ops)
        parts: dict[tuple, list[_Branch]] = {k: [] for k in used}
        seen = np.array([], dtype=np.int64)
        front = np.unique(np.array(starts, dtype=np.int64))
        while len(front):
            seen = np.union1d(seen, front)
            if len(seen) > self.MAX_STATES:
                raise TooBig
            x = self._decode(front)
            # the target is absorbing: nothing more is done after it
            live = ~self._is_goal(x)
            x, codes = x[live], front[live]
            new = []
            for key in used:
                for rows, to, w in self._fns[key](x, codes) if len(codes) else ():
                    keep = w > 0
                    if keep.any():
                        parts[key].append((codes[rows[keep]], to[keep], w[keep]))
                        new.append(to[keep])
            front = np.setdiff1d(np.concatenate(new), seen) if new else np.array([], dtype=np.int64)
        self.codes = seen
        x = self._decode(seen)
        self.goal = self._is_goal(x)
        self.hits = (x[:, [k + 1 for k in self.goals]] == HIT).sum(axis=1)
        done = np.flatnonzero(self.goal)
        n = len(seen)
        for key, ps in parts.items():
            i = np.concatenate([np.searchsorted(seen, a) for a, _, _ in ps] + [done])
            j = np.concatenate([np.searchsorted(seen, b) for _, b, _ in ps] + [done])
            w = np.concatenate([c for _, _, c in ps] + [np.ones(len(done))])
            self._ops[key] = Op(n, i, j, w)

    @property
    def states(self) -> list[State]:
        return [self.state(i) for i in range(len(self.codes))]

    # --- solution --------------------------------------------------------------------------
    def _apply_all(self, actions: list[Action], v: np.ndarray) -> np.ndarray:
        """The "action × state" matrix: the average v after an action. Shared tails are calculated once."""
        memo: dict[tuple, np.ndarray] = {(): v}

        def run(ops: tuple) -> np.ndarray:
            if ops not in memo:
                memo[ops] = self._ops[ops[0]](run(ops[1:]))
            return memo[ops]
        return np.array([run(a.ops) for a in actions])

    def _rows(self, a: Action, at: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Where an action leads from the states at, and with what probability."""
        i, j, p = at, at, np.ones(len(at))
        for key in a.ops:
            i, j, p = _merge(len(self.codes), *self._ops[key].expand(i, j, p))
        return i, j, p

    def _proper(self, actions: list[Action]) -> tuple[np.ndarray, np.ndarray]:
        """An initial strategy that is certain to reach the target, and the states where there is one."""
        n = len(self.codes)
        alive = np.ones(n, bool)
        while True:
            # an action will do if it does not lead out of alive
            safe = self._apply_all(actions, np.where(alive, 0.0, BIG)) < 0.5
            policy, reached = np.full(n, -1), self.goal.copy()
            while True:
                hits = self._apply_all(actions, reached.astype(float))
                ok = safe & (hits > 1e-12) & (hits < 2)
                new = ok.any(axis=0) & ~reached
                if not new.any():
                    break
                policy[new] = np.argmax(np.where(ok, hits, -1), axis=0)[new]
                reached |= new
            if (reached == alive).all():
                return policy, alive
            alive = reached

    def solve(self, start: State, omens: bool = True, restart: bool = True, runs: int = 1000, buy: bool = True) -> Plan:
        si = self.find(start)
        if si is None:
            raise Unreachable
        if self.goal[si]:
            return Plan(0.0, start=start)
        bought = {b.name for b in self.buys}
        actions = [a for a in self.actions if (omens or not any(i.startswith("Omen") for i, _ in a.items))
                   and (restart or a.items[0][0] not in bought | {NEW_BASE}) and (buy or a.items[0][0] not in bought)]
        if not actions:
            raise Unreachable
        policy, alive = self._proper(actions)
        if not alive[si]:
            raise Unreachable
        n = len(self.codes)
        cost = np.array([a.cost for a in actions])
        total = cost + self.effort * np.array([a.work for a in actions])      # including the player's time
        act = np.flatnonzero(alive & ~self.goal)                 # states that need a decision
        pos = np.full(n, -1)
        pos[act] = np.arange(len(act))
        v = np.full(n, BIG)
        v[self.goal] = 0.0
        guess, exact, check = None, True, False  # check is the last check: exact to the end
        for turn in range(200):
            i, j, p = self._matrix(actions, policy, act)
            keep = pos[j] >= 0
            guess = evaluate(len(act), pos[i[keep]], pos[j[keep]], p[keep], total[policy[act]], pos[si], guess, exact,
                             1e-9 if check else 1e-6)
            v[act] = guess
            q = total[:, None] + self._apply_all(actions, v)
            best = np.argmin(q, axis=0)
            better = q[best, np.arange(n)] < v - 1e-6 * np.maximum(1.0, v)
            better &= alive & ~self.goal
            # the approximate estimate is below its strategy and "improves" by itself: only new actions matter
            better &= best != policy
            if better.any():
                # approximate steps are faster, but on their own they take hundreds to converge: every few steps one is
                # exact
                policy[better], exact = best[better], turn % 4 == 3
                check = False
            elif check:
                break
            else:
                exact = check = True             # verify the answer with an exact calculation
        self.values, self.policy, self.used = v, policy, actions
        # from here on only the states this strategy really leads to matter
        i, j, _ = self._matrix(actions, policy, act)
        near = _reach(n, i, j, si) & ~self.goal
        act = np.flatnonzero(near)
        pos = np.full(n, -1)
        pos[act] = np.arange(len(act))
        i, j, p = self._matrix(actions, policy, act)
        keep = pos[j] >= 0
        a, b, p = pos[i[keep]], pos[j[keep]], p[keep]
        unit = np.zeros(len(act))
        unit[pos[si]] = 1.0
        visits = linear_solve(len(act), b, a, p, unit)
        plan = Plan(float(visits @ cost[policy[act]]), start=start, action=actions[policy[si]].title,
                    targets=actions[policy[si]].targets, total=float(v[si]))
        self._describe(plan, actions, policy, act, visits)
        self._simulate(plan, pos[si], len(act), a, b, p, cost[policy[act]], runs)
        return plan

    def value(self, s: State) -> float | None:
        """How much is left to spend on average from this state (by the last solution, including the price of time)."""
        i = self.find(s)
        return None if i is None or self.values[i] >= BIG / 2 else float(self.values[i])

    def _matrix(self, actions, policy, at: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        parts = [self._rows(actions[a], at[policy[at] == a]) for a in np.unique(policy[at])]
        return tuple(np.concatenate(x) for x in zip(*parts))

    def _describe(self, plan: Plan, actions, policy, act, visits) -> None:
        si = self.find(plan.start)
        _, js, ps = self._rows(actions[policy[si]], np.array([si]))
        for t, p in sorted(zip(js, ps), key=lambda x: -x[1]):
            plan.outcomes.append(Outcome(float(p), self.state(t), "" if self.goal[t] else actions[policy[t]].title))
            if self.hits[t] > self.hits[si]:
                plan.chance += float(p)
        used: dict[str, float] = defaultdict(float)
        for s, x in zip(act, visits):
            for item, n in actions[policy[s]].items:
                used[item] += float(x) * n
        own = {NEW_BASE: self.base_cost, **{b.name: b.cost for b in self.buys}}
        plan.usage = sorted(((i, c, c * (own[i] if i in own else self.price(i))) for i, c in used.items() if c > 0.005),
                            key=lambda u: -u[2])
        plan.steps = float(visits.sum())

        self._walk(plan, actions, policy, dict(zip(act.tolist(), visits)))

    PATH = 14

    def _walk(self, plan: Plan, actions, policy, visits: dict[int, float]) -> None:
        """The "if everything goes well" path: from every state to the most likely of those from which finishing is
        cheaper. The remaining price keeps falling, so the path never loops."""
        i = self.find(plan.start)
        while not self.goal[i] and len(plan.path) < self.PATH:
            a = actions[policy[i]]
            _, js, ps = self._rows(a, np.array([i]))
            better = self.values[js] < self.values[i] - 1e-9
            j = int(js[better][np.argmax(ps[better])])
            before, after = self.state(i), self.state(j)
            why = self._why(a, before)
            if "Exalted" in a.title and any(after.junk[sd - 1] > before.junk[sd - 1] and all(before.status[k] or self.wants[k].line.guaranteed_only for k in self.on[sd] if k in self.goals)
                                            for sd in (PREFIX, SUFFIX)) and after.status == before.status:
                why.append(("fill",))
            plan.path.append(Step(a.title, a.targets, before, after, float(visits.get(i, 1.0)), why))
            i = j

    def _why(self, a: Action, s: State) -> list[tuple]:
        """Why this step is good right now. Reasons: eraser, breach, flux, rune, pair, bone_again, fill (added by
        _walk), one_slot (side, fractured), block (modifier, gain)."""
        names, out = [n for n, _ in a.items], []
        main, omens = names[0], " ".join(n for n in names if n.startswith("Omen"))
        g = next((g for g in self.cls.guarantees if g.name == main), None)
        if a.eraser:
            out.append(("eraser",))
        if g and g.fractures:
            out.append(("breach",))
        if main in FLUX:
            out.append(("flux",))
        if main == CRAFT_RUNE:
            out.append(("rune",))
        if len(a.targets) > 1:
            out.append(("pair",))
        if any(t in (DIRTY_P, DIRTY_S) or t > 0 and t == s.desecrated for t in a.targets):
            out.append(("bone_again",))
        adds = main.split()[-1] in BONES.values() or "Exalted" in main or "Chaos" in main
        for sd in (PREFIX, SUFFIX):
            side = PREFIX if "Sinistral" in omens else SUFFIX if "Dextral" in omens else 0
            if s.rarity != RARE or side not in (0, sd):
                continue
            locked = s.locked(sd, self.wants)
            if locked and self.limits[sd - 1] - locked == 1 and (adds or a.eraser) and "Greater Exaltation" not in omens:
                out.append(("one_slot", sd, locked))
            if not adds and not a.targets:
                continue
            pool = self.pool(35)
            total = pool["junk"][sd][0] + sum(pool["hit"][k] + pool["low"][k] for k in self.on[sd])
            for k in self.on[sd]:
                mine = pool["hit"][k] + pool["low"][k]
                if self.wants[k].optional and s.status[k] != MISSING and total > mine and k + 1 not in a.targets:
                    out.append(("block", k, total / (total - mine) - 1))
        return out

    LONG, WIDE = 300, 2500

    def _simulate(self, plan: Plan, si: int, n: int, a, b, p, cost, runs: int) -> None:
        """The price spread: the average says little when one player gets lucky at once and another burns a hundred
        orbs."""
        if plan.steps > self.LONG or n > self.WIDE:
            # hundreds of independent attempts from the start: the sum is distributed almost exponentially
            plan.median, plan.p90 = plan.cost * 0.693, plan.cost * 2.303
            return
        dense = np.zeros((n, n))
        np.add.at(dense, (a, b), p)
        rng = np.random.default_rng(1)
        cum = np.cumsum(dense, axis=1)
        at, spent = np.full(runs, si), np.zeros(runs)
        done = np.zeros(runs, bool)
        for _ in range(int(min(20000, 40 * plan.steps + 50))):
            live = np.flatnonzero(~done)
            if len(live) <= runs * 0.05:         # the 90th percentile is already known
                break
            u = rng.random(len(live))
            here = at[live]
            spent[live] += cost[here]
            order = np.argsort(here, kind="stable")
            states, first = np.unique(here[order], return_index=True)
            for s, idx in zip(states, np.split(order, first[1:])):
                k = np.searchsorted(cum[s], u[idx], side="right")
                out = k >= n                     # beyond the last state is the target
                done[live[idx[out]]] = True
                at[live[idx[~out]]] = k[~out]
        spent[~done] = np.inf
        s = np.sort(spent)
        plan.median, plan.p90 = float(s[int(runs * 0.5)]), float(s[int(runs * 0.9)])
