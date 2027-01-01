"""Your own stash search regexes: a list in the ``regexes`` setting, each row is [name, regex, hotkey, note].

``hotkey_regex`` (Alt+R) opens the window with the list; editing is in F7 → Regex (ui/regex_window.py).
"""
from __future__ import annotations

import re
from dataclasses import astuple, dataclass

from companion.regex_builder import LIMIT
from core.hotkeys import parse_hotkey
from ui.i18n import tr

_TERM = re.compile(r'"([^"]*)"|(\S+)')          # search terms are separated by spaces; quoted ones may contain spaces


@dataclass
class SavedRegex:
    name: str = ""
    regex: str = ""
    hotkey: str = ""               # optional: copies right away, without the window
    note: str = ""                 # what to do with the highlighted items

    @property
    def title(self) -> str:
        return tr(self.name) if self.name else self.regex


def load(rows: list) -> list[SavedRegex]:
    """Rows from the settings; the file is also edited by hand, so rows that make no sense are skipped."""
    return [SavedRegex(*r[:4]) for r in rows
            if isinstance(r, (list, tuple)) and len(r) >= 2 and all(isinstance(x, str) for x in r[:4])]


def dump(items: list[SavedRegex]) -> list[list[str]]:
    return [list(astuple(i)) for i in items if i.regex]


def regex_problem(text: str) -> str:
    """Why the search will not work in the game. Empty: everything is fine."""
    if len(text) > LIMIT:
        return tr("{n} characters, the game accepts up to {limit}", n=len(text), limit=LIMIT)
    if text.count('"') % 2:
        return tr("A quote is not closed")
    for quoted, bare in _TERM.findall(text):
        term = (quoted or bare).removeprefix("!")
        try:
            re.compile(term)
        except re.error:
            return tr("Broken regex: {part}", part=term)
    return ""


def key_of(spec: str) -> tuple[int, int] | None:
    try:
        return parse_hotkey(spec)
    except ValueError:
        return None


def used_hotkeys(settings) -> set[tuple[int, int]]:
    """Hotkeys of all other overlay features."""
    specs = [v for k, v in vars(settings).items() if isinstance(v, str) and (k.startswith("hotkey_") or k.endswith("_hotkey"))]
    specs += [row[0] for row in (*settings.commands, *settings.bookmarks)]
    return {k for s in specs if (k := key_of(s))}


def hotkey_problem(spec: str, taken: set[tuple[int, int]]) -> str:
    if not spec:
        return ""
    key = key_of(spec)
    if key is None:
        return tr("Unknown hotkey: {key}", key=spec)
    return tr("Hotkey {key} already does something else", key=spec) if key in taken else ""
