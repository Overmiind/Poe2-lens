"""Trade Companion panel, a copy of trade-notifications-panel / trade-notification from PoE Overlay.

Colours and sizes from trade-notification.component.scss: card header #2C2C2C, body #3C3C3C, buttons #4C4C4C (radius 8,
border 2px gray), text #F0F0F0, player #FFD700 (joined #32CD32, left #7C7C7C), incoming → #B22222, outgoing ← #32CD32,
time #B8860B, icons 22px, width 350px.
"""
from __future__ import annotations

import ctypes
import sys
import threading
from typing import Callable

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from modules.trade_companion import TradeButton, TradeCompanion, TradeNotification
from ui.evaluate import style as S
from ui.evaluate.widgets import currency_pixmap, draw_icon_fallback
from ui.i18n import tr

BROKEN_WHITE, LIGHT_GREY, GREY, DARK_GREY = "#F0F0F0", "#4C4C4C", "#3C3C3C", "#2C2C2C"
GOLDENROD, FIRE_BRICK, LIME, GOLD = "#B8860B", "#B22222", "#32CD32", "#FFD700"
ICON = 22
WIDTH = 350


def _alpha(hex_color: str, a: float) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{int(a * 255)})"


class TIcon(QWidget):
    """mat-icon 22px; .clickable:hover has a 1px #F0F0F0 border."""

    clicked = Signal()

    def __init__(self, icon: str, color: str = BROKEN_WHITE, tip: str = "", clickable: bool = True,
                 rotate: bool = False, parent=None):
        super().__init__(parent)
        self.icon, self.color, self.clickable, self.rotate = icon, color, clickable, rotate
        self._hover = False
        self.setFixedSize(S.z(ICON + 2), S.z(ICON + 2))
        if tip:
            self.setToolTip(tip)
        if clickable:
            self.setCursor(Qt.PointingHandCursor)

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, e):
        if self.clickable and e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.clickable and self._hover:
            p.setPen(QPen(QColor(BROKEN_WHITE), 1))
            p.drawRect(r)
        if self.rotate:
            p.translate(self.width() / 2, self.height() / 2)
            p.rotate(180)
            p.translate(-self.width() / 2, -self.height() / 2)
        p.setPen(QColor(self.color))
        if S.has_material():
            p.setFont(S.material(ICON))
            p.drawText(r, Qt.AlignCenter, S.MI[self.icon])
        else:
            draw_icon_fallback(p, self.icon, r, QColor(self.color))
        p.end()


class ElideLabel(QLabel):
    """white-space: nowrap; overflow: hidden; text-overflow: ellipsis; + a hover border for clickable ones."""

    clicked = Signal()

    def __init__(self, text: str, color: str, clickable: bool = False, small: bool = False, parent=None):
        super().__init__(parent)
        self.full = text
        self.clickable = clickable
        f = S.roboto(14 * (0.9 if small else 1.0))
        self.setFont(f)
        self.setToolTip(text)
        self.base_css = f"color: {color}; border: 1px solid transparent; padding-top: 1px;"
        self.setStyleSheet(self.base_css)
        self.setMinimumWidth(10)
        if clickable:
            self.setCursor(Qt.PointingHandCursor)
        self.setText(text)

    def resizeEvent(self, e):
        super().setText(QFontMetrics(self.font()).elidedText(self.full, Qt.ElideRight, max(10, self.width() - 4)))

    def setText(self, t):
        self.full = t
        super().setText(QFontMetrics(self.font()).elidedText(t, Qt.ElideRight, max(10, self.width() - 4)))

    def enterEvent(self, e):
        if self.clickable:
            self.setStyleSheet(self.base_css.replace("transparent", BROKEN_WHITE))

    def leaveEvent(self, e):
        self.setStyleSheet(self.base_css)

    def mouseReleaseEvent(self, e):
        if self.clickable and e.button() == Qt.LeftButton:
            self.clicked.emit()


class PriceTag(QWidget):
    """«5 [img]» — .price + currency image."""

    def __init__(self, amount: str, currency_id: str | None, currency_text: str, parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(1)
        lbl = QLabel(amount)
        lbl.setFont(S.roboto(14))
        lbl.setStyleSheet(f"color: {BROKEN_WHITE};")
        h.addWidget(lbl)
        if currency_id:
            img = QLabel()
            img.setPixmap(currency_pixmap(currency_id, S.z(ICON)))
            h.addWidget(img)
        else:
            q = QLabel(f" {currency_text or '???'}")
            q.setFont(S.roboto(12))
            q.setStyleSheet(f"color: {BROKEN_WHITE};")
            h.addWidget(q)
        self.setToolTip(f"{amount} {currency_text}")


class TradeButtonWidget(QLabel):
    clicked = Signal()

    CSS = (f"background-color: {LIGHT_GREY}; border-radius: 8px; border: 2px solid gray; padding: 4px;"
           f" color: {BROKEN_WHITE};")

    def __init__(self, label: str, parent=None):
        super().__init__(label, parent)
        self.setFont(S.roboto(14))
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(self.CSS)
        self.setCursor(Qt.PointingHandCursor)

    def enterEvent(self, e):
        self.setStyleSheet(self.CSS.replace("2px solid gray", f"2px solid {BROKEN_WHITE}"))

    def leaveEvent(self, e):
        self.setStyleSheet(self.CSS)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()


def _bg(widget: QWidget, color: str, opacity: float, name: str) -> None:
    widget.setObjectName(name)
    widget.setAttribute(Qt.WA_StyledBackground, True)
    widget.setStyleSheet(f"#{name} {{ background-color: {_alpha(color, opacity)}; }}")


class NotificationCard(QWidget):
    def __init__(self, n: TradeNotification, panel: "TradePanel", active: bool):
        super().__init__()
        self.n = n
        self.panel = panel
        tc = panel.companion
        op = panel.opacity
        self.setFixedWidth(S.z(WIDTH))
        self.setObjectName("card")
        self.setAttribute(Qt.WA_StyledBackground, True)
        border = _alpha(GOLD, op) if active else _alpha("#000000", op)
        self.setStyleSheet(f"#card {{ border: 1px solid {border}; }}")
        v = QVBoxLayout(self)
        v.setContentsMargins(1, 1, 1, 1)
        v.setSpacing(0)

        # ---- header ------------------------------------------------------------
        header = QWidget()
        _bg(header, DARK_GREY, op, "hdr")
        h = QHBoxLayout(header)
        h.setContentsMargins(4, 4, 4, 4)
        h.setSpacing(0)
        coll = TIcon("keyboard_arrow_right" if n.collapsed else "keyboard_arrow_down",
                     tip=tr("Expand") if n.collapsed else tr("Collapse"))
        coll.clicked.connect(self._toggle_collapse)
        h.addWidget(coll)
        color = LIME if n.in_area else "#7C7C7C" if n.in_area is False else GOLD
        name = ElideLabel(n.player, color, clickable=True)
        name.setToolTip(tr("{player} — click to whisper", player=n.player))
        name.clicked.connect(lambda: panel.run(tc.whisper, n))
        h.addWidget(name, 1)
        h.addStretch(0)
        if n.incoming:
            h.addWidget(TIcon("forward", FIRE_BRICK, tr("Incoming trade"), clickable=False))
        else:
            h.addWidget(TIcon("forward", LIME, tr("Outgoing trade"), clickable=False, rotate=True))
        h.addWidget(PriceTag(n.price_amount, panel.currency_id(n.price_currency), n.price_currency))
        self.elapsed = QLabel(n.elapsed())
        self.elapsed.setFont(S.roboto(14 * 0.9))
        self.elapsed.setStyleSheet(f"color: {GOLDENROD}; margin-right: 4px; margin-left: 2px;")
        h.addWidget(self.elapsed)
        if n.incoming:
            for icon, col, tip, fn in (("add_circle_outline", LIME, tr("Invite to party"), tc.invite),
                                       ("title", GOLD, tr("Request trade"), tc.trade),
                                       ("remove_circle_outline", FIRE_BRICK, tr("Kick from party"), tc.kick)):
                b = TIcon(icon, col, tip)
                b.clicked.connect(lambda f=fn: panel.run(f, n))
                h.addWidget(b)
        else:
            for icon, col, tip, fn in (("home", LIME, tr("Go to player's hideout"), tc.visit_hideout),
                                       ("title", GOLD, tr("Request trade"), tc.trade),
                                       ("directions_run", FIRE_BRICK, tr("Leave party"), tc.leave_party),
                                       ("person_outline", BROKEN_WHITE, tr("Who is"), tc.whois)):
                b = TIcon(icon, col, tip)
                b.clicked.connect(lambda f=fn: panel.run(f, n))
                h.addWidget(b)
        w = TIcon("textsms", "#CCCCCC", tr("Whisper player"))
        w.clicked.connect(lambda: panel.run(tc.whisper, n))
        h.addWidget(w)
        x = TIcon("close", BROKEN_WHITE, tr("Dismiss"))
        x.clicked.connect(lambda: tc.dismiss(n))
        h.addWidget(x)
        v.addWidget(header)

        # ---- body --------------------------------------------------------------------
        if not n.collapsed:
            body = QWidget()
            _bg(body, GREY, op, "body")
            bv = QVBoxLayout(body)
            bv.setContentsMargins(4, 4, 4, 4)
            bv.setSpacing(2)
            row = QHBoxLayout()
            row.setSpacing(0)
            if n.left is not None:
                item = ElideLabel(n.item, BROKEN_WHITE, clickable=n.incoming)
                item.setToolTip(f"{n.item} ({n.location})")
                if n.incoming:
                    item.clicked.connect(lambda: panel.highlight.emit(n))
                row.addWidget(item, 100)
            else:
                cur = QHBoxLayout()
                cur.setSpacing(0)
                cur.addWidget(PriceTag(n.item_amount, panel.currency_id(n.item), n.item))
                try:
                    ratio = float(n.price_amount.replace(",", "")) / float(n.item_amount.replace(",", ""))
                    rt = PriceTag(f"({ratio:.4g}", panel.currency_id(n.price_currency), n.price_currency)
                    cur.addWidget(rt)
                    close = QLabel(")")
                    close.setStyleSheet(f"color: {BROKEN_WHITE};")
                    cur.addWidget(close)
                except (ValueError, ZeroDivisionError):
                    pass
                cur.addStretch(1)
                row.addLayout(cur, 100)
            if n.offer:
                row.addWidget(ElideLabel(n.offer, BROKEN_WHITE))
            if n.incoming:
                q = TIcon("help_outline", BROKEN_WHITE, tr("Ask if still interested"))
                q.clicked.connect(lambda: panel.run(tc.ask_interested, n))
            else:
                q = TIcon("refresh", BROKEN_WHITE, tr("Repeat trade whisper"))
                q.clicked.connect(lambda: panel.run(tc.repeat_whisper, n))
            row.addWidget(q)
            bv.addLayout(row)
            buttons = QHBoxLayout()
            buttons.setSpacing(S.z(8))
            buttons.addStretch(1)
            for tb in (panel.incoming_buttons if n.incoming else panel.outgoing_buttons):
                armed = tb.kick and tb.label in n.kick_armed
                bw = TradeButtonWidget((tr("Kick") if n.incoming else tr("Leave")) if armed else tb.label)
                if armed:
                    bw.setToolTip(tr("Message sent. Click again to kick from party" if n.incoming else
                                     "Message sent. Click again to leave party"))
                bw.clicked.connect(lambda b=tb: panel.run(lambda nn: tc.button(nn, b), n))
                buttons.addWidget(bw)
            buttons.addStretch(1)
            bv.addLayout(buttons)
            v.addWidget(body)

    def _toggle_collapse(self):
        self.n.collapsed = not self.n.collapsed
        self.panel.rebuild()

    def tick(self):
        self.elapsed.setText(self.n.elapsed())


class TradePanel(QWidget):
    """The panel window: it does not take the focus away from the game, is excluded from capture and is dragged by
    the ✥ icon while the lock is open; the position is saved."""

    changed = Signal()                    # from the log thread -> GUI
    highlight = Signal(object)            # TradeNotification -> highlight in the stash
    open_settings = Signal()
    moved = Signal(int, int)

    def __init__(self, companion: TradeCompanion, currency_id: Callable[[str], str | None],
                 incoming_buttons: list[TradeButton], outgoing_buttons: list[TradeButton],
                 chat: Callable[[str, bool], bool], pos: tuple[int, int] = (420, 40), opacity: float = 1.0,
                 max_visible: int = 5):
        super().__init__(None)
        self.companion = companion
        self.currency_id = currency_id
        self.incoming_buttons, self.outgoing_buttons = incoming_buttons, outgoing_buttons
        self.chat = chat
        self.opacity = opacity
        self.max_visible = max_visible
        self.locked = True
        self._drag: QPoint | None = None
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
                            | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(0, 0, 0, 0)
        self.v.setSpacing(0)
        self.move(*pos)
        self.cards: list[NotificationCard] = []
        self.changed.connect(self.rebuild)
        companion.listeners.append(self.changed.emit)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(lambda: [c.tick() for c in self.cards])
        self.rebuild()

    def run(self, fn, n) -> None:
        """Actions send keys with pauses: do not block the GUI thread."""
        threading.Thread(target=fn, args=(n,), daemon=True).start()

    def _header(self) -> QWidget:
        hdr = QWidget()
        _bg(hdr, GREY, self.opacity, "panelhdr")
        hdr.setStyleSheet(hdr.styleSheet() + f" #panelhdr {{ border: 1px solid {_alpha('#000000', self.opacity)}; }}")
        h = QHBoxLayout(hdr)
        h.setContentsMargins(4, 4, 4, 4)
        h.setSpacing(S.z(10))
        lock = TIcon("lock" if self.locked else "lock_open", BROKEN_WHITE,
                     tr("Locked — click to unlock") if self.locked else tr("Unlocked — drag to move"))
        lock.clicked.connect(self._toggle_lock)
        h.addWidget(lock)
        self.handle = TIcon("open_with", BROKEN_WHITE, tr("Unlock to move") if self.locked else tr("Drag handle"),
                            clickable=False)
        self.handle.setCursor(Qt.SizeAllCursor if not self.locked else Qt.ArrowCursor)
        h.addWidget(self.handle)
        home = TIcon("home", BROKEN_WHITE, tr("Hideout"))
        home.clicked.connect(lambda: threading.Thread(target=self.chat, args=("/hideout", True), daemon=True).start())
        h.addWidget(home)
        st = TIcon("settings", BROKEN_WHITE, tr("Settings"))
        st.clicked.connect(self.open_settings.emit)
        h.addWidget(st)
        h.addStretch(1)
        off = TIcon("power_settings_new", BROKEN_WHITE, tr("Hide panel"))
        off.clicked.connect(self.hide)
        h.addWidget(off)
        hdr.setFixedWidth(S.z(WIDTH))
        return hdr

    def _toggle_lock(self):
        self.locked = not self.locked
        self.rebuild()

    def rebuild(self) -> None:
        while self.v.count():
            it = self.v.takeAt(0)
            if it.widget():
                w = it.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()
        items = list(self.companion.items)[-self.max_visible:]
        self.v.addWidget(self._header())
        self.cards = [NotificationCard(n, self, i == 0) for i, n in enumerate(items)]
        for c in self.cards:
            self.v.addWidget(c)
        if self.cards and not self._timer.isActive():
            self._timer.start()
        elif not self.cards:
            self._timer.stop()
        self.adjustSize()

    # --- dragging by the handle ----------------------------------------------------
    def mousePressEvent(self, e):
        if not self.locked and e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            self.moved.emit(self.x(), self.y())

    def showEvent(self, e):
        super().showEvent(e)
        if sys.platform == "win32":
            hwnd = int(self.winId())
            u = ctypes.windll.user32
            u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x00000080)
            u.SetWindowDisplayAffinity(hwnd, 0x11)
