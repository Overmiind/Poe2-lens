"""The performance monitor panel over the game: frames, CPU, GPU, memory, ping and the last drop.

It can be dragged; a click opens the report, a right click opens a menu. It is redrawn twice a second.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QWidget

from perf.monitor import Live
from ui.i18n import tr
from ui.perf_text import cause_text
from ui.styles import GOLD_DARK, GREEN, HUD_QSS, RED, TEXT, TEXT_DIM

W, H, PAD, GRAPH_H, ROW, NAME = 326, 206, 10, 42, 18, 68
H_WAITING = 42                     # the game is not running: a single row
AMBER = "#fbb315"

FRAMES_STATE = {
    "no": "FPS needs a permission: click here",
    "relogin": "FPS will appear after you sign out of Windows and back in",
    "download": "Downloading PresentMon…",
    "error": "FPS is not available: see the overlay log",
}


def _num(v: float | None, fmt: str = "{:.0f}") -> str:
    return fmt.format(v) if v is not None else "—"


def _heat(v: float | None, warm: float, hot: float) -> str:
    if v is None or v < warm:
        return TEXT
    return RED if v >= hot else AMBER


class PerfPanel(QWidget):
    report_requested = Signal()
    close_requested = Signal()
    moved = Signal(int, int)

    def __init__(self, pos: tuple[int, int], opacity: float = 0.9):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowOpacity(opacity)
        self.setFixedSize(W, H_WAITING)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tr("Click — report, drag — move"))
        self.live = Live()
        self._press: QPoint | None = None
        self._dragged = False
        self.move(*pos)

    @Slot(object)
    def apply(self, live: Live) -> None:
        if live.playing != self.live.playing:
            self.setFixedSize(W, H if live.playing else H_WAITING)
        self.live = live
        if self.isVisible():
            self.update()

    # --- drawing ---------------------------------------------------------------------------------
    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(GOLD_DARK), 1))
        p.setBrush(QColor(14, 11, 8, 224))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        self._head(p)
        if self.live.playing:
            self._graph(p, QRectF(PAD, 38, W - 2 * PAD, GRAPH_H))
            self._rows(p, 38 + GRAPH_H + 6)
        p.end()

    @staticmethod
    def _text(p: QPainter, r: QRectF, text: str, color: str = TEXT, size: int = 12, bold: bool = False,
              align=Qt.AlignLeft | Qt.AlignVCenter) -> float:
        f = QFont("Segoe UI")
        f.setPixelSize(size)
        f.setWeight(QFont.DemiBold if bold else QFont.Normal)
        p.setFont(f)
        p.setPen(QColor(color))
        p.drawText(r, align, text)
        return p.fontMetrics().horizontalAdvance(text)

    def _head(self, p: QPainter) -> None:
        live, r = self.live, QRectF(PAD, 6, W - 2 * PAD, 30)
        if not live.playing:
            self._text(p, r, tr("Waiting for the game…"), TEXT_DIM, 13)
            return
        w = self._text(p, r, _num(live.fps), TEXT, 24, True)
        self._text(p, r.adjusted(w + 5, 7, 0, 0), "FPS", TEXT_DIM)
        right = [tr("1% low {v}", v=_num(live.low))]
        if live.fps:
            right.insert(0, tr("{v} ms", v=f"{1000 / live.fps:.1f}"))
        self._text(p, r.adjusted(0, 7, 0, 0), " · ".join(right), TEXT_DIM, align=Qt.AlignRight | Qt.AlignVCenter)

    def _graph(self, p: QPainter, r: QRectF) -> None:
        ms = self.live.recent
        if len(ms) < 2:
            state = FRAMES_STATE.get(self.live.frames)
            if state:
                self._text(p, r, tr(state), AMBER, align=Qt.AlignCenter | Qt.TextWordWrap)
            return
        # one column per pixel: the longest frame in it. The top of the scale is four times longer than a usual frame
        usual = sorted(ms)[len(ms) // 2]
        top, n = max(4 * usual, 1.0), int(r.width())
        columns = [max(ms[i * len(ms) // n:max(i * len(ms) // n + 1, (i + 1) * len(ms) // n)]) for i in range(n)]
        y = [r.bottom() - r.height() * min(1.0, v / top) for v in columns]
        p.setPen(QPen(QColor(GREEN), 1.5))
        p.drawPolyline(QPolygonF([QPointF(r.left() + i, v) for i, v in enumerate(y)]))
        p.setPen(QPen(QColor(RED), 2))
        for i, v in enumerate(columns):
            if v >= max(2.5 * usual, usual + 20):
                p.drawLine(QPointF(r.left() + i, r.bottom()), QPointF(r.left() + i, y[i]))

    def _rows(self, p: QPainter, top: float) -> None:
        live, s = self.live, self.live.sample
        if s is None:
            return
        rows = [
            (tr("CPU"), [(tr("{v}%, game thread {t}%", v=_num(s.cpu), t=_num(s.thread)), TEXT),
                         (f"{_num(s.cpu_temp)}°", _heat(s.cpu_temp, 90, 95)),
                         (tr("{v} GHz", v=_num(s.mhz / 1000 if s.mhz else None, "{:.1f}")), TEXT_DIM)]),
            (tr("GPU"), [(f"{_num(s.gpu)}%", TEXT), (f"{_num(s.gpu_temp)}°", _heat(s.gpu_temp, 80, 87)),
                         (tr("{v} GHz", v=_num(s.gpu_mhz / 1000 if s.gpu_mhz else None, "{:.1f}")), TEXT_DIM),
                         (tr("{v} W", v=_num(s.gpu_w)), TEXT_DIM)]),
            (tr("Memory"), [(tr("{v} GB free", v=_num(s.ram_free, "{:.1f}")), RED if (s.ram_free or 9) < 1 else TEXT),
                            (tr("video {v}/{all} GB", v=_num(s.vram, "{:.1f}"), all=_num(s.vram_all, "{:.0f}")),
                             RED if s.vram and s.vram_all and s.vram > 0.97 * s.vram_all else TEXT)]),
            (tr("Ping"), [(tr("{v} ms", v=_num(live.ping)), _heat(live.ping, 120, 200)),
                          (tr("router {v} ms", v=_num(live.router)), TEXT_DIM)]),
        ]
        y = top
        for name, parts in rows:
            self._text(p, QRectF(PAD, y, NAME, ROW), name, TEXT_DIM)
            x = float(PAD + NAME)
            for text, color in parts:
                x += self._text(p, QRectF(x, y, W - x, ROW), text, color) + 10
            y += ROW
        d = live.last
        if d is None:
            text, color = tr("No drops so far") if live.frames == "ok" else "", TEXT_DIM
        else:
            text, color = tr("Drops: {n}. Last: {why}", n=live.dips, why=cause_text(d.causes[0])), TEXT
        r = QRectF(PAD, y + 3, W - 2 * PAD, H - y - 8)
        self._text(p, r, text, color, 11, align=Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap)

    # --- mouse -----------------------------------------------------------------------------------
    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._press, self._dragged = e.globalPosition().toPoint() - self.pos(), False

    def mouseMoveEvent(self, e) -> None:
        if self._press is not None and e.buttons() & Qt.LeftButton:
            to = e.globalPosition().toPoint() - self._press
            if self._dragged or (to - self.pos()).manhattanLength() > 5:
                self._dragged = True
                self.move(to)

    def mouseReleaseEvent(self, e) -> None:
        if self._press is not None and e.button() == Qt.LeftButton:
            self._press = None
            if self._dragged:
                self.moved.emit(self.x(), self.y())
            else:
                self.report_requested.emit()

    def contextMenuEvent(self, e) -> None:
        m = QMenu(self)
        m.setStyleSheet(HUD_QSS)
        m.addAction(tr("Performance report"), self.report_requested.emit)
        m.addAction(tr("Turn the monitor off"), self.close_requested.emit)
        m.exec(e.globalPos())
