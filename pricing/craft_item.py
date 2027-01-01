"""Item from the clipboard -> its modifiers in terms of the craft database -> a state for the solver."""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations, product
from math import prod

from pricing.craft_data import MARK, PREFIX, SUFFIX, CraftClass, Line, Tier, template, text_ranges
from pricing.craft_solver import HIT, LOCKED_JUNK, LOW, MAGIC, MISSING, NORMAL, NOWHERE, RARE, State, Want
from pricing.item_text import ParsedItem, _NUM

RARITY = {"normal": NORMAL, "magic": MAGIC, "rare": RARE}
AFFIX_KINDS = ("explicit", "crafted", "fractured", "desecrated")


@dataclass(slots=True)
class FoundMod:
    side: int
    families: frozenset[str]
    template: str
    level: int
    fractured: bool = False
    crafted: bool = False
    desecrated: bool = False


@dataclass(slots=True)
class Recognized:
    mods: list[FoundMod] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def why_not(item: ParsedItem) -> str:
    """Why the item cannot be crafted ("" means it can)."""
    if item.rarity_key not in RARITY:
        return "Unique items cannot be crafted" if item.rarity_key == "unique" else "This is not a craftable item"
    for flag, word in ((item.corrupted, "Corrupted"), (item.mirrored, "Mirrored"), (item.sanctified, "Sanctified")):
        if flag:
            return f"{word} items cannot be modified"
    return "Identify the item first" if item.unidentified else ""


def has_craft_rune(item: ParsedItem) -> bool:
    """Whether Astrid's Creativity is socketed."""
    return any("additional crafted modifier" in m.text.lower() for m in item.mods)


def _quality(item: ParsedItem) -> float:
    """Catalysts boost jewellery modifiers: with "Quality (Life Modifiers): +20%" the values are above the tier
    range."""
    for k, v in item.properties:
        if k.startswith("Quality ("):
            m = _NUM.search(v)
            return float(m.group()) / 100 if m else 0.0
    return 0.0


def _parts(line: Line) -> list[str]:
    return [template(p).lower() for p in line.tiers[0].text.split("\n")]


def _tier_ranges(t: Tier) -> list[list[tuple[float, float]]]:
    return [text_ranges(p) for p in t.text.split("\n")]


def _sums_fit(choice, values: dict[str, list[float]], quality: float) -> bool:
    """Whether the chosen tiers add up to the numbers on the item: the game writes a regular and a hybrid modifier as
    one line."""
    total: dict[str, list[list[float]]] = {}
    for line, tier in choice:
        for tpl, ranges in zip(_parts(line), _tier_ranges(tier)):
            acc = total.setdefault(tpl, [[0.0, 0.0] for _ in values[tpl]])
            if len(ranges) != len(acc):
                return False
            for x, (lo, hi) in zip(acc, ranges):
                x[0] += lo
                x[1] += hi
    slack = 1.0 if quality else 0.0
    return total.keys() == values.keys() and all(
        lo - 1e-6 <= v <= hi * (1 + quality) + slack + 1e-6
        for tpl, acc in total.items() for (lo, hi), v in zip(acc, values[tpl]))


def _explain(values: dict[str, list[float]], lines: list[Line], quality: float,
             limits: tuple[int, int] = (3, 3)) -> list[list[tuple[Line, Tier]]]:
    """The shortest sets of modifiers that give these numbers; the first one is the most likely."""
    fits = {l.key: [t for t in l.tiers if all(
        len(r) == len(values[p]) and all(lo <= v + 1e-6 for (lo, _), v in zip(r, values[p]))
        for p, r in zip(_parts(l), _tier_ranges(t)))] for l in lines}
    for n in range(1, min(4, len(lines)) + 1):
        found = []
        for subset in combinations(lines, n):
            if any(a.families & b.families for a, b in combinations(subset, 2)) or \
                    any(sum(l.side == sd for l in subset) > limits[sd - 1] for sd in (PREFIX, SUFFIX)):
                continue
            best = max(((prod(t.weight or 1e-3 for t in tiers), sum(t.level for t in tiers), tiers)
                        for tiers in product(*(fits[l.key] for l in subset))
                        if _sums_fit(list(zip(subset, tiers)), values, quality)), key=lambda x: x[:2], default=None)
            if best:
                found.append((best[0], list(zip(subset, best[2]))))
        if found:
            return [c for _, c in sorted(found, key=lambda f: -f[0])]
    return []


def _groups(values: dict[str, list[float]], lines: list[Line]) -> list[tuple[dict, list[Line]]]:
    """Independent groups of lines: linked if one hybrid modifier can give them."""
    left, out = dict(values), []
    while left:
        names = {next(iter(left))}
        while True:
            own = [l for l in lines if names & set(_parts(l))]
            more = names.union(*(_parts(l) for l in own))
            if more == names:
                break
            names = more
        out.append(({n: left.pop(n) for n in list(left) if n in names}, own))
    return out


def flags(kind: str) -> dict[str, bool]:
    return {kind: True} if kind in ("fractured", "crafted", "desecrated") else {}


def recognize(item: ParsedItem, cls: CraftClass) -> Recognized:
    out = Recognized()
    quality = _quality(item)
    limits = cls.limits(item.base_type)
    side_name = {PREFIX: "prefix", SUFFIX: "suffix"}

    def freer(sides) -> int:
        return min(sides, key=lambda s: sum(m.side == s for m in out.mods) - limits[s - 1])

    def add(line: Line, tier: Tier, kind: str) -> None:
        out.mods.append(FoundMod(line.side, line.families, line.template, tier.level, **flags(kind)))

    unsure = []
    for kind in AFFIX_KINDS:                     # the game does not add up lines with different marks
        texts = {template(m.text).lower(): m for m in item.mods if m.kind == kind}
        values = {t: m.values for t, m in texts.items()}
        usable = [l for l in cls.lines if set(_parts(l)) <= values.keys()]
        for vals, own in _groups(values, usable):
            normal = [l for l in own if not l.guaranteed_only]
            options = _explain(vals, normal, 0.0, limits) or (quality and _explain(vals, normal, quality, limits)) \
                or _explain(vals, own, quality, limits)
            if options:
                if len({tuple(sorted(l.side for l, _ in o)) for o in options}) > 1:
                    unsure.append((kind, [texts[t].text for t in vals], options))
                else:
                    for line, tier in options[0]:
                        add(line, tier, kind)
                continue
            for tpl, v in vals.items():
                mod = texts[tpl]
                line = next((l for l in own if _parts(l) == [tpl]), None)
                if line:                         # the number is out of range: the nearest tier below
                    below = [t for t in line.tiers if all(lo <= x for (lo, _), x in zip(t.ranges, v))]
                    add(line, below[-1] if below else line.tiers[0], kind)
                    continue
                side = next((s for s, t in cls.others if t.lower() == tpl), 0)
                if not side:
                    side = freer((PREFIX, SUFFIX))
                    out.notes.append(f"Unknown modifier «{mod.text}» counted as a {side_name[side]}")
                out.mods.append(FoundMod(side, frozenset(), template(mod.text), 1, **flags(kind)))
    for kind, names, options in unsure:          # Rarity can be both a prefix and a suffix with the same text
        side = freer((PREFIX, SUFFIX))
        best = next((o for o in options if o[0][0].side == side), options[0])
        for line, tier in best:
            add(line, tier, kind)
        out.notes.append(f"«{' / '.join(names)}» can be a prefix or a suffix, counted as a "
                         + " and a ".join(side_name[l.side] for l, _ in best))
    return out


@dataclass(slots=True)
class Start:
    state: State
    limits: tuple[int, int] = (3, 3)


def start_state(rarity: int, mods: list[FoundMod], wants: list[Want], limits: tuple[int, int] = (3, 3), rune: bool = False) -> Start:
    """rune: Astrid's Creativity is socketed, so one crafted modifier no longer prevents adding another."""
    crafted = sum(m.crafted and not m.desecrated for m in mods)
    rune = rune or crafted > 1
    status, junk = [MISSING] * len(wants), {PREFIX: 0, SUFFIX: 0}
    where = {"crafted": NOWHERE, "desecrated": NOWHERE}
    locked: list[int] = []
    for m in mods:
        k = next((i for i, w in enumerate(wants) if w.line.families & m.families and w.line.side == m.side), None)
        if k is None:
            junk[m.side] += 1
            at = -m.side
        else:
            w = wants[k]
            status[k] = HIT if (w.optional or m.template == w.line.template) and m.level >= w.level else LOW
            at = k + 1
        if m.fractured:
            locked.append(at)
        if m.desecrated:
            where["desecrated"] = at
        elif m.crafted:
            where["crafted"] = at - 2 if MARK in m.template else LOCKED_JUNK if m.fractured and at < 0 else at
    if rune and crafted < 2:
        where["crafted"] = NOWHERE
    return Start(State(rarity, tuple(status), (junk[PREFIX], junk[SUFFIX]), **where, fractured=tuple(locked), rune=rune), limits)
