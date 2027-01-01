"""Ready-made targets: which modifiers people usually want on this kind of item. Pick one and only the tiers are left
to adjust."""
from __future__ import annotations

import re
from dataclasses import dataclass

from pricing.craft_data import PREFIX, SUFFIX, CraftClass
from pricing.craft_market import room_for
from pricing.craft_quality import options, pack
from pricing.craft_solver import Want

P, S = PREFIX, SUFFIX
BOOSTED = -1                                     # the best tier, raised by quality to the next whole level
LIFE, FIRE, COLD = (P, r"\+# to maximum Life", 1), (S, r"\+#% to Fire Resistance", 2), (S, r"\+#% to Cold Resistance", 2)
SPIRIT, SPEED = (P, r"\+# to Spirit", 2), (S, "#% increased Attack Speed", 1)
LIGHTNING = (S, r"\+#% to Lightning Resistance", 2)
FLAT = r"\+# to (?:maximum )?(?:Armour|Evasion|Energy Shield)(?: Rating)?(?:\W+\+# to (?:maximum )?(?:Evasion|Energy Shield)(?: Rating)?)*"
DEFENCE = "#% increased (?:Armour|Evasion|Energy Shield)(?: Rating)?(?:,? (?:and )?(?:Evasion|Energy Shield)(?: Rating)?)*"


@dataclass(frozen=True, slots=True)
class Goal:
    title: str
    items: str                                   # regex on the class name
    # (side, regex on the modifier template, tier: 0 is the best, BOOSTED also needs quality)
    mods: tuple[tuple[int, str, int], ...]


def _levels(what: str, title: str, tier: int = 1) -> Goal:
    return Goal(title, "Amulets", ((S, rf"\+# to Level of all {what} Skills", tier), SPIRIT, (P, "#% increased maximum Life", 2)))


GOALS = (
    Goal("Movement speed, life, two resistances", "Boots", ((P, "#% increased Movement Speed", 1), LIFE, FIRE, COLD)),
    Goal("Attack speed, added damage, life", "Gloves", ((P, "Adds # to # Physical Damage to Attacks", 2), SPEED, LIFE)),
    _levels("Spell", "Spell levels, spirit, life"), _levels("Minion", "Minion levels, spirit, life"),
    _levels("Projectile", "Projectile levels, spirit, life"), _levels("Melee", "Melee levels, spirit, life"),
    _levels("Spell", "+4 spell levels with quality, spirit, life", BOOSTED),
    _levels("Minion", "+4 minion levels with quality, spirit, life", BOOSTED),
    _levels("Melee", "+4 melee levels with quality, spirit, life", BOOSTED),
    Goal("Four added damage modifiers (Dusk or Penumbra Ring)", "Rings",
         tuple((P, f"Adds # to # {x} Damage to Attacks", 3) for x in ("Physical", "Fire", "Cold", "Lightning"))),
    Goal("Life and two resistances", "Rings|Belts|Amulets|Gloves|Helmets|Boots|Body|.*Shields|Targes|Bucklers", (LIFE, FIRE, COLD)),
    Goal("Life and three resistances", "Rings|Belts|Amulets|Gloves|Helmets|Boots|Body", (LIFE, FIRE, COLD, LIGHTNING)),
    Goal("Three resistances raised by Sovereign Alloy", "Rings|Amulets|Belts",
         ((P, "#% increased Explicit Resistance Modifier magnitudes", 0), FIRE, COLD, LIGHTNING)),
    Goal("Flat and increased defence, two resistances", "Body|Helmets|Gloves|Boots", ((P, FLAT, 2), (P, DEFENCE, 2), FIRE, COLD)),
    Goal("Flat and increased defence, spirit", "Body", ((P, FLAT, 2), (P, DEFENCE, 2), SPIRIT)),
    Goal("Two added damage modifiers, two resistances", "Rings",
         ((P, "Adds # to # Physical Damage to Attacks", 2), (P, "Adds # to # Lightning Damage to Attacks", 2), FIRE, COLD)),
    Goal("Defence, life, a resistance", "Body|Helmets|Gloves|Boots|.*Shields|Targes", ((P, DEFENCE, 2), LIFE, FIRE)),
    Goal("Defence and two resistances", "Body|Helmets|Gloves|Boots|Bucklers|Foci", ((P, DEFENCE, 2), FIRE, COLD)),
    Goal("Attack damage, life, a resistance", "Rings", ((P, "Adds # to # Physical Damage to Attacks", 2), LIFE, FIRE)),
    Goal("Cast speed, mana, a resistance", "Rings", ((P, r"\+# to maximum Mana", 2), (S, "#% increased Cast Speed", 1), FIRE)),
    Goal("Item rarity, life", "Rings|Amulets", ((P, "#% increased Rarity of Items found", 0), (S, "#% increased Rarity of Items found", 0), LIFE)),
    Goal("Physical damage, attack speed", r"Bows|Crossbows|Quarterstaves|Spears|.*Maces|Talismans|Flails|Daggers|Claws|.*Swords|.*Axes",
         ((P, "#% increased Physical Damage", 2), (P, "Adds # to # Physical Damage", 2), SPEED)),
    Goal("Physical damage, attack speed, extra arrow", "Bows",
         ((P, "#% increased Physical Damage", 2), (P, "Adds # to # Physical Damage", 2), SPEED, (S, ".*(?:additional|extra).*(?:Arrow|Projectile).*", 0))),
    Goal("Elemental damage, attack speed", r"Bows|Crossbows|Quarterstaves|Spears|.*Maces|Talismans|Daggers|Claws|.*Swords|.*Axes",
         ((P, "Adds # to # Fire Damage", 2), (P, "Adds # to # Lightning Damage", 2), SPEED)),
    Goal("Spell damage, spell levels, cast speed", "Wands|Staves|Foci",
         ((P, "#% more Spell Damage", 2), (P, r"\+# to Level of all Spell Skills", 1), (S, "#% increased Cast Speed", 2))),
    Goal("Spirit and minion levels", "Sceptres", ((P, "#% increased Spirit", 2), (P, r"\+# to Level of all Minion Skills", 1))),
    Goal("Bow damage, attack speed, critical hits", "Quivers",
         ((P, "#% increased Damage with Bow Skills", 2), SPEED, (S, "#% increased Critical Hit Chance for Attacks", 2))),
)


def targets(goal: Goal, cls: CraftClass, ilvl: int = 100) -> list[list] | None:
    """Target -> [[modifier key, tier level], …] for the window; None: this class has no such modifiers."""
    out = []
    for side, pattern, tier in goal.mods:
        line = next((l for l in cls.lines if l.side == side and l.source in ("", "essence")
                     and re.fullmatch(pattern, " ".join(l.template.split()), re.I)), None)
        can = [t for t in line.tiers if t.level <= ilvl and (t.weight > 0 or line.guaranteed_only)] if line else []
        if not can:
            return None
        boost = options(cls, line) if tier == BOOSTED else []
        if tier == BOOSTED and (not boost or can[-1] is not line.tiers[-1]):
            return None
        out.append([line.key, pack(can[-1].level, boost[0][0]) if boost else can[max(0, len(can) - 1 - tier)].level])
    wants = [Want(cls.line(k), 1) for k, _ in out]
    return out if any(room_for(wants, x) for x in ((3, 3), *(b.limits for b in cls.special_bases))) else None


def goals_for(cls: CraftClass) -> list[Goal]:
    return [g for g in GOALS if re.match(g.items, cls.name) and targets(g, cls)]
