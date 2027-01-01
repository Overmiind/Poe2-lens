"""Build guide (build.json, imported from Mobalytics): variants by level, gems, gear, quests.

The campaign uses the variants with ``levels`` (1–21, 22 to the end of the campaign); the rest are endgame.
The ``auto`` mode shows the campaign stage for the character level taken from the log.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

from companion.store import Store

SLOT_LABEL = {"mainHand": "Weapon", "offHand": "Off-hand", "helmet": "Helmet", "body": "Body armour",
              "gloves": "Gloves", "boots": "Boots", "amulet": "Amulet", "leftRing": "Ring", "rightRing": "Ring",
              "extraRing": "Ring (3rd)", "belt": "Belt", "flask1": "Life flask", "flask2": "Mana flask",
              "charm1": "Charm", "charm2": "Charm", "charm3": "Charm"}


@dataclass(frozen=True)
class Family:
    id: str
    label: str
    kw: re.Pattern
    mod: re.Pattern


def _f(i, label, kw, mod) -> Family:
    return Family(i, label, re.compile(kw, re.I), re.compile(mod, re.I))


# stat families: how the guide's words ("life, resistances, attack speed…") map to modifiers
FAMILIES = [
    _f("life", "Life", r"\blife\b", r"maximum life|life regeneration"),
    _f("res", "Resistances", r"resist", r"resistance"),
    _f("armour", "Armour", r"armou?r\b", r"armour"),
    _f("str", "Strength", r"strength|\bstr\b", r"strength|all attributes"),
    _f("dex", "Dexterity", r"\bdex", r"dexterity|all attributes"),
    _f("int", "Intelligence", r"\bint\b|intelligence", r"intelligence|all attributes"),
    _f("attr", "Attributes", r"attributes", r"all attributes|strength|dexterity|intelligence"),
    _f("aspd", "Attack speed", r"attack speed", r"attack speed"),
    _f("flat", "Flat damage", r"flat", r"^adds \d+ to \d+ .*damage"),
    _f("melee", "+Melee skills", r"melee skills", r"level of all (melee )?skills"),
    _f("phys", "Phys damage %", r"phys(ical)? damage %|phys damage", r"increased physical damage"),
    _f("spirit", "Spirit", r"spirit", r"spirit"),
    _f("move", "Movement speed", r"move|movement", r"movement speed"),
    _f("leech", "Leech", r"leech", r"leech"),
    _f("block", "Block", r"block", r"block"),
    _f("crit", "Crit", r"crit", r"critical"),
]
FAMILY_BY_ID = {f.id: f for f in FAMILIES}

_SLOT_WORDS = [(r"armou?r|body|chest", ["body"]), (r"boots?", ["boots"]), (r"helm", ["helmet"]),
               (r"gloves?", ["gloves"]), (r"rings?", ["leftRing", "rightRing", "extraRing"]),
               (r"weapon", ["mainHand"]), (r"amulet|ammy", ["amulet"]), (r"belt", ["belt"]),
               (r"shield", ["offHand"])]


def slots_for_class(cls: str) -> list[str]:
    """"Item Class: Gloves" from the item text → guide slots."""
    c = str(cls or "")
    table = [(r"Glove", ["gloves"]), (r"Boot", ["boots"]), (r"Helmet", ["helmet"]), (r"Body Armour", ["body"]),
             (r"Ring", ["leftRing", "rightRing", "extraRing"]), (r"Amulet", ["amulet"]), (r"Belt", ["belt"]),
             (r"Shield|Buckler|Foci|Focus|Quiver", ["offHand"]), (r"Life Flask", ["flask1"]),
             (r"Mana Flask", ["flask2"]), (r"Charm", ["charm1", "charm2", "charm3"]),
             (r"Mace|Sword|Axe|Sta(ff|ves)|Bow|Crossbow|Spear|Wand|Sceptre|Dagger|Claw|Flail|Talisman",
              ["mainHand"])]
    for pat, slots in table:
        if re.search(pat, c, re.I):
            return slots
    return []


def families_of_mod(text: str) -> list[str]:
    return [f.id for f in FAMILIES if f.mod.search(text)]


def html_to_text(h: str) -> str:
    s = re.sub(r"<br>|</p>|</li>|</h5>", "\n", str(h or ""))
    return html.unescape(re.sub(r"<[^>]+>", "", s))


def priorities(notes_html: str) -> dict[str, dict]:
    """Lines like "Gloves - flat damage, life, attack speed" → {gloves: {text, fams}}."""
    out: dict[str, dict] = {}
    for line in html_to_text(notes_html).split("\n"):
        m = re.match(r"^\s*([^-–:]{3,60}?)\s*[-–:]\s*(.+)$", line)
        if not m:
            continue
        slots = [s for pat, ss in _SLOT_WORDS if re.search(pat, m.group(1), re.I) for s in ss]
        if not slots:
            continue
        fams: list[str] = []
        for part in re.split(r",|\band\b", m.group(2)):
            for f in FAMILIES:
                if f.kw.search(part) and f.id not in fams:
                    fams.append(f.id)
        text = re.split(r"\s[-–]\s", m.group(2))[0].strip()
        for s in slots:
            out[s] = {"text": text, "fams": fams}
    return out


@dataclass
class Diff:
    added: list[dict] = field(default_factory=list)
    removed: list[dict] = field(default_factory=list)
    changed: list[tuple[dict, list[dict]]] = field(default_factory=list)   # (gem, new supports)


class BuildGuide:
    def __init__(self, data: dict | None, store: Store):
        self.b = data
        self.store = store

    # --- variant choice ------------------------------------------------------------------------
    @property
    def variants(self) -> list[dict]:
        return (self.b or {}).get("variants") or []

    def variant(self, vid: str | None) -> dict | None:
        return next((v for v in self.variants if v.get("id") == vid), None) if vid else None

    def campaign_variants(self) -> list[dict]:
        return [v for v in self.variants if v.get("levels")]

    def endgame_variants(self) -> list[dict]:
        return [v for v in self.variants if not v.get("campaign") and not v.get("levels")]

    @property
    def mode(self) -> str:
        return self.store.get("build.mode", "auto")

    @mode.setter
    def mode(self, value: str) -> None:
        self.store.set("build.mode", value)

    @property
    def endgame(self) -> dict | None:
        return self.variant(self.store.get("build.endgame", "")) or next(iter(self.endgame_variants()), None)

    def set_endgame(self, vid: str) -> None:
        self.store.set("build.endgame", vid)

    def for_level(self, level: int | None) -> dict | None:
        cv = self.campaign_variants()
        if not cv:
            return self.variants[0] if self.variants else None
        if not level:
            return cv[0]
        for v in cv:
            lv = v["levels"]
            if level >= lv["from"] and (lv.get("to") is None or level <= lv["to"]):
                return v
        return cv[-1]

    def current(self, level: int | None) -> dict | None:
        if self.mode != "auto":
            v = self.variant(self.mode)
            if v:
                return v
        return self.for_level(level)

    def next_campaign(self, v: dict | None) -> dict | None:
        cv = self.campaign_variants()
        if v in cv:
            i = cv.index(v)
            return cv[i + 1] if i < len(cv) - 1 else None
        return None

    # --- contents ------------------------------------------------------------------------------
    def gear_notes(self, v: dict | None) -> str:
        if v and v.get("gearNotes"):
            return v["gearNotes"]
        return next((x["gearNotes"] for x in self.variants if x.get("gearNotes")), "")

    def prio(self, v: dict | None) -> dict[str, dict]:
        own = priorities((v or {}).get("gearNotes", ""))
        if own:
            return own
        for x in self.variants:
            p = priorities(x.get("gearNotes", ""))
            if p:
                return p
        return {}

    def gear_rows(self, v: dict | None) -> list[tuple[str, str]]:
        """[("Gloves, Boots", "life, resistances")]: slots with the same priorities are grouped together."""
        pr = self.prio(v)
        rows, seen = [], set()
        for p in pr.values():
            if p["text"] in seen:
                continue
            seen.add(p["text"])
            slots = [("Ring" if s == "extraRing" else SLOT_LABEL.get(s, s)) for s, q in pr.items() if q["text"] == p["text"]]
            rows.append((", ".join(dict.fromkeys(slots)), p["text"]))
        return rows

    @staticmethod
    def diff(a: dict | None, b: dict | None) -> Diff:
        A = {g["name"]: g for g in (a or {}).get("gems") or []}
        B = {g["name"]: g for g in (b or {}).get("gems") or []}
        out = Diff()
        for n, g in B.items():
            if n not in A:
                out.added.append(g)
            else:
                had = {s["name"] for s in A[n].get("supports") or []}
                plus = [s for s in g.get("supports") or [] if s["name"] not in had]
                if plus:
                    out.changed.append((g, plus))
        out.removed = [g for n, g in A.items() if n not in B]
        return out

    def ascendancy(self, v: dict | None) -> list[dict]:
        if v and (v.get("tree") or {}).get("ascendancy"):
            return v["tree"]["ascendancy"]
        return ((self.endgame or v or {}).get("tree") or {}).get("ascendancy") or []

    def quest_picks(self) -> list[dict]:
        done = self.store.get("build.quests", {}) or {}
        out = []
        for q in (self.b or {}).get("quests") or []:
            if q.get("choice"):
                k = f"{q['act']}|{q['area']}|{q['quest']}"
                out.append({**q, "k": k, "done": bool(done.get(k))})
        return out

    def toggle_quest(self, k: str) -> None:
        d = dict(self.store.get("build.quests", {}) or {})
        d[k] = not d.get(k)
        self.store.set("build.quests", d)

    def quest_hints(self, zone_name: str, norm) -> list[str]:
        """The quest reward choice in this zone that is not ticked yet."""
        n = norm(zone_name)
        return [f"{q['quest']} → {(q['pick'] + ': ') if q.get('pick') else ''}{q['reward']}"
                for q in self.quest_picks() if not q["done"] and norm(q["area"]) == n]

    def wanted(self, item_class: str, v: dict | None) -> dict | None:
        """Which stats the build wants on an item of this class (for the price check)."""
        slots = slots_for_class(item_class)
        if not slots or not self.b:
            return None
        notes = self.prio(v)
        fams: list[str] = []
        text = ""
        pr = next((notes[s] for s in slots if s in notes), None)
        if pr:
            fams += [f for f in pr["fams"] if f not in fams]
            text = pr["text"]
        goal = self.endgame
        items = []
        for s in slots:
            e = ((goal or {}).get("equipment") or {}).get(s) or {}
            items += [e[k] for k in ("set1", "set2") if e.get(k)]
        for it in items:
            if not it.get("unique"):
                for m in it.get("mods") or []:
                    for f in families_of_mod(m.get("t", "")):
                        if f not in fams:
                            fams.append(f)
        return {"slots": slots, "fams": fams, "text": text, "goal": (goal or {}).get("title", ""),
                "uniques": [it["name"] for it in items if it.get("unique")]}
