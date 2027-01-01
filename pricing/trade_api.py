"""PoE2 trade search and listing analysis (the "Search" section of the evaluation window, as in PoE Overlay).

Data flow:  ParsedItem + QueryState -> build_query() -> POST search -> GET fetch (10 ids at a time) -> analyze() ->
SearchResult (mean/median/mode/range, histogram groups, table rows).

Network calls run in a separate thread with its own asyncio loop (``AsyncRunner``); the GUI gets the result through a
Future -> Qt signal. Request limits follow the ``X-Rate-Limit-*`` headers (on 429 there is a pause of ``Retry-After``).

If GGG changes the trade API format, only this file needs changes: build_query / _parse_listing.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
import re
import statistics
import threading
import time
from collections import Counter, defaultdict, deque
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import quote

import httpx
from rapidfuzz import fuzz, process

from pricing.item_text import ItemMod, ParsedItem
from pricing.trade_item import GROUPS, plain, settle

log = logging.getLogger(__name__)

SITE = "https://www.pathofexile.com"
API = f"{SITE}/api/trade2"


# ============================================================================ async runner
class AsyncRunner:
    """One asyncio loop in a daemon thread; submit() returns a concurrent Future."""

    def __init__(self, name: str = "trade"):
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, name=name, daemon=True)
        self._thread.start()

    def submit(self, coro) -> Future:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)


# ============================================================================ rate limit
class RateLimiter:
    """Sliding windows by the rules from the headers: "5:10:60,15:60:300" = hits:period:ban."""

    MAX_WAIT_S = 3.0               # do not wait silently for longer: the window shows a countdown

    def __init__(self, default_rules: list[tuple[int, int]]):
        self.rules = list(default_rules)
        self.hits: deque[float] = deque(maxlen=2048)      # there are rules of up to 600 requests per 6 hours
        self.blocked_until = 0.0
        self._lock = asyncio.Lock()

    def wait_s(self, now: float | None = None) -> float:
        """How long to wait for the next allowed request."""
        now = time.monotonic() if now is None else now
        wait = max(0.0, self.blocked_until - now)
        for max_hits, period in self.rules:
            window = [t for t in self.hits if now - t < period]
            if len(window) >= max(1, max_hits - 1):      # a margin of 1 request
                wait = max(wait, period - (now - window[0]) + 0.05)
        return wait

    async def acquire(self, max_wait: float | None = None) -> None:
        """max_wait: how long we are willing to wait silently (MAX_WAIT_S by default)."""
        limit = self.MAX_WAIT_S if max_wait is None else max_wait
        async with self._lock:
            while True:
                now = time.monotonic()
                wait = self.wait_s(now)
                if wait <= 0:
                    self.hits.append(now)
                    return
                if wait > limit:
                    raise RateLimited(f"Limit reached. Please try again in {math.ceil(wait)}s.", wait)
                await asyncio.sleep(wait)

    def update(self, headers: httpx.Headers) -> None:
        rules = headers.get("x-rate-limit-rules")
        if not rules:
            return
        parsed: list[tuple[int, int]] = []
        now = time.monotonic()
        for rule in rules.split(","):
            pol = headers.get(f"x-rate-limit-{rule.strip().lower()}")
            state = headers.get(f"x-rate-limit-{rule.strip().lower()}-state")
            if not pol:
                continue
            shorter = 0                      # windows go from short to long
            for p, s in zip(pol.split(","), (state or "").split(",") + [""] * 8):
                try:
                    hits, period, _ = (int(x) for x in p.split(":"))
                except ValueError:
                    continue
                parsed.append((hits, period))
                if s:
                    cur, _, restricted = (int(x) for x in s.split(":"))
                    if restricted:
                        self.blocked_until = max(self.blocked_until, now + restricted)
                    # sync the local counter with the server's. Requests missing from a short window are older than it:
                    # recording them as "now" would mean blocking ourselves
                    local = sum(1 for t in self.hits if now - t < period)
                    if cur > local:
                        self.hits = deque(sorted([*self.hits, *[now - shorter] * (cur - local)]), self.hits.maxlen)
                shorter = period
        if parsed:
            self.rules = parsed

    def on_429(self, retry_after: str | None) -> float:
        secs = float(retry_after or 60)
        self.blocked_until = time.monotonic() + secs
        return secs


class TradeError(Exception):
    pass


class TradeDown(TradeError):
    """The trade site does not answer or is temporarily unavailable: trying again later will help."""


class RateLimited(TradeError):
    def __init__(self, message: str, seconds: float = 0.0):
        super().__init__(message)
        self.seconds = seconds


# ============================================================================ stats
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


@dataclass(frozen=True, slots=True)
class StatMatch:
    id: str
    sign: int                      # "reduced" on trade is "increased" with a minus
    # the modifier's numbers in place of "#" (constant numbers of the template are not included)
    values: tuple[float, ...]

    @property
    def value(self) -> float | None:
        """One number for the filter: "Adds 3 to 7 Fire Damage" -> 5 (the average, as on trade)."""
        return sum(self.values) / len(self.values) if self.values else None


# "# to Accuracy Rating (Local)", "Recover #% of maximum Mana on Kill (Jewel)": the item does not show the mark
_QUALIFIER = re.compile(r"\s*\([a-z ]+\)$")


# "Adds Ritual Altars to a Map / 10 uses remaining": the game says "uses", the trade reference data says "use"
_USES = re.compile(r"\buses remaining\b", re.I)
USES_LEFT = re.compile(r"\buses? remaining\b", re.I)


class StatIndex:
    """Trade API modifier texts ("+# to maximum Life") -> stat ids by type.

    262 texts of the reference data contain constant numbers: "#% increased Attack Speed per 20 Dexterity". The
    modifier "8% increased Attack Speed per 20 Dexterity" is matched with such a text by template: the number 20 must
    match literally, and only 8 becomes the filter value."""

    KIND_TO_TYPE = {"explicit": "explicit", "implicit": "implicit", "rune": "augment", "enchant": "enchant",
                    "crafted": "crafted", "fractured": "fractured", "desecrated": "desecrated"}

    def __init__(self, data: dict):
        self.by_type: dict[str, dict[str, str]] = defaultdict(dict)
        # texts with constant numbers: type -> the "all numbers = #" form -> [(regex, id)]
        self.const: dict[str, dict[str, list[tuple[re.Pattern, str]]]] = defaultdict(lambda: defaultdict(list))
        # several stats can share one text ("+# to Spirit"): the item text does not tell them apart
        same: dict[tuple[str, str], list[str]] = defaultdict(list)
        for group in data.get("result", []):
            for e in group.get("entries", []):
                t = e.get("type") or e["id"].split(".", 1)[0]
                text = self._norm(e["text"])
                same[(t, _QUALIFIER.sub("", text).replace("+#", "#"))].append(e["id"])
                self.by_type[t][text] = e["id"]
                if _NUM_RE.search(text):
                    self.const[t][_NUM_RE.sub("#", text).replace("+#", "#")].append((self._pattern(text), e["id"]))
        # a mark the item does not show: "… Gold found in Map (Gold Piles)"
        self.bare = {t: {_QUALIFIER.sub("", x): i for x, i in d.items() if _QUALIFIER.search(x)} for t, d in self.by_type.items()}
        self._keys = {t: list(d) for t, d in self.by_type.items()}
        self._same = {i: ids for ids in same.values() for i in ids}

    @staticmethod
    def _norm(t: str) -> str:
        return _USES.sub("use remaining", " ".join(t.lower().replace("\n", " ").split()))

    @staticmethod
    def _pattern(text: str) -> re.Pattern:
        """Reference text -> regex: "#" captures a value, other numbers match literally."""
        parts = [re.escape(p) for p in text.replace("+#", "#").split("#")]
        return re.compile(r"[+-]?(\d+(?:\.\d+)?)".join(parts) + "$")

    def variants(self, stat_id: str) -> list[str]:
        """All ids trade may keep this modifier under. A regular, fractured, crafted or desecrated modifier affects
        the price the same way, and trade finds them all by "explicit.…": the other kinds must not be listed next to
        it, otherwise an "N of M" search would count one modifier as two."""
        kind, _, stat = stat_id.partition(".")
        if kind in ("fractured", "crafted", "desecrated") and f"explicit.{stat}" in self._same:
            stat_id = f"explicit.{stat}"
        return list(dict.fromkeys(self._same.get(stat_id, (stat_id,))))

    MAX_LINES = 4

    def merge_lines(self, mods: list[ItemMod], local: bool = False) -> list[ItemMod]:
        """A modifier of several lines is one stat on trade: join the lines if together they match it."""
        out, i = [], 0
        while i < len(mods):
            for n in range(min(self.MAX_LINES, len(mods) - i), 1, -1):
                part = mods[i:i + n]
                if len({m.kind for m in part}) == 1:
                    joined = ItemMod("\n".join(m.text for m in part), part[0].kind)
                    if self.match(joined, local, fuzzy=False):
                        out.append(joined)
                        i += n
                        break
            else:
                out.append(mods[i])
                i += 1
        return out

    def find(self, mod: ItemMod, local: bool = False) -> str | None:
        r = self.match(mod, local)
        return r.id if r else None

    def lookup(self, mod: ItemMod, local: bool = False) -> tuple[str, int] | None:
        """-> (stat id, sign of the value)."""
        r = self.match(mod, local)
        return (r.id, r.sign) if r else None

    def match(self, mod: ItemMod, local: bool = False, fuzzy: bool = True) -> StatMatch | None:
        """"implicit" without a mark in the text is a guess by the line's place: if no base has one like this, it is
        a property from a Vaal Orb."""
        found = self._match(mod, local, False)
        if found is None and mod.kind == "implicit":
            found = self._match(ItemMod(mod.text, "enchant"), local, False)
        return found or (self._match(mod, local, True) if fuzzy else None)

    def _match(self, mod: ItemMod, local: bool, fuzzy: bool) -> StatMatch | None:
        t = self.KIND_TO_TYPE.get(mod.kind, "explicit")
        if t not in self.by_type:
            t = "explicit"
        table = self.by_type.get(t, {})
        text = self._norm(mod.text)
        key = self._norm(mod.template)
        sign = -1 if "-#" in key else 1
        key = key.replace("-#", "#")
        variants = [(key, text, sign)]
        for a, b in (("reduced", "increased"), ("less", "more"), ("increased", "reduced"), ("more", "less"),
                     ("fewer", "additional")):
            if f" {a} " in key:
                variants.append((key.replace(f" {a} ", f" {b} "), text.replace(f" {a} ", f" {b} "), -sign))
        values = tuple(abs(v) for v in mod.values)
        for k, txt, sg in variants:
            for cand in (k, k.replace("+#", "#")):
                forms = (cand, cand + " (local)")
                for form in reversed(forms) if local else forms:
                    if form in table:
                        return StatMatch(table[form], sg, values)
            # constant numbers in the reference text
            shape = k.replace("+#", "#")
            consts = self.const.get(t, {})
            for form in (shape + " (local)", shape) if local else (shape, shape + " (local)"):
                for pat, sid in consts.get(form, ()):
                    m = pat.match(txt + " (local)" if form.endswith("(local)") else txt)
                    if m:
                        return StatMatch(sid, sg, tuple(float(g) for g in m.groups()))
        for k, _, sg in variants:
            for form in (k, k.replace("+#", "#")):
                if form in self.bare.get(t, {}):
                    return StatMatch(self.bare[t][form], sg, values)
        if not fuzzy:
            return None
        words = {"reduced", "increased", "less", "more"}
        m = process.extractOne(key, self._keys.get(t) or [], scorer=fuzz.ratio, score_cutoff=92)
        if m and words & set(m[0].split()) == words & set(key.split()) and not _NUM_RE.search(m[0]):
            return StatMatch(table[m[0]], sign, values)
        return None


# ============================================================================ query
# Tablet modifiers that hardly affect the price: tablets are bought for their mechanic (ritual, breach…), not for an
# extra essence on the map
_TABLET_JUNK = re.compile(
    r"^Map (?:contains|has|is inhabited by) .*\b(?:Essences?|Shrines?|Strongbox(?:es)?|Azmeri Spirits?|Rogue Exiles?|"
    r"Summoning Circles?|Rare Chests?|Magic Monsters)$|Gold found in Map$|Experience gain in Map$|"
    r"Quantity of Waystones found in Map$", re.I)
# Better general modifiers: needed only if there are none of the tablet's own mechanic. On Ritual tablets they are
# equally common above 10 and below 3 chaos (measured on 2026-12-23, 50 listings each)
_TABLET_COMMON = re.compile(
    r"^Monsters have \d+% increased Effectiveness$|Rarity of Items found in Map$|^\d+% increased Pack Size in Map$|"
    r"^Map has \d+% increased (?:number of Rare Monsters|Monster Rarity)$|^Map has .* additional random Modifiers?$|"
    r"^Unique Monsters have .* additional Rare Modifiers?$", re.I)
# …but on these kinds of tablets a general modifier raises the price by itself. Share of listings with it, cheap ->
# expensive (measured on 2026-12-25, up to 0.4 and from 2.5 divines): effectiveness: Abyss 2 -> 35%, Delirium 5 -> 40%,
# Expedition 10 -> 60%, Breach 28 -> 51%, Overseer 14 -> 37% (Temple 28 -> 32% does not count); rare monsters: Abyss 5
# -> 42%, Delirium 5 -> 18%
_TABLET_GOOD = ((re.compile(r"^Monsters have \d+% increased Effectiveness$", re.I),
                 ("Abyss", "Breach", "Delirium", "Expedition", "Overseer")),
                (re.compile(r"increased number of Rare Monsters$", re.I), ("Abyss", "Delirium")))
# These hold the price on their own: Omens are on 78% of expensive Ritual tablets and 2% of cheap ones; Abyssal Depths
# on Abyss, 68% and 0%
_TABLET_KEY = re.compile(r"chance to be Omens$|chance to lead to an Abyssal Depths$", re.I)


def is_tablet(item: ParsedItem) -> bool:
    return "tablet" in item.item_class.lower() or item.base_type.endswith("Tablet")


def _tablet_common(item: ParsedItem, text: str) -> bool:
    """A general modifier that does not raise the price of this kind of tablet."""
    return bool(_TABLET_COMMON.search(text)) and not any(
        rx.search(text) and any(f"{kind} Tablet" in item.base_type for kind in kinds) for rx, kinds in _TABLET_GOOD)


@dataclass
class QueryState:
    """What is included in the search (clickable rows of the evaluation window)."""

    name: bool = False
    base_type: bool = True
    item_level: bool = False
    gem_level: bool = False
    mods: set[int] = field(default_factory=set)
    status: str = "securable"      # securable | available | online | any
    props: set[str] = field(default_factory=set)      # filter ids from prop_filters()
    auto: bool = True              # the stats were chosen automatically -> the search may be relaxed
    league: str = ""
    # three states: "true" | "false" | "any"
    corrupted: str = "false"
    mirrored: str = "false"
    sanctified: str = "false"
    rarity: str = ""               # "" is any; "normal", "magic" means only those
    category: str = ""             # trade category ("accessory.ring") when the base does not matter
    max_level: bool = False        # required level not above the item's (levelling)
    value_mode: str = "exact"       # see VALUE_MODES
    pseudo: set[str] = field(default_factory=set)      # ids from pseudo_stats()
    # custom bounds (from, to) instead of value_mode; the key is "mod:3", "pseudo:<id>", "prop:<id>", "ilvl",
    # "gem_level"
    bounds: dict[str, tuple[float | None, float | None]] = field(default_factory=dict)
    must: set[int] = field(default_factory=set)      # modifiers the search never drops when relaxing
    lower_better: set[str] = field(default_factory=set)      # keys of modifiers where a smaller absolute value is better
    # the item level was included automatically -> if there are no such listings, search without it
    auto_level: bool = False

    @staticmethod
    def default_for(item: ParsedItem) -> "QueryState":
        q = QueryState()
        q.corrupted = "true" if item.corrupted else "false"
        q.mirrored = "true" if item.mirrored else "false"
        q.sanctified = "true" if item.sanctified else "false"
        # a white base is bought for chancing and crafting: magic and rare items on it do not count
        if item.rarity.lower() in ("normal", "magic"):
            q.rarity = item.rarity.lower()
        if _unknown_unique(item):
            q.rarity = "unique"
        if item.item_level and any(p.auto for p in _quality_and_sockets(item)):
            # an exceptional base is bought for crafting: on 2026-12-25 a Dueling Wand with two sockets cost from 7
            # divines, and from 13 with level 81
            q.item_level = q.auto_level = True
            if item.item_level > TOP_MOD_LEVEL:
                q.bounds["ilvl"] = (TOP_MOD_LEVEL, None)
        if item.rarity_key == "unique" and not item.unidentified:
            q.name = True
        if item.rarity_key == "gem" or item.gem_level:
            q.gem_level = True
        q.lower_better = {f"mod:{i}" for i, m in enumerate(item.mods) if is_drawback(m.text)}
        props = prop_filters(item)
        q.props = {p.id for p in props if p.auto}
        if item.rarity_key in ("rare", "magic") and not q.props:
            q.mods = {i for i, m in enumerate(item.mods) if m.kind != "implicit"}
            # three resistances of 30% and one of 90% cost the same: search by the sum, not by each one
            for p in pseudo_stats(item):
                if p.id == "pseudo.pseudo_total_resistance":
                    continue                       # overlaps with the elemental sum
                q.pseudo.add(p.id)
                q.mods -= set(p.parts)
        # what is valuable on a weapon but not part of DPS
        if item.rarity_key in ("rare", "magic") and "dps" in q.props:
            q.mods = {i for i, m in enumerate(item.mods) if m.kind != "implicit" and _WEAPON_EXTRA.search(m.text)}
        if q.name:                                 # the price of a unique depends on how its modifiers rolled
            q.mods = {i for i, m in enumerate(item.mods) if m.kind not in ("implicit", "rune", "enchant")
                      # a lucky Vaal outcome is part of the price
                      or m.kind == "enchant" and item.corrupted and not m.text.startswith("Allocates")}
            if q.mods:
                q.props = set()                    # a weapon's DPS follows from its modifiers
        if item.rarity_key in ("rare", "magic"):   # without such a modifier it is a different item with a different price
            q.must = {i for i in q.mods if _KEY_MOD.search(item.mods[i].text)}
        if is_tablet(item):
            # a tablet with 1 use left gets listed at the price of a full one: the remaining uses must not be below ours
            q.must = {i for i, m in enumerate(item.mods) if USES_LEFT.search(m.text) or _TABLET_KEY.search(m.text)}
            useful = {i for i in q.mods if not _TABLET_JUNK.search(item.mods[i].text)}
            own = {i for i in useful if not _tablet_common(item, item.mods[i].text)}
            q.mods = (own or useful) | q.must
        return q


@dataclass(frozen=True, slots=True)
class PropFilter:
    """An item property trade can search by (not a modifier): a map's drop chance, DPS, armour…"""

    id: str
    group: str
    label: str
    value: float
    auto: bool = False             # turn it on right away: this is what sets the price


_PROPS = {
    "Waystone Drop Chance": ("map_bonus", "map_filters", True),
    "Item Rarity": ("map_iir", "map_filters", True),
    "Pack Size": ("map_packsize", "map_filters", True),
    "Monster Rarity": ("map_rare_monsters", "map_filters", True),
    "Monster Effectiveness": ("map_magic_monsters", "map_filters", True),
    "Revives Available": ("map_revives", "map_filters", False),
    "Armour": ("ar", "equipment_filters", False),
    "Evasion Rating": ("ev", "equipment_filters", False),
    "Energy Shield": ("es", "equipment_filters", False),
    "Runic Ward": ("ward", "equipment_filters", False),
    "Block Chance": ("block", "equipment_filters", False),
    "Spirit": ("spirit", "equipment_filters", False),
    "Critical Hit Chance": ("crit", "equipment_filters", False),
    "Attacks per Second": ("aps", "equipment_filters", False),
}
_PROPS_CI = {k.lower(): (k, *v) for k, v in _PROPS.items()}
_DMG_RANGE = re.compile(r"(\d[\d,]*)\s*-\s*(\d[\d,]*)")


_TWO_HANDED = ("Bows", "Crossbows", "Staves", "Quarterstaves", "Two Hand Maces", "Two Hand Swords", "Two Hand Axes", "Talismans")
# What can have rune sockets. Properties cannot tell: a wand has neither defence nor attacks per second
_SOCKETED = frozenset((*_TWO_HANDED, "Body Armours", "Helmets", "Gloves", "Boots", "Shields", "Tower Shields", "Crest Shields",
                       "Targes", "Bucklers", "Foci", "Wands", "Sceptres", "Spears", "Flails", "Claws", "Daggers", "Traps",
                       "One Hand Maces", "One Hand Swords", "One Hand Axes"))
TOP_MOD_LEVEL = 82             # there are no modifiers above this level: for crafting, base 82 and base 86 are the same


def _sockets(item: ParsedItem) -> int | None:
    """How many sockets the item has; None: such items never have any. Some belts and rings do have sockets, so we
    look at the text first, not at the class."""
    text = next((v for k, v in item.properties if k == "Sockets"), None)
    if text is not None:
        return len(re.findall(r"\b[A-Z]\b", text))      # "S S" on gear, "G G G" on gems
    return 0 if item.item_class in _SOCKETED else None


def _quality_and_sockets(item: ParsedItem) -> list[PropFilter]:
    """An exceptional base has more of them than usual (quality above 20%, an extra socket), and that is what people
    pay for: on a white item it is searched right away, on others by click."""
    white, out = item.rarity_key == "normal", []
    if item.quality:
        out.append(PropFilter("quality", "type_filters", "Quality", item.quality, white and item.quality > 20))
    sockets = _sockets(item)
    if sockets is not None and item.rarity_key == "gem":
        out.append(PropFilter("gem_sockets", "misc_filters", "Sockets", sockets))
    elif sockets is not None:
        many = 3 if item.item_class in ("Body Armours", *_TWO_HANDED) else 2
        out.append(PropFilter("rune_sockets", "equipment_filters", "Sockets", sockets, white and sockets >= many))
    return out


def _unknown_unique(item: ParsedItem) -> bool:
    return item.rarity_key == "unique" and (item.unidentified or item.name == item.base_type)


def prop_filters(item: ParsedItem) -> list[PropFilter]:
    out: list[PropFilter] = []
    phys = other = ele = aps = 0.0
    # trade compares physical damage and defence as if quality had already been raised to 20% (on corrupted items it
    # cannot be raised)
    boost = 1.0 if item.corrupted else max(1.0, 1.2 / (1 + (item.quality or 0) / 100))
    note = " (20% quality)" if boost > 1 else ""
    for name, text in item.properties:
        num = re.search(r"\d[\d,]*(?:\.\d+)?", text)
        if num is None:
            continue
        value = float(num.group(0).replace(",", ""))
        if name.endswith("Damage"):
            avg = sum((float(a.replace(",", "")) + float(b.replace(",", ""))) / 2 for a, b in _DMG_RANGE.findall(text))
            if name.startswith("Physical"):
                phys += avg
            else:
                other += avg
                if not name.startswith("Chaos"):
                    ele += avg
            continue
        spec = _PROPS_CI.get(name.lower())
        if spec is None:
            continue
        label, pid, group, auto = spec
        if group == "map_filters" and "waystone" not in item.base_type.lower():
            continue
        if pid == "aps":
            aps = value
        if pid in ("ar", "ev", "es"):
            value, label = float(round(value * boost)), label + note
        out.append(PropFilter(pid, group, label, value, auto))
    phys *= boost
    note = note if phys else ""
    if aps and phys + other:            # DPS sets the price of a weapon, not separate modifiers
        dps = [PropFilter("dps", "equipment_filters", "DPS" + note, round((phys + other) * aps, 1), True)]
        if phys and other:
            dps.append(PropFilter("pdps", "equipment_filters", "Physical DPS" + note, round(phys * aps, 1)))
        if ele and (phys or other > ele):
            dps.append(PropFilter("edps", "equipment_filters", "Elemental DPS", round(ele * aps, 1)))
        out = dps + out
    return out + _quality_and_sockets(item)


# ---------------------------------------------------------------- pseudo stats
_RES = re.compile(r"^([+-]\d+)% to (.+?) Resistances?$", re.I)
_ATTR = re.compile(r"^([+-]\d+) to (.+)$", re.I)
_ATTR_NAMES = ("strength", "dexterity", "intelligence")


@dataclass(frozen=True, slots=True)
class PseudoStat:
    id: str
    label: str
    value: float
    parts: tuple[int, ...]         # indexes of the modifiers the value is made of


def pseudo_stats(item: ParsedItem, min_parts: int = 2) -> list[PseudoStat]:
    """The sums trade searches as "total": resistances, attributes, life, mana. Usually only if the stat is made of
    at least two modifiers; otherwise it is no better than the modifier itself. Negative numbers are subtracted, as
    on trade (checked on Ventor's Gamble: 27 − 40 + 32 = 19)."""
    ele: dict[int, float] = {}
    chaos: dict[int, float] = {}
    attrs: dict[int, float] = {}
    flat: dict[str, dict[int, float]] = {"life": {}, "mana": {}}
    for i, m in enumerate(item.mods):
        t = m.text.strip()
        if r := _RES.match(t):
            v, kinds = float(r.group(1)), r.group(2).lower()
            n = 3 if "all elemental" in kinds else sum(k in kinds for k in ("fire", "cold", "lightning"))
            if n:
                ele[i] = v * n
            if "chaos" in kinds:
                chaos[i] = v
        elif a := _ATTR.match(t):
            v, what = float(a.group(1)), a.group(2).lower()
            if what == "all attributes":
                attrs[i] = v * 3
            elif what in ("maximum life", "maximum mana"):
                flat[what.split()[1]][i] = v
            else:
                n = sum(k in what for k in _ATTR_NAMES)
                if n and all(w in _ATTR_NAMES + ("and",) for w in what.split()):
                    attrs[i] = v * n
    out: list[PseudoStat] = []
    for pid, label, parts in (("pseudo.pseudo_total_elemental_resistance", "Total Elemental Resistance", ele),
                              ("pseudo.pseudo_total_resistance", "Total Resistance", {**ele, **chaos} if chaos else {}),
                              ("pseudo.pseudo_total_attributes", "Total Attributes", attrs),
                              ("pseudo.pseudo_total_life", "Total maximum Life", flat["life"]),
                              ("pseudo.pseudo_total_mana", "Total maximum Mana", flat["mana"])):
        if len(parts) >= min_parts and sum(parts.values()) > 0:
            out.append(PseudoStat(pid, label, sum(parts.values()), tuple(sorted(parts))))
    return out


def find_base_type(name: str, bases: set[str]) -> str:
    """"Seething Sapphire Ring of the Drake" -> "Sapphire Ring": the affixes of magic items are part of the name, and
    trade accepts only the base. The longest match is taken."""
    if name in bases:
        return name
    padded = f" {name} "
    return max((b for b in bases if f" {b} " in padded), key=len, default=name)


def is_equipment(item: ParsedItem) -> bool:
    """Armour and weapons: their "#% increased Armour" style modifiers are local."""
    names = {k.lower() for k, _ in item.properties}
    return bool(names & {"armour", "evasion rating", "energy shield", "attacks per second", "block chance"})


VALUE_MODES = ("-10%", "exact", "rounded", "any")      # how to bound stat values


_KEY_MOD = re.compile(r"^\+\d+ to Level of all .*Skills$", re.I)      # holds the price on its own
_WEAPON_EXTRA = re.compile(r"to Level of all|Critical|additional (?:Arrow|Projectile)", re.I)
_NEGATIVE = re.compile(r"\b(?:reduced|less)\b|(?:^|\s)-\d", re.I)
_POSITIVE = re.compile(r"\b(?:increased|more)\b", re.I)
_WANT_LOW = re.compile(r"requirements|cost(?!.*efficiency)|\btaken\b|\bon you\b|against you|penalty|slow|charges (?:used|per use)"
                       r"|^enemies|delay", re.I)
_ALWAYS_LOW = re.compile(r"attribute requirements|cost(?!.*efficiency)|damage taken$|charges (?:used|per use)|slowing potency", re.I)


def is_drawback(text: str) -> bool:
    """The modifier hurts its owner: "18% reduced Rarity", "10% increased Attribute Requirements". The smaller the
    number, the better."""
    if _NEGATIVE.search(text):
        return not _WANT_LOW.search(text)
    return bool(_POSITIVE.search(text) and _ALWAYS_LOW.search(text))


def stat_bound(v: float, mode: str, min_range: float = 0.1) -> dict | None:
    """Bound for a stat value. v < 0 is "reduced": the same or stronger means max."""
    if mode == "any":
        return None
    if mode == "exact":
        b = round(v, 2)
    elif mode == "rounded":                  # down to a "round" step: 87 -> 80, 7 -> 7, 135 -> 130
        step = 10 ** max(0, len(str(int(abs(v)))) - 2) * (5 if abs(v) >= 20 else 1)
        b = math.floor(abs(v) / step) * step * (1 if v > 0 else -1)
    else:
        b = round(v * (1 - min_range), 2)
    return {"min": b} if v > 0 else {"max": b}


_ROUNDED = {f"prop:{p}" for p in ("dps", "pdps", "edps", "ar", "ev", "es")}


def effective_bound(q: QueryState, key: str, value: float, min_range: float = 0.1) -> tuple[float | None, float | None]:
    """The bounds (from, to) the value goes into the search with; None: not bounded. For "reduced", absolute values."""
    if key in q.bounds:
        return q.bounds[key]
    if key == "prop:rune_sockets":
        # there are no sockets but the row was turned on: the user wants the same item with a socket
        return max(value, 1), None
    if key in ("ilvl", "gem_level", "prop:map_revives", "prop:quality", "prop:gem_sockets"):
        return value, None
    # the game shows rounded numbers, trade calculates with exact ones
    if key in _ROUNDED and q.value_mode == "exact":
        return math.floor(value - max(1.0, value * 0.01)), None
    # the property is on, so its value matters
    mode = "-10%" if key.startswith("prop:") and q.value_mode == "any" else q.value_mode
    if key in q.lower_better:
        b = stat_bound(abs(value), mode, -min_range)
        return (None, b["min"]) if b else (None, None)
    b = stat_bound(abs(value), mode, min_range)
    return (b["min"], None) if b else (None, None)


def _bound_filter(q: QueryState, key: str, value: float, min_range: float, sign: int = 1) -> dict | None:
    lo, hi = effective_bound(q, key, value, min_range)
    if sign < 0:          # "12% reduced X" = increased X ≤ −10.8: the same or stronger is max, not min
        lo, hi = (None if hi is None else -hi), (None if lo is None else -lo)
    out = {k: v for k, v in (("min", lo), ("max", hi)) if v is not None}
    return out or None


def bound_step(value: float) -> float:
    """Mouse wheel step: noticeable for large numbers, precise for small ones."""
    v = abs(value)
    if v < 10 and v != int(v):
        return 0.1
    return 1 if v < 100 else 5 if v < 1000 else 50


def stat_filters(item: ParsedItem, q: QueryState, stats: StatIndex | None, min_range: float = 0.1,
                 must: bool | None = None) -> list[list[dict]]:
    """The chosen stats; each is a list of equivalent filters, one of which will match. must: only the required ones
    (True) or only the rest (False)."""
    return [variants for _, variants in named_filters(item, q, stats, min_range, must)]


def named_filters(item: ParsedItem, q: QueryState, stats: StatIndex | None, min_range: float = 0.1,
                  must: bool | None = None) -> list[tuple[str, list[dict]]]:
    """The same as stat_filters(), but with the name of each stat."""
    out: list[tuple[str, list[dict]]] = []
    if stats is not None:
        for i in sorted(q.mods):
            if must is not None and must != (i in q.must):
                continue
            mod = item.mods[i]
            found = stats.match(mod, local=is_equipment(item))
            if found is None:
                log.info("no trade stat for %r", mod.text)
                continue
            bound = _bound_filter(q, f"mod:{i}", found.value, min_range, found.sign) if found.value is not None else None
            out.append((mod.text, [{"id": sid, "value": bound} if bound else {"id": sid}
                                   for sid in stats.variants(found.id)]))
    for p in pseudo_stats(item) if q.pseudo and not must else ():
        if p.id in q.pseudo:
            bound = _bound_filter(q, f"pseudo:{p.id}", p.value, min_range)
            out.append((f"Σ {p.label}: +{p.value:g}", [{"id": p.id, "value": bound} if bound else {"id": p.id}]))
    return out


def missing_stats(lot: dict, wanted: list[tuple[str, list[dict]]], stats: StatIndex | None
                  ) -> tuple[tuple[str, float | None], ...] | None:
    """Which of the searched stats the listing lacks: (name, how much it has; None: not at all). None instead of a
    list: trade sent the modifiers in an unfamiliar form, so they cannot be compared."""
    def own(line: dict) -> bool:                  # the line's stat is the one its text is about
        found = stats.match(ItemMod(plain(line.get("description")), "explicit"), fuzzy=False)
        stat = str(line.get("hash") or "").rsplit(".", 1)[-1]
        return found is not None and stat in {i.rsplit(".", 1)[-1] for i in stats.variants(found.id)}
    mods: list[ItemMod] = []
    have: dict[tuple[str, str], float] = {}        # (kind, "stat_123") -> value
    for kind, key in GROUPS:
        lines = lot.get(key) or []
        for line in settle(lines, own) if stats is not None else lines:
            if not isinstance(line, dict) or not line.get("hash"):
                return None
            mod = ItemMod(plain(line.get("description")), kind)
            found = stats.match(mod) if stats is not None else None
            value = found.value * found.sign if found and found.value is not None else mod.value or 0.0
            k = kind, line["hash"].rsplit(".", 1)[-1]
            have[k] = have.get(k, 0.0) + value
            mods.append(mod)
    totals = {p.id: p.value for p in pseudo_stats(ParsedItem(mods=mods), 1)}
    # trade adds strength to life and intelligence to mana: 2 per point
    for pid, attr in (("pseudo.pseudo_total_life", "strength"), ("pseudo.pseudo_total_mana", "intelligence")):
        extra = sum(2 * float(a.group(1)) for m in mods if (a := _ATTR.match(m.text))
                    and (attr in a.group(2).lower() or a.group(2).lower() == "all attributes"))
        if extra:
            totals[pid] = totals.get(pid, 0.0) + extra
    out: list[tuple[str, float | None]] = []
    for label, variants in wanted:
        got = None
        for f in variants:
            kind, _, stat = f["id"].partition(".")
            kind = "rune" if kind == "augment" else kind if kind in ("implicit", "enchant") else "explicit"
            value = totals.get(f["id"]) if f["id"].startswith("pseudo.") else have.get((kind, stat))
            if value is None:
                continue
            got = value
            bound = f.get("value") or {}
            if bound.get("min", value) - 0.01 <= value <= bound.get("max", value) + 0.01:
                break
        else:
            out.append((label, got))
    return tuple(out)


def build_query(item: ParsedItem, q: QueryState, stats: StatIndex | None, min_range: float = 0.1,
                need: int | None = None) -> dict:
    """need: how many of the chosen stats must match (None: all of them, 0: stats do not matter)."""
    query: dict = {"status": {"option": q.status}, "stats": [{"type": "and", "filters": []}], "filters": {}}
    if q.name and item.rarity_key == "unique" and not _unknown_unique(item):
        query["name"] = item.name
    if q.base_type or q.name:
        query["type"] = item.base_type
    misc: dict = {}
    types: dict = {}
    if q.rarity:
        types["rarity"] = {"option": q.rarity}
    if q.rarity == "unique" and _unknown_unique(item):
        # the name is unknown: look for the same unidentified uniques on this base
        misc["identified"] = {"option": "false"}
    if q.category:
        types["category"] = {"option": q.category}
    if q.item_level and item.item_level:
        types["ilvl"] = _bound_filter(q, "ilvl", item.item_level, min_range) or {}
    if q.gem_level and item.gem_level:
        misc["gem_level"] = _bound_filter(q, "gem_level", item.gem_level, min_range) or {}
    for key in ("corrupted", "mirrored", "sanctified"):
        opt = getattr(q, key)
        if opt in ("true", "false"):
            misc[key] = {"option": opt}
    if q.max_level and item.required_level:
        query["filters"]["req_filters"] = {"filters": {"lvl": {"max": item.required_level}}}
    if types:
        query["filters"]["type_filters"] = {"filters": types}
    for p in prop_filters(item):
        if p.id in q.props:
            bound = _bound_filter(q, f"prop:{p.id}", p.value, min_range) or {}
            query["filters"].setdefault(p.group, {"filters": {}})["filters"][p.id] = bound
    if misc:
        query["filters"].setdefault("misc_filters", {"filters": {}})["filters"].update(misc)
    fixed = stat_filters(item, q, stats, min_range, must=True)
    if need is not None:
        need = max(0, need - len(fixed))
    wanted = stat_filters(item, q, stats, min_range, must=False) if need != 0 else []
    group = query["stats"][0]
    group["filters"] = [f for variants in wanted for f in variants]
    need = len(wanted) if need is None else min(need, len(wanted))
    if need < len(group["filters"]):
        # variants of one stat never occur together on an item, so "N filters" = "N stats"
        group["type"], group["value"] = "count", {"min": need}
    if fixed:
        query["stats"].append({"type": "and", "filters": [f for variants in fixed for f in variants]})
    return {"query": query, "sort": {"price": "asc"}}


# ============================================================================ results
@dataclass
class Listing:
    amount: float                # in the listing's currency
    currency: str
    amount_ex: float | None      # converted to Ex
    seller: str
    indexed: datetime | None
    instant: bool
    item: dict = field(default_factory=dict, repr=False)      # the whole item, for the card shown on hover
    # see missing_stats(); None: the search was not relaxed
    missing: tuple[tuple[str, float | None], ...] | None = None


@dataclass
class TableRow:
    amount: float                # in the target currency
    count: int
    seller: str
    age: str
    tradetype: str               # instantbuyout | whisper
    price: float = 0.0           # as priced by the seller, without conversion
    currency: str = ""
    item: dict = field(default_factory=dict, repr=False)      # the item of the cheapest of these listings
    missing: tuple[tuple[str, float | None], ...] | None = None


@dataclass
class Group:
    value: float
    count: int
    hidden: int = 0


@dataclass
class SearchResult:
    search_id: str
    total: int
    listings: list[Listing]
    currency: str = "exalted"           # target display currency
    mean: float = 0.0
    median: float = 0.0
    median_div: float = 0.0             # median in divines; 0: the rate is unknown
    mode: float = 0.0
    min: float = 0.0
    max: float = 0.0
    groups: list[Group] = field(default_factory=list)
    rows: list[TableRow] = field(default_factory=list)
    url: str = ""
    matched: tuple[int, int] = (0, 0)        # how many of the chosen stats must match, and out of how many
    outliers: int = 0                        # hidden listings cheaper than OUTLIER_SHARE of the median
    # prices differ several times over: the median says nothing, the cheap listings are the guide
    wide: bool = False
    wanted: frozenset[str] = frozenset()     # the stats searched for ("stat_123")
    notes: list[str] = field(default_factory=list)   # what else to say below the result
    # listings closer than the ones shown but too rare for a median: (stats matched, number of such listings, the
    # cheapest one)
    closest: tuple[int, int, Listing] | None = None
    # prices differ several times over and the search was relaxed: (the listing that starts the most expensive set of
    # stats; what that set lacks)
    similar: tuple[Listing, tuple[str, ...]] | None = None
    # when trade answered: the result may come from the cache
    fetched: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class Impact:
    """A stat and the price without it: how much it holds the price."""

    label: str
    median_without: float | None     # Ex; None: there are no listings without it
    base: float                      # Ex, the median with it
    total_without: int

    @property
    def share(self) -> float | None:
        """The share of the price the stat gives: 0.6 means the median is 60% lower without it."""
        if self.median_without is None or not self.base:
            return None
        return max(-1.0, min(1.0, 1 - self.median_without / self.base))


def from_now(dt: datetime | None) -> str:
    """Like moment.fromNow(): "a few seconds ago", "5 minutes ago", "2 days ago"."""
    if dt is None:
        return ""
    s = (datetime.now(timezone.utc) - dt).total_seconds()
    for limit, div, one, many in ((45, 1, "a few seconds", None), (90, 60, "a minute", None),
                                  (45 * 60, 60, None, "minutes"), (90 * 60, 3600, "an hour", None),
                                  (22 * 3600, 3600, None, "hours"), (36 * 3600, 86400, "a day", None),
                                  (26 * 86400, 86400, None, "days"), (46 * 86400, 2592000, "a month", None),
                                  (320 * 86400, 2592000, None, "months")):
        if s < limit:
            return f"{one} ago" if one else f"{round(s / div)} {many} ago"
    return f"{max(1, round(s / 31536000))} years ago" if s >= 548 * 86400 else "a year ago"


OUTLIER_SHARE = 0.6
# how many times the median is above the cheap listings (the third one or, if there are few, the second or the first)
WIDE_RATIO = 3
OUTLIER_MAX = 0.2                       # fakes are few: if there are more cheap listings than that, this is the market


def _low(prices: list) -> int:
    """Number of the first listing that can be trusted: the third from the start or, if there are few, the second or
    the first."""
    return min(2, len(prices) // 4)


def _dearest_set(lots: list[Listing]) -> tuple[Listing, tuple[str, ...]] | None:
    """A relaxed search mixes listings that lack different stats, and the cheapest are those without the most
    valuable one. But the item is worth no less than any of these sets, since it has all the stats, so the guide is
    the most expensive set."""
    sets: dict[tuple[str, ...], list[Listing]] = defaultdict(list)
    for l in lots:
        if l.missing:
            sets[tuple(label for label, _ in l.missing)].append(l)
    starts = []
    for gone, same in sets.items():
        if len(same) >= 3:                       # one or two listings can cost anything
            same.sort(key=lambda l: l.amount_ex)
            starts.append((same[_low(same)], gone))
    return max(starts, key=lambda s: s[0].amount_ex, default=None)


def analyze(res: SearchResult, to_ex: Callable[[str], float | None], currency: str) -> SearchResult:
    """Conversion to the target currency, statistics, histogram groups and table rows."""
    rate = to_ex(currency) or 1.0
    vals: list[tuple[float, Listing]] = []
    for l in res.listings:
        if l.amount_ex is None:
            continue
        vals.append((round(l.amount_ex / rate, 2), l))
    res.currency, res.wide, res.similar = currency, False, None
    if not vals:
        return res
    # Listings much cheaper than the median are often fake: the seller does not answer. Instant buyout cannot be faked,
    # such a listing would simply be bought, so its price is real however low it is
    res.outliers = 0
    if len(vals) >= 5:
        med = statistics.median(v for v, _ in vals)
        kept = [(v, l) for v, l in vals if l.instant or v >= med * OUTLIER_SHARE]
        if len(vals) - len(kept) <= len(vals) * OUTLIER_MAX:
            res.outliers = len(vals) - len(kept)
            vals = kept
    nums = [v for v, _ in vals]
    exact = sorted(l.amount_ex for _, l in vals)              # without rounding: small prices get lost in divines
    res.wide = len(exact) >= 3 and statistics.median(exact) >= WIDE_RATIO * exact[_low(exact)]
    if res.wide and (best := _dearest_set([l for _, l in vals])) and best[0].amount_ex > exact[_low(exact)]:
        res.similar = best
    res.mean = round(statistics.fmean(nums), 2)
    res.median = round(statistics.median(nums), 2)
    div = to_ex("divine")
    res.median_div = statistics.median(l.amount_ex for _, l in vals) / div if div else 0.0
    res.mode = Counter(nums).most_common(1)[0][0]
    res.min, res.max = min(nums), max(nums)
    # groups: no more than 15 columns, the values are rounded to "nice" steps
    distinct = sorted(set(nums))
    if len(distinct) > 15:
        step = (res.max - res.min) / 14 or 1
        key = lambda v: round(res.min + round((v - res.min) / step) * step, 2)  # noqa: E731
    else:
        key = lambda v: v  # noqa: E731
    seller_count = Counter(l.seller for _, l in vals)
    groups: dict[float, Group] = {}
    for v, l in vals:
        g = groups.setdefault(key(v), Group(key(v), 0))
        if seller_count[l.seller] > 1 and any(o is not l and o.seller == l.seller and key(ov) == key(v)
                                              for ov, o in vals):
            g.hidden += 1
        g.count += 1
    res.groups = [groups[k] for k in sorted(groups)]
    rows: dict[tuple, TableRow] = {}
    for v, l in vals:
        r = rows.get((l.seller, l.amount, l.currency))
        if r is None:
            rows[(l.seller, l.amount, l.currency)] = TableRow(
                v, 1, l.seller, from_now(l.indexed), "instantbuyout" if l.instant else "whisper", l.amount, l.currency,
                l.item, l.missing)
        else:
            r.count += 1
    res.rows = sorted(rows.values(), key=lambda r: r.amount)
    return res


# ============================================================================ client
class TradeClient:
    def __init__(self, cache_dir: Path, contact: str = "", poesessid: str = "", fetch_count: int = 20):
        ua = "poe2-overlay/0.2"
        if contact:
            ua += f" (contact: {contact})"
        self.headers = {"User-Agent": ua, "Accept": "application/json"}
        self.cookies = {"POESESSID": poesessid} if poesessid else {}
        self.fetch_count = fetch_count
        self.cache_dir = cache_dir
        self.search_limit = RateLimiter([(5, 10), (15, 60)])
        self.fetch_limit = RateLimiter([(10, 4), (30, 60)])
        self._client: httpx.AsyncClient | None = None
        self._stats: StatIndex | None = None
        self._bases: set[str] | None = None
        self._uniques: dict[str, list[str]] | None = None
        self._cache: dict[str, tuple[float, SearchResult]] = {}
        self._offers: dict[str, tuple[float, tuple]] = {}

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            # HTTP/1.1 keep-alive: repeated searches without a TLS handshake (saves ~150 ms)
            self._client = httpx.AsyncClient(headers=self.headers, cookies=self.cookies,
                                             timeout=httpx.Timeout(self.TIMEOUT_S, connect=5),
                                             limits=httpx.Limits(max_keepalive_connections=4))
        return self._client

    TIMEOUT_S = 8.0
    RETRY_S = 1.0                  # pause before the second attempt
    DOWN = (500, 502, 503, 504, 520, 521, 522, 523, 524)      # 52x: Cloudflare could not reach trade

    async def _request(self, limiter: RateLimiter, method: str, url: str, max_wait: float | None = None,
                       **kw) -> dict:
        # Under load, trade often loses a single request and handles the next one right away: try twice
        for last in (False, True):
            await limiter.acquire(max_wait)
            try:
                r = await self.client().request(method, url, **kw)
            except httpx.TransportError as exc:          # timeout, dropped connection, no network
                problem = type(exc).__name__
            else:
                limiter.update(r.headers)
                if r.status_code not in self.DOWN:
                    break
                problem = f"HTTP {r.status_code}"
            log.warning("trade request failed: %s%s", problem, "" if last else ", trying again")
            if last:
                raise TradeDown(problem)
            await asyncio.sleep(self.RETRY_S)
        if r.status_code == 429:
            secs = limiter.on_429(r.headers.get("retry-after"))
            raise RateLimited(f"Limit reached. Please try again in {secs:.0f}s.", secs)
        if r.status_code >= 400:
            raise TradeError(f"HTTP {r.status_code}: {r.text[:200]}")
        return r.json()

    async def _cached_data(self, name: str) -> dict:
        """Trade reference data (/data/stats, /data/items), cached for a day."""
        path = self.cache_dir / f"trade_{name}.json"
        if path.exists() and time.time() - path.stat().st_mtime < 86400:
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                pass
        data = await self._request(self.fetch_limit, "GET", f"{API}/data/{name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return data

    async def stats(self) -> StatIndex:
        if self._stats is None:
            self._stats = StatIndex(await self._cached_data("stats"))
        return self._stats

    def mod_value(self, item: ParsedItem, i: int) -> float | None:
        """The modifier's number that goes into the filter (without the template's constant numbers if the reference
        data is already loaded)."""
        m = self._stats.match(item.mods[i], is_equipment(item)) if self._stats is not None else None
        return m.value if m else item.mods[i].value

    async def base_types(self) -> set[str]:
        if self._bases is None:
            data = await self._cached_data("items")
            self._bases = {e["type"] for g in data.get("result", []) for e in g.get("entries", []) if e.get("type")}
        return self._bases

    async def unique_names(self, base: str) -> list[str]:
        """Which uniques exist on this base (for an unidentified unique)."""
        if self._uniques is None:
            data = await self._cached_data("items")
            self._uniques = defaultdict(list)
            for g in data.get("result", []):
                for e in g.get("entries", []):
                    if (e.get("flags") or {}).get("unique") and e.get("name"):
                        self._uniques[e["type"]].append(e["name"])
        return sorted(set(self._uniques.get(base, [])))

    # the same item is often checked again a few minutes later; fresh prices are one button away in the window
    CACHE_S = 1800.0

    async def search(self, item: ParsedItem, q: QueryState, to_ex: Callable[[str], float | None],
                     progress: Callable[[int, int], None] | None = None, fresh: bool = False) -> SearchResult:
        """fresh: forget the previous answer to this request and ask trade again."""
        stats = await self.stats() if q.mods else None
        if item.rarity_key in ("magic", "normal"):
            item.base_type = find_base_type(item.base_type, await self.base_types())
        league = quote(q.league)
        first = build_query(item, q, stats)
        key = json.dumps([q.league, self.fetch_count, q.auto, q.auto_level, first], sort_keys=True)
        # really forget it: if the limit gets in the way, a retry must not return the old answer
        if fresh:
            self._cache.pop(key, None)
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < self.CACHE_S:
            log.info("trade search from cache (%.0f s old)", time.monotonic() - hit[0])
            if progress:
                progress(hit[1].total, len(hit[1].listings))
            return copy.copy(hit[1])
        notes: list[str] = []
        if stats is not None:
            missing = [item.mods[i].text for i in sorted(q.mods) if stats.match(item.mods[i], is_equipment(item)) is None]
            notes += [f"Not on trade, ignored: {t}" for t in missing]
        if _unknown_unique(item):
            names = await self.unique_names(item.base_type)
            if names:
                notes.append("Unidentified. Could be: " + ", ".join(names[:6]) + ("…" if len(names) > 6 else ""))
        # Exact copies of a rare item usually do not exist: an automatic selection is relaxed to "N of M stats". Usually
        # no more than three requests (the limit is 5 searches per 10 s); if the user ticked the stats, they are
        # followed strictly.
        full = len(stat_filters(item, q, stats))
        needs = [full]
        if q.auto and full > 1:
            # all copies of a unique have the same modifiers, and one roll often holds the price: drop only one stat
            fixed = len(stat_filters(item, q, stats, must=True))
            loose = full - 1 if q.name else fixed + math.ceil((full - fixed) * 0.6)
            if fixed < loose < full:
                # First without any one stat. "N of M" sorted by price shows the cheapest combinations: on 2026-12-28 a
                # ring by "3 of 5" had 2589 listings from 1 chaos, and by "4 of 5", 45 listings with a median of 30
                # divines
                needs.append(full - 1)
            needs += [loose] if max(fixed, 1) <= loose < full else []
            # a "+2 to skills" alone is not enough: such items cost several times less
            if fixed and not is_tablet(item):
                needs.append(fixed + math.ceil((full - fixed) * 0.4))
            elif fixed:
                needs.append(fixed)                # the last attempt: only what is required
        if q.auto and full and q.name:             # a rare unique: the price of any copy is better than nothing
            needs.append(0)
        near: tuple[int, dict] | None = None       # the closest step that has listings, but only a few
        for need in dict.fromkeys(needs):
            data = await self._post_search(league, item, q, stats, need)
            # a couple of close listings say more about the price than a hundred distant ones, especially for an item
            # with a key modifier
            enough = 5
            if not q.name and not is_tablet(item):
                enough = 1 if need < full and q.must else 3 if need >= full - 1 else 5
            found = int(data.get("total", 0))
            if found >= enough:
                break
            if found and near is None:
                near = need, data
        if q.auto and q.auto_level and q.item_level and not data.get("total"):
            data = await self._post_search(league, item, replace(q, item_level=False), stats, need)
            if data.get("total"):
                notes.append("Nobody sells one with this item level: these are lower")
        sid, ids, total = data.get("id", ""), data.get("result", []), int(data.get("total", 0))
        url = f"{SITE}/trade2/search/poe2/{league}/{sid}"
        if progress:
            progress(total, min(len(ids), self.fetch_count))
        ids = ids[:self.fetch_count]
        chunks = [ids[i:i + 10] for i in range(0, len(ids), 10)]
        results = await asyncio.gather(*(self._request(self.fetch_limit, "GET",
                                                       f"{API}/fetch/{','.join(c)}", params={"query": sid})
                                         for c in chunks))
        listings = [l for r in results for x in r.get("result", []) if x and (l := _parse_listing(x, to_ex))]
        closest = None
        if near and near[0] > need and int(near[1]["total"]) < total and (best := await self._cheapest(near[1], to_ex)):
            closest = near[0], int(near[1]["total"]), best
        if q.status == "securable":            # all results are instant buyout listings
            for l in listings:
                l.instant = True
        if need < full:
            wanted = named_filters(item, q, stats)
            for l in listings:
                l.missing = missing_stats(l.item, wanted, stats)
                if l.missing is not None and full - len(l.missing) < need:
                    l.missing = None               # trade counted differently: better to say nothing than to mislead
        res = SearchResult(sid, total, listings, url=url, matched=(need, full), notes=notes, closest=closest)
        res.wanted = frozenset(f["id"].rsplit(".", 1)[-1] for v in stat_filters(item, q, stats) for f in v)
        self._cache = {k: v for k, v in self._cache.items() if time.monotonic() - v[0] < self.CACHE_S}
        self._cache[key] = (time.monotonic(), res)
        return copy.copy(res)

    async def _cheapest(self, data: dict, to_ex: Callable[[str], float | None]) -> Listing | None:
        """The cheapest listing among the first ten search results."""
        ids = data.get("result", [])[:10]
        if not ids:
            return None
        r = await self._request(self.fetch_limit, "GET", f"{API}/fetch/{','.join(ids)}", params={"query": data.get("id", "")})
        lots = [l for x in r.get("result", []) if x and (l := _parse_listing(x, to_ex)) and l.amount_ex is not None]
        return min(lots, key=lambda l: l.amount_ex, default=None)

    async def _post_search(self, league: str, item: ParsedItem, q: QueryState, stats: StatIndex | None,
                           need: int | None = None, max_wait: float | None = None) -> dict:
        kw = {} if max_wait is None else {"max_wait": max_wait}
        body = build_query(item, q, stats, need=need)
        return await self._request(self.search_limit, "POST", f"{API}/search/poe2/{league}", json=body, **kw)

    OFFERS_CACHE_S = 300.0

    async def offers(self, league: str, body: dict, to_ex: Callable[[str], float | None], count: int = 10,
                     max_wait: float = 60) -> tuple[int, str, list[tuple[dict, Listing]]]:
        """The cheapest listings in full, with their items: -> (total count, link, [(item, listing)]). Only by
        button: it waits for the limit instead of failing."""
        key = json.dumps([league, count, body], sort_keys=True)
        hit = self._offers.get(key)
        if hit and time.monotonic() - hit[0] < self.OFFERS_CACHE_S:
            return hit[1]
        data = await self._request(self.search_limit, "POST", f"{API}/search/poe2/{quote(league)}", json=body, max_wait=max_wait)
        ids, out = data.get("result", [])[:count], []
        for i in range(0, len(ids), 10):
            r = await self._request(self.fetch_limit, "GET", f"{API}/fetch/{','.join(ids[i:i + 10])}", max_wait=max_wait,
                                    params={"query": data.get("id", "")})
            out += [(x.get("item") or {}, l) for x in r.get("result", []) if x and (l := _parse_listing(x, to_ex))]
        res = int(data.get("total", 0)), f"{SITE}/trade2/search/poe2/{quote(league)}/{data.get('id', '')}", out
        self._offers = {k: v for k, v in self._offers.items() if time.monotonic() - v[0] < self.OFFERS_CACHE_S}
        self._offers[key] = (time.monotonic(), res)
        return res

    def prepare(self, item: ParsedItem) -> None:
        """Join multi-line modifiers before the window is shown. The reference data is loaded when the overlay
        starts."""
        if self._stats is not None and item.mods:
            item.mods = self._stats.merge_lines(item.mods, is_equipment(item))

    IMPACT_MAX = 6                 # more stats would mean too many searches (the limit is 5 per 10 s)

    async def mod_impact(self, item: ParsedItem, q: QueryState, to_ex: Callable[[str], float | None],
                         base_ex: float, progress: Callable[[int, int], None] | None = None) -> list["Impact"]:
        """Which stats drive the price: a search without each of them in turn, the median of the first listings. The
        more it falls without a stat, the more that stat is worth. Only by button: it spends one search and one fetch
        per stat and waits for the limit instead of failing."""
        stats = await self.stats() if q.mods else None
        keys = [("mod", i) for i in sorted(q.mods)] + [("pseudo", p) for p in sorted(q.pseudo)] + \
               [("prop", p) for p in sorted(q.props)]
        labels = {("mod", i): item.mods[i].text for i in q.mods}
        labels.update({("pseudo", p.id): "Σ " + p.label for p in pseudo_stats(item)})
        labels.update({("prop", p.id): p.label for p in prop_filters(item)})
        out: list[Impact] = []
        league = quote(q.league)
        keys = keys[:self.IMPACT_MAX]
        for n, (kind, k) in enumerate(keys):
            if progress:
                progress(n, len(keys))
            qq = copy.deepcopy(q)
            qq.auto = False
            {"mod": qq.mods, "pseudo": qq.pseudo, "prop": qq.props}[kind].discard(k)
            data = await self._post_search(league, item, qq, stats, max_wait=60)
            ids = data.get("result", [])[:10]
            median = None
            if ids:
                r = await self._request(self.fetch_limit, "GET", f"{API}/fetch/{','.join(ids)}", max_wait=60,
                                        params={"query": data.get("id", "")})
                vals = [l.amount_ex for x in r.get("result", []) if x and (l := _parse_listing(x, to_ex))
                        and l.amount_ex is not None]
                median = statistics.median(vals) if vals else None
            out.append(Impact(labels.get((kind, k), str(k)), median, base_ex, int(data.get("total", 0))))
        return out

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()


def _parse_listing(x: dict, to_ex: Callable[[str], float | None]) -> Listing | None:
    lst = x.get("listing") or {}
    price = lst.get("price") or {}
    amount, cur = price.get("amount"), price.get("currency")
    if amount is None or not cur:
        return None
    rate = to_ex(cur)
    acc = lst.get("account") or {}
    try:
        idx = datetime.fromisoformat(lst["indexed"].replace("Z", "+00:00")) if lst.get("indexed") else None
    except ValueError:
        idx = None
    return Listing(float(amount), cur, float(amount) * rate if rate else None,
                   acc.get("lastCharacterName") or acc.get("name") or "?", idx,
                   bool(lst.get("hideout_token")), x.get("item") or {})
