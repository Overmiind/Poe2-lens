"""PoE2 experience penalty and recommended zone levels.

Formula (poe2wiki.net "Experience", GuyThatDies' guide "How To: Campaign EXP", valid up to level 65):
multiplier = ((L + 5) / (L + 5 + d^2.5))^1.3, where d is how many levels the zone is beyond the threshold 3 + floor(L /
16).
"""
from __future__ import annotations

import re


def safe_range(level: int) -> int:
    return 3 + level // 16


def multiplier(level: int, area: int) -> float:
    d = max(abs(level - area) - safe_range(level), 0)
    if not d:
        return 1.0
    return max(0.01, ((level + 5) / (level + 5 + d ** 2.5)) ** 1.3)


def grade(m: float) -> str:
    return "good" if m >= 0.999 else "warn" if m >= 0.7 else "bad"


def verdict(level: int, area: int) -> str:
    m, s, diff = multiplier(level, area), safe_range(level), area - level
    pre = "(rough estimate above level 65) " if level > 65 else ""
    if m >= 0.999:
        if diff > 0:
            return pre + f"{diff} above you — full XP, good spot"
        if diff < 0:
            more = f"{s + diff} more and it drops" if s + diff >= 1 else "at the edge"
            return pre + f"{-diff} below you — still full XP ({more})"
        return pre + "same level — full XP"
    if diff > 0:
        n = diff - s
        return pre + f"{n} level{'s' if n > 1 else ''} too high — survive it or level a bit first"
    n = -diff - s
    return pre + f"{n} level{'s' if n > 1 else ''} too low — move on to a higher area"


def waystone_tiers(level: int) -> list[tuple[int, int, float]]:
    """(tier, area level, multiplier): tier 1 = area 65 … tier 16 = area 80."""
    return [(t, 64 + t, multiplier(level, 64 + t)) for t in range(1, 17)]


RULE_BANDS = [(1, 15), (16, 31), (32, 47), (48, 63), (64, 79), (80, 95), (96, 100)]


def _gnorm(n: str) -> str:
    s = str(n or "").lower()
    s = re.sub(r"\s*\(.*?\)|\s*—.*$", "", s)
    return re.sub(r"^the ", "", s).strip()


class ZoneLevels:
    """levels.json: recommended level for entering a zone and the ⚡ "great XP" mark."""

    def __init__(self, data: dict | None):
        self.zones = {_gnorm(k): v for k, v in ((data or {}).get("zones") or {}).items()}

    def get(self, name: str) -> dict | None:
        return self.zones.get(_gnorm(name))

    @staticmethod
    def status(g: dict | None, level: int | None) -> str:
        if not g or not g.get("lvl") or not level:
            return ""
        diff = level - g["lvl"]
        return "good" if diff >= 0 else "warn" if diff >= -1 else "bad"
