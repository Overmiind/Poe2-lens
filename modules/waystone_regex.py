"""Regexes for the stash search: "hide waystones with dangerous modifiers" and "show tablets with the wanted ones".

For every template in ``map_danger_mods`` the shortest substring is chosen that
* occurs in all modifier texts matching the template (otherwise some dangerous waystones would stay),
* occurs in no safe modifier and no waystone property (otherwise good ones would be hidden too).
The modifier texts come from the trade reference data (``.cache/trade_stats.json``), which includes map modifiers.
The result is a string like ``"!cursed|flask ch|…"`` for the stash search field; for tablets (modifiers from
``tablet_wanted_mods``) it is the same without "!". The game's search field accepts up to 250 characters.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# what else is written on a waystone: the substring must not hit this either
WAYSTONE_PROPERTIES = ("item class: waystones", "rarity: normal", "rarity: magic", "rarity: rare", "waystone tier",
                       "waystone drop chance", "item rarity", "pack size", "monster rarity", "monster effectiveness",
                       "revives available", "item quantity", "item level", "corrupted", "unidentified")
WAYSTONE_PROPERTIES_RU = ("класс предмета: путевые камни", "редкость: обычный", "редкость: волшебный",
                          "редкость: редкий", "уровень путевого камня", "шанс выпадения путевого камня",
                          "редкость предметов", "размер групп монстров", "редкость монстров",
                          "эффективность монстров", "доступно возрождений", "уровень предмета", "осквернено",
                          "неопознано", "волшебные монстры", "редкие монстры")
TABLET_PROPERTIES = ("item class: tablet", "rarity: normal", "rarity: magic", "rarity: rare", "rarity: unique",
                     "abyss tablet", "breach tablet", "delirium tablet", "expedition tablet", "irradiated tablet",
                     "overseer tablet", "ritual tablet", "temple tablet", "item level", "corrupted", "unidentified",
                     "uses remaining", "can be used in a personal map device to add modifiers to a map")
TABLET_PROPERTIES_RU = ("класс предмета: плитка", "редкость: обычный", "редкость: волшебный", "редкость: редкий",
                        "редкость: уникальный", "уровень предмета", "осквернено", "неопознано")
_MAP_MOD = re.compile(r"\b(monsters?|players?|area)\b", re.I)
_TABLET_MOD = re.compile(r"\b(maps?|expeditions?|effectiveness)\b", re.I)
_FLIPS = (("increased", "reduced"), ("more", "less"))


def tablet_mod_texts(stats_path: Path) -> list[str]:
    """Tablet modifier texts: almost all of them mention a map."""
    return map_mod_texts(stats_path, _TABLET_MOD)


def map_mod_texts(stats_path: Path, kind: re.Pattern = _MAP_MOD) -> list[str]:
    """Map modifier texts from the trade reference data; the game writes "-20% more" as "20% less", so that is added
    too."""
    try:
        data = json.loads(stats_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: set[str] = set()
    for g in data.get("result", []):
        if g.get("id") not in ("explicit", "implicit"):
            continue
        for e in g.get("entries", []):
            t = e["text"].replace("\n", " ")
            if kind.search(t):
                out.add(t.lower())
                for a, b in _FLIPS:
                    if f" {a} " in t:
                        out.add(t.lower().replace(f" {a} ", f" {b} "))
    return sorted(out)


def _matcher(pattern: str) -> re.Pattern:
    return re.compile(re.escape(pattern.strip().lower()).replace(r"\#", r"[+-]?(?:#|\d+(?:\.\d+)?)"))


_SPECIAL = set("\\.^$*+?()[]{}|\"!")


def _fragments(pattern: str) -> list[str]:
    return [p.strip() for p in pattern.lower().split("#") if len(p.strip()) >= 2]


def _subs(text: str, n: int):
    for i in range(len(text) - n + 1):
        s = text[i:i + n]
        if s == s.strip() and not _SPECIAL & set(s):
            yield s


def _candidates(pattern: str):
    """Substrings of the template without numbers, from short to long; then "a.*b" pairs across a number (the stash
    search understands regex): "monsters have 40% increased crit" cannot be told from "players have 40% increased
    crit" by one piece, only by a pair."""
    frags = _fragments(pattern)
    longest = max((len(f) for f in frags), default=0)
    seen = set()
    for n in range(3, longest + 1):
        for f in frags:
            for s in _subs(f, n):
                if s not in seen:
                    seen.add(s)
                    yield s
    for total in range(4, 2 * longest + 1):
        for i, a in enumerate(frags):
            for b in frags[i + 1:]:
                for na in range(2, min(len(a), total - 2) + 1):
                    nb = total - na
                    if nb > len(b):
                        continue
                    for sa in _subs(a, na):
                        for sb in _subs(b, nb):
                            yield f"{sa}.*{sb}"


def _hit(token: str, text: str) -> bool:
    return re.search(token, text) is not None


def shortest_tokens(patterns: list[str], corpus: list[str],
                    properties: tuple[str, ...] = WAYSTONE_PROPERTIES) -> list[str]:
    pats = [p for p in patterns if p.strip()]
    matchers = [_matcher(p) for p in pats]
    safe = [t for t in corpus if not any(m.search(t) for m in matchers)] + list(properties)
    tokens: list[str] = []
    for p, m in zip(pats, matchers):
        hits = [t for t in corpus if m.search(t)] or [p.lower()]
        if tokens and all(any(_hit(t, h) for t in tokens) for h in hits):
            continue                        # already covered by another template
        token = next((s for s in _candidates(p) if all(_hit(s, h) for h in hits) and not any(_hit(s, t) for t in safe)),
                     None)
        if token is None:                   # they cannot be told apart: use the whole template, with numbers as ".*"
            token = ".*".join(f for f in _fragments(p) if not _SPECIAL & set(f)) or p.lower()
        tokens = [t for t in tokens if not all(_hit(token, h) for h in [t])] + [token]
    return tokens


def danger_regex(patterns: list[str], corpus: list[str]) -> str:
    return _quote(shortest_tokens(patterns, corpus), hide=True)


def wanted_regex(patterns: list[str], corpus: list[str]) -> str:
    """Highlight tablets that have at least one of the modifiers."""
    return _quote(shortest_tokens(patterns, corpus, TABLET_PROPERTIES), hide=False)


def danger_regex_ru(patterns: list[str], corpus: list[str], stats: list[list]) -> str:
    """The same for the Russian client: the templates are in English, but the stash has to be searched for Russian
    text."""
    return _quote(_tokens_ru(patterns, corpus, stats, WAYSTONE_PROPERTIES_RU), hide=True)


def wanted_regex_ru(patterns: list[str], corpus: list[str], stats: list[list]) -> str:
    return _quote(_tokens_ru(patterns, corpus, stats, TABLET_PROPERTIES_RU), hide=False)


def _quote(tokens: list[str], hide: bool) -> str:
    return f'"{"!" if hide else ""}{"|".join(tokens)}"' if tokens else ""


def _tokens_ru(patterns: list[str], corpus: list[str], stats: list[list], properties: tuple[str, ...]) -> list[str]:
    slot = re.compile(r"\{\d+[^}]*\}")
    known = {re.sub(r"[+-]#", "#", t) for t in corpus}
    matchers = [_matcher(p) for p in patterns if p.strip()]
    ru_corpus, picked = [], []
    for ru, en, _local in stats:
        en = slot.sub("#", en).replace("\n", " ").lower()
        if re.sub(r"[+-]#", "#", en) not in known:
            continue
        ru = slot.sub("#", ru).replace("\n", " ").lower()
        ru_corpus.append(ru)
        if any(m.search(en) for m in matchers):
            picked.append(ru)
    return shortest_tokens(list(dict.fromkeys(picked)), sorted(set(ru_corpus)), properties)
