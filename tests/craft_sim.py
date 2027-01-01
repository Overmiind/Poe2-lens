"""An independent check of the craft solver: the item is just a list of modifiers, and the game rules are written again,
without matrices.

The strategy comes from the solver; we craft many items in a row and compare the average price with the promised one.
"""
from __future__ import annotations

import random
import statistics

from pricing.craft_data import MARK, PREFIX, SUFFIX
from pricing.craft_solver import (CATALYSTS, CRAFT_RUNE, DIRTY_P, DIRTY_S, FLUX, FORGE, HIT, LOCKED_JUNK, LOW, MAGIC, MISSING, NEW_BASE, NORMAL, ORBS, RARE, SCRAP, Solver,
                                  State)

SIDES = (PREFIX, SUFFIX)


class Item:
    def __init__(self, solver: Solver, rng: random.Random, every: dict):
        self.s, self.rng, self.every, self.rarity, self.mods, self.rune = solver, rng, every, NORMAL, [], False

    # --- questions about the item
    def count(self, side: int) -> int:
        return sum(m["line"].side == side for m in self.mods)

    def free(self, side: int) -> bool:
        most = self.s.limits[side - 1]
        return self.count(side) < {NORMAL: 0, MAGIC: max(0, most - 2), RARE: most}[self.rarity]

    def families(self) -> set:
        return set().union(*(m["line"].families for m in self.mods)) if self.mods else set()

    def wanted(self, line) -> int | None:
        return next((k for k, w in enumerate(self.s.wants) if w.line.families & line.families and w.line.side == line.side), None)

    def state(self) -> State:
        status, junk, at, locks = [MISSING] * len(self.s.wants), [0, 0], {"crafted": 0, "desecrated": 0}, []
        idle = {PREFIX: 0, SUFFIX: 0}            # unwanted ones that are fractured
        for m in self.mods:
            k = self.wanted(m["line"])
            if k is None:
                junk[m["line"].side - 1] += 1
                pos = -m["line"].side
            else:
                w = self.s.wants[k]
                status[k] = HIT if (w.optional or m["line"] is w.line) and m["level"] >= w.level else LOW
                pos = k + 1
            if m.get("fractured"):
                locks.append(pos)
                if pos > 0 and status[pos - 1] == LOW and not self.s.wants[pos - 1].optional:
                    return State(SCRAP, (MISSING,) * len(status), (0, 0))
                idle[m["line"].side] += pos < 0 or self.s.wants[pos - 1].optional
            for what in at:
                if m.get(what):
                    at[what] = pos - 2 if what == "crafted" and MARK in m["line"].template else \
                        LOCKED_JUNK if pos < 0 and m.get("fractured") else pos
        for sd in SIDES:
            if idle[sd] and sum(w.line.side == sd and not w.optional for w in self.s.wants) > self.s.limits[sd - 1] - idle[sd]:
                return State(SCRAP, (MISSING,) * len(status), (0, 0))
        return State(self.rarity, tuple(status), tuple(junk), **at, fractured=tuple(locks), rune=self.rune)

    # --- what currency does
    def pool(self, level: int, side: int = 0, tag: str = "") -> list[tuple]:
        if level not in self.every:              # all modifiers that can roll at this minimum level
            self.every[level] = out = []
            for l in self.s.cls.lines:
                can = [t for t in l.tiers if t.level <= self.s.ilvl and t.weight > 0]
                if not l.source:
                    out.append((l, [(l, t.level, t.weight) for t in ([t for t in can if t.level >= level] or can[-1:])]))
        taken, free = self.families(), [sd for sd in SIDES if side in (0, sd) and self.free(sd)]
        return [(l, lv, w * 5) if tag and tag in l.tags else (l, lv, w) for line, tiers in self.every[level]
                if line.side in free and not line.families & taken for l, lv, w in tiers]

    def add(self, level: int, side: int = 0, tag: str = "", **marks) -> None:
        pool = self.pool(level, side, tag)
        if pool:
            line, lv, _ = self.rng.choices(pool, [p[2] for p in pool])[0]
            self.mods.append({"line": line, "level": lv, **marks})

    def remove(self, side: int = 0, lowest: bool = False) -> None:
        can = [m for m in self.mods if not m.get("fractured") and side in (0, m["line"].side)]
        self.mods.remove(min(can, key=lambda m: (m["level"], self.rng.random())) if lowest else self.rng.choice(can))

    def use(self, action) -> None:
        names = [n for n, _ in action.items]
        main, omens = names[0], " ".join(n for n in names if n.startswith("Omen"))
        side = PREFIX if "Sinistral" in omens else SUFFIX if "Dextral" in omens else 0
        level = next((lv for group in ORBS.values() for n, lv in group if n == main), 1)
        if main == NEW_BASE:
            self.rarity, self.mods, self.rune = NORMAL, [], False
        elif "Transmutation" in main:
            self.rarity, self.mods = MAGIC, []
            self.add(level)
        elif "Augmentation" in main:
            self.add(level)
        elif "Regal" in main:
            self.rarity = RARE
            self.add(level, side)
        elif "Alchemy" in main:
            self.rarity, self.mods = RARE, []
            for _ in range(4):
                self.add(1)
        elif "Exalted" in main:
            tag = next((CATALYSTS[n] for n in names if n in CATALYSTS), "")
            for _ in range(2 if "Greater Exaltation" in omens else 1):
                self.add(level, side, tag)
        elif "Chaos" in main:
            self.remove(side, "Whittling" in omens)
            self.add(level)
        elif "Annulment" in main:
            if "Light" in omens:
                self.mods = [m for m in self.mods if not m.get("desecrated")]
            else:
                self.remove(side)
        elif main in FLUX:
            self.flux(FLUX[main])
        elif main == CRAFT_RUNE:
            assert not self.rune
            self.rune = True
            for m in self.mods:
                m.pop("crafted", None)
        elif main == "Fracturing Orb":
            can = [m for m in self.mods if not m.get("desecrated")]
            assert len(can) >= 4 and not any(m.get("fractured") for m in self.mods)
            self.rng.choice(can)["fractured"] = True
        elif "Essence" in main or "Alloy" in main:
            self.essence(next(g for g in self.s.cls.guarantees if g.name == main), side)
        elif main.split()[-1] in ("Rib", "Jawbone", "Collarbone"):
            self.desecrate(40 if "Ancient" in main else 1, side, "Echoes" in omens)
        else:
            self.forge(next(lv for group in FORGE.values() for n, lv, _ in group if n == main), action.targets)

    def essence(self, g, side: int) -> None:
        assert not any(m.get("crafted") for m in self.mods)
        self.rarity = RARE
        o = self.rng.choice([o for o in g.outcomes if not o[1] & self.families()
                             and (self.free(o[0]) or g.removes and side in (0, o[0]))])
        if g.removes:
            self.remove(side if self.free(o[0]) else o[0])
        line = next(l for l in self.s.cls.lines if (l.side, l.families, l.template) == (o[0], o[1], o[2]))
        self.mods.append({"line": line, "level": o[3], "crafted": True, "fractured": g.fractures})

    def desecrate(self, level: int, side: int, echoes: bool) -> None:
        assert not any(m.get("desecrated") for m in self.mods)
        mark = next((m for m in self.mods if MARK in m["line"].template), None)
        if mark:
            self.mods.remove(mark)
            side = side if side and self.free(side) else mark["line"].side
        else:
            if not any(self.free(sd) for sd in SIDES if side in (0, sd)):
                self.remove(side)
            side = side or self.rng.choice([sd for sd in SIDES if self.free(sd)])
        special = [l for sd, _, l in self.s.cls.exclusive if sd == side and not l.families & self.families()]
        for _ in range(2 if echoes else 1):
            n = self.rng.choices((1, 2, 3), (80, 15, 5))[0] if special else 0
            offers = [(l, l.tiers[0].level) for l in self.rng.sample(special, min(n, len(special)))]
            used = set()
            while len(offers) < 3:
                pool = [p for p in self.pool(level, side) if not p[0].families & used]
                line, lv, _w = self.rng.choices(pool, [p[2] for p in pool])[0]
                used |= line.families
                offers.append((line, lv))
            good = [(l, lv) for l, lv in offers if any(l is w.line and lv >= w.level and not w.optional for w in self.s.wants)]
            if good:
                break
        order = [self.s.wants[k].line for k in self.s._priority(level, side)]
        # a "plug"
        good = good or [(l, lv) for l, lv in offers if any(l is w.line and lv >= w.level for w in self.s.wants)]
        line, lv = min(good, key=lambda o: order.index(o[0])) if good else \
            self.rng.choice([o for o in offers if self.wanted(o[0]) is None] or offers)
        self.mods.append({"line": line, "level": lv, "desecrated": True})

    def flux(self, template: str) -> None:
        """A random one of the other elements' resistances gets a new element and keeps its tier."""
        res = {l.template: l for l in self.s.cls.lines if l.template in FLUX.values() and not l.source}
        assert all(m["line"] is not res[template] for m in self.mods)
        known = [w.line for w in self.s.wants]
        m = self.rng.choice([m for m in self.mods if m["line"].template in res and not m.get("fractured") and any(m["line"] is l for l in known)])
        rung = [t.level for t in m["line"].tiers].index(m["level"])
        m["line"] = res[template]
        m["level"] = m["line"].tiers[rung].level

    def forge(self, level: int, targets: tuple[int, ...]) -> None:
        assert not any(m.get("fractured") for m in self.mods)
        for target in targets:
            def fits(m) -> bool:
                k = self.wanted(m["line"])
                junk = {PREFIX: DIRTY_P, SUFFIX: DIRTY_S}[m["line"].side] if m.get("desecrated") else -m["line"].side
                return not (m.get("crafted") or m.get("fractured")) and target == (junk if k is None else k + 1)
            m = self.rng.choice([m for m in self.mods if fits(m)])
            self.mods.remove(m)
            self.add(level, m["line"].side, fractured=True)
            if self.state().rarity == SCRAP:
                return


def average(solver: Solver, runs: int, seed: int = 1) -> tuple[float, float, set[str]]:
    """The average price of the last solution's strategy, its error and all the currency that was used."""
    rng, costs, used, every = random.Random(seed), [], set(), {}
    for _ in range(runs):
        item, spent = Item(solver, rng, every), 0.0
        while not (item.rarity in (MAGIC, RARE) and all(item.state().status[k] == HIT for k in solver.goals)):
            action = solver.used[solver.policy[solver.find(item.state())]]
            spent += action.cost
            used.update(n for n, _ in action.items)
            item.use(action)
        costs.append(spent)
    return statistics.mean(costs), statistics.stdev(costs) / runs ** 0.5, used
