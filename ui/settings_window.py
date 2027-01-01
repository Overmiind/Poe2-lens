"""Settings window (F7) in the spirit of PoE Overlay's menu (Material dark: #2a2a2a / #313131 / #383838, accent #88f,
labels rgba(200,200,200,.54)). The fields are described declaratively; saving writes user_settings.json and applies
hotkeys/panels on the fly.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPlainTextEdit, QPushButton, QSpinBox, QStackedWidget, QVBoxLayout,
                               QWidget)

from ui.i18n import tr
from ui.regex_window import RegexEditor

log = logging.getLogger(__name__)

QSS = """
QWidget { background: #2a2a2a; color: #c8c8c8; font-family: 'Segoe UI', Roboto, sans-serif; font-size: 13px; }
QListWidget { background: #313131; border: none; outline: none; padding-top: 6px; }
QListWidget::item { padding: 9px 14px; border-left: 3px solid transparent; }
QListWidget::item:selected { background: #383838; color: #ffffff; border-left: 3px solid #8888ff; }
QListWidget::item:hover { background: #343434; }
QLabel#Title { font-family: FontinSmallCaps, Georgia, serif; font-size: 20px; color: #dbcfad; padding: 4px 0 8px 0; }
QLabel#Hint { color: rgba(200,200,200,0.54); font-size: 12px; }
QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #383838; border: 1px solid #444; border-radius: 3px; padding: 4px 6px; color: #e8e8e8;
    selection-background-color: #8888ff; }
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: #8888ff; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #666; border-radius: 3px; background: #383838; }
QCheckBox::indicator:checked { background: #8888ff; border-color: #8888ff; }
QPushButton { background: #383838; border: 1px solid #555; border-radius: 3px; padding: 6px 18px; }
QPushButton:hover { border-color: #8888ff; }
QPushButton#Primary { background: #8888ff; color: #101018; border: none; font-weight: 600; }
QComboBox QAbstractItemView { background: #383838; selection-background-color: #8888ff; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { width: 0; border: none; }
QComboBox::drop-down { border: none; width: 18px; }
"""

# (attr, label, kind, extra)
PAGES: list[tuple[str, list[tuple]]] = [
    ("General", [
        ("ui_language", "Interface language (restart)", "choice", ["auto", "en", "ru"]),
        ("trade_league", "League (empty = current from poe.ninja)", "str", None),
        ("character_name", "Character name (for «leave party»)", "str", None),
        ("dialog_opacity", "Dialog opacity", "float", (0.3, 1.0, 0.05)),
        ("dialog_zoom", "Dialog zoom", "float", (0.6, 2.0, 0.05)),
        ("dialog_in_screenshots", "Show price window in screenshots", "bool", None),
        ("hide_when_game_unfocused", "Hide overlay when game is not focused", "bool", None),
        ("above_normal_priority", "Above-normal process priority (restart)", "bool", None),
        ("client_log_path", "Client.txt path (restart)", "str", None),
    ]),
    ("Evaluate", [
        ("price_check_hotkey", "Price check hotkey", "str", None),
        ("trade_enabled", "Search the official trade site (restart)", "bool", None),
        ("trade_auto_search", "Run initial search", "bool", None),
        ("trade_status", "Listing status", "choice", ["securable", "available", "online", "any"]),
        ("trade_fetch_count", "Fetch count", "int", (10, 100)),
        ("trade_contact", "Contact for trade User-Agent (restart)", "str", None),
        ("trade_poesessid", "POESESSID (optional, restart)", "password", None),
        ("clipboard_fallback", "Also evaluate on manual Ctrl+C", "bool", None),
        ("show_loot_filter_rule", "Show which loot filter rule shows / hides the item", "bool", None),
        ("loot_filter_path", "Loot filter file (empty = newest in My Games\\Path of Exile 2)", "str", None),
    ]),
    ("Trade Companion", [
        ("trade_companion", "Enabled", "bool", None),
        ("trade_max_visible", "Max visible notifications", "int", (1, 10)),
        ("trade_panel_opacity", "Opacity", "float", (0.3, 1.0, 0.05)),
        ("stash_highlight_seconds", "Stash highlight duration, s", "float", (3, 120, 1)),
        ("trade_incoming_buttons", "Incoming buttons:  Label | message | kick | dismiss", "buttons", None),
        ("trade_outgoing_buttons", "Outgoing buttons:  Label | message | leave | dismiss", "buttons", None),
    ]),
    ("Commands", [
        ("hotkey_wiki", "Open item in wiki", "str", None),
        ("hotkey_poedb", "Open item in poe2db", "str", None),
        ("hotkey_map_info", "Map info", "str", None),
        ("hotkey_stash_search", "Highlight item in stash", "str", None),
        ("hotkey_craft", "Craft calculator", "str", None),
        ("hotkey_settings", "Settings", "str", None),
        ("hotkey_hide_all", "Hide / show all overlay windows", "str", None),
        ("stash_wheel_nav", "Ctrl + mouse wheel navigates stash tabs", "bool", None),
        ("commands", "Chat commands:  hotkey = /command", "pairs", None),
        ("bookmarks", "Bookmarks:  hotkey = https://url", "pairs", None),
    ]),
    ("Companion", [
        ("enable_companion", "Enabled: campaign route, build guide, XP, regex, timer (restart)", "bool", None),
        ("companion_show_on_start", "Show the companion window on start", "bool", None),
        ("companion_toasts", "Pop-up hints (zone, skipped buffs, XP penalty, build)", "bool", None),
        ("companion_hotkey", "Show / hide companion", "str", None),
        ("timer_pause_hotkey", "Speedrun timer: start / pause", "str", None),
        ("route_prev_hotkey", "Campaign: previous stop", "str", None),
        ("route_next_hotkey", "Campaign: next stop", "str", None),
        ("companion_opacity", "Opacity (restart)", "float", (0.3, 1.0, 0.02)),
    ]),
    ("Map info", [
        ("map_danger_mods", "Dangerous waystone modifiers (one per line, # = number)", "lines", None),
        ("tablet_wanted_mods", "Wanted tablet modifiers (or click them in Map info on a tablet)", "lines", None),
    ]),
    ("Regex", [
        ("hotkey_regex", "Show the list at the cursor", "str", None),
        ("regexes", "Your stash search regexes: a click in the list or the hotkey of a regex copies it", "regexes", None),
    ]),
    ("Performance", [
        ("enable_perf", "Monitor: FPS, load, temperatures, ping and reasons of drops", "bool", None),
        ("hotkey_perf", "Turn the monitor on / off", "str", None),
    ]),
    ("Overlay", [
        ("enable_expedition", "Expedition rewards", "bool", None),
        ("enable_ritual", "Ritual favours", "bool", None),
        ("enable_hover", "Price on hover (OCR)", "bool", None),
        ("enable_stash", "Stash: prices on the cells and the value of the open tab", "bool", None),
        ("enable_well", "Well of Souls: source and tier of offered modifiers", "bool", None),
        ("scan_mode", "Read the screen: hotkey = once per key press, auto = in background",
         "choice", ["hotkey", "auto"]),
        ("hotkey_scan", "Scan hotkey (hover, Expedition, Ritual, stash)", "str", None),
        ("show_first_hints", "First-time hints: look for the window once a second until each hint is shown", "bool", None),
        ("hints_seen", "Show first-time hints again", "reset", None),
        ("scan_show_s", "Keep scan results on screen, s", "float", (3, 120, 1)),
        ("enable_hud", "Loot HUD", "bool", None),
        ("loot_source", "Loot source", "choice", ["labels", "inventory_diff"]),
        ("idle_fps", "Idle scan rate, FPS", "float", (0.5, 10, 0.5)),
        ("active_fps", "Active scan rate, FPS", "float", (1, 30, 1)),
        ("client_language", "Game client language (restart): auto = detect by the first copied item", "choice",
         ["auto", "ru"]),
        ("ocr_backend", "OCR backend (restart)", "choice", ["auto", "winrt", "winocr", "rapidocr"]),
        ("capture_backend", "Capture backend (restart)", "choice", ["auto", "dxcam", "mss"]),
        ("ui_scale", "In-game UI scale", "float", (0.5, 2.0, 0.05)),
    ]),
]


def _pairs_to_text(v) -> str:
    return "\n".join(f"{a} = {b}" for a, b in v)


def _text_to_pairs(t: str) -> list:
    out = []
    for line in t.splitlines():
        if "=" in line:
            k, _, val = line.partition("=")
            if k.strip() and val.strip():
                out.append([k.strip().lower(), val.strip()])
    return out


def _buttons_to_text(v) -> str:
    return "\n".join(f"{b[0]} | {b[1]} | {'yes' if b[2] else 'no'} | {'yes' if b[3] else 'no'}" for b in v)


def _text_to_buttons(t: str) -> list:
    out = []
    for line in t.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 2 and parts[0] and parts[1]:
            flag = lambda i: len(parts) > i and parts[i].lower() in ("yes", "y", "true", "1", "+")  # noqa: E731
            out.append([parts[0], parts[1], flag(2), flag(3)])
    return out


class SettingsWindow(QWidget):
    saved = Signal()
    HINT = "Changes apply right after Save; items marked (restart) — after restart."

    def __init__(self, settings):
        super().__init__(None)
        self.s = settings
        self.setWindowTitle(tr("PoE2 Overlay — Settings"))
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(QSS)
        self.resize(760, 560)
        self.editors: dict[str, tuple[str, QWidget]] = {}
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        nav = self.nav = QListWidget()
        nav.setFixedWidth(170)
        stack = QStackedWidget()
        for title, fields in PAGES:
            nav.addItem(tr(title))
            stack.addWidget(self._page(title, fields))
        nav.currentRowChanged.connect(stack.setCurrentIndex)
        nav.setCurrentRow(0)
        root.addWidget(nav)
        right = QVBoxLayout()
        right.setContentsMargins(18, 12, 18, 12)
        right.addWidget(stack, 1)
        bar = QHBoxLayout()
        self.status = QLabel(tr(self.HINT))
        self.status.setObjectName("Hint")
        bar.addWidget(self.status, 1)
        close = QPushButton(tr("Close"))
        close.clicked.connect(self.hide)
        save = QPushButton(tr("Save"))
        save.setObjectName("Primary")
        save.clicked.connect(self.save)
        bar.addWidget(close)
        bar.addWidget(save)
        right.addLayout(bar)
        root.addLayout(right, 1)

    def _page(self, title: str, fields: list[tuple]) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        t = QLabel(tr(title))
        t.setObjectName("Title")
        v.addWidget(t)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        for attr, label, kind, extra in fields:
            label = tr(label)
            val = getattr(self.s, attr)
            if kind == "reset":                   # the "already shown" list is cleared at once, without Save
                ed = QPushButton(tr("Reset"))
                ed.clicked.connect(lambda _=False, a=attr: self._reset(a))
                form.addRow(label, ed)
                continue
            if kind == "bool":
                ed = QCheckBox()
                ed.setChecked(bool(val))
            elif kind == "float":
                ed = QDoubleSpinBox()
                ed.setRange(extra[0], extra[1])
                ed.setSingleStep(extra[2])
                ed.setValue(float(val))
            elif kind == "int":
                ed = QSpinBox()
                ed.setRange(extra[0], extra[1])
                ed.setValue(int(val))
            elif kind == "choice":
                ed = QComboBox()
                ed.addItems(extra)
                ed.setCurrentText(str(val))
            elif kind == "regexes":
                ed = RegexEditor(self.s)
                ed.set_value(val)
                lbl = QLabel(label)
                lbl.setObjectName("Hint")
                lbl.setWordWrap(True)
                form.addRow(lbl)
                form.addRow(ed)
                self.editors[attr] = (kind, ed)
                continue
            elif kind in ("lines", "pairs", "buttons"):
                ed = QPlainTextEdit()
                ed.setPlainText({"lines": "\n".join, "pairs": _pairs_to_text, "buttons": _buttons_to_text}[kind](val))
                ed.setMinimumHeight(110 if kind != "lines" else 170)
                lbl = QLabel(label)
                lbl.setObjectName("Hint")
                form.addRow(lbl)
                form.addRow(ed)
                self.editors[attr] = (kind, ed)
                continue
            else:
                ed = QLineEdit(str(val))
                if kind == "password":
                    ed.setEchoMode(QLineEdit.Password)
            form.addRow(label, ed)
            self.editors[attr] = (kind, ed)
        v.addLayout(form)
        v.addStretch(1)
        return w

    def _reset(self, attr: str) -> None:
        setattr(self.s, attr, [])
        try:
            self.s.save()
            self.status.setText(tr("Saved."))
        except OSError as exc:
            log.error("settings not saved: %s", exc)

    def reload(self) -> None:
        """Show the current values: they also change outside the window (the HUD's cross and menu), otherwise Save
        would bring the old ones back."""
        for attr, (kind, ed) in self.editors.items():
            val = getattr(self.s, attr)
            if kind == "bool":
                ed.setChecked(bool(val))
            elif kind == "float":
                ed.setValue(float(val))
            elif kind == "int":
                ed.setValue(int(val))
            elif kind == "choice":
                ed.setCurrentText(str(val))
            elif kind == "regexes":
                ed.set_value(val)
            elif kind in ("lines", "pairs", "buttons"):
                ed.setPlainText({"lines": "\n".join, "pairs": _pairs_to_text, "buttons": _buttons_to_text}[kind](val))
            else:
                ed.setText(str(val))
        self.status.setText(tr(self.HINT))

    def save(self) -> None:
        for attr, (kind, ed) in self.editors.items():
            if kind == "bool":
                val = ed.isChecked()
            elif kind in ("float", "int"):
                val = ed.value()
            elif kind == "choice":
                val = ed.currentText()
            elif kind == "regexes":
                val = ed.value()
            elif kind == "lines":
                val = [l.strip() for l in ed.toPlainText().splitlines() if l.strip()]
            elif kind == "pairs":
                val = _text_to_pairs(ed.toPlainText())
            elif kind == "buttons":
                val = _text_to_buttons(ed.toPlainText())
            else:
                val = ed.text().strip()
                if attr.startswith("hotkey") or attr.endswith("_hotkey"):
                    val = val.lower().replace(" ", "")
            setattr(self.s, attr, val)
        try:
            self.s.save()
            self.status.setText(tr("Saved."))
        except OSError as exc:
            log.error("settings not saved: %s", exc)
            self.status.setText(f"Could not write user_settings.json: {exc}")
        self.saved.emit()

    def open_page(self, title: str) -> None:
        self.nav.setCurrentRow([t for t, _ in PAGES].index(title))
        if self.isVisible():                      # there may be unsaved edits
            self.raise_()
            self.activateWindow()
        else:
            self.toggle()

    def toggle(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.reload()
            self.show()
            self.raise_()
            self.activateWindow()
