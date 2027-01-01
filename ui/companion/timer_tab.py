"""Timer tab: a campaign speedrun with splits by act and a personal best."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from companion.speedrun import ACTS, SpeedrunTimer, fmt
from ui.companion import theme
from ui.companion.widgets import ClickLabel, label


class TimerTab(QWidget):
    def __init__(self, timer: SpeedrunTimer, hotkeys_text):
        super().__init__()
        self.t, self.hotkeys_text = timer, hotkeys_text
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 6, 8, 8)
        v.setSpacing(6)
        self.total = label("0:00.00", "Big", wrap=False)
        self.total.setAlignment(Qt.AlignCenter)
        v.addWidget(self.total)
        self.state = label(name="Muted")
        self.state.setAlignment(Qt.AlignCenter)
        v.addWidget(self.state)
        row = QHBoxLayout()
        self.b_play = QPushButton("▶ Start")
        self.b_play.setObjectName("Primary")
        self.b_play.clicked.connect(timer.toggle_pause)
        b_split = QPushButton("Split")
        b_split.setToolTip("Close this act now (acts split by themselves from the game log)")
        b_split.clicked.connect(timer.split)
        b_stop = QPushButton("⏹ Stop")
        b_stop.clicked.connect(lambda: timer.finish())
        b_reset = QPushButton("Reset")
        b_reset.clicked.connect(timer.reset)
        for b in (self.b_play, b_split, b_stop, b_reset):
            row.addWidget(b)
        v.addLayout(row)
        self.table = QTableWidget(ACTS, 4)
        self.table.setHorizontalHeaderLabels(["Act", "Segment", "Total", "vs PB"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setFixedHeight(self.table.horizontalHeader().sizeHint().height() + ACTS * 24 + 4)
        v.addWidget(self.table)
        self.pb = label(name="Muted")
        v.addWidget(self.pb)
        clear = ClickLabel(f"<span style='color:{theme.TEXT_DIM}'>clear personal best</span>")
        clear.clicked.connect(timer.clear_pb)
        v.addWidget(clear)
        v.addStretch(1)
        self._n = 0
        self._tick = QTimer(self, interval=47, timeout=self.tick)
        self._tick.start()
        self.render()

    def tick(self) -> None:
        if not self.isVisible():
            return
        self._n += 1
        if self._n % 10 == 0:
            self.render()
        elif self.t.running and not self.t.paused:
            self.total.setText(fmt(self.t.elapsed(), cs=True))

    def render(self) -> None:
        t, r = self.t, self.t.run
        total = t.elapsed()
        self.total.setText(fmt(total, cs=True))
        col = theme.TEXT_DIM if t.paused else theme.GOLD if r else theme.TEXT_DIM
        if r and r.get("end") is not None:
            col = theme.GREEN if t.pb and t.pb["total"] == r["end"] else theme.TEXT
        self.total.setStyleSheet(f"color: {col};")
        if not r:
            st = "Press ▶ Start when your run begins — acts split by themselves from the game log"
        elif r.get("end") is not None:
            st = "Finished" + (f" · {r['char']}" if r.get("char") else "")
        else:
            st = ("⏸ PAUSED · " if t.paused else "") + f"Act {min(r['act'], ACTS)}" + (f" · {r['char']}" if r.get("char") else "")
        self.state.setText(html.escape(st))
        self.b_play.setText("▶ Start" if not t.running else "▶ Resume" if t.paused else "⏸ Pause")
        for i, row in enumerate(t.rows()):
            cells = [f"Act {row['act']}",
                     fmt(row["seg"], cs=True) if row["seg"] is not None else "—",
                     fmt(row["cum"], cs=True) if row["cum"] is not None else (fmt(row["pb"], cs=True) if row["pb"] else "—"),
                     fmt(row["delta"], signed=True) if row["delta"] is not None else ""]
            for j, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setTextAlignment(Qt.AlignCenter)
                c = theme.TEXT
                if j == 1 and row["gold"]:
                    c = theme.GOLD
                elif j == 2 and row["cum"] is None and row["pb"]:
                    c = theme.TEXT_DIM
                elif j == 3 and row["delta"] is not None:
                    c = theme.GREEN if row["delta"] <= 0 else theme.RED
                elif row["cur"]:
                    c = theme.GOLD
                it.setForeground(QColor(c))
                self.table.setItem(i, j, it)
        sob = t.sum_of_best()
        pb = (f"Personal best <b>{fmt(t.pb['total'])}</b>" + (f" ({html.escape(t.pb['char'])})" if t.pb.get("char") else "")
              + (f" · sum of best acts {fmt(sob)}" if sob else "")) if t.pb else "No personal best yet."
        self.pb.setText(pb + "<br>" + html.escape(self.hotkeys_text()))

    def mini_text(self) -> str:
        """The timer row for the collapsed strip."""
        t, r = self.t, self.t.run
        if not r:
            return ""
        total = t.elapsed()
        act = "DONE" if r.get("end") is not None else "PAUSED" if t.paused else f"ACT {min(r['act'], ACTS)}"
        a = r["act"] if r.get("end") is None else max([1] + [int(k) for k in r["splits"]])
        pbc = (t.pb or {}).get("splits", {}).get(str(a))
        d = ""
        if pbc is not None:
            dd = total - pbc
            d = f" <span style='color:{theme.GREEN if dd <= 0 else theme.RED}'>{fmt(dd, signed=True)}</span>"
        return f"⏱ <b>{fmt(total, cs=True)}</b> <span style='color:{theme.TEXT_DIM}'>{act}</span>{d}"
