"""Your own stash regexes: a window with the list at the cursor (Alt+R, a click copies) and an editor for F7 → Regex."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import (QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

from companion.regex_builder import LIMIT
from modules.saved_regex import SavedRegex, dump, hotkey_problem, key_of, load, regex_problem, used_hotkeys
from ui.evaluate import style as S
from ui.evaluate.dialog import ClickLabel, PoeDialog, _hcenter, _label
from ui.evaluate.widgets import Separator, _Clickable
from ui.i18n import tr


class _Row(_Clickable):
    """Name, hotkey, note and the regex itself in one row."""

    def __init__(self, item: SavedRegex, parent=None):
        super().__init__(parent, True)
        self.item = item
        width, pad = S.z(S.DETAIL_MIN_W), S.z(8)
        self.setFixedWidth(width)
        self.setToolTip(item.regex)
        v = QVBoxLayout(self)
        v.setContentsMargins(pad, S.z(5), pad, S.z(5))
        v.setSpacing(S.z(1))
        top = QHBoxLayout()
        name = _label(item.title, S.WHITE)
        name.setWordWrap(True)
        name.setAlignment(Qt.AlignLeft)
        top.addWidget(name, 1)
        if item.hotkey:
            top.addWidget(_label(item.hotkey, S.LIGHT_DARK_GREY, px=12))
        v.addLayout(top)
        if item.note:
            note = _label(tr(item.note), S.LIGHT_GREY, px=12)
            note.setWordWrap(True)
            note.setAlignment(Qt.AlignLeft)
            v.addWidget(note)
        regex = _label("", S.LIGHT_DARK_GREY)
        # lower-case letters of the game font are small caps, which makes a regex unreadable
        font = QFont("Consolas")
        font.setPixelSize(S.z(12))
        regex.setFont(font)
        regex.setText(QFontMetricsF(regex.font()).elidedText(item.regex, Qt.ElideRight, width - 2 * pad))
        regex.setTextFormat(Qt.PlainText)
        regex.setAlignment(Qt.AlignLeft)
        v.addWidget(regex)

    def enterEvent(self, _):
        self.update()

    def leaveEvent(self, _):
        self.update()

    def paintEvent(self, _):
        if self.underMouse():
            p = QPainter(self)
            p.fillRect(self.rect(), S.QUERY_ACTIVE_BG)
            p.end()


class RegexDialog(PoeDialog):
    picked = Signal(object)               # SavedRegex
    edit_requested = Signal()

    def build(self, items: list[SavedRegex]) -> None:
        _, fv = self._new_frame()
        fv.setContentsMargins(0, S.z(4), 0, S.z(4))
        fv.addWidget(_label(tr("Click to copy, then Ctrl+F and Ctrl+V in the stash"), px=12))
        for item in items:
            fv.addWidget(Separator("currency"))
            row = _Row(item)
            row.clicked.connect(lambda i=item: self._pick(i))
            fv.addWidget(row)
        fv.addWidget(Separator("currency"))
        edit = ClickLabel(tr("Add or change"))
        edit.clicked.connect(self._edit)
        fv.addLayout(_hcenter(edit))
        self.refit()

    def _pick(self, item: SavedRegex) -> None:
        self.close_dialog()
        self.picked.emit(item)

    def _edit(self) -> None:
        self.close_dialog()
        self.edit_requested.emit()

    def _beside_tooltip(self, cursor: QPoint) -> QPoint:
        """This is a menu, not item details: open it right under the cursor, so there is no need to reach for it."""
        return self._on_screen(cursor - QPoint(self.width() // 2, S.z(12)))


class RegexEditor(QWidget):
    """A list on the left, fields of the selected row on the right. It gets into the settings with the Save button of
    the F7 window."""

    def __init__(self, settings):
        super().__init__()
        self.s = settings
        self.items: list[SavedRegex] = []
        self._loading = False
        self.list = QListWidget()
        self.list.setFixedWidth(240)
        self.list.setStyleSheet("QListWidget::item { padding: 7px 6px; }")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)       # a long name gets an ellipsis
        self.list.currentRowChanged.connect(self._show)
        self.add_btn, self.delete_btn, self.up_btn, self.down_btn = (QPushButton(t) for t in (tr("Add"), tr("Delete"), "↑", "↓"))
        self.add_btn.clicked.connect(self._add)
        self.delete_btn.clicked.connect(self._delete)
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn.clicked.connect(lambda: self._move(1))
        self.name, self.hotkey, self.note = QLineEdit(), QLineEdit(), QLineEdit()
        self.hotkey.setPlaceholderText(tr("not required, for example ctrl+alt+3"))
        self.note.setPlaceholderText(tr("what to do with the highlighted items"))
        self.regex = QPlainTextEdit()
        self.regex.setMinimumHeight(90)
        self.status = QLabel()
        self.status.setObjectName("Hint")
        self.status.setWordWrap(True)
        for w in (self.name, self.hotkey, self.note, self.regex):
            w.textChanged.connect(self._changed)

        left = QVBoxLayout()
        left.addWidget(self.list, 1)
        for pair in ((self.add_btn, self.delete_btn), (self.up_btn, self.down_btn)):
            bar = QHBoxLayout()
            for b in pair:
                b.setStyleSheet("padding: 5px 4px;")
                bar.addWidget(b)
            left.addLayout(bar)
        form = QFormLayout()
        form.setVerticalSpacing(8)
        form.addRow(tr("Name"), self.name)
        form.addRow(tr("Hotkey"), self.hotkey)
        form.addRow(tr("Note"), self.note)
        right = QVBoxLayout()
        right.addLayout(form)
        right.addWidget(self.regex, 1)
        right.addWidget(self.status)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addLayout(left)
        root.addLayout(right, 1)

    # --- exchange with the settings window -------------------------------------------------
    def set_value(self, rows: list) -> None:
        # names of the ready-made regexes are translated; tr() returns custom ones unchanged
        self.items = [replace(i, name=tr(i.name), note=tr(i.note)) for i in load(rows)]
        self._refill(0)

    def value(self) -> list[list[str]]:
        return dump(self.items)

    # --- list ---------------------------------------------------------------------------------
    def _refill(self, row: int) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems([self._title(i) for i in self.items])
        self.list.setCurrentRow(min(row, len(self.items) - 1))
        self.list.blockSignals(False)
        self._show()

    @staticmethod
    def _title(item: SavedRegex) -> str:
        return item.name or item.regex or tr("New regex")

    def _current(self) -> SavedRegex | None:
        row = self.list.currentRow()
        return self.items[row] if 0 <= row < len(self.items) else None

    def _add(self) -> None:
        self.items.append(SavedRegex())
        self._refill(len(self.items) - 1)
        self.name.setFocus()

    def _delete(self) -> None:
        row = self.list.currentRow()
        if self._current() is not None:
            del self.items[row]
            self._refill(row)

    def _move(self, step: int) -> None:
        row, to = self.list.currentRow(), self.list.currentRow() + step
        if self._current() is not None and 0 <= to < len(self.items):
            self.items[row], self.items[to] = self.items[to], self.items[row]
            self._refill(to)

    # --- fields --------------------------------------------------------------------------------
    def _show(self, _row: int = 0) -> None:
        item = self._current()
        self._loading = True
        for w in (self.name, self.hotkey, self.note, self.regex, self.delete_btn, self.up_btn, self.down_btn):
            w.setEnabled(item is not None)
        shown = item or SavedRegex()
        self.name.setText(shown.name)
        self.hotkey.setText(shown.hotkey)
        self.note.setText(shown.note)
        self.note.setCursorPosition(0)            # a long note is shown from its beginning
        self.regex.setPlainText(shown.regex)
        self._loading = False
        self._check()

    def _changed(self) -> None:
        item = self._current()
        if self._loading or item is None:
            return
        item.name, item.note = self.name.text().strip(), self.note.text().strip()
        item.hotkey = self.hotkey.text().lower().replace(" ", "")
        item.regex = " ".join(self.regex.toPlainText().split("\n")).strip()       # the game's search has a single line
        self.list.currentItem().setText(self._title(item))
        self._check()

    def _check(self) -> None:
        item = self._current()
        if item is None:
            self.status.setText("")
            return
        others = {k for i in self.items if i is not item and (k := key_of(i.hotkey))}
        problem = regex_problem(item.regex) or hotkey_problem(item.hotkey, used_hotkeys(self.s) | others)
        self.status.setText(problem or tr("{n} of {limit} characters", n=len(item.regex), limit=LIMIT))
        self.status.setStyleSheet("color: #e63244;" if problem else "")
