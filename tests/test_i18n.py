"""Russian interface: every string has a translation with the same placeholders."""
import ast
import re
from pathlib import Path

import pytest

import config
from ui import i18n
from ui.i18n import RU, ago, note, plural, tr

ROOT = Path(__file__).resolve().parents[1]
FILES = [ROOT / "main.py", *(ROOT / "modules").glob("*.py"), *(ROOT / "ui").glob("*.py"), *(ROOT / "ui" / "evaluate").glob("*.py")]


@pytest.fixture
def russian(monkeypatch):
    monkeypatch.setattr(i18n, "_lang", "ru")


def _strings(node) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _strings(node.body) + _strings(node.orelse)
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Dict):
        return [s for v in node.value.values for s in _strings(v)]
    return []


def _used() -> dict[str, str]:
    out = {}
    for f in FILES:
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr" and n.args:
                for s in _strings(n.args[0]):
                    out[s] = f.name
    return out


def test_every_string_is_translated():
    from ui.evaluate.dialog import RARITIES, STATUSES, TRISTATE, VALUE_LABELS
    from ui.price_sheet import PriceSheet
    from perf.diagnose import CAUSES, NOTES
    from ui.perf_panel import FRAMES_STATE
    from ui.perf_text import KINDS
    from ui.perf_window import CHARTS, EXTRA, PerfWindow
    from ui.settings_window import PAGES, SettingsWindow
    keys = set(_used()) | {v for d in (RARITIES, STATUSES, TRISTATE, VALUE_LABELS) for v in d.values()} | {SettingsWindow.HINT}
    keys |= {t for t, _ in PAGES} | {f[1] for _, fields in PAGES for f in fields} | set(PriceSheet.COLUMNS)
    keys |= {t for pair in CAUSES.values() for t in pair if t} | set(NOTES.values()) | set(KINDS.values()) | set(FRAMES_STATE.values())
    keys |= {c[0] for c in CHARTS} | {label for c in CHARTS for _, label, _ in c[2] if label} | {e[1] for e in EXTRA}
    keys |= {"{v} " + e[2].partition(" ")[2] for e in EXTRA if " " in e[2]} | set(PerfWindow.COLUMNS)
    keys |= {t for row in config._DEFAULT_REGEXES for t in (row[0], row[3])}
    same = {"-10%", "Chaos", "Ex", "Div", "FPS", "SSD"}                          # these are written the same way
    assert len(keys) > 200 and sorted(k for k in keys - same if k not in RU) == []


def test_placeholders_match():
    names = lambda s: sorted(re.findall(r"\{(\w+)\}", s))  # noqa: E731
    assert [k for k, v in RU.items() if names(k) != names(v)] == []


def test_translation_and_fallback(russian):
    assert tr("Search") == "Искать" and tr("Chaos Orb") == "Chaos Orb"
    assert tr("Copied: {note}", note="~price 5 chaos") == "Скопировано: ~price 5 chaos"
    assert note("Not on trade, ignored: +5 to X") == "Нет на трейде, пропущено: +5 to X"
    assert ago("5 minutes ago") == "5 минут назад" and ago("a day ago") == "день назад" and ago("22 hours ago") == "22 часа назад"
    assert ago("a few seconds ago") == "только что" and ago("") == ""
    assert [plural(n, "час", "часа", "часов") for n in (1, 3, 5, 11, 12, 21, 111)] == \
        ["час", "часа", "часов", "часов", "часов", "час", "часов"]


def test_english_stays_english(monkeypatch):
    monkeypatch.setattr(i18n, "_lang", "en")
    assert tr("{n} Results", n=20) == "20 Results" and ago("5 minutes ago") == "5 minutes ago"
    assert i18n.setup("ru") == "ru" and i18n.setup("en") == "en"
