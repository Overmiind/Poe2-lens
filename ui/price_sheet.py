"""Price Sheet: all poe.ninja prices of the current league in one table with search.

It works without the screen and without trade: if OCR did not recognize an item, its price can be found here. It opens
from the tray. The table is rebuilt on every price update.
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from pricing.market_service import MarketService
from pricing.providers import MarketSnapshot
from ui.i18n import tr
from ui.settings_window import QSS


class _Num(QTableWidgetItem):
    """A cell with a number: sorted by value, not by text."""

    def __init__(self, text: str, value: float):
        super().__init__(text)
        self.value = value
        self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other):
        return self.value < getattr(other, "value", 0.0)


class PriceSheet(QWidget):
    _updated = Signal()
    COLUMNS = ("Item", "Category", "Chaos", "Ex", "Div", "7 days", "Listings")

    def __init__(self, market: MarketService):
        super().__init__(None)
        self.market = market
        self.setWindowTitle(tr("PoE2 Overlay — Price Sheet"))
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(QSS + "QTableWidget { background: #2a2a2a; gridline-color: #383838; border: none; }"
                                 "QHeaderView::section { background: #313131; color: #c8c8c8; border: none;"
                                 " padding: 4px; }")
        self.resize(720, 640)
        v = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search: name or part of it"))
        self.search.textChanged.connect(self._filter)
        self.category = QComboBox()
        self.category.currentIndexChanged.connect(self._filter)
        top.addWidget(self.search, 1)
        top.addWidget(self.category)
        v.addLayout(top)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c, w in enumerate((130, 82, 82, 70, 66, 76), start=1):       # the rest goes to the name
            self.table.setColumnWidth(c, w)
        self.table.setSortingEnabled(True)
        v.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("Hint")
        v.addWidget(self.status)
        self._updated.connect(self.rebuild)
        market.on_update(lambda _snap: self._updated.emit())      # from the update thread, through a signal
        self.rebuild()

    def toggle(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.search.setFocus()

    def rebuild(self) -> None:
        snap: MarketSnapshot | None = self.market.snapshot
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        if snap is None:
            self.status.setText(tr("Prices are loading…"))
            return
        div, chaos = snap.div_in_ex or 1.0, snap.chaos_in_ex or 1.0
        entries = sorted(snap.entries, key=lambda e: -e.value_ex)
        self.table.setRowCount(len(entries))
        for r, e in enumerate(entries):
            name = e.name + (f" ({e.base})" if e.base else "") + (f" (Level {e.level})" if e.level else "")
            stale = snap.stale.get(e.category)
            cells = [QTableWidgetItem(name), QTableWidgetItem(e.category + (" *" if stale else "")),
                     _Num(f"{e.value_ex / chaos:,.2f}", e.value_ex / chaos),
                     _Num(f"{e.value_ex:,.2f}", e.value_ex), _Num(f"{e.value_ex / div:,.3f}", e.value_ex / div),
                     _Num(f"{round(e.change):+d}%", e.change), _Num(f"{e.volume:,.0f}", e.volume)]
            for c, it in enumerate(cells):
                self.table.setItem(r, c, it)
        self.table.setSortingEnabled(True)
        self.table.sortItems(2, Qt.DescendingOrder)               # the most expensive ones on top
        cats = sorted({e.category for e in snap.entries})
        cur = self.category.currentText()
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItems([tr("All categories")] + cats)
        if cur in cats:
            self.category.setCurrentText(cur)
        self.category.blockSignals(False)
        age = (time.time() - snap.fetched_at) / 60
        note = tr("  * — category could not be updated, older prices") if snap.stale else ""
        self.status.setText(tr("{league}: {n} prices, 1 Div = {div} Chaos, 1 Chaos = {chaos} Ex, updated {age} min ago{note}",
                               league=snap.league, n=len(entries), div=f"{div / chaos:.1f}", chaos=f"{chaos:.1f}",
                               age=f"{age:.0f}", note=note))
        self._filter()

    def _filter(self) -> None:
        words = self.search.text().lower().split()
        cat = self.category.currentText() if self.category.currentIndex() > 0 else ""
        for r in range(self.table.rowCount()):
            name = self.table.item(r, 0).text().lower()
            category = self.table.item(r, 1).text()
            show = all(w in name for w in words) and (not cat or category.rstrip(" *") == cat)
            self.table.setRowHidden(r, not show)
