"""Parses the PoE2 item text that the game puts on the clipboard on Ctrl+C.

    Item Class: Rings
    Rarity: Rare
    Grim Coil
    Sapphire Ring
    --------
    Requires: Level 40
    --------
    Item Level: 79
    --------
    +19% to Cold Resistance (implicit)
    --------
    +82 to maximum Life
    +31% to Fire Resistance
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pricing import ru_client

_SEP = re.compile(r"^-{4,}\s*$", re.MULTILINE)
_NUM = re.compile(r"\d+(?:\.\d+)?")
_MARKER = re.compile(r"\s*\((implicit|rune|enchant|crafted|fractured|desecrated|augmented|unmet)\)\s*$", re.I)
_MOD_MARKER = re.compile(r"\((implicit|rune|enchant|crafted|fractured|desecrated)\)\s*$", re.I)
_AUGMENTED = re.compile(r"\s*\((augmented|unmet)\)\s*$", re.I)
_PROP = re.compile(r"^([^\W\d_][^:]{0,40}):\s*(.+)$")
# extended description (Ctrl+Alt+C): "{ Prefix Modifier … }" and ranges "+82(80-99)", "-40(-40-+40)"
_ADV_HEADER = re.compile(r"^\{.*\}$")
_ADV_RANGE = re.compile(r"(?<=\d)\([+-]?\d+(?:\.\d+)?(?:-[+-]?\d+(?:\.\d+)?)?\)")
_UNID_TIER = re.compile(r"^Unidentified \(Tier \d+\)$")          # the game also writes the tier of an unidentified item
_SUPERIOR = re.compile(r"^(?:Superior|Exceptional) ")
# "Legacy of Jade(Amethyst-Topaz) — Unscalable Value" -> "Legacy of Jade"
_UNSCALABLE = re.compile(r"(?:\([^()\d]+-[^()\d]+\))?\s+— Unscalable Value$")
# the game's hints, not modifiers
_HELP = re.compile(r"^(?:Place into|Right click|Can only be equipped|Can be used|Shift click)\b")
STATE_LINES = {"Corrupted", "Unidentified", "Mirrored", "Split", "Unmodifiable", "Sanctified"}

RARITY_KEYS = {"normal": "normal", "magic": "magic", "rare": "rare", "unique": "unique",
               "currency": "currency", "gem": "gem", "quest": "normal"}


@dataclass(slots=True)
class ItemMod:
    text: str                  # without the "(implicit)" mark
    kind: str = "explicit"     # explicit | implicit | rune | enchant | crafted | fractured | desecrated

    @property
    def template(self) -> str:
        """"+82 to maximum Life" -> "+# to maximum Life" (the format of trade API stat texts)."""
        return _NUM.sub("#", self.text)

    @property
    def values(self) -> list[float]:
        return [float(v) for v in _NUM.findall(self.text)]

    @property
    def value(self) -> float | None:
        """One number for the filter: "Adds 3 to 7 Fire Damage" -> 5 (the average, as on trade)."""
        v = self.values
        return sum(v) / len(v) if v else None


@dataclass(slots=True)
class ParsedItem:
    item_class: str = ""
    rarity: str = ""
    name: str = ""
    base_type: str = ""
    properties: list[tuple[str, str]] = field(default_factory=list)
    requirements: str = ""
    item_level: int | None = None
    gem_level: int | None = None
    stack: tuple[int, int] | None = None
    quality: int | None = None
    mods: list[ItemMod] = field(default_factory=list)
    states: list[str] = field(default_factory=list)
    raw: str = ""
    local_name: str = ""           # name in the client language, for the stash search (empty: English)

    @property
    def rarity_key(self) -> str:
        return RARITY_KEYS.get(self.rarity.lower(), "normal")

    @property
    def double_header(self) -> bool:
        return self.rarity_key in ("rare", "unique") and self.name != self.base_type

    @property
    def count(self) -> int:
        return self.stack[0] if self.stack else 1

    @property
    def corrupted(self) -> bool:
        return "Corrupted" in self.states

    @property
    def mirrored(self) -> bool:
        return "Mirrored" in self.states

    @property
    def sanctified(self) -> bool:
        return "Sanctified" in self.states

    @property
    def unidentified(self) -> bool:
        return "Unidentified" in self.states

    @property
    def required_level(self) -> int | None:
        m = re.search(r"Level:?\s*(\d+)", self.requirements)
        return int(m.group(1)) if m else None

    @property
    def lookup_names(self) -> list[str]:
        """Candidates for the price lookup on the poe.ninja exchange."""
        out = [self.name]
        if self.base_type and self.base_type != self.name:
            out.append(self.base_type)
        return out


def _to_int(s: str) -> int | None:
    m = re.search(r"\d[\d,]*", s)
    return int(m.group(0).replace(",", "")) if m else None


def parse_item(text: str) -> ParsedItem | None:
    if ru_client.is_russian(text):
        translated = ru_client.to_english(text)
        it = parse_item(translated[0]) if translated else None
        if it is not None:
            it.raw, it.local_name = text, translated[1]
        return it
    if not text or "Rarity:" not in text:
        return None
    text = text.replace("\r\n", "\n").strip()
    blocks = [[_UNSCALABLE.sub("", _ADV_RANGE.sub("", l.strip())) for l in b.strip().splitlines()
               if l.strip() and not _ADV_HEADER.match(l.strip())] for b in _SEP.split(text)]
    blocks = [b for b in blocks if b]
    it = ParsedItem(raw=text)
    names: list[str] = []
    for line in blocks[0]:
        if line.startswith("Item Class:"):
            it.item_class = line.split(":", 1)[1].strip()
        elif line.startswith("Rarity:"):
            it.rarity = line.split(":", 1)[1].strip()
        else:
            names.append(line)
    if not names:
        return None
    it.name = names[0]
    it.base_type = names[1] if len(names) > 1 else names[0]
    if it.rarity_key not in ("currency", "gem"):        # "Superior Sapphire Ring": the base goes without the prefix
        it.base_type = _SUPERIOR.sub("", it.base_type)
        if len(names) == 1:
            it.name = it.base_type

    is_unique = it.rarity_key == "unique"
    is_currency = it.rarity_key == "currency"
    is_gem = it.rarity_key == "gem"
    mod_blocks: list[list[str]] = []
    for block in blocks[1:]:
        first = block[0]
        if first.startswith("Requires"):
            it.requirements = " ".join(block).replace("Requires:", "Requires").strip()
            continue
        if first.startswith("Item Level:"):
            it.item_level = _to_int(first)
            continue
        if len(block) == 1:
            state = {"Twice Corrupted": "Corrupted"}.get(first, _UNID_TIER.sub("Unidentified", first))
            if state in STATE_LINES:
                it.states.append(state)
                continue
        if first.startswith("Note:"):
            continue
        props = [m.groups() for l in block if (m := _PROP.match(l)) and not _MOD_MARKER.search(l)]
        # a gem has a line of tags above "Level: 14" in the same block
        if props and (is_gem or len(props) == len(block)):
            for k, v in props:
                v = _AUGMENTED.sub("", v)          # "+40% (augmented)" -> "+40%"
                it.properties.append((k.strip(), v.strip()))
                if k == "Stack Size":
                    a, _, b = v.partition("/")
                    if _to_int(a) is not None:
                        it.stack = (_to_int(a), _to_int(b) or 0)
                elif k == "Level" and it.gem_level is None:
                    it.gem_level = _to_int(v)
                elif k == "Quality":
                    it.quality = _to_int(v)
            continue
        if is_currency or is_gem or _HELP.match(first):
            continue                     # descriptions of currency and gems, instructions: not modifiers
        mod_blocks.append(block)

    # the last block of a unique without numbers is flavour text
    if is_unique and mod_blocks and not any(_NUM.search(l) for l in mod_blocks[-1]):
        mod_blocks.pop()
    # The text may lack the "(implicit)" mark. The main modifiers are the last block with numbers; unmarked lines in the
    # blocks before it are the base's own modifiers.
    plain = [i for i, b in enumerate(mod_blocks) if any(_NUM.search(l) and not _MOD_MARKER.search(l) for l in b)]
    main = plain[-1] if plain else 0
    # The game writes a property from a Vaal Orb as a separate block before the base's own modifier; on trade it is an
    # enchant.
    before = [i for i in plain if i < main]
    vaal = before[0] if it.corrupted and len(before) > 1 else -1
    for i, block in enumerate(mod_blocks):
        for l in block:
            m = _MARKER.search(l)
            kind = m.group(1).lower() if m else "explicit"
            if kind in ("augmented", "unmet"):
                kind = "explicit"
            if kind == "explicit" and i < main:
                kind = "enchant" if i == vaal else "implicit"
            it.mods.append(ItemMod(_MARKER.sub("", l).strip(), kind))
    return it
