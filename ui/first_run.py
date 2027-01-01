"""First-run wizard: path to Client.txt, screen reading mode, main hotkeys.

It is shown once, while there is no user_settings.json. Without the right path to Client.txt the map timer, Trade
Companion and the guide do not work, and the overlay would not say so by itself.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

from ui.settings_window import QSS
from ui.i18n import tr


class FirstRunWizard(QWidget):
    def __init__(self, settings):
        super().__init__(None)
        self.s = settings
        self.setWindowTitle(tr("PoE2 Overlay — first start"))
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(QSS)
        self.resize(620, 360)
        v = QVBoxLayout(self)
        title = QLabel(tr("Welcome to PoE2 Overlay"))
        title.setObjectName("Title")
        v.addWidget(title)
        form = QFormLayout()
        row = QHBoxLayout()
        self.log_path = QLineEdit(settings.client_log_path)
        self.log_path.textChanged.connect(self._check)
        browse = QPushButton(tr("Browse…"))
        browse.clicked.connect(self._browse)
        row.addWidget(self.log_path, 1)
        row.addWidget(browse)
        form.addRow(tr("Client.txt (game folder → logs)"), row)
        self.log_state = QLabel()
        self.log_state.setObjectName("Hint")
        form.addRow("", self.log_state)
        self.mode = QComboBox()
        self.mode.addItem(tr("Only when I press the scan hotkey (recommended)"), "hotkey")
        self.mode.addItem(tr("In the background, all the time"), "auto")
        self.mode.setCurrentIndex(0 if settings.scan_mode == "hotkey" else 1)
        form.addRow(tr("Read the screen"), self.mode)
        self.hints = QCheckBox(tr("Remind me of the hotkey when I first open Ritual, Expedition, Well of Souls or the stash"))
        self.hints.setToolTip(tr("First-time hints: look for the window once a second until each hint is shown"))
        self.hints.setChecked(settings.show_first_hints)
        form.addRow("", self.hints)
        v.addLayout(form)
        keys = QLabel(
            "".join(f"<b>{key}</b> — {tr(what)}<br>" for key, what in (
                (settings.price_check_hotkey, "price check of the item under the cursor"),
                (settings.hotkey_scan, "price the stash tab / Expedition / Ritual / tooltip on screen"),
                (settings.hotkey_map_info, "waystone info and stash regex"),
                (settings.hotkey_hide_all, "hide / show all overlay windows"),
                (settings.hotkey_settings, "settings (also the tray icon)")))
            + "<br>" + tr("English and Russian game clients are supported. Hotkeys work only while the game is active."))
        keys.setTextFormat(Qt.RichText)
        keys.setWordWrap(True)
        v.addWidget(keys, 1)
        ok = QPushButton(tr("Start"))
        ok.setObjectName("Primary")
        ok.clicked.connect(self._save)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(ok)
        v.addLayout(bar)
        self.saved = False
        self._check()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Client.txt", str(Path(self.log_path.text()).parent),
                                              "Client.txt (Client.txt);;Text (*.txt)")
        if path:
            self.log_path.setText(path)

    def _check(self) -> bool:
        ok = Path(self.log_path.text()).is_file()
        self.log_state.setText(tr("Found.") if ok else
                               tr("Not found: map timer, trade panel and guide will not work until it is set."))
        return ok

    def _save(self) -> None:
        self.s.client_log_path = self.log_path.text().strip()
        self.s.scan_mode = self.mode.currentData()
        self.s.show_first_hints = self.hints.isChecked()
        self.s.save()
        self.saved = True
        self.close()
