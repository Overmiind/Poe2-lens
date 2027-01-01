"""Your own stash regexes: the ready-made ones, the Alt+R window, hotkeys and the editor in the settings."""
import itertools
import os
import re

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

import config  # noqa: E402
from modules.saved_regex import hotkey_problem, load, regex_problem, used_hotkeys  # noqa: E402

REMNANT = "Expeditions have +34% Surpassing chance to contain an additional Verisium Remnant"
OTHERS = ("Map has 1 additional random Modifier", "Monsters have 12% increased Effectiveness",
          "Map has 30% increased number of Rare Monsters")
JUNK = ("Adds a Kalguuran Expedition to a Map", "10 uses remaining", "Expedition Tablet",
        "Monsters from Verisium Remnants drop 20% increased Verisium",
        "Verisium Remnants have +28% chance to add an additional Runic Modifier in Map",
        "Map contains 20% increased number of Runic Monster Markers", "16% increased Expedition Monster Rarity in Map",
        "The first 2 unearthed Runic Monsters will be Rare Monsters in Map", "18% increased Gold found in Map")


def highlighted(regex: str, lines) -> bool:
    """The game's search: every quoted condition must be found in at least one line of the item."""
    return all(any(re.search(t, line, re.I) for line in lines) for t in re.findall(r'"([^"]*)"', regex))


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_SETTINGS_FILE", tmp_path / "s.json")
    return config.Settings()


def test_tablet_regexes():
    before, after = (i.regex for i in load(config.Settings().regexes))
    assert not highlighted(before, JUNK) and not highlighted(after, JUNK)
    for mod in (REMNANT, *OTHERS):
        assert highlighted(before, [*JUNK, mod])
        assert highlighted(after, [*JUNK, mod]) == (mod == REMNANT)          # one ordinary modifier is not enough
    for pair in itertools.combinations(OTHERS, 2):
        assert highlighted(after, [*JUNK, *pair])
    assert regex_problem(before) == regex_problem(after) == ""


def test_problems(settings):
    assert "quote" in regex_problem('"abc') and "Broken" in regex_problem('"a(b"') and "250" in regex_problem("a" * 251)
    assert regex_problem('"!cursed|flask ch" rare') == ""
    taken = used_hotkeys(settings)
    assert hotkey_problem("", taken) == "" and hotkey_problem("ctrl+alt+3", taken) == ""
    assert all(hotkey_problem(k, taken) for k in ("alt+d", "Alt + D", "f5", "ctrl+alt+1", "alt+", "alt+ы1"))


def test_broken_rows_are_skipped():
    assert [i.name for i in load([["a", "x"], ["b"], "c", None, [1, 2], ["d", "y", "", "", "лишнее"]])] == ["a", "d"]


def test_window_and_hotkey_copy(app, settings):
    from PySide6.QtGui import QGuiApplication
    from modules.actions import OverlayActions
    from pricing.item_text import parse_item
    from ui.regex_window import _Row
    settings.regexes[1][2] = "ctrl+alt+3"
    settings.regexes.append(["Чужой хоткей", "zzz", "alt+d", ""])
    a, hints, price_check = OverlayActions(settings, lambda: 0, lambda: None), [], lambda: None
    a.hint.connect(lambda text, _s: hints.append(text))
    keys = a.bindings(price_check)
    assert keys["alt+d"] is price_check                       # a regex does not take over the item evaluation key

    keys["alt+r"]()
    rows = a.regex_dialog.findChildren(_Row)
    assert a.regex_dialog.isVisible() and len(rows) == 3
    rows[0].clicked.emit()
    assert QGuiApplication.clipboard().text() == settings.regexes[0][1] and not a.regex_dialog.isVisible()
    keys["ctrl+alt+3"]()
    assert QGuiApplication.clipboard().text() == settings.regexes[1][1]
    assert len(hints) == 2 and hints[0] != hints[1]
    assert parse_item(settings.regexes[1][1]) is None          # "price check on Ctrl+C" will not take it for an item
    keys["alt+r"]()
    keys["alt+r"]()                                            # a second press closes it
    assert not a.regex_dialog.isVisible()


def test_editor_saves(app, settings):
    from ui.settings_window import SettingsWindow
    w = SettingsWindow(settings)
    w.open_page("Regex")
    ed = w.editors["regexes"][1]
    assert w.isVisible() and ed.isVisible() and ed.list.count() == 2
    ed.add_btn.click()
    ed.name.setText("Кольца")
    ed.regex.setPlainText('"rarity|\nspirit"\n')
    ed.hotkey.setText("Ctrl + Alt + 4")
    assert ed.list.currentItem().text() == "Кольца" and "250" in ed.status.text()
    ed.up_btn.click()
    ed.up_btn.click()
    ed.add_btn.click()                                         # an empty row is not saved
    w.save()
    saved = config.Settings.load().regexes
    assert saved == settings.regexes and len(saved) == 3
    assert saved[0] == ["Кольца", '"rarity| spirit"', "ctrl+alt+4", ""]
    w.reload()
    assert ed.list.count() == 3
    for _ in range(4):
        ed.delete_btn.click()
    w.save()
    assert config.Settings.load().regexes == []                # deleted ready-made regexes do not come back
    ed.hotkey.setText("x")                                     # the fields of an empty list break nothing
    w.hide()


def test_own_duplicate_hotkey_is_reported(app, settings):
    from ui.regex_window import RegexEditor
    ed = RegexEditor(settings)
    ed.set_value([["a", "x", "ctrl+alt+3", ""], ["b", "y", "", ""]])
    ed.list.setCurrentRow(1)
    ed.hotkey.setText("ctrl+alt+3")
    assert "ctrl+alt+3" in ed.status.text()
    ed.hotkey.setText("ctrl+alt+4")
    assert "ctrl+alt+4" not in ed.status.text()
