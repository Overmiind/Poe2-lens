"""The market for the craft calculator: which items to look for on trade and what they are.

* half-made items: some of the wanted modifiers are already there, and there are open slots for the rest;
* items on which a wanted modifier is already fractured;
* white bases, including exceptional ones with an extra socket.
A trade listing is described precisely: every modifier has a side, a tier and a level, so the item state does not have
to be guessed.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field, replace

from pricing.craft_data import _VALUE, CLASSES, PREFIX, SUFFIX, Base, CraftClass, template, text_ranges
from pricing.craft_item import FoundMod, _parts, start_state
from pricing.craft_quality import scaled
from pricing.craft_solver import EXCLUSIVE_ILVL, MAGIC, NORMAL, RARE, State, Want, kind_of
from pricing.item_text import ItemMod, ParsedItem
from pricing.trade_api import Listing, QueryState, StatIndex, build_query
from pricing.trade_item import settle

EMPTY = {PREFIX: "pseudo.pseudo_number_of_empty_prefix_mods", SUFFIX: "pseudo.pseudo_number_of_empty_suffix_mods"}
_LINK = re.compile(r"\[(?:[^\]|]*\|)?([^\]]*)\]")                # "[Resistances|Fire Resistance]" -> "Fire Resistance"


@dataclass(slots=True)
class Search:
    """A trade request and what it looks for."""

    kind: str                                    # ready | half | fractured | base | rare
    body: dict
    have: tuple[int, ...] = ()                   # numbers of the wanted modifiers that are already there


@dataclass(slots=True)
class Offer:
    """A listing to start crafting from."""

    name: str
    price: float                                 # Ex
    listing: Listing
    ilvl: int
    base: str = ""
    state: State | None = None                   # None: it cannot be used as a start
    mods: list[FoundMod] = field(default_factory=list)
    url: str = ""
    limits: tuple[int, int] = (3, 3)             # how many prefixes and suffixes this base can have


# ============================================================================ bases
ANY, STRONG = "", "strong"
STRONG_SHARE = 0.85                              # a strong base is at least this share of the best one
_TRADE_STAT = {"Armour": "ar", "Evasion Rating": "ev", "Energy Shield": "es"}


def _physical(wants: list[Want]) -> bool:
    return any("Physical Damage" in w.line.template for w in wants)


def best_bases(cls: CraftClass, wants: list[Want] = (), limit: int = 8) -> list[Base]:
    """The strongest bases of the class, the best one first; empty: the bases differ only in their implicit, there is
    nothing to compare."""
    rated = sorted(((b.strength(_physical(wants)), b) for b in cls.bases), key=lambda x: (-x[0], -x[1].level))
    # much stronger than the rest: this is a unique's base (there is no white one) or a base with a catch such as 0%
    # crit
    while len(rated) > 1 and rated[0][0] > 1.3 * rated[1][0]:
        rated.pop(0)
    return [b for x, b in rated if x > 0][:limit]


@dataclass(frozen=True, slots=True)
class BaseChoice:
    """Which bases will do: any, strong ones (names and lower bounds for trade) or a single one."""

    name: str = ""
    names: frozenset[str] = frozenset()
    floors: tuple[tuple[str, int], ...] = ()     # (trade filter, at least)
    limits: tuple[int, int] = (3, 3)

    def apply(self, query: dict) -> None:
        if self.name:
            query["type"] = self.name
        for stat, least in self.floors:
            query["filters"].setdefault("equipment_filters", {"filters": {}})["filters"][stat] = {"min": least}

    def fits(self, base: str) -> bool:
        return not self.names or base in self.names


def room_for(wants: list[Want], limits: tuple[int, int]) -> bool:
    return all(sum(w.line.side == sd and not w.optional for w in wants) <= limits[sd - 1] for sd in (PREFIX, SUFFIX))


def base_choice(cls: CraftClass, wants: list[Want], key: str) -> BaseChoice:
    """key is ANY, STRONG or a base name. If the wanted modifiers do not fit on a regular base, the one they fit on
    is used."""
    if key not in (ANY, STRONG):
        return BaseChoice(key, limits=cls.limits(key))
    if not room_for(wants, (3, 3)):
        fit = min((b for b in cls.special_bases if room_for(wants, b.limits)), key=lambda b: max(b.limits), default=None)
        if fit:
            return BaseChoice(fit.name, limits=fit.limits)
    if key == ANY:
        return BaseChoice()
    top = best_bases(cls, wants, 1)
    if not top:
        return BaseChoice()
    phys, best = _physical(wants), top[0]
    least = best.strength(phys) * STRONG_SHARE
    names = frozenset(b.name for b in cls.bases if b.strength(phys) >= least)
    own = [(_TRADE_STAT[k], float(v)) for k, v in best.stats.items() if k in _TRADE_STAT]
    # trade compares at 20% quality; hybrid bases split their defence types differently, so the bound is softer
    if own:
        share = STRONG_SHARE if len(own) == 1 else 0.6
        return BaseChoice("", names, tuple((k, int(v * 1.2 * share)) for k, v in own))
    return BaseChoice("", names, (("pdps" if phys else "dps", int(least)),))


# ============================================================================ requests
def target_item(cls_name: str, wants: list[Want]) -> ParsedItem:
    """The item to look for on trade: the wanted modifiers with the lowest values of the chosen tiers, quality
    included."""
    mods = []
    for w in wants:
        if w.optional:
            continue
        tier = next(t for t in w.line.tiers if t.level == w.level)
        for part in tier.text.split("\n"):
            lows = iter([scaled(lo, w.quality) if w.quality else lo for lo, _hi in text_ranges(part)])
            mods.append(ItemMod(_VALUE.sub(lambda _m: f"{next(lows):g}", part)))
    # the property marks armour and weapons: their modifiers are searched among the local trade stats
    props = [] if CLASSES[cls_name][1].startswith("accessory") else [("Armour", "0")]
    return ParsedItem(item_class=cls_name, rarity="Rare", name="", base_type="", mods=mods, properties=props)


def _search(kind: str, cls_name: str, wants: list[Want], stats: StatIndex, choice: BaseChoice, status: str, rarity: str,
            have: tuple[int, ...]) -> Search:
    item = target_item(cls_name, wants)
    q = QueryState(base_type=False, mods=set(range(len(item.mods))), status=status, auto=False, rarity=rarity,
                   value_mode="exact", category=CLASSES[cls_name][1])
    body = build_query(item, q, stats)
    choice.apply(body["query"])
    return Search(kind, body, have)


def min_ilvl(wants: list[Want]) -> int:
    """The item level from which the missing modifiers can still be obtained."""
    wants = [w for w in wants if not w.optional]
    return max([w.level for w in wants if not w.line.guaranteed_only]
               + [EXCLUSIVE_ILVL for w in wants if w.line.source in ("desecrated", "bloodmark")] + [1])


def _levels(low: int, high: int) -> dict:
    return {"min": low} if high >= 100 else {"min": low, "max": high}


def ready_search(cls_name: str, wants: list[Want], stats: StatIndex, choice: BaseChoice, status: str) -> Search:
    # how a finished item reached its "+4" does not matter: a modifier that only raises quality is not searched for
    seen = [w for w in wants if not (any(x.quality for x in wants) and "Maximum Quality" in w.line.template)]
    return _search("ready", cls_name, seen, stats, choice, status, "nonunique", tuple(range(len(wants))))


def half_search(cls_name: str, wants: list[Want], have: tuple[int, ...], stats: StatIndex, choice: BaseChoice, status: str,
                fractured: bool = False, top: int = 100) -> Search:
    """An item with the modifiers have and open slots for the rest. fractured: these modifiers must be fractured.
    top: the highest item level; above it the wanted modifiers roll less often than calculated."""
    wants = [replace(w, quality=0) for w in wants if not w.optional]      # we raise the quality ourselves
    rest = [w for k, w in enumerate(wants) if k not in have]
    out = _search("fractured" if fractured else "half", cls_name, [wants[k] for k in have], stats, choice, status, "rare", have)
    query = out.body["query"]
    query["filters"]["type_filters"]["filters"]["ilvl"] = _levels(min_ilvl(rest), top)
    if fractured:
        for f in query["stats"][0]["filters"]:
            f["id"] = "fractured." + f["id"].split(".", 1)[1]
        query["filters"]["misc_filters"]["filters"]["fractured_item"] = {"option": "true"}
    room = [{"id": EMPTY[sd], "value": {"min": n}} for sd in (PREFIX, SUFFIX)
            if (n := sum(w.line.side == sd for w in rest))]
    if room:
        query["stats"].append({"type": "and", "filters": room})
    return out


TWO_HANDED = ("Bows", "Crossbows", "Staves", "Quarterstaves", "Two Hand Maces", "Two Hand Swords", "Two Hand Axes", "Talismans")
EXCEPTIONAL_ILVL = 78                            # exceptional bases do not drop below this level


def extra_sockets(cls_name: str) -> int:
    """How many sockets an exceptional base has (0: such items have no sockets)."""
    if kind_of(cls_name) == "jewellery" or cls_name == "Quivers":
        return 0
    return 3 if cls_name.startswith("Body Armours") or cls_name in TWO_HANDED else 2


def base_search(cls_name: str, levels: tuple[int, int], choice: BaseChoice, status: str, exceptional: bool = True,
                rarity: str = "normal") -> Search:
    """rarity="rare" is for bases that are not sold white (Penumbra Ring): the cheapest rare item."""
    misc = {"corrupted": {"option": "false"}, "mirrored": {"option": "false"}}
    types = {"category": {"option": CLASSES[cls_name][1]}, "rarity": {"option": rarity}, "ilvl": _levels(*levels)}
    query: dict = {"status": {"option": status}, "stats": [{"type": "and", "filters": []}],
                   "filters": {"type_filters": {"filters": types}, "misc_filters": {"filters": misc}}}
    choice.apply(query)
    if exceptional and extra_sockets(cls_name):
        query["filters"].setdefault("equipment_filters", {"filters": {}})["filters"]["rune_sockets"] = {"min": extra_sockets(cls_name)}
    return Search("base" if rarity == "normal" else "rare", {"query": query, "sort": {"price": "asc"}})


# ============================================================================ listings
def offer_mods(item: dict, cls: CraftClass) -> list[FoundMod] | None:
    """Modifiers of a listing in terms of the craft database. None: there is an unrevealed desecrated modifier, and
    what is behind it is unknown."""
    if item.get("veiledMods") or item.get("corrupted") or item.get("duplicated") or item.get("sanctified"):
        return None
    def text_of(line: dict) -> str:
        return template(_LINK.sub(r"\1", line.get("description", ""))).lower()

    def known(line: dict) -> bool:                           # this class has a modifier with this text, side and tier
        return any(l.side == (PREFIX if (m.get("tier") or "")[:1] == "P" else SUFFIX) and text_of(line) in _parts(l)
                   and any(t.level == m.get("level") for t in l.tiers) for m in line.get("mods") or [] for l in cls.lines)
    whole: dict[tuple, tuple[set[str], dict]] = {}           # trade returns the lines of a hybrid modifier separately
    for line in settle(item.get("explicitMods") or [], known):
        text = text_of(line)
        for m in line.get("mods") or []:
            whole.setdefault((m.get("tier") or "", m.get("name")), (set(), {**line, **m}))[0].add(text)
    out = []
    for (tier, _name), (texts, m) in whole.items():
        if tier[:1] not in ("P", "S"):
            return None
        side, level = PREFIX if tier[0] == "P" else SUFFIX, int(m.get("level") or 1)
        marks = {k: True for k in ("fractured", "crafted", "desecrated") if (m.get("flags") or {}).get(k)}
        found = [l for l in cls.lines if l.side == side and set(_parts(l)) == texts]
        line = next((l for l in found if any(t.level == level for t in l.tiers)), found[0] if found else None)
        out.append(FoundMod(side, line.families if line else frozenset(), line.template if line else " ".join(sorted(texts)),
                            level, **marks))
    return out


RARITY = {"Normal": NORMAL, "Magic": MAGIC, "Rare": RARE}


def read_offer(item: dict, listing: Listing, cls: CraftClass, wants: list[Want], url: str = "") -> Offer | None:
    if listing.amount_ex is None or item.get("rarity") not in RARITY:
        return None
    mods = offer_mods(item, cls)
    out = Offer(" ".join(x for x in (item.get("name"), item.get("typeLine")) if x), listing.amount_ex, listing,
                int(item.get("ilvl") or 0), item.get("baseType", ""), None, mods or [], url, cls.limits(item.get("baseType", "")))
    if mods is not None:
        out.state = start_state(RARITY[item["rarity"]], mods, wants).state
    return out


TYPICAL_MIN = 3                                  # fewer listings: you could not buy the same one a second time


def typical_price(offers: list[Offer]) -> float | None:
    """What another one like it costs: the median without listings much cheaper than it, which are either already
    sold or a mistake."""
    prices = [o.price for o in offers]
    if not prices:
        return None
    middle = statistics.median(prices)
    return statistics.median([p for p in prices if p >= middle * 0.6])
