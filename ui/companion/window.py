"""Guide window: Campaign · Build · XP · Regex · Timer tabs and a collapsed strip.

The collapsed strip (◉) shows where you are, ★ power-ups in the zone, the next step and where to go next, plus the timer
if a run is on. A click on the strip expands the window. The window is dragged by its header/strip.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QPushButton, QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from ui.companion import theme
from ui.companion.widgets import label


class _DragMixin:
    def _drag_press(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._press = e.globalPosition().toPoint()
            self._origin = self.window().frameGeometry().topLeft()
            self._moved = False

    def _drag_move(self, e) -> None:
        if getattr(self, "_press", None) is not None and e.buttons() & Qt.LeftButton:
            d = e.globalPosition().toPoint() - self._press
            if d.manhattanLength() > 4:
                self._moved = True
            if self._moved:
                self.window().move(self._origin + d)

    def _drag_release(self) -> bool:
        """True: it was a click (without dragging)."""
        was_click = getattr(self, "_press", None) is not None and not self._moved
        if self._press is not None and self._moved:
            self.window().moved.emit(self.window().x(), self.window().y())
        self._press = None
        return was_click


class _Header(QWidget, _DragMixin):
    def __init__(self):
        super().__init__()
        self._press = None

    def mousePressEvent(self, e):
        self._drag_press(e)

    def mouseMoveEvent(self, e):
        self._drag_move(e)

    def mouseReleaseEvent(self, e):
        self._drag_release()


class _Strip(QFrame, _DragMixin):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self._press = None
        self.setObjectName("Strip")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to open · drag to move")

    def mousePressEvent(self, e):
        self._drag_press(e)

    def mouseMoveEvent(self, e):
        self._drag_move(e)

    def mouseReleaseEvent(self, e):
        if self._drag_release():
            self.clicked.emit()


class CompanionWindow(QWidget):
    moved = Signal(int, int)
    compact_changed = Signal(bool)

    def __init__(self, tabs: list[tuple[str, QWidget]], pos=(60, 80), opacity: float = 0.96):
        super().__init__(None)
        self.setWindowTitle("PoE2 Companion")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowOpacity(opacity)
        self.setStyleSheet(theme.QSS)
        self.compact = False
        self.strip_source = lambda: ("", "", "", "")      # (route head, step, warn, timer)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        # --- full window ---------------------------------------------------------------------
        full = QFrame()
        full.setObjectName("CompanionRoot")
        fv = QVBoxLayout(full)
        fv.setContentsMargins(6, 4, 6, 6)
        fv.setSpacing(2)
        head = _Header()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(4, 0, 0, 0)
        hl.addWidget(label("◆ PoE2 Companion", "Title", wrap=False))
        self.pill = label(name="Muted", wrap=False)
        hl.addWidget(self.pill, 1, Qt.AlignRight)
        b_min = QPushButton("◉")
        b_min.setObjectName("Flat")
        b_min.setToolTip("Collapse to the route strip")
        b_min.clicked.connect(lambda: self.set_compact(True))
        b_hide = QPushButton("✕")
        b_hide.setObjectName("Flat")
        b_hide.setToolTip("Hide (Ctrl+Shift+Space or the tray brings it back)")
        b_hide.clicked.connect(self.hide)
        hl.addWidget(b_min)
        hl.addWidget(b_hide)
        fv.addWidget(head)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        for title, w in tabs:
            self.tabs.addTab(w, title)
        fv.addWidget(self.tabs, 1)
        self.stack.addWidget(full)

        # --- collapsed strip -------------------------------------------------------------------
        self.strip = _Strip()
        sv = QVBoxLayout(self.strip)
        sv.setContentsMargins(10, 6, 10, 6)
        sv.setSpacing(2)
        self.s_head = label()
        self.s_step = label()
        self.s_warn = label()
        self.s_warn.setStyleSheet(f"color: {theme.AMBER};")
        self.s_timer = label()
        for w in (self.s_head, self.s_step, self.s_warn, self.s_timer):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
            sv.addWidget(w)
        self.strip.clicked.connect(lambda: self.set_compact(False))
        self.stack.addWidget(self.strip)

        self._full_size = (480, 680)
        self.resize(*self._full_size)
        self.move(*pos)
        self._strip_timer = QTimer(self, interval=500, timeout=self.refresh_strip)

    # --- collapsed / expanded -----------------------------------------------------------------
    def set_compact(self, on: bool) -> None:
        if on == self.compact:
            return
        if on:
            self._full_size = (self.width(), self.height())
        self.compact = on
        self.stack.setCurrentIndex(1 if on else 0)
        if on:
            self.refresh_strip()
            self.setFixedWidth(400)
            self.setMinimumHeight(0)
            self._strip_timer.start()
        else:
            self._strip_timer.stop()
            self.setMinimumWidth(0)
            self.setMaximumWidth(16777215)
            self.setMaximumHeight(16777215)
            self.resize(*self._full_size)
        self.compact_changed.emit(on)

    def refresh_strip(self) -> None:
        if not self.compact:
            return
        head, step, warn, timer = self.strip_source()
        self.s_head.setText(head or "<span style='color:#9C927E'>Campaign route — waiting for the game log</span>")
        self.s_step.setText(step)
        self.s_step.setVisible(bool(step))
        self.s_warn.setText(warn)
        self.s_warn.setVisible(bool(warn))
        self.s_timer.setText(timer)
        self.s_timer.setVisible(bool(timer))
        self.strip.adjustSize()
        self.setFixedHeight(self.strip.sizeHint().height())

    def toggle(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()

    def show_tab(self, title: str) -> None:
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == title:
                self.tabs.setCurrentIndex(i)
