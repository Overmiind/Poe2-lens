"""The card of an item from a listing: shown next to the evaluation window while the cursor is on a table row."""
from __future__ import annotations

import ctypes
import html
import sys

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

import config
from pricing.item_text import ParsedItem
from pricing.trade_item import ModLine, TradeItem
from ui.evaluate import style as S
from ui.evaluate.widgets import ItemHeader, Separator
from ui.i18n import tr

VALUE_COLORS = {"augmented": S.PURPLE, "fire": "#e25822", "cold": "#6fa8ff", "lightning": "#ffd700", "chaos": "#d02090"}
WIDTH = 430
SIDE = 34                                        # tier column on the left and the same margin on the right
GAP = 8


class ItemCard(QWidget):
    """Takes no input or focus: clicks and the wheel go through it."""

    def __init__(self, item: TradeItem, count: int = 1, parent: QWidget | None = None,
                 missing: tuple[tuple[str, float | None], ...] = ()):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
                            | Qt.WindowTransparentForInput | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(S.z(WIDTH))
        self.kind = ParsedItem(rarity=item.rarity).rarity_key
        self.v = v = QVBoxLayout(self)
        v.setContentsMargins(1, 1, 1, S.z(6))
        v.setSpacing(0)
        header = ItemHeader(ParsedItem(rarity=item.rarity, name=item.name, base_type=item.base), False)
        v.addWidget(header)
        grey, white = S.LIGHT_DARK_GREY, S.LIGHT_GREY
        for name, values in item.properties:
            if values:
                shown = ", ".join(self._span(t, VALUE_COLORS.get(k, white)) for t, k in values)
                self._line((html.escape(name) + ": " if name else "") + shown, grey)
            elif name:
                self._line(html.escape(name), grey)
        if item.sockets:
            self._line(tr("Sockets: ") + self._span(str(item.sockets), white), grey)
        if item.dps:
            self._separator()
            self._line("&nbsp;&nbsp; ".join(f"{tr(t)}: {self._span(f'{x:g}', white)}" for t, x in item.dps), grey)
        if item.item_level or item.requirements:
            self._separator()
        if item.item_level:
            self._line(tr("Item Level: ") + self._span(str(item.item_level), white), grey)
        if item.requirements:
            self._line(tr("Requires: ") + self._span(html.escape(item.requirements), white), grey)
        for group in item.groups:
            self._separator()
            for mod in group:
                self._mod(mod)
        if missing:                              # how the listing is worse than the wanted item
            self._separator()
            for text, got in missing:
                note = tr("Lower: {stat} (here {n})", stat=text, n=f"{got:g}") if got is not None else tr("Missing: {stat}", stat=text)
                self._line(html.escape(note.replace("\n", " ")), S.NEGATIVE, px=12)
        if item.states:
            self._separator()
            for state in item.states:
                self._line(tr(state), S.CORRUPTED if state in ("Corrupted", "Unidentified") else S.PURPLE)
        if count > 1:
            self._separator()
            self._line(tr("{n} such listings from this seller, the first one is shown", n=count), grey, px=12)
        self.adjustSize()

    @staticmethod
    def _span(text: str, color: str) -> str:
        return f"<span style='color:{color}'>{text}</span>"

    def _text(self, text: str, color: str, px: float, width: int) -> QLabel:
        l = QLabel(text)
        l.setTextFormat(Qt.RichText)
        l.setFont(S.fontin(px))
        l.setStyleSheet(f"color: {color}; background: transparent;")
        l.setAlignment(Qt.AlignCenter)
        l.setWordWrap(True)
        l.setFixedWidth(width)
        l.setFixedHeight(l.heightForWidth(width))
        return l

    def _line(self, text: str, color: str, px: float = S.BODY_FONT_PX) -> None:
        self.v.addWidget(self._text(text, color, px, S.z(WIDTH - 16)), 0, Qt.AlignHCenter)

    def _separator(self) -> None:
        self.v.addWidget(Separator(self.kind))

    def _mod(self, mod: ModLine) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        tier = QLabel(mod.tier)
        tier.setFont(S.fontin(11))
        tier.setAlignment(Qt.AlignCenter)
        tier.setStyleSheet(f"color: {S.LIGHT_DARK_GREY}; background: transparent;")
        tier.setFixedWidth(S.z(SIDE))
        text = html.escape(mod.text)
        if mod.ranges:
            text += f" <span style='color:{S.LIGHT_DARK_GREY}; font-size:{S.z(11)}px'>({mod.ranges})</span>"
        label = self._text(text, S.MOD_COLORS.get(mod.kind, S.PURPLE), S.BODY_FONT_PX, S.z(WIDTH - 2 * SIDE))
        if mod.wanted:                           # this stat was searched for: the same highlight as in the window
            c = S.QUERY_ACTIVE_BG
            label.setStyleSheet(label.styleSheet() + f"background: rgba({c.red()},{c.green()},{c.blue()},{c.alpha()});")
        row.addStretch(1)
        row.addWidget(tier)
        row.addWidget(label)
        row.addSpacing(S.z(SIDE))
        row.addStretch(1)
        self.v.addLayout(row)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(8, 8, 8))
        p.setPen(QPen(QColor(S.RARITY_COLORS.get(self.kind, S.LIGHT_DARK_GREY)).darker(200), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()

    def show_beside(self, window: QRect, y: int) -> None:
        """Beside the evaluation window, where there is more room; y is the height of the row under the cursor."""
        screen = QGuiApplication.screenAt(window.center()) or QGuiApplication.primaryScreen()
        self.move(beside(window, self.width(), self.height(), y, screen.availableGeometry()))
        if sys.platform == "win32" and QGuiApplication.platformName() == "windows":
            # before showing, so that the card does not get into our own screen capture
            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0 if config.settings.dialog_in_screenshots else 0x11)
        self.show()
        self.raise_()


def beside(window: QRect, w: int, h: int, y: int, screen: QRect) -> QPoint:
    right, left = window.right() + 1 + GAP, window.left() - GAP - w
    fits_right = right + w <= screen.right() + 1
    x = right if fits_right or screen.right() - window.right() >= window.left() - screen.left() else left
    x = max(screen.left(), min(x, screen.right() + 1 - w))
    return QPoint(x, max(screen.top(), min(y - S.z(30), screen.bottom() + 1 - h)))
