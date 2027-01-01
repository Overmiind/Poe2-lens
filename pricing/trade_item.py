"""An item from a trade listing -> lines for the card (shown when hovering a listing in the evaluation window).

Trade sends the whole item together with the price, so the card needs no extra requests.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import permutations
from typing import Callable

_LINK = re.compile(r"\[(?:[^\]|]*\|)?([^\]]*)\]")                # "[Resistances|Fire Resistance]" -> "Fire Resistance"
# the order is the same as in the game's tooltip
GROUPS = (("enchant", "enchantMods"), ("rune", "runeMods"), ("implicit", "implicitMods"), ("explicit", "fracturedMods"),
          ("explicit", "explicitMods"), ("explicit", "desecratedMods"), ("explicit", "craftedMods"))
MARKS = ("fractured", "desecrated", "crafted")
STATES = (("corrupted", "Corrupted"), ("duplicated", "Mirrored"), ("mirrored", "Mirrored"), ("sanctified", "Sanctified"))
# kind of value: 1 is changed by modifiers, 4–7 are elements
VALUE_KINDS = {1: "augmented", 4: "fire", 5: "cold", 6: "lightning", 7: "chaos"}


@dataclass(slots=True)
class ModLine:
    text: str
    kind: str = "explicit"                       # as in ItemMod: the colour depends on it
    tier: str = ""                               # "P2"; for a hybrid modifier, "P2+P4"
    ranges: str = ""                             # "155–169"
    wanted: bool = False                         # this stat was searched for


@dataclass(slots=True)
class TradeItem:
    name: str
    base: str
    rarity: str
    item_level: int = 0
    sockets: int = 0
    properties: list[tuple[str, list[tuple[str, str]]]] = field(default_factory=list)      # (name, [(text, kind)])
    requirements: str = ""
    dps: list[tuple[str, float]] = field(default_factory=list)
    groups: list[list[ModLine]] = field(default_factory=list)
    states: list[str] = field(default_factory=list)


def plain(text) -> str:
    return _LINK.sub(r"\1", str(text or "")).strip()


def _property(p: dict) -> tuple[str, list[tuple[str, str]]]:
    name = plain(p.get("name"))
    values = [(plain(v[0]), VALUE_KINDS.get(v[1], "")) for v in p.get("values") or [] if v]
    if p.get("displayMode") == 3:                # "{0} … {1}": the values are inside the text
        for i, (v, _) in enumerate(values):
            name = name.replace(f"{{{i}}}", v)
        return name, []
    return name, values


def _requirement(p: dict) -> str:
    name, values = _property(p)
    value = values[0][0] if values else ""
    return f"{value} {name}".strip() if p.get("displayMode") == 1 else f"{name} {value}".strip()


_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_LABELS = ("hash", "mods")                       # stat, side, tier and range of the modifier


def settle(lines: list, score: Callable[[dict], float]) -> list:
    """Give fractured modifiers their labels back: stat, side, tier.

    If other modifiers are fractured next to the Essence of the Breach one, trade often shifts the labels in a
    circle: the text "+20% to Maximum Quality" gets its neighbour's stat and tier (2026-12-30: 44 of 67 listings with
    two or more fractured modifiers). score: how well a line's labels fit its text; on a tie, trade's order stays."""
    at = [i for i, l in enumerate(lines) if isinstance(l, dict) and (l.get("flags") or {}).get("fractured")]
    if not 2 <= len(at) <= 6:                    # an item never has more than six modifiers
        return lines
    made = [[{**{k: v for k, v in lines[i].items() if k not in _LABELS}, **{k: lines[j][k] for k in _LABELS if k in lines[j]}}
             for j in at] for i in at]
    rate = [[score(x) for x in row] for row in made]
    best = max(permutations(range(len(at))), key=lambda p: sum(rate[i][j] for i, j in enumerate(p)))
    out = list(lines)
    for i, j in enumerate(best):
        out[at[i]] = made[i][j]
    return out


def _in_range(line: dict) -> int:
    """The modifier's numbers are within the tier range: 2; they could have grown from it through jewellery quality:
    1; no: 0."""
    values = [float(x) for x in _NUMBER.findall(plain(line.get("description")))]
    try:
        ranges = [sorted((abs(float(g["min"])), abs(float(g["max"])))) for m in line.get("mods") or []
                  for g in m.get("magnitudes") or []]
    except (KeyError, TypeError, ValueError):
        return 0
    if not values or len(values) != len(ranges):
        return 0
    if all(lo <= v <= hi for v, (lo, hi) in zip(values, ranges)):
        return 2
    return int(all(lo <= v <= hi * 1.5 for v, (lo, hi) in zip(values, ranges)))


def _stat(line: dict) -> str:
    """"stat.explicit.stat_123" -> "stat_123": one stat can have several kinds."""
    return str(line.get("hash") or "").rsplit(".", 1)[-1]


def _mod(line, kind: str, wanted: frozenset[str]) -> list[ModLine]:
    if isinstance(line, str):
        return [ModLine(t, kind) for x in line.split("\n") if (t := plain(x))]
    mods = line.get("mods") or []
    for mark in MARKS:
        if any((x.get("flags") or {}).get(mark) for x in (line, *mods)):
            kind = mark
    ranges = []
    for m in mods if len(mods) == 1 else ():     # the stat is made of two modifiers: separate ranges would only confuse
        for g in m.get("magnitudes") or []:
            lo, hi = str(g.get("min", "")), str(g.get("max", ""))
            if lo != hi:
                ranges.append(f"{lo}–{hi}")
    out = [ModLine(t, kind) for x in str(line.get("description") or "").split("\n") if (t := plain(x))]
    if out:
        out[0].tier = "+".join(t for m in mods if (t := m.get("tier")))
        out[0].ranges = ", ".join(ranges)
        for l in out:
            l.wanted = _stat(line) in wanted
    return out


def read_item(item: dict, wanted: frozenset[str] = frozenset()) -> TradeItem | None:
    """wanted: the stats searched for ("stat_123")."""
    base = plain(item.get("typeLine") or item.get("baseType"))
    if not base:
        return None
    gem = item.get("frameTypeId") == "Gem"
    rarity = "Gem" if gem else item.get("rarity") or item.get("frameTypeId") or "Normal"
    out = TradeItem(plain(item.get("name")) or base, base, rarity, int(item.get("ilvl") or 0))
    out.sockets = len(item.get("gemSockets") or ()) if gem else sum(s.get("type") == "rune" for s in item.get("sockets") or ())
    out.properties = [_property(p) for p in item.get("properties") or []]
    out.requirements = ", ".join(_requirement(p) for p in item.get("requirements") or [])
    ext = item.get("extended")
    ext = ext if isinstance(ext, dict) else {}   # gems have an empty list instead of a dictionary
    out.dps = [(title, float(ext[k])) for k, title in (("dps", "DPS"), ("pdps", "Physical DPS"), ("edps", "Elemental DPS"))
               if ext.get(k)]
    groups: dict[str, list[ModLine]] = {}
    for kind, key in GROUPS:
        for line in settle(item.get(key) or [], _in_range):
            groups.setdefault(kind, []).extend(_mod(line, kind, wanted))
    out.groups = [g for g in groups.values() if g]
    if item.get("identified") is False:
        out.states.append("Unidentified")
    out.states += list(dict.fromkeys(title for key, title in STATES if item.get(key)))
    return out
