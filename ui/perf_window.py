"""The performance monitor report: why the game dropped frames, session charts and a list of drops.

The charts are stacked with a shared time axis: an FPS drop is visible opposite load, temperatures and ping.
"""
from __future__ import annotations

import html
import logging
import os
import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from perf import frames
from perf.diagnose import Summary, summarize
from perf.session import Session, load, saved
from ui.i18n import tr
from ui.perf_text import KINDS, advice, cause_text, clock, note_text, report, span, what, why
from ui.settings_window import QSS

log = logging.getLogger(__name__)

SURFACE, GRID, INK, DIM = "#2a2a2a", "#3a3a3a", "#e8e8e8", "#9c9c9c"
# a colour belongs to a device and is the same in all charts; the router and the SSD are background, grey
CPU, GPU, MAIN, BACK = "#338ced", "#e76624", "#00a888", "#8a8a8a"
BAD = "#dc3c3d"

# chart: title, minimum top of the scale, lines (Sample field, label, colour)
CHARTS = [
    ("FPS", 60, [("fps", "", MAIN)]),
    ("Load, %", 100, [("thread", "CPU: main thread of the game", CPU), ("gpu", "Video card", GPU)]),
    ("Temperature, °C", 100, [("cpu_temp", "CPU", CPU), ("gpu_temp", "Video card", GPU), ("ssd_temp", "SSD", BACK)]),
    ("Ping, ms", 100, [("ping", "Game server", MAIN), ("router", "Router", BACK)]),
]
# not in the charts, but shown in the tooltip
EXTRA = [("worst", "Longest frame", "{:.0f} ms"), ("cpu", "Whole CPU", "{:.0f}%"), ("mhz", "CPU frequency", "{:.0f} MHz"),
         ("gpu_mhz", "Video card frequency", "{:.0f} MHz"), ("gpu_w", "Video card power", "{:.0f} W"),
         ("vram", "Video memory", "{:.1f} GB"), ("ram_free", "Free memory", "{:.1f} GB"), ("disk_ms", "Disk answer", "{:.1f} ms")]


def _nice(v: float) -> float:
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000):
        if v <= 4 * step:
            return float(-(-v // step) * step)
    return float(v)


class Timeline(QWidget):
    LEFT, RIGHT, TITLE, AXIS, GAP = 44, 14, 20, 20, 8

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumHeight(360)
        self.t = np.zeros(0)
        self.data: dict[str, np.ndarray] = {}
        self.bands: list[tuple[float, float, str]] = []
        self.a = self.b = 0.0                       # the time span on display
        self._hover: float | None = None
        self._drag: tuple[float, float, float] | None = None

    def set_session(self, session: Session, summary: Summary) -> None:
        names = {f for _, _, lines in CHARTS for f, _, _ in lines} | {f for f, _, _ in EXTRA}
        self.t = np.array([s.t for s in session.samples])
        self.data = {n: np.array([np.nan if (v := getattr(s, n)) is None else v for s in session.samples], float) for n in names}
        self.data["worst"][self.data["worst"] == 0] = np.nan
        self.bands = [(d.start, d.end, BACK if d.kind == "loading" else BAD) for d in summary.dips]
        self.show_all()

    def show_all(self) -> None:
        self.a, self.b = (self.t[0], self.t[-1]) if len(self.t) > 1 else (0.0, 1.0)
        self.update()

    def show_span(self, start: float, end: float) -> None:
        self.a, self.b = start, end
        self._clamp()

    def _clamp(self) -> None:
        if len(self.t) < 2:
            return
        lo, hi = self.t[0], self.t[-1]
        width = min(max(self.b - self.a, 10.0), hi - lo)
        self.a = min(max(self.a, lo), hi - width)
        self.b = self.a + width
        self.update()

    # --- drawing ---------------------------------------------------------------------------------
    def _x(self, t):
        return self.LEFT + (t - self.a) / (self.b - self.a) * (self.width() - self.LEFT - self.RIGHT)

    def _time(self, x: float) -> float:
        return self.a + (x - self.LEFT) / (self.width() - self.LEFT - self.RIGHT) * (self.b - self.a)

    def _areas(self):
        h = (self.height() - self.AXIS) / len(CHARTS)
        for i, chart in enumerate(CHARTS):
            yield chart, QRectF(self.LEFT, i * h + self.TITLE, self.width() - self.LEFT - self.RIGHT, h - self.TITLE - self.GAP)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(SURFACE))
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        p.setFont(font)
        fm = QFontMetricsF(font)
        if len(self.t) < 2:
            p.setPen(QColor(DIM))
            p.drawText(self.rect(), Qt.AlignCenter, tr("No records yet: turn the monitor on and play."))
            return
        i0, i1 = max(0, np.searchsorted(self.t, self.a) - 1), np.searchsorted(self.t, self.b) + 1
        for (title, least, lines), r in self._areas():
            self._title(p, fm, r, title, lines)
            top = max([least] + [float(np.nanmax(v)) for f, _, _ in lines
                                 if (v := self.data[f][i0:i1]).size and not np.isnan(v).all()])
            if title != "FPS":
                top = min(top, 5 * least)               # one lost answer must not flatten the whole chart
            top = _nice(top)
            for v in (0.0, top / 2, top):
                y = r.bottom() - r.height() * v / top
                p.setPen(QPen(QColor(GRID), 1))
                p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
                p.setPen(QColor(DIM))
                p.drawText(QRectF(0, y - 8, self.LEFT - 6, 16), Qt.AlignRight | Qt.AlignVCenter, f"{v:g}")
            p.save()
            p.setClipRect(r)
            for start, end, color in self.bands:
                if end >= self.a and start <= self.b:
                    c = QColor(color)
                    c.setAlpha(70)
                    x = self._x(start)
                    p.fillRect(QRectF(x, r.top(), max(2.0, self._x(end) - x), r.height()), c)
            for field, _, color in reversed(lines):       # the main line is on top
                p.setPen(QPen(QColor(color), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(self._path(self.data[field][i0:i1], self.t[i0:i1], r, top))
            p.restore()
        self._time_axis(p, fm)
        if self._hover is not None:
            self._tooltip(p, fm)
        p.end()

    def _title(self, p, fm, r: QRectF, title: str, lines) -> None:
        p.setPen(QColor(INK))
        text = tr(title)
        p.drawText(QPointF(r.left(), r.top() - 6), text)
        x = r.left() + fm.horizontalAdvance(text) + 18
        for _, label, color in lines:
            if not label:
                continue
            p.setPen(QPen(QColor(color), 2))
            p.drawLine(QPointF(x, r.top() - 10), QPointF(x + 14, r.top() - 10))
            p.setPen(QColor(DIM))
            p.drawText(QPointF(x + 19, r.top() - 6), tr(label))
            x += 19 + fm.horizontalAdvance(tr(label)) + 16

    def _path(self, v: np.ndarray, t: np.ndarray, r: QRectF, top: float) -> QPainterPath:
        """The average by pixel; a gap where there was no data for more than three seconds."""
        ok = ~np.isnan(v)
        v, t = v[ok], t[ok]
        path = QPainterPath()
        if not len(v):
            return path
        px = np.round(self._x(t)).astype(int)
        starts = np.flatnonzero(np.r_[True, np.diff(px) > 0])
        mean = np.add.reduceat(v, starts) / np.diff(np.r_[starts, len(v)])
        last = None
        for i, k in enumerate(starts):
            pt = QPointF(px[k], r.bottom() - r.height() * min(1.0, mean[i] / top))
            if last is None or t[k] - last > 3:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
            last = t[(starts[i + 1] if i + 1 < len(starts) else len(t)) - 1]
        return path

    def _time_axis(self, p, fm) -> None:
        width = self.b - self.a
        step = next((s for s in (5, 10, 30, 60, 120, 300, 600, 1200, 1800, 3600) if width / s <= 8), 7200)
        p.setPen(QColor(DIM))
        t = np.ceil(self.a / step) * step
        while t <= self.b:
            text = clock(t) if step < 60 else clock(t)[:5]
            w = fm.horizontalAdvance(text)
            x = min(max(self._x(t) - w / 2, 0), self.width() - w)
            p.drawText(QPointF(x, self.height() - 6), text)
            t += step

    def _tooltip(self, p, fm) -> None:
        i = int(np.abs(self.t - self._hover).argmin())
        x = self._x(self.t[i])
        p.setPen(QPen(QColor(DIM), 1))
        p.drawLine(QPointF(x, self.TITLE), QPointF(x, self.height() - self.AXIS))
        rows = [("", clock(self.t[i]), "")]
        for title, _, lines in CHARTS:
            for field, label, color in lines:
                v = self.data[field][i]
                if not np.isnan(v):
                    unit = title.partition(", ")[2]
                    rows.append((color, f"{v:.0f}{'%' if unit == '%' else '°' if unit else ''}" if unit != "ms"
                                 else tr("{v} ms", v=f"{v:.0f}"), tr(label or title)))
        for field, label, fmt in EXTRA:
            v = self.data[field][i]
            if not np.isnan(v):
                number, _, unit = fmt.format(v).partition(" ")
                rows.append(("", tr("{v} " + unit, v=number) if unit else number, tr(label)))
        value_w = max(fm.horizontalAdvance(v) for _, v, _ in rows)
        w = 30 + value_w + max(fm.horizontalAdvance(n) for _, _, n in rows) + 14
        h = 17 * len(rows) + 10
        left = x + 12 if x + 12 + w < self.width() else x - 12 - w
        p.setPen(QPen(QColor("#555555"), 1))
        p.setBrush(QColor(24, 24, 24, 240))
        p.drawRoundedRect(QRectF(left, 24, w, h), 4, 4)
        for n, (color, value, name) in enumerate(rows):
            y = 24 + 18 + 17 * n
            if color:
                p.setPen(QPen(QColor(color), 2))
                p.drawLine(QPointF(left + 8, y - 4), QPointF(left + 20, y - 4))
            p.setPen(QColor(INK))
            p.drawText(QPointF(left + 26, y), value)
            p.setPen(QColor(DIM))
            p.drawText(QPointF(left + 34 + value_w, y), name)

    # --- mouse -----------------------------------------------------------------------------------
    def mouseMoveEvent(self, e) -> None:
        x = e.position().x()
        if self._drag is not None:
            x0, a, b = self._drag
            shift = (x0 - x) / (self.width() - self.LEFT - self.RIGHT) * (b - a)
            self.a, self.b = a + shift, b + shift
            self._clamp()
        self._hover = self._time(x) if self.LEFT <= x <= self.width() - self.RIGHT and self._drag is None else None
        self.update()

    def mousePressEvent(self, e) -> None:
        self._drag = (e.position().x(), self.a, self.b)

    def mouseReleaseEvent(self, _) -> None:
        self._drag = None

    def mouseDoubleClickEvent(self, _) -> None:
        self.show_all()

    def leaveEvent(self, _) -> None:
        self._hover = None
        self.update()

    def wheelEvent(self, e) -> None:
        at, k = self._time(e.position().x()), 0.8 if e.angleDelta().y() > 0 else 1.25
        self.a, self.b = at - (at - self.a) * k, at + (self.b - at) * k
        self._clamp()


class PerfWindow(QWidget):
    _granted = Signal(str)
    _loaded = Signal(object, object)
    COLUMNS = ("Time", "What", "How much", "Probable reason")

    def __init__(self, folder: Path):
        super().__init__(None)
        self.folder = folder
        self.session: Session | None = None
        self.summary = Summary()
        self.setWindowTitle(tr("PoE2 Overlay — Performance"))
        self.setWindowFlags(Qt.Window)
        self.setStyleSheet(QSS + "QTableWidget { background: #2a2a2a; gridline-color: #383838; border: none; }"
                                 "QHeaderView::section { background: #313131; color: #c8c8c8; border: none; padding: 4px; }"
                                 "QLabel#Tile { background: #313131; border-radius: 4px; padding: 6px 10px; }"
                                 "QLabel#Ask { background: #3a3323; border-radius: 4px; padding: 8px 10px; }")
        self.resize(1020, 900)
        v = QVBoxLayout(self)
        v.setSpacing(8)

        bar = QHBoxLayout()
        self.sessions = QComboBox()
        self.sessions.setMinimumWidth(220)
        self.sessions.currentIndexChanged.connect(self._open)
        self.loads = QCheckBox(tr("Show zone loading"))
        self.loads.toggled.connect(self._fill_table)
        refresh, copy, folder_btn = (QPushButton(tr(t)) for t in ("Refresh", "Copy report", "Open folder"))
        refresh.clicked.connect(self.reload)
        copy.clicked.connect(self._copy)
        folder_btn.clicked.connect(lambda: os.startfile(self.folder) if self.folder.exists() else None)
        self.copy_btn = copy
        for w in (self.sessions, refresh, self.loads):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(copy)
        bar.addWidget(folder_btn)
        v.addLayout(bar)

        self.ask = QWidget()
        ask = QHBoxLayout(self.ask)
        ask.setContentsMargins(0, 0, 0, 0)
        self.ask_text = QLabel(objectName="Ask", wordWrap=True)
        self.ask_btn = QPushButton(tr("Allow"))
        self.ask_btn.clicked.connect(self._grant)
        ask.addWidget(self.ask_text, 1)
        ask.addWidget(self.ask_btn)
        v.addWidget(self.ask)

        self.tiles = QHBoxLayout()
        v.addLayout(self.tiles)
        self.reasons = QLabel(wordWrap=True, textFormat=Qt.RichText)
        v.addWidget(self.reasons)
        self.timeline = Timeline()
        v.addWidget(self.timeline, 3)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._zoom)
        v.addWidget(self.table, 1)
        self._granted.connect(self._show_rights)
        self._loaded.connect(self._show)

    # --- FPS permission ----------------------------------------------------------------------------
    def _show_rights(self, state: str) -> None:
        self.ask_btn.setEnabled(True)
        self.ask.setVisible(state != "ok")
        self.ask_btn.setVisible(state == "no")
        self.ask_text.setText(tr(
            "Done. Sign out of Windows and back in (or restart the computer): after that the monitor will see FPS."
            if state == "relogin" else
            "FPS and frame time are not recorded yet: Windows gives them only to members of the «Performance Log Users» "
            "group. The button adds your account to it: Windows asks for an administrator once. The group only allows "
            "reading performance events."))

    def _grant(self) -> None:
        self.ask_btn.setEnabled(False)
        threading.Thread(target=lambda: self._granted.emit(frames.grant()), name="perf-grant", daemon=True).start()

    # --- data ----------------------------------------------------------------------------------------
    def open(self) -> None:
        self._show_rights(frames.rights())
        self.reload()
        self.show()
        self.raise_()
        self.activateWindow()

    def reload(self) -> None:
        self.sessions.blockSignals(True)
        self.sessions.clear()
        for path in saved(self.folder):
            day, _, hour = path.stem.partition("_")
            self.sessions.addItem(f"{day[8:]}.{day[5:7]}.{day[:4]}  {hour[:5].replace('-', ':')}", path)
        self.sessions.blockSignals(False)
        self._open()

    def _open(self) -> None:
        path = self.sessions.currentData()
        if path is None:
            self._show(Session(), Summary())
            return

        def _load() -> None:
            t0 = time.perf_counter()
            try:
                s = load(path)
                result = summarize(s.samples, s.marks, s.info)
            except Exception:
                log.exception("performance log %s not read", path.name)
                s, result = Session(), Summary()
            log.info("performance report: %d samples in %.1f s", len(s.samples), time.perf_counter() - t0)
            self._loaded.emit(s, result)
        threading.Thread(target=_load, name="perf-report", daemon=True).start()

    def _show(self, session: Session, summary: Summary) -> None:
        self.session, self.summary = session, summary
        self._fill_tiles()
        self._fill_reasons()
        self.timeline.set_session(session, summary)
        self._fill_table()

    def _fill_tiles(self) -> None:
        while self.tiles.count():
            self.tiles.takeAt(0).widget().deleteLater()
        s = self.summary
        num = lambda v, unit="": f"{v:.0f}{unit}" if v is not None else "—"  # noqa: E731
        dips = [d for d in s.dips if d.kind in ("stutter", "drop")]
        for name, value in (("Played", span(s.seconds)), ("Average FPS", num(s.fps)), ("1% low", num(s.low)),
                            ("Drops", str(len(dips)) if s.fps else "—"),
                            ("CPU, max", num(s.peaks.get("cpu_temp"), "°")),
                            ("Video card, max", num(s.peaks.get("gpu_temp"), "°")),
                            ("Ping", tr("{v} ms", v=num(s.ping))), ("Packets lost", f"{s.lost:.1f}%" if s.ping is not None else "—")):
            tile = QLabel(f"<span style='color:{DIM};font-size:11px'>{tr(name)}</span><br>"
                          f"<span style='color:{INK};font-size:20px;font-weight:600'>{value}</span>", objectName="Tile")
            self.tiles.addWidget(tile, 1)

    def _fill_reasons(self) -> None:
        s, rows = self.summary, []
        for _, n, seconds, cause in s.tally[:5]:
            tip = advice(cause)
            rows.append(f"<tr><td style='color:{INK};padding:2px 12px 2px 0' align=right><b>{n}×</b></td>"
                        f"<td style='color:{DIM};padding:2px 12px 2px 0' align=right>{span(seconds)}</td>"
                        f"<td style='padding:2px 0'>{html.escape(cause_text(cause))}"
                        + (f"<br><span style='color:{DIM}'>{html.escape(tip)}</span>" if tip else "") + "</td></tr>")
        text = f"<table cellspacing=0>{''.join(rows)}</table>" if rows else (
            tr("No drops found.") if s.fps else tr("Without FPS, drops cannot be found; the sensors and ping are recorded.")
            if s.seconds else "")
        text += "".join(f"<div style='color:{DIM};margin-top:3px'>• {html.escape(note_text(c))}</div>" for c in s.notes)
        self.reasons.setText(text)

    def _fill_table(self) -> None:
        self._rows = [d for d in self.summary.dips if d.kind != "loading" or self.loads.isChecked()]
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._rows))
        for i, d in enumerate(self._rows):
            for j, text in enumerate((clock(d.start), tr(KINDS[d.kind]), what(d), why(d))):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(i, j, item)
        self.table.clearSelection()
        self.table.blockSignals(False)

    def _zoom(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            d = self._rows[rows[0].row()]
            self.timeline.show_span(d.start - 20, d.end + 20)

    def _copy(self) -> None:
        if self.session is not None and self.session.samples:
            QGuiApplication.clipboard().setText(report(self.summary, self.session.info, self.sessions.currentText()))
            self.copy_btn.setText(tr("Copied"))
