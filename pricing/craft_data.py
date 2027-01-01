"""Modifier database for the craft calculator: modifiers, tiers and weights from poe2db.tw.

Weights are estimates: the game files do not contain them, and poe2db itself says so. Some modifiers (and all of them on
shields, swords and axes) have a placeholder of 0 or 1 instead of a weight. Such a weight is taken from modifiers of the
same family on other items or, if there are none, from the lower quartile of the known weights; the modifier is marked
with ``Line.estimated``.

Updates (in the background; the old data works until the new data arrives):
* the league on poe.ninja changed: at once;
* the first two weeks of a league: once a day, since poe2db fills in the weights after the first day;
* later: once a week (mid-league patches).
A page that could not be parsed or suddenly shrank does not replace the old data.
"""
from __future__ import annotations

import html
import json
import logging
import re
import statistics
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import httpx

log = logging.getLogger(__name__)

VERSION = 5
URL = "https://poe2db.tw/us/{page}"


def _classes() -> dict[str, tuple[str, str]]:
    """Name in the list -> (poe2db page, trade category)."""
    out = {"Rings": ("Rings", "accessory.ring"), "Amulets": ("Amulets", "accessory.amulet"),
           "Belts": ("Belts", "accessory.belt")}
    for name, cat in (("Body Armours", "chest"), ("Helmets", "helmet"), ("Gloves", "gloves"), ("Boots", "boots")):
        for attrs, label in DEFENCES.items():
            if attrs != "str_dex_int" or name == "Body Armours":
                out[f"{name}: {label}"] = (f"{name.replace(' ', '_')}_{attrs}", f"armour.{cat}")
    for name, cat in (("Tower Shields", "towershield"), ("Crest Shields", "crestshield"), ("Targes", "targe"),
                      ("Bucklers", "buckler"), ("Foci", "focus"), ("Quivers", "quiver")):
        out[name] = (name.replace(" ", "_"), f"armour.{cat}")
    for name, cat in (("Bows", "bow"), ("Crossbows", "crossbow"), ("Wands", "wand"), ("Staves", "staff"),
                      ("Quarterstaves", "warstaff"), ("Sceptres", "sceptre"), ("Spears", "spear"),
                      ("One Hand Maces", "onemace"), ("Two Hand Maces", "twomace"), ("Talismans", "talisman"),
                      ("Flails", "flail"), ("Daggers", "dagger"), ("Claws", "claw"), ("One Hand Swords", "onesword"),
                      ("Two Hand Swords", "twosword"), ("One Hand Axes", "oneaxe"), ("Two Hand Axes", "twoaxe")):
        out[name] = (name.replace(" ", "_"), f"weapon.{cat}")
    return out


DEFENCES = {"str": "Armour", "dex": "Evasion", "int": "Energy Shield", "str_dex": "Armour + Evasion",
            "str_int": "Armour + Energy Shield", "dex_int": "Evasion + Energy Shield",
            "str_dex_int": "Armour + Evasion + Energy Shield"}
CLASSES = _classes()
_SHIELDS = {"str": "Tower Shields", "str_int": "Crest Shields", "str_dex": "Targes"}


def class_of(item_class: str, properties) -> str | None:
    """Item Class from the item text -> CLASSES key. The modifier pool of armour depends on the defence type."""
    if item_class in CLASSES:
        return item_class
    have = {k for k, _ in properties}
    attrs = "_".join(a for a, p in (("str", "Armour"), ("dex", "Evasion Rating"), ("int", "Energy Shield")) if p in have)
    if item_class == "Shields":
        return _SHIELDS.get(attrs)
    name = f"{item_class}: {DEFENCES.get(attrs)}"
    return name if name in CLASSES else None


DAY = 86400.0
FRESH_LEAGUE_S, FRESH_AGE_S, MAX_AGE_S = 14 * DAY, DAY, 7 * DAY
MIN_MODS = 50                      # fewer: the page is broken or the format has changed
PREFIX, SUFFIX = 1, 2

_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<br\s*/?>", re.I)
_RANGE = re.compile(r"\((-?\d+(?:\.\d+)?)\s*[—–-]\s*(-?\d+(?:\.\d+)?)\)")
_VALUE = re.compile(r"\(-?\d+(?:\.\d+)?\s*[—–-]\s*-?\d+(?:\.\d+)?\)|\d+(?:\.\d+)?")
_ALLOWED = re.compile(r"([+-]\d+) (Prefix|Suffix) Modifiers? allowed")
_LORD = re.compile(r"^of (the )?|'s$")
OTHER_GROUPS = ("desecrated", "bloodmark", "breach_otherworldly", "breach_minion", "breach_caster")
MARK = "Mark of the Abyssal Lord"                # modifier of Essence of the Abyss: the next desecration takes its place
# tag of a Bloodmark modifier -> whose Bloodvial gives it
VIALS = {"conquerors_karui_mod": "Komaki", "conquerors_ezomyte_mod": "Eldra", "conquerors_maraketh_mod": "Rithva",
         "conquerors_vampire_mod": "Sevira"}


@dataclass(frozen=True, slots=True)
class Tier:
    level: int
    weight: float
    text: str                                    # "+(80—89) to maximum Mana"

    @property
    def ranges(self) -> list[tuple[float, float]]:
        return text_ranges(self.text)


@dataclass(slots=True)
class Line:
    """One modifier (a row in the picker) with all its tiers, from weak to strong."""

    side: int                                    # PREFIX | SUFFIX
    families: frozenset[str]                     # an item never has two modifiers of one family
    template: str
    tiers: list[Tier]
    estimated: bool = False                      # the weight is unknown: taken from similar modifiers
    # "": rolls randomly; otherwise only from: essence | desecrated | bloodmark
    source: str = ""
    tags: frozenset[str] = frozenset()           # "life", "attack": catalysts act on them
    lords: tuple[str, ...] = ()                  # whose desecration or Bloodvial gives the modifier

    @property
    def guaranteed_only(self) -> bool:
        """Does not roll randomly."""
        return bool(self.source)

    @property
    def key(self) -> str:
        extra = f"|{self.source}" if self.source in ("desecrated", "bloodmark") else ""
        return f"{self.side}|{'+'.join(sorted(self.families))}|{self.template}{extra}"


@dataclass(frozen=True, slots=True)
class Guarantee:
    """An essence or an alloy: which modifier it adds. Several outcomes are equally likely."""

    name: str
    removes: bool                                # Perfect / Corrupted / Alloy: a rare item, removes a modifier first
    outcomes: tuple[tuple[int, frozenset[str], str, int], ...]      # (side, families, template, level)

    @property
    def fractures(self) -> bool:
        """Essence of the Breach adds a modifier that is already fractured."""
        return self.name == "Essence of the Breach"


@dataclass(frozen=True, slots=True)
class Base:
    """Base type of an item."""

    name: str
    level: int
    stats: dict[str, str]                        # "Energy Shield" -> "171"
    implicits: tuple[str, ...] = ()

    @property
    def limits(self) -> tuple[int, int]:
        """How many prefixes and suffixes fit on a rare item: 5 and 1 on a Penumbra Ring."""
        extra = {side: int(n) for t in self.implicits for n, side in _ALLOWED.findall(t)}
        return 3 + extra.get("Prefix", 0), 3 + extra.get("Suffix", 0)

    def strength(self, physical: bool = False) -> float:
        """How bases of one class differ: defence or damage per second (0: there is nothing to compare). physical:
        count only physical damage for weapons."""
        nums = {k: [float(x) for x in re.findall(r"\d+(?:\.\d+)?", v)] for k, v in self.stats.items()}
        hit = sum(sum(v) / len(v) for k, v in nums.items() if v and k.endswith("Damage") and (not physical or k.startswith("Phys")))
        if hit:
            return hit * (nums.get("Attacks per Second") or [1.0])[0]
        return sum(v[0] for k, v in nums.items() if k in ("Armour", "Evasion Rating", "Energy Shield") and v)


@dataclass(slots=True)
class CraftClass:
    name: str
    lines: list[Line]
    guarantees: list[Guarantee]
    others: list[tuple[int, str]] = field(default_factory=list)     # desecration and the rest: (side, template)
    desecrated: list[tuple[int, str, str]] = field(default_factory=list)        # (side, whose, text with ranges)
    bases: list[Base] = field(default_factory=list)

    def limits(self, base: str) -> tuple[int, int]:
        """base is the name of the base; magic items have more words around it."""
        found = max((b for b in self.bases if b.name in base), key=lambda b: len(b.name), default=None)
        return found.limits if found else (3, 3)

    @property
    def special_bases(self) -> list[Base]:
        """Bases with an unusual number of prefixes and suffixes."""
        return [b for b in self.bases if b.limits != (3, 3)]

    @property
    def exclusive(self) -> list[tuple[int, str, Line]]:
        """Modifiers that only desecration gives: (side, whose, line)."""
        return [(l.side, who, l) for l in self.lines if l.source == "desecrated" for who in l.lords]

    @property
    def guessed(self) -> float:
        """Share of the pool whose weight is not from poe2db but taken from similar modifiers (for the worse side)."""
        out = 0.0
        for side in (PREFIX, SUFFIX):
            w = [(t.weight, l.estimated) for l in self.lines if l.side == side for t in l.tiers]
            total = sum(x for x, _ in w)
            out = max(out, sum(x for x, est in w if est) / total if total else 0.0)
        return out

    def line(self, key: str) -> Line | None:
        return next((l for l in self.lines if l.key == key), None)


def template(text: str) -> str:
    return " ".join(_VALUE.sub("#", text).split())


def text_ranges(text: str) -> list[tuple[float, float]]:
    out = []
    for m in _VALUE.finditer(text):
        r = _RANGE.match(m.group())
        a, b = (float(r.group(1)), float(r.group(2))) if r else (float(m.group()),) * 2
        out.append((min(a, b), max(a, b)))
    return out


def _clean(s) -> str:
    s = _BR.sub("\n", str(s))
    # a hybrid modifier: poe2db separates the lines with blocks, not with <br>
    s = re.sub(r"</div>\s*<div[^>]*>", "\n", s)
    lines = [" ".join(html.unescape(_TAG.sub("", l)).split()) for l in s.split("\n")]
    return "\n".join(l for l in lines if l)


# ============================================================================ page parsing
def extract(page: str) -> dict:
    """HTML of a class page -> a compact dict (also the cache format)."""
    i = page.find("ModsView(")
    if i < 0:
        raise ValueError("no ModsView on the page: poe2db changed its format")
    data, _ = json.JSONDecoder().raw_decode(page[i + len("ModsView("):].lstrip())

    def row(x: dict) -> list:
        return [int(x["ModGenerationTypeID"]), sorted(x["ModFamilyList"]), int(x["Level"]),
                float(x.get("DropChance") or 0), _clean(x["str"]), sorted(x.get("fossil_no") or [])]

    def affixes(group: str) -> list[dict]:
        return [x for x in data.get(group) or [] if str(x.get("ModGenerationTypeID")) in ("1", "2")]
    mods = [row(x) for x in affixes("normal")]
    if len(mods) < MIN_MODS:
        raise ValueError(f"only {len(mods)} modifiers on the page")
    essences = [[_clean(x["Name"]), bool(x.get("Removes")), *row(x)]
                for g in ("essence", "perfect_essence") for x in affixes(g)]
    others = sorted({(int(x["ModGenerationTypeID"]), t) for g in OTHER_GROUPS for x in affixes(g)
                     for t in template_lines(_clean(x["str"]))})
    # "Amanamu's" / "of Amanamu": whose desecration gives the modifier
    desecrated = [[int(x["ModGenerationTypeID"]), _LORD.sub("", _clean(x["Name"])), _clean(x["str"])]
                  for x in affixes("desecrated")]
    special = [["desecrated", [_LORD.sub("", _clean(x["Name"]))], *row(x)] for x in affixes("desecrated")]
    special += [["bloodmark", [v for t, v in VIALS.items() if t in x["fossil_no"]], *row(x)]
                for x in affixes("bloodmark") if x.get("fossil_no")]
    return {"mods": mods, "essences": essences, "others": [list(o) for o in others], "desecrated": desecrated,
            "special": special, "bases": _bases(page)}


_BASE = re.compile(r'flex-grow-1 ms-2"><a class="whiteitem [^>]*>([^<]+)</a>(.*?)'
                   r'(?=<div class="col">|</div></div></div></div></div>|<h5|<script)', re.S)
_NOT_DROPPED = re.compile(r"^(?:Runemastered|Runeforged) ")          # these are made on the Verisium Anvil


def _bases(page: str) -> list[list]:
    """White items at the bottom of a class page: [name, level, {property: value}, [implicits]]."""
    out: dict[str, list] = {}
    for m in _BASE.finditer(page):
        name = _clean(m[1])
        props = dict(p.split(": ", 1) for x in re.findall(r'<div class="property">(.*?)</div>', m[2], re.S)
                     if ": " in (p := _clean(x)))
        level = re.search(r"Level\s*(\d+)", _clean(m[2]))
        implicits = [t for x in re.findall(r'<div class="implicitMod">(.*?)(?:</div>|$)', m[2], re.S) if (t := _clean(x))]
        if not _NOT_DROPPED.match(name):
            out.setdefault(name, [name, int(level[1]) if level else 1, props, implicits])
    return list(out.values())


def has_weights(data: dict) -> bool:
    return any(m[3] > 1 for m in data["mods"])


def references(raw: dict[str, dict]) -> dict[frozenset, list[list[tuple[int, float]]]]:
    """Modifier family -> its known (level, weight) for every item class."""
    out: dict[frozenset, list] = {}
    for data in raw.values():
        own: dict[frozenset, list] = {}
        for _side, fam, level, weight, _text, *_ in data["mods"]:
            if weight > 1:
                own.setdefault(frozenset(fam), []).append((level, weight))
        for fam, tiers in own.items():
            out.setdefault(fam, []).append(tiers)
    return out


def _guess(fam: frozenset, level: int, refs: dict, default: float) -> float:
    found = [min(tiers, key=lambda t: abs(t[0] - level))[1] for tiers in refs.get(fam, ())]
    return statistics.median(found) if found else default


def template_lines(text: str) -> list[str]:
    return [template(l) for l in text.split("\n")]


def _attribute(text: str, families) -> str:
    """The essence gives one of three attributes: every outcome has its own modifier, but they share one text."""
    for a in ("Strength", "Dexterity", "Intelligence"):
        if any(a in f for f in families):
            return text.replace("Strength, Dexterity or Intelligence", a)
    return text


def build(name: str, data: dict, refs: dict | None = None) -> CraftClass:
    groups: dict[tuple, list[Tier]] = {}
    tags: dict[tuple, frozenset[str]] = {}
    for side, fam, level, weight, text, *more in data["mods"]:
        key = (side, frozenset(fam), template(text))
        groups.setdefault(key, []).append(Tier(level, weight, text))
        tags[key] = frozenset(more[0]) if more else frozenset()
    if refs is None:
        refs = references({name: data})
    known = sorted(w for lists in refs.values() for tiers in lists for _, w in tiers)
    default = known[len(known) // 4] if known else 1000.0
    lines = []
    for (side, fam, tpl), tiers in groups.items():
        estimated = any(t.weight <= 1 for t in tiers)
        tiers = [t if t.weight > 1 else Tier(t.level, _guess(fam, t.level, refs, default), t.text) for t in tiers]
        lines.append(Line(side, fam, tpl, sorted(tiers, key=lambda t: t.level), estimated, tags=tags[side, fam, tpl]))
    ess: dict[tuple[str, bool], list] = {}
    for title, removes, side, fam, level, _w, text, *_ in data["essences"]:
        text = _attribute(text, fam)
        ess.setdefault((title, removes), []).append((side, frozenset(fam), text, level))
    guarantees = []
    have = {(l.side, l.families, l.template) for l in lines}
    for (title, removes), outs in ess.items():
        outcomes = []
        for side, fam, text, level in outs:
            tpl = template(text)
            if (side, fam, tpl) not in have:
                line = next((l for l in lines if l.key == Line(side, fam, tpl, []).key), None)
                if line is None:
                    lines.append(Line(side, fam, tpl, [Tier(level, 0.0, text)], source="essence"))
                elif all(t.level != level for t in line.tiers):
                    line.tiers = sorted(line.tiers + [Tier(level, 0.0, text)], key=lambda t: t.level)
            outcomes.append((side, fam, tpl, level))
        guarantees.append(Guarantee(title, removes, tuple(outcomes)))
    for source, lords, side, fam, level, _w, text, *more in data.get("special", []):
        line = Line(side, frozenset(fam), template(text), [Tier(level, 0.0, text)], source=source,
                    tags=frozenset(more[0]) if more else frozenset(), lords=tuple(lords))
        same = next((l for l in lines if l.key == line.key), None)
        if same is None:
            lines.append(line)
        else:                                    # two lords can have the same modifier
            same.lords = tuple(dict.fromkeys(same.lords + line.lords))
    bases = [Base(n, lv, st, tuple(im)) for n, lv, st, im in data.get("bases", [])]
    return CraftClass(name, lines, guarantees, [tuple(o) for o in data.get("others", [])],
                      [tuple(d) for d in data.get("desecrated", [])], bases)


# ============================================================================ storage and updates
class CraftData:
    PAUSE_S = 1.0                                # between pages: do not put a load on poe2db
    BATCH = 10                                   # show and save what is ready every so many pages

    def __init__(self, cache_dir: Path, fetch: Callable[[str], str] | None = None):
        self.path = cache_dir / "craft_mods.json"
        self._fetch = fetch or self._http
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._league = ""
        self.classes: dict[str, CraftClass] = {}
        self.meta: dict = {"seen": {}}           # league, league_since, seen: class -> [league, when it was downloaded]
        self.errors: dict[str, str] = {}
        self.listeners: list[Callable[[], None]] = []
        self.priority = ""                       # the class the window needs right now
        self._raw: dict[str, dict] = {}
        self._load()

    # --- state ----------------------------------------------------------------------
    def updated_at(self, name: str) -> float:
        return float(self.meta["seen"].get(name, ("", 0))[1])

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("version") != VERSION:
                return
            raw = {n: d for n, d in data["classes"].items() if n in CLASSES}
            refs = references(raw)
            self.classes = {n: build(n, d, refs) for n, d in raw.items()}
            self._raw, self.meta = raw, data["meta"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("craft data cache ignored: %s", exc)

    def pending(self, league: str, now: float | None = None) -> list[str]:
        """Which classes are due for a new download; the one the window needs comes first."""
        now = time.time() if now is None else now
        young = now - float(self.meta.get("league_since", 0)) < FRESH_LEAGUE_S or league != self.meta.get("league")
        max_age = FRESH_AGE_S if young else MAX_AGE_S
        out = []
        for name in CLASSES:
            seen_league, at = self.meta["seen"].get(name, ("", 0))
            if name not in self._raw or (league and league != seen_league) or now - at > max_age:
                out.append(name)
        return sorted(out, key=lambda n: n != self.priority)

    # --- update ---------------------------------------------------------------------
    @staticmethod
    def _http(page: str) -> str:
        r = httpx.get(URL.format(page=page), timeout=60, follow_redirects=True,
                      headers={"User-Agent": "poe2-overlay/0.2"})
        r.raise_for_status()
        return r.text

    def refresh(self, league: str, now: float | None = None) -> bool:
        """Download everything that is outdated. True: there were no errors."""
        todo = self.pending(league, now)
        now = time.time() if now is None else now
        if league and league != self.meta.get("league"):
            self.meta["league"], self.meta["league_since"] = league, now
        done = 0
        while todo and not self._stop.is_set():
            todo.sort(key=lambda n: n != self.priority)      # the window may have been opened while loading was under way
            name = todo.pop(0)
            try:
                new = extract(self._fetch(CLASSES[name][0]))
                build(name, new)
                old = self._raw.get(name)
                if old and len(new["mods"]) < len(old["mods"]) * 0.6:
                    raise ValueError(f"suspicious: {len(new['mods'])} modifiers instead of {len(old['mods'])}")
                if old and has_weights(old) and not has_weights(new):
                    raise ValueError("weights are gone from the page")
                self._raw = {**self._raw, name: new}
                self.meta["seen"][name] = [league, now]
                self.errors.pop(name, None)
                done += 1
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                self.errors[name] = str(exc)
                log.warning("craft data, %s: %s", name, exc)
            if not todo or name == self.priority or done % self.BATCH == 0:
                self._publish()
            if todo:
                self._stop.wait(self.PAUSE_S)
        log.info("craft data for %s: %d classes updated, %d failed", league or "?", done, len(self.errors))
        return not self.errors

    def _publish(self) -> None:
        refs = references(self._raw)
        self.classes = {n: build(n, d, refs) for n, d in self._raw.items()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": VERSION, "meta": self.meta, "classes": self._raw}, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(self.path)
        for cb in self.listeners:
            cb()

    def need(self, name: str) -> None:
        """The class is open in the window: if it is not there yet, download it first."""
        self.priority = name
        if name not in self.classes:
            self._wake.set()

    def on_league(self, league: str) -> None:
        """Subscription to price updates: the snapshot reports the current league. Called from any thread."""
        if league != self._league:
            self._league = league
            self._wake.set()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="craft-data", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _run(self) -> None:
        self._wake.wait(30)                      # usually the league is known a couple of seconds after start
        backoff = 60.0
        while not self._stop.is_set():
            self._wake.clear()
            wait = 3600.0
            try:
                if self.pending(self._league):
                    ok = self.refresh(self._league)
                    wait, backoff = (3600.0, 60.0) if ok else (backoff, min(backoff * 2, 6 * 3600))
            except Exception:
                log.exception("craft data refresh failed")
                wait, backoff = backoff, min(backoff * 2, 6 * 3600)
            self._wake.wait(wait)
