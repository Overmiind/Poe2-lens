"""Shared guide widgets: button flow, cards, clickable rows, pop-ups, pictures."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (QFrame, QLabel, QLayout, QPushButton, QSizePolicy, QToolButton, QVBoxLayout,
                               QWidget)

from ui.companion import theme


class FlowLayout(QLayout):
    """Items in a row with wrapping (like flex-wrap)."""

    def __init__(self, parent=None, spacing: int = 4):
        super().__init__(parent)
        self._items = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._layout(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _layout(self, rect: QRect, test: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        for it in self._items:
            if it.widget() is not None and not it.widget().isVisibleTo(it.widget().parentWidget()):
                continue
            hint = it.sizeHint()
            nx = x + hint.width() + self._sp
            if nx - self._sp > rect.right() + 1 and line > 0:
                x, y, line = rect.x(), y + line + self._sp, 0
                nx = x + hint.width() + self._sp
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x, line = nx, max(line, hint.height())
        return y + line - rect.y()


def clear_layout(lay: QLayout) -> None:
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.hide()                 # deleteLater runs later: do not let the old widget flash
            w.setParent(None)
            w.deleteLater()
        elif it.layout() is not None:
            clear_layout(it.layout())


def label(text: str = "", name: str = "", wrap: bool = True, rich: bool = True) -> QLabel:
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    lb.setWordWrap(wrap)
    lb.setTextFormat(Qt.RichText if rich else Qt.PlainText)
    lb.setOpenExternalLinks(False)
    return lb


def card(spacing: int = 4, margins: int = 8) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    v = QVBoxLayout(f)
    v.setContentsMargins(margins, margins - 2, margins, margins - 2)
    v.setSpacing(spacing)
    return f, v


def sep() -> QFrame:
    f = QFrame()
    f.setObjectName("Sep")
    return f


def chip(text: str, checkable: bool = True, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("Chip")
    b.setCheckable(checkable)
    b.setCursor(Qt.PointingHandCursor)
    if tip:
        b.setToolTip(tip)
    return b


class ClickLabel(QLabel):
    """A QLabel with a clicked signal (a campaign step row, a quest and so on)."""

    clicked = Signal()
    double_clicked = Signal()

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setWordWrap(True)
        self.setTextFormat(Qt.RichText)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def mouseDoubleClickEvent(self, e):
        self.double_clicked.emit()


class Collapsible(QWidget):
    """A ▸/▾ header button and collapsible contents; the state goes to toggled."""

    toggled = Signal(bool)

    def __init__(self, title: str, opened: bool = False, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)
        self.head = QToolButton()
        self.head.setStyleSheet(f"QToolButton {{ border: none; color: {theme.GOLD_DIM}; font-size: 12px; }}")
        self.head.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.head.setCursor(Qt.PointingHandCursor)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(6, 0, 0, 0)
        self.body_layout.setSpacing(3)
        v.addWidget(self.head)
        v.addWidget(self.body)
        self._title = title
        self.head.clicked.connect(lambda: self.set_open(not self.body.isVisible(), True))
        self.set_open(opened)

    def set_title(self, title: str) -> None:
        self._title = title
        self.set_open(self.body.isVisibleTo(self))

    def set_open(self, on: bool, user: bool = False) -> None:
        self.body.setVisible(on)
        self.head.setText(("▾ " if on else "▸ ") + self._title)
        if user:
            self.toggled.emit(on)


class Toast(QWidget):
    """A short message over the game: takes no focus and lets the mouse through."""

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.lb = QLabel()
        self.lb.setWordWrap(True)
        self.lb.setMaximumWidth(560)
        self.lb.setStyleSheet(f"background: rgba(18,14,10,235); color: {theme.TEXT}; border: 1px solid {theme.GOLD_DARK};"
                              f"border-radius: 6px; padding: 8px 14px; font-family: {theme.BODY_FONT}; font-size: 13px;")
        v.addWidget(self.lb)
        self._t = QTimer(self, singleShot=True, timeout=self.hide)
        self.anchor: QRect | None = None          # the game window; otherwise the primary screen

    def show_message(self, text: str, ms: int = 2200) -> None:
        self.lb.setText(text)
        self.adjustSize()
        area = self.anchor or QGuiApplication.primaryScreen().availableGeometry()
        self.move(area.x() + (area.width() - self.width()) // 2, area.y() + int(area.height() * 0.12))
        self.show()
        self.raise_()
        self._t.start(ms)


class PictureThumb(QLabel):
    """A reward picture (poe2wiki, CC BY-NC 3.0): a thumbnail, a click enlarges it."""

    def __init__(self, path: Path, caption: str, width: int = 170, height: int = 96):
        super().__init__()
        self.path, self.caption = path, caption
        pm = QPixmap(str(path))
        if not pm.isNull():
            self.setPixmap(pm.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.setToolTip(f"{caption} — click to enlarge (image: poe2wiki.net, CC BY-NC 3.0)")
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def mouseReleaseEvent(self, e):
        Lightbox.open(self.path, self.caption)


class Lightbox(QWidget):
    _inst: "Lightbox | None" = None

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        v = QVBoxLayout(self)
        f = QFrame()
        f.setObjectName("Strip")
        f.setStyleSheet(theme.QSS)
        fv = QVBoxLayout(f)
        self.img = QLabel()
        self.cap = label(name="Muted")
        fv.addWidget(self.img)
        fv.addWidget(self.cap)
        v.addWidget(f)

    @classmethod
    def open(cls, path: Path, caption: str) -> None:
        if cls._inst is None:
            cls._inst = Lightbox()
        lb = cls._inst
        pm = QPixmap(str(path))
        lb.img.setPixmap(pm.scaledToWidth(min(640, pm.width() or 640), Qt.SmoothTransformation))
        lb.cap.setText(f"{caption} · image: poe2wiki.net, CC BY-NC 3.0 · click to close")
        lb.adjustSize()
        scr = QGuiApplication.screenAt(QGuiApplication.primaryScreen().geometry().center()) \
            or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        lb.move(g.center() - lb.rect().center())
        lb.show()
        lb.raise_()

    def mouseReleaseEvent(self, e):
        self.hide()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide()
