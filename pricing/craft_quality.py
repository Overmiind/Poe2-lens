"""Jewellery quality as part of the target: "+4 to the level of spells" is "+3" plus 34% quality of a suitable catalyst.

The usual quality limit is 20%; Essence of the Breach raises it to 40%. Catalysts are applied at the very end: Omen of
Catalysing Exaltation consumes quality, and quality does not affect random modifiers. An item has only one kind of
catalyst, so the boosted modifiers must share a tag.

In the settings a target is stored as a pair [modifier key, code]: the code is the tier level plus quality × 1000.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

from pricing.craft_data import CraftClass, Line, Tier, text_ranges
from pricing.craft_solver import CATALYSTS, Solver, Want

USUAL, HIGHEST = 20, 40


def pack(level: int, quality: int = 0) -> int:
    return level + 1000 * quality


def unpack(code: int) -> tuple[int, int]:
    return code % 1000, code // 1000


def catalysts_for(line: Line) -> frozenset[str]:
    return frozenset(name for name, tag in CATALYSTS.items() if tag in line.tags)


def breach_line(cls: CraftClass) -> Line | None:
    """The "+20% to Maximum Quality" modifier from Essence of the Breach."""
    o = next((g.outcomes[0] for g in cls.guarantees if g.fractures), None)
    return next((l for l in cls.lines if o and (l.side, l.families, l.template) == o[:3]), None)


def options(cls: CraftClass, line: Line) -> list[tuple[int, Tier]]:
    """What quality adds on top of the best tier: [(quality, tier)]. For a "+N to level" modifier only a whole step
    matters."""
    if cls.name not in ("Rings", "Amulets") or line.source == "essence" or not catalysts_for(line):
        return []
    top, limit = line.tiers[-1], HIGHEST if breach_line(cls) else USUAL
    if "to Level of" in line.template:
        value = max(hi for _, hi in top.ranges)
        need = math.ceil(100 / value - 1e-9)
        return [(need, top)] if need <= limit else []
    return [(q, top) for q in (USUAL, HIGHEST) if q <= limit]


def scaled(value: float, quality: int) -> float:
    """The number on the item: the game rounds whole modifiers down."""
    out = value * (1 + quality / 100)
    return math.floor(out + 1e-9) if float(value).is_integer() else round(out, 1)


def wants_of(cls: CraftClass, targets: list) -> list[Want]:
    """What is ticked in the window -> wanted modifiers; quality above 20% also needs the Essence of the Breach
    modifier."""
    out = []
    for key, code in targets:
        line = cls.line(key)
        if line is not None:
            level, quality = unpack(code)
            out.append(Want(line, level, quality=quality))
    raised = [w for w in out if w.quality]
    if raised and not frozenset.intersection(*(catalysts_for(w.line) for w in raised)):
        raise ValueError("Quality can boost only one kind of modifiers: these need different catalysts")
    extra = breach_line(cls)
    if extra and any(w.quality > USUAL for w in raised) and all(w.line is not extra for w in out):
        out.append(Want(extra, extra.tiers[-1].level))
    return out


@dataclass(frozen=True, slots=True)
class Finish:
    """The last crafting step: raise the quality."""

    catalyst: str
    count: float
    quality: int
    cost: float


def finish(wants: list[Want], ilvl: int, price: Callable[[str], float | None]) -> Finish | None:
    raised = [w for w in wants if w.quality]
    if not raised:
        return None
    quality = max(w.quality for w in raised)
    names = frozenset.intersection(*(catalysts_for(w.line) for w in raised))
    priced = sorted((p, n) for n in names if (p := price(n)))
    if not priced:
        raise ValueError(f"No price for {' / '.join(sorted(names))}")
    count = math.ceil(quality * Solver.catalysts_needed(ilvl) / USUAL)
    return Finish(priced[0][1], count, quality, priced[0][0] * count)


