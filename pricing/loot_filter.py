"""Loot filter: which rule shows or hides the item.

A filter consists of ``Show`` / ``Hide`` / ``Minimal`` blocks with conditions. The first matching block applies; a block
with ``Continue`` is applied and the search goes on (the result is the last one that matched). Conditions that cannot be
checked from the item text (level of the zone it dropped in, size, affix names) are treated as met and are listed in the
answer as assumptions.
"""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from pricing.item_text import ParsedItem

RARITY_ORDER = {"normal": 0, "magic": 1, "rare": 2, "unique": 3}
_ACTIONS = ("Show", "Hide", "Minimal")
_OPS = ("==", "!=", "<=", ">=", "<", ">", "=", "!")


@dataclass
class Condition:
    key: str
    op: str
    values: list[str]
    line: int


@dataclass
class Block:
    action: str                   # Show | Hide | Minimal
    line: int
    comment: str = ""
    conditions: list[Condition] = field(default_factory=list)
    cont: bool = False


@dataclass
class FilterMatch:
    block: Block | None           # the first rule that matched without assumptions
    # earlier rules that would match if an unverifiable condition is met: (rule, conditions)
    unless: list[tuple[Block, list[str]]] = field(default_factory=list)
    path: Path | None = None

    @property
    def visible(self) -> bool:
        return self.block is None or self.block.action != "Hide"

    def describe(self, tr=lambda text, **kw: text.format(**kw)) -> str:
        """tr is the translation function (``ui.i18n.tr``): this layer knows nothing about the interface."""
        if self.block is None:
            return tr("Loot filter: no rule matches (shown by default)")
        b = self.block
        text = tr({"Show": "Loot filter: shown by the rule at line {n}", "Hide": "Loot filter: hidden by the rule at line {n}",
                   "Minimal": "Loot filter: shown small by the rule at line {n}"}[b.action], n=b.line)
        if b.comment:
            text += f" ({b.comment[:60]})"
        for ub, conds in self.unless[:2]:
            if ub.action != b.action:
                text += tr("; but shown by line {n} if {conds}" if ub.action != "Hide" else "; but hidden by line {n} if {conds}",
                           n=ub.line, conds=", ".join(conds[:2]))
        return text


def parse_filter(text: str) -> list[Block]:
    blocks: list[Block] = []
    cur: Block | None = None
    for n, raw in enumerate(text.splitlines(), start=1):
        line, _, comment = raw.partition("#")
        line = line.strip()
        if not line:
            continue
        word = line.split()[0]
        if word in _ACTIONS:
            cur = Block(word, n, comment.strip())
            blocks.append(cur)
            continue
        if cur is None:
            continue
        if word == "Continue":
            cur.cont = True
            continue
        if word.startswith(("Set", "Play", "Minimap", "Disable", "Enable", "Custom")):
            continue                                   # styling, does not affect visibility
        rest = line[len(word):].strip()
        op = next((o for o in _OPS if rest.startswith(o)), "")
        rest = rest[len(op):].strip()
        try:
            values = shlex.split(rest)
        except ValueError:
            values = rest.split()
        cur.conditions.append(Condition(word, op, values, n))
    return blocks


def _cmp(a: float, op: str, b: float) -> bool:
    return {"": a == b, "=": a == b, "==": a == b, "!=": a != b, "!": a != b,
            "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


def _num(values: list[str]) -> list[float]:
    out = []
    for v in values:
        try:
            out.append(float(v))
        except ValueError:
            pass
    return out


def _text_match(actual: str, cond: Condition) -> bool:
    """Class / BaseType: "==" is an exact match with any of the values, no operator means a substring."""
    a = actual.lower()
    exact = cond.op in ("==", "=")
    hit = any((a == v.lower()) if exact else (v.lower() in a) for v in cond.values)
    return not hit if cond.op in ("!=", "!") else hit


def _bool(actual: bool, cond: Condition) -> bool:
    want = (cond.values[0].lower() == "true") if cond.values else True
    return actual == want


def check(cond: Condition, item: ParsedItem, area_level: int | None) -> bool | None:
    """True / False, or None if the item text is not enough to tell."""
    k = cond.key
    if k == "Class":
        return _text_match(item.item_class, cond)
    if k == "BaseType":
        return _text_match(item.base_type, cond)
    if k == "Rarity":
        r = RARITY_ORDER.get(item.rarity_key)
        if r is None:
            return False                               # currency, gems: they have no rarity in the filter
        targets = [RARITY_ORDER[v.lower()] for v in cond.values if v.lower() in RARITY_ORDER]
        if cond.op in ("", "=", "=="):
            return r in targets
        return any(_cmp(r, cond.op, t) for t in targets)
    numeric = {"ItemLevel": item.item_level, "StackSize": item.count if item.stack else 1,
               "Quality": item.quality or 0, "GemLevel": item.gem_level, "AreaLevel": area_level,
               "WaystoneTier": _waystone_tier(item)}
    if k in numeric:
        v = numeric[k]
        if v is None:
            return None
        return any(_cmp(v, cond.op, t) for t in _num(cond.values))
    flags = {"Corrupted": item.corrupted, "Mirrored": item.mirrored, "Identified": not item.unidentified,
             "AnyEnchantment": any(m.kind == "enchant" for m in item.mods),
             "TwiceCorrupted": "Twice Corrupted" in item.states}
    if k in flags:
        return _bool(flags[k], cond)
    if k == "UnidentifiedItemTier" and not item.unidentified:
        return False                                   # only an unidentified item has a tier
    if k in ("HasVaalUniqueMod", "IsVaalUnique") and not item.corrupted:
        return _bool(False, cond)                      # vaal modifiers only come from corruption
    return None


def _waystone_tier(item: ParsedItem) -> int | None:
    m = re.search(r"Tier (\d+)", item.base_type)
    if m:
        return int(m.group(1))
    for name, value in item.properties:
        if name == "Waystone Tier":
            return int(re.sub(r"\D", "", value) or 0) or None
    return None


def match(blocks: list[Block], item: ParsedItem, area_level: int | None = None) -> FilterMatch:
    """area_level: where the item dropped; if unknown, the item level is used (usually they match)."""
    area = area_level if area_level is not None else item.item_level
    result: Block | None = None
    unless: list[tuple[Block, list[str]]] = []
    for b in blocks:
        unknown = []
        ok = True
        for c in b.conditions:
            r = check(c, item, area)
            if r is None:
                unknown.append(f"{c.key} {c.op} {' '.join(c.values)}".replace("  ", " ").strip())
            elif not r:
                ok = False
                break
        if not ok:
            continue
        if unknown:                     # it is up to a condition that cannot be checked from the item text
            if not b.cont:
                unless.append((b, unknown))
            continue
        result = b
        if not b.cont:
            break
    return FilterMatch(result, unless)


def default_filter_dir() -> Path:
    docs = Path(os.environ.get("USERPROFILE", Path.home())) / "Documents"
    return docs / "My Games" / "Path of Exile 2"


def find_filter(configured: str = "") -> Path | None:
    """The path from the settings, otherwise the newest .filter in the game folder."""
    if configured:
        p = Path(configured)
        return p if p.is_file() else None
    d = default_filter_dir()
    files = sorted(d.glob("*.filter"), key=lambda p: p.stat().st_mtime, reverse=True) if d.is_dir() else []
    return files[0] if files else None


class LootFilter:
    """Cache of the parsed filter: re-read only if the file has changed."""

    def __init__(self, configured: str = ""):
        self.configured = configured
        self._key: tuple | None = None
        self._blocks: list[Block] = []
        self.path: Path | None = None

    def blocks(self) -> list[Block]:
        path = find_filter(self.configured)
        if path is None:
            self.path, self._blocks, self._key = None, [], None
            return []
        key = (str(path), path.stat().st_mtime)
        if key != self._key:
            self._blocks = parse_filter(path.read_text(encoding="utf-8-sig", errors="replace"))
            self._key, self.path = key, path
        return self._blocks

    def match(self, item: ParsedItem, area_level: int | None = None) -> FilterMatch | None:
        blocks = self.blocks()
        if not blocks:
            return None
        m = match(blocks, item, area_level)
        m.path = self.path
        return m
