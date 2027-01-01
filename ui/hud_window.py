"""A compact draggable HUD (Dark Fantasy / PoE2).

    ┌─────────────────────────────────────────┐
    │ 04:37   Crypt      +42.4k  +18.2M (5.8%)│
    │ ───────────── gold separator ───────────│
    │ Profit: 5.21 Div          1.9 Div/h     │
    │ ────────────────────────────────────────│
    │ [ic] Divine Orb  = 300 | +1  [ic] ...   │
    └─────────────────────────────────────────┘

The window is NOT click-through (it can be dragged with the left button); a right click opens a menu: reset the session,
loot source, debug frames, hide, exit. The cross hides the HUD too.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal, Slot
from PySide6.QtGui import QAction, QActionGroup, QMouseEvent
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget

from modules.loot_hud import HudState
from pricing.market_service import fmt_num
from ui.overlay_window import ICONS
from ui.i18n import tr
from ui.styles import HUD_QSS

MAX_ROWS = 14


def fmt_time(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def fmt_big(v: float) -> str:
    sign = "+" if v >= 0 else "-"
    v = abs(v)
    if v >= 1e9:
        return f"{sign}{v / 1e9:.2f}B"
    if v >= 1e6:
        return f"{sign}{v / 1e6:.1f}M"
    if v >= 1e3:
        return f"{sign}{v / 1e3:.1f}k"
    return f"{sign}{v:.0f}"


class _LootCell(QWidget):
    def __init__(self):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        self.name = QLabel(objectName="LootName")
        self.value = QLabel(objectName="LootValue")
        self.count = QLabel(objectName="LootCount")
        lay.addWidget(self.icon)
        lay.addWidget(self.name, 1)
        lay.addWidget(self.value)
        lay.addWidget(self.count)

    def set(self, name: str, value: str, count: int, icon: str, at_least: bool = False) -> None:
        self.name.setText(name if len(name) <= 22 else name[:21] + "…")
        self.name.setToolTip(name)
        self.value.setText(f"= {value}")
        self.count.setText(f"| {'≥' if at_least else '+'}{count}")
        pm = ICONS.get(icon, 16)
        if pm:
            self.icon.setPixmap(pm)
        self.setVisible(True)


class HudWindow(QWidget):
    reset_requested = Signal()
    source_changed = Signal(str)
    debug_toggled = Signal(bool)
    quit_requested = Signal()
    close_requested = Signal()
    moved = Signal(int, int)

    def __init__(self, pos: tuple[int, int] = (40, 260), opacity: float = 0.9, source: str = "labels",
                 debug: bool = False):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowOpacity(opacity)
        self.setStyleSheet(HUD_QSS)
        self._drag: QPoint | None = None
        self._source = source
        self._debug = debug

        root = QFrame(self, objectName="HudRoot")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(5)

        head = QHBoxLayout()
        self.timer = QLabel("00:00", objectName="Timer")
        self.map = QLabel("", objectName="Status")
        self.gold = QLabel("+0", objectName="Gold")
        self.xp = QLabel("+0 (0.0%)", objectName="Xp")
        head.addWidget(self.timer)
        head.addWidget(self.map, 1)
        head.addWidget(self.gold)
        head.addSpacing(8)
        head.addWidget(self.xp)
        self.close_btn = QPushButton("×", objectName="HudClose")
        self.close_btn.setFixedSize(22, 22)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setToolTip(tr("Hide the loot HUD (F7 → Overlay → Loot HUD brings it back)"))
        self.close_btn.clicked.connect(self.close_requested.emit)
        head.addSpacing(6)
        head.addWidget(self.close_btn)
        v.addLayout(head)
        v.addWidget(self._sep())

        prof = QHBoxLayout()
        self.profit = QLabel(tr("Profit: {v}", v="0.00 Div"), objectName="Profit")
        self.rate = QLabel("", objectName="ProfitRate")
        prof.addWidget(self.profit, 1)
        prof.addWidget(self.rate)
        v.addLayout(prof)
        v.addWidget(self._sep())

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(2)
        self.cells: list[_LootCell] = []
        for i in range(MAX_ROWS):
            c = _LootCell()
            c.setVisible(False)
            self.cells.append(c)
            self.grid.addWidget(c, i // 2, i % 2)
        v.addLayout(self.grid)
        self.status = QLabel("", objectName="Status")
        v.addWidget(self.status)

        self.setMinimumWidth(440)
        self.move(*pos)

    @staticmethod
    def _sep() -> QFrame:
        f = QFrame(objectName="GoldSeparator")
        f.setFrameShape(QFrame.NoFrame)
        return f

    # data ------------------------------------------------------------------------
    @Slot(object)
    def apply_state(self, s: HudState) -> None:
        self.timer.setText(fmt_time(s.timer_s))
        self.timer.setStyleSheet("" if s.running else "color: #9C927E;")
        self.map.setText(s.map_name)
        self.gold.setText(fmt_big(s.gold_gain))
        xp_abs = fmt_big(s.xp_abs) + " " if s.xp_abs is not None else ""
        self.xp.setText(f"{xp_abs}({s.xp_pct:+.1f}%)")
        self.profit.setText(tr("Profit: {v}", v=f"{s.profit_div:.2f} Div" if s.div_in_ex else f"{fmt_num(s.profit_ex)} Ex"))
        self.rate.setText(tr("{v} Div/h", v=f"{s.per_hour_div:.1f}") if s.per_hour_div else "")
        for i, cell in enumerate(self.cells):
            if i < len(s.loot):
                e = s.loot[i]
                val, icon = s.price(e.total_ex) if s.price else (f"{fmt_num(e.total_ex)} Ex", "exalted")
                cell.set(e.name if e.level is None else f"{e.name} (L{e.level})", val, e.count, icon, e.at_least)
            else:
                cell.setVisible(False)
        self.status.setText(tr(s.status))
        self.status.setVisible(bool(s.status))
        self.adjustSize()

    # dragging + menu -----------------------------------------------------------------
    def mousePressEvent(self, e: QMouseEvent) -> None:
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        if self._drag is not None:
            self._drag = None
            self.moved.emit(self.x(), self.y())

    def contextMenuEvent(self, e) -> None:
        m = QMenu(self)
        m.addAction(tr("Reset session"), self.reset_requested.emit)
        src = m.addMenu(tr("Loot source"))
        grp = QActionGroup(src)
        for key, title in (("labels", "Ground labels (screen)"), ("inventory_diff", "Inventory snapshot diff")):
            a = QAction(tr(title), src, checkable=True, checked=self._source == key)
            a.triggered.connect(lambda _=False, k=key: self._set_source(k))
            grp.addAction(a)
            src.addAction(a)
        dbg = QAction(tr("Debug bounds"), m, checkable=True, checked=self._debug)
        dbg.toggled.connect(self._set_debug)
        m.addAction(dbg)
        m.addSeparator()
        m.addAction(tr("Hide HUD"), self.close_requested.emit)
        m.addAction(tr("Quit overlay"), self.quit_requested.emit)
        m.exec(e.globalPos())

    def _set_source(self, k: str) -> None:
        self._source = k
        self.source_changed.emit(k)

    def _set_debug(self, on: bool) -> None:
        self._debug = on
        self.debug_toggled.emit(on)
