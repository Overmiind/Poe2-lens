"""Item evaluation window, a copy of PoE Overlay's Evaluate Dialog.

    ┌─────────── header (rarity sprite, name/base) ─────────────┐
    │ ≡                                                         │  <- options (league, status, count, Reset)
    │                 Stack Size: 3/20                          │  <- properties (clickable = filter)
    │                ───── separator ─────                      │
    │                   Item Level: 79                          │
    │             +82 to maximum Life   (modifiers #88f)        │
    │                ───── separator ─────                      │
    │      1 ⇄ 328.50 [div]        ↗ 3.2%   ▁▂▃▅▆ (7 days)      │  <- Exchange rate (poe.ninja)
    │                ───── separator ─────                      │
    │       Mean: 1.20  Median: 1.00  Mode: 1.00                │  <- Search (trade)
    │              Range: 0.80 - 2.00 [ex]                      │
    │  20/1,234                                    [▮▮] [≡]     │
    │  ▆ ▇ ▅ ▂ ▁   histogram 396x200 / table Value|Seller|Age   │
    └───────────────────────────────────────────────────────────┘

The window does not take the focus away from the game (WS_EX_NOACTIVATE), can be dragged by any point and closes on Esc,
a click outside or a second press of the hotkey.
"""
from __future__ import annotations

import ctypes
import math
import sys
import time
from datetime import datetime, timezone

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFontMetricsF, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

import config
from pricing.item_text import ParsedItem
from pricing.market_service import MarketService, PriceResult, div_hint
from pricing.trade_api import QueryState, SearchResult, bound_step, effective_bound, from_now, prop_filters, pseudo_stats
from ui.evaluate import style as S
from pricing.trade_item import read_item
from ui.evaluate.charts import RateAreaChart, SearchBarChart
from ui.evaluate.preview import ItemCard
from ui.i18n import ago, note, tr
from ui.evaluate.widgets import (currency_pixmap, CurrencyFrame, IconButton, ProgressBar, QueryLine, Separator,
                                 _Clickable, fmt2, item_pixmap)

IS_WINDOWS = sys.platform == "win32"
CURRENCIES = ("exalted", "divine", "chaos")
SCROLL_QSS = ("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }"
              "QScrollBar:vertical { width: 6px; background: transparent; }"
              "QScrollBar::handle:vertical { background: rgba(200,200,200,0.35); border-radius: 3px; }"
              "QScrollBar::add-line, QScrollBar::sub-line { height: 0; }")
STATUSES = {"securable": "Instant buyout", "available": "Instant + in person", "online": "In person (online)",
            "any": "Any (incl. offline)"}
TRISTATE = {"false": "No", "true": "Yes", "any": "Any"}
RARITIES = {"": "Any rarity", "normal": "Normal only", "magic": "Magic only", "rare": "Rare only", "unique": "Unique only"}
VALUE_LABELS = {"-10%": "Values −10%", "exact": "Same values or better", "rounded": "Values rounded down",
                "any": "Any value (stat only)"}


def _label(text: str, color: str = S.LIGHT_DARK_GREY, px: float = S.BODY_FONT_PX, h: int | None = None) -> QLabel:
    l = QLabel(text)
    l.setFont(S.fontin(px))
    l.setStyleSheet(f"color: {color}; background: transparent;")
    l.setAlignment(Qt.AlignCenter)
    if h:
        l.setFixedHeight(S.z(h))
    return l


def _bound_text(lo: float | None, hi: float | None) -> str:
    if lo is None and hi is None:
        return tr("any")
    if hi is None:
        return f"≥ {lo:g}"
    return f"≤ {hi:g}" if not lo else f"{lo:g}–{hi:g}"


class ClickLabel(_Clickable):
    """Clickable text (div.clickable): "Search", "No results. Open in browser?"."""

    def __init__(self, text: str, color: str = S.LIGHT_DARK_GREY, parent=None):
        super().__init__(parent, True)
        self.text = text
        self.color = color
        self.font = S.fontin(S.BODY_FONT_PX)
        fm = QFontMetricsF(self.font)
        self.setFixedHeight(int(fm.height() + S.z(4)))
        self.setMinimumWidth(int(fm.horizontalAdvance(text) + 6))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setFont(self.font)
        p.setPen(QColor(self.color))
        p.drawText(self.rect(), Qt.AlignCenter, self.text)
        p.end()


def _hcenter(*widgets: QWidget, spacing: int = 0) -> QHBoxLayout:
    h = QHBoxLayout()
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(spacing)
    h.addStretch(1)
    for w in widgets:
        h.addWidget(w)
    h.addStretch(1)
    return h


# ============================================================================ exchange rate
class ExchangeRateSection(QWidget):
    """app-evaluate-exchange-rate: "1 ⇄ 22.50 [img]" + the 7-day trend + an area chart."""

    currency_cycle = Signal(int)
    open_url = Signal()

    def __init__(self, price: PriceResult, market: MarketService, currency: str, stack: int, parent=None):
        super().__init__(parent)
        self.price, self.market, self.currency, self.stack = price, market, currency, stack
        self.inverse = False
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(S.z(S.RATE_PAD_LEFT), 0, 0, 0)
        self.lay.setSpacing(0)
        self.rebuild()

    def _amount(self) -> float:
        rate = self.market.currency_ex(self.currency) or 1.0
        return self.price.unit_ex / rate

    def _factor(self, amount: float) -> int:
        if self.stack > 1:
            return self.stack
        if 0 < amount < 1:
            return 10 ** math.ceil(-math.log10(amount))
        return 1

    def rebuild(self) -> None:
        while self.lay.count():
            it = self.lay.takeAt(0)
            if it.widget():
                w = it.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()
        amount = self._amount()
        factor = self._factor(amount)

        def column(values: list[str], clickable: bool = False) -> QWidget:
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(0)
            for t in values:
                v.addWidget(_label(t + " ", S.LIGHT_GREY, h=15))
            return w

        swap = IconButton("compare_arrows")
        swap.setToolTip(tr("Switch"))
        swap.clicked.connect(self._swap)
        frame = CurrencyFrame(currency=self.currency)
        if not self.inverse:
            left = column(["1"] + ([f"{factor:,}"] if factor > 1 else []))
            right = column([fmt2(round(amount, 2))] + ([fmt2(round(amount * factor, 2))] if factor > 1 else []))
        else:
            inv = 1 / amount if amount else 0
            left = column([fmt2(inv)])
            right = column(["1"])
        cells = [left, swap, right, frame]
        if not self.inverse and self.currency != "divine":
            hints = [self.market.div_hint(self.price.unit_ex * n) for n in ((1, factor) if factor > 1 else (1,))]
            if any(hints):
                cells.append(column(hints))
        self.setMaximumWidth(S.z(S.RATE_MAX_W + (S.RATE_HINT_W if len(cells) > 4 else 0)))
        for w in cells:
            self.lay.addWidget(w, 0, Qt.AlignVCenter)
        self.lay.addStretch(1)

        entry = self.price.entry
        change = entry.change if entry else 0.0
        history = list(entry.history) if entry and entry.history else []
        values = _ClickBox()
        values.clicked.connect(self.open_url.emit)
        values.setToolTip(tr("Click to open in browser"))
        vl = QVBoxLayout(values)
        vl.setContentsMargins(S.z(6), 0, S.z(6), 0)
        vl.setSpacing(0)
        color = S.POSITIVE if change > 0 else S.NEGATIVE if change < 0 else S.LIGHT_DARK_GREY
        row = QHBoxLayout()
        row.setSpacing(0)
        icon = "trending_up" if change > 0 else "trending_down" if change < 0 else "trending_flat"
        row.addWidget(IconButton(icon, color, clickable=False))
        row.addWidget(_label(f" {change:g}%", color, h=18))
        vl.addLayout(row)
        when = self.market.price_time(self.price)
        if self.market.is_stale(self.price) and when is not None:
            # the price was not updated (no network, or poe.ninja did not return the category): show its age
            age = ago(from_now(datetime.fromtimestamp(when, timezone.utc)))
            vl.addWidget(_label(age, S.NEGATIVE, px=12, h=12))
            values.setToolTip(tr("poe.ninja price from {age}: it could not be updated. Click to open in browser", age=age))
        else:
            vl.addWidget(_label(tr("Last 7 days"), S.LIGHT_DARK_GREY, px=12, h=12))
        self.lay.addWidget(values, 0, Qt.AlignVCenter)
        if len(history) >= 2:
            base = (1 / amount if self.inverse and amount else amount) / (1 + change / 100)
            self.lay.addWidget(RateAreaChart([round(base * (1 + h / 100), 2) for h in history]), 0, Qt.AlignVCenter)

    def _swap(self):
        self.inverse = not self.inverse
        self.rebuild()

    def wheelEvent(self, e):
        self.currency_cycle.emit(1 if e.angleDelta().y() < 0 else -1)

    def enterEvent(self, e):
        self._hl(True)

    def leaveEvent(self, e):
        self._hl(False)

    def _hl(self, on: bool):
        for f in self.findChildren(CurrencyFrame):
            f.setProperty("hover_hl", on)
            f.update()


class _ClickBox(_Clickable):
    def __init__(self, parent=None):
        super().__init__(parent, True)


# ============================================================================ search table
class SearchTable(QWidget):
    """app-evaluate-search-table: Value | (xN) | Seller | Age | tradetype; a fixer (>=3) is red. A click on a row
    sets the price tag (like (click)="onRowClick" in PoE Overlay), hovering shows the item card."""

    amount_selected = Signal(float, str)      # the price and its currency ("" is the median's currency)
    COLS = (88, 34, 0, 105, 16)
    ICON = 16                                  # the currency next to every price
    HOVER_MS = 120                             # so that the cards do not flicker while the cursor is passing by

    def mouseReleaseEvent(self, e):
        i = int(e.position().y() // S.z(S.TABLE_ROW_H))
        if 0 <= i < len(self.rows) and not getattr(self.window(), "dragged", False):
            self.amount_selected.emit(self.rows[i].price, self.rows[i].currency)

    def __init__(self, result: SearchResult, parent=None):
        super().__init__(parent)
        self.rows = result.rows
        self.font = S.fontin(S.BODY_FONT_PX)
        self.small = S.fontin(S.BODY_FONT_PX * 0.83)
        self.setFixedHeight(S.z(S.TABLE_ROW_H) * len(self.rows))
        self.setMinimumWidth(S.z(S.TOOLS_W))
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.wanted = result.wanted
        self.full = result.matched[1]          # how many stats were searched for
        self.hover = -1
        self.card: ItemCard | None = None
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(self.HOVER_MS)
        self._delay.timeout.connect(self._show_card)

    # --- listing card ------------------------------------------------------------------
    def _set_hover(self, i: int) -> None:
        if i == self.hover:
            return
        self.hover = i
        self.update()
        if i < 0:
            self._drop_card()
        elif self.card is not None:            # one is already open: the next one appears at once
            self._show_card()
        else:
            self._delay.start()

    def _drop_card(self) -> None:
        self._delay.stop()
        if self.card is not None:
            self.card.hide()
            self.card.deleteLater()
            self.card = None

    def _show_card(self) -> None:
        self._drop_card()
        if not (0 <= self.hover < len(self.rows)) or not self.isVisible():
            return
        row = self.rows[self.hover]
        item = read_item(row.item, self.wanted) if row.item else None
        if item is not None:
            self.card = ItemCard(item, row.count, self, row.missing or ())
            y = self.mapToGlobal(QPoint(0, self.hover * S.z(S.TABLE_ROW_H))).y()
            self.card.show_beside(self.window().frameGeometry(), y)

    def _row_at(self, y: float) -> int:
        i = int(y // S.z(S.TABLE_ROW_H))
        return i if 0 <= i < len(self.rows) else -1

    def mouseMoveEvent(self, e):
        self._set_hover(-1 if e.buttons() else self._row_at(e.position().y()))
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e):              # a click or dragging the window: the card must not stay in place
        self._set_hover(-1)
        super().mousePressEvent(e)

    def leaveEvent(self, e):
        self._set_hover(-1)

    def hideEvent(self, e):
        self._set_hover(-1)
        super().hideEvent(e)

    def moveEvent(self, e):                    # the list was scrolled: another row is under the cursor now
        super().moveEvent(e)
        if self.hover >= 0:
            self._set_hover(self._row_at(self.mapFromGlobal(QCursor.pos()).y()))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        rh = S.z(S.TABLE_ROW_H)
        w = self.width() - S.z(8)              # room for the scroll bar on the right
        c_amt, c_cnt, _, c_age, c_tt = (S.z(c) for c in self.COLS)
        seller_w = w - c_amt - c_cnt - c_age - c_tt
        for i, r in enumerate(self.rows):
            y = i * rh
            if i == self.hover:
                p.fillRect(QRectF(0, y, w, rh), S.QUERY_ACTIVE_BG)
            base = QColor(S.RED) if r.count >= 3 else QColor(S.LIGHT_DARK_GREY)
            p.setFont(self.font)
            p.setPen(QColor(S.RED) if r.count >= 3 else QColor(S.LIGHT_GREY))
            icon = S.z(self.ICON)
            if r.currency in CURRENCIES:
                p.drawText(QRectF(0, y, c_amt - icon - S.z(3), rh), Qt.AlignRight | Qt.AlignVCenter, f"{r.price:g}")
                p.drawPixmap(int(c_amt - icon), int(y + (rh - icon) / 2), currency_pixmap(r.currency, icon))
            else:                              # there is no icon: show the name, so it is not taken for exalted
                p.drawText(QRectF(0, y, c_amt, rh), Qt.AlignRight | Qt.AlignVCenter,
                           QFontMetricsF(self.font).elidedText(f"{r.price:g} {r.currency}", Qt.ElideRight, c_amt))
            p.setPen(base)
            if r.missing is not None and r.currency in CURRENCIES:      # how many stats matched if the search was relaxed
                p.setFont(self.small)
                got = f"{self.full - len(r.missing)}/{self.full}"
                taken = icon + S.z(9) + QFontMetricsF(self.font).horizontalAdvance(f"{r.price:g}")
                if QFontMetricsF(self.small).horizontalAdvance(got) + taken <= c_amt:
                    p.drawText(QRectF(S.z(3), y, c_amt, rh), Qt.AlignLeft | Qt.AlignVCenter, got)
            if r.count > 1:
                p.setFont(self.small)
                p.drawText(QRectF(c_amt, y, c_cnt, rh), Qt.AlignCenter, f" x {r.count}")
            p.setFont(self.font)
            p.drawText(QRectF(c_amt + c_cnt, y, seller_w, rh), Qt.AlignCenter,
                       QFontMetricsF(self.font).elidedText(r.seller, Qt.ElideRight, seller_w - S.z(6)))
            p.setFont(self.small)
            p.drawText(QRectF(c_amt + c_cnt + seller_w, y, c_age, rh), Qt.AlignCenter, ago(r.age))
            pm = item_pixmap(f"{r.tradetype}.png")
            if not pm.isNull():
                p.drawPixmap(QRectF(w - c_tt, y + (rh - c_tt) / 2, c_tt, c_tt).toRect(), pm)
        p.end()


class TableHeader(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.font = S.fontin(S.BODY_FONT_PX)
        self.font.setBold(True)
        self.setFixedHeight(S.z(S.TABLE_ROW_H) + 1)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setFont(self.font)
        p.setPen(QColor(S.LIGHT_DARK_GREY))
        w, rh = self.width() - S.z(8), S.z(S.TABLE_ROW_H)
        c_amt, c_cnt, _, c_age, c_tt = (S.z(c) for c in SearchTable.COLS)
        seller_w = w - c_amt - c_cnt - c_age - c_tt
        p.drawText(QRectF(0, 0, c_amt, rh), Qt.AlignRight | Qt.AlignVCenter, tr("Price"))
        p.drawText(QRectF(c_amt + c_cnt, 0, seller_w, rh), Qt.AlignCenter, tr("Seller"))
        p.drawText(QRectF(c_amt + c_cnt + seller_w, 0, c_age, rh), Qt.AlignCenter, tr("Age"))
        p.setPen(QPen(QColor(S.LIGHT_DARK_GREY), 1))
        p.drawLine(0, self.height() - 1, w, self.height() - 1)
        p.end()


# ============================================================================ search section
class _Busy(_Clickable):
    """Dims the previous result while a new search is running: the window keeps its size, and the filter rows do not
    slip away from under the cursor. A click cancels."""

    SLOW_S = 4.0

    def __init__(self, text: str, parent: QWidget):
        super().__init__(parent, True)
        self.text = text
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(ProgressBar(indeterminate=True))
        v.addStretch(1)
        QTimer.singleShot(int(self.SLOW_S * 1000), self, self._slow)

    def _slow(self) -> None:
        self.text = tr("Trade is responding slowly…")
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 170))
        p.setFont(S.fontin(S.BODY_FONT_PX))
        text = f"{self.text}\n{tr('Cancel?')}"
        box = p.boundingRect(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, text).adjusted(-S.z(12), -S.z(8), S.z(12), S.z(8))
        p.fillRect(box, S.TOOLTIP_BG)
        p.setPen(QColor(S.WHITE))
        p.drawText(box, Qt.AlignCenter | Qt.TextWordWrap, text)
        p.end()


class SearchSection(QWidget):
    graph = False                       # the "list/chart" choice is shared by all later windows
    amount_selected = Signal(float, str)      # the price and its currency ("" is the median's currency)
    search_clicked = Signal()
    retry = Signal()                    # the countdown is over
    refresh_clicked = Signal()          # the result came from the cache, a fresh one is wanted
    OLD_S = 60                          # older than this: show the age of the result and "Refresh?"
    impact_clicked = Signal()
    cancel_clicked = Signal()
    open_browser = Signal()
    currency_cycle = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.v = QVBoxLayout()
        self.v.setContentsMargins(0, 0, 0, 0)
        self.v.setSpacing(0)
        outer.addLayout(self.v)
        outer.addStretch(1)             # the section does not shrink (hold), short contents stay at the top
        self.busy: _Busy | None = None
        self.full = False               # a result is shown, not a message
        self.result: SearchResult | None = None
        self.set_idle()

    def hold(self) -> None:
        """Do not shrink until the window is closed: otherwise the filter rows jump under the cursor."""
        lay = self.layout()                       # not height(): before the layout it is arbitrary
        need = lay.heightForWidth(S.z(S.DIALOG_W - 2 * S.DETAIL_PADDING)) if lay.hasHeightForWidth() else lay.sizeHint().height()
        self.setMinimumHeight(max(self.minimumHeight(), need))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.busy is not None:
            self.busy.setGeometry(self.rect())

    def _drop_busy(self) -> None:
        if self.busy is not None:
            self.busy.hide()
            self.busy.deleteLater()
            self.busy = None

    def _clear(self):
        self._drop_busy()
        self.full = False

        def wipe(layout):
            while layout.count():
                it = layout.takeAt(0)
                if it.widget():
                    w = it.widget()
                    w.hide()               # take it out of the layout at once, delete it later
                    w.setParent(None)
                    w.deleteLater()
                elif it.layout():
                    wipe(it.layout())
        wipe(self.v)

    def _text_with_progress(self, text: str, clickable: bool = False, on_click=None, delayed: str = ""):
        self._clear()
        if clickable:
            w = ClickLabel(text + (f" {delayed}" if delayed else ""))
            if on_click:
                w.clicked.connect(on_click)
            self.v.addLayout(_hcenter(w))
        else:
            self.v.addWidget(_label(text))
        self.v.addWidget(ProgressBar(indeterminate=True))

    def set_idle(self):
        self._clear()
        w = ClickLabel(tr("Search"))
        w.clicked.connect(self.search_clicked.emit)
        self.v.addLayout(_hcenter(w))

    def set_loading(self):
        self.setMinimumHeight(max(self.minimumHeight(), S.z(S.RESULT_H)))      # make room for the answer right away
        if self.full:
            self._drop_busy()
            self.busy = _Busy(tr("Loading..."), self)
            self.busy.clicked.connect(self.cancel_clicked.emit)
            self.busy.setGeometry(self.rect())
            self.busy.show()
            self.busy.raise_()
        else:
            self._text_with_progress(tr("Loading..."), True, self.cancel_clicked.emit)

    def set_fetching(self, total: int, count: int):
        text = tr("Found {total}. Fetching {count} entries...", total=f"{total:,}", count=f"{count:,}")
        if self.busy is not None:
            self.busy.text = text
            self.busy.update()
            return
        self._text_with_progress(text, True,
                                 self.cancel_clicked.emit, delayed=tr("Cancel?"))

    def set_empty(self, res: SearchResult | None = None):
        self._clear()
        w = ClickLabel(tr("No results. Open in browser?"))
        w.clicked.connect(self.open_browser.emit)
        self.v.addLayout(_hcenter(w))
        if res is not None:
            if (old := self._age(res)) is not None:
                self.v.addLayout(_hcenter(old))
            self._notes(res)

    def set_canceled(self):
        self._clear()
        w = ClickLabel(tr("Search canceled. Open in browser?"))
        w.clicked.connect(self.open_browser.emit)
        self.v.addLayout(_hcenter(w))

    def set_error(self, message: str = ""):
        self._clear()
        self.v.addWidget(_label(tr("An error occured.")))
        if message:
            m = _label(message, S.LIGHT_DARK_GREY, px=12)
            m.setWordWrap(True)
            m.setMaximumWidth(S.z(S.DETAIL_MIN_W))
            self.v.addWidget(m)
        w = ClickLabel(tr("Try again"), S.LIGHT_GREY)
        w.clicked.connect(self.search_clicked.emit)
        self.v.addLayout(_hcenter(w))

    def set_wait(self, text: str, seconds: float):
        """Trade asks to wait: a countdown, after which the search continues by itself."""
        self._clear()
        lbl = _label("")
        self.v.addWidget(lbl)
        end = time.monotonic() + seconds

        def tick():
            if lbl.parent() is None or not self.isVisible():      # another search was started or the window was closed
                return
            left = math.ceil(end - time.monotonic())
            if left <= 0:
                self.retry.emit()
                return
            lbl.setText(tr(text, n=left))
            QTimer.singleShot(250, tick)
        tick()

    def _age(self, res: SearchResult) -> ClickLabel | None:
        """"5 minutes ago. Refresh?" if the result is not fresh from trade."""
        if (datetime.now(timezone.utc) - res.fetched).total_seconds() < self.OLD_S:
            return None
        w = ClickLabel(tr("{age}. Refresh?", age=ago(from_now(res.fetched))))
        w.setToolTip(tr("This result is saved from the last search. Click to ask the trade site again"))
        w.clicked.connect(self.refresh_clicked.emit)
        return w

    def _notes(self, res: SearchResult) -> None:
        lines = [note(t) for t in res.notes]
        if res.outliers:
            lines.insert(0, tr("{n} listing(s) under 60% of the median hidden (likely fake prices)", n=res.outliers))
        for t in lines:
            m = _label(t, S.LIGHT_DARK_GREY, px=12)
            m.setWordWrap(True)
            m.setMaximumWidth(S.z(S.DETAIL_MIN_W))
            self.v.addLayout(_hcenter(m))

    def set_result(self, res: SearchResult):
        self.result = res
        self._clear()
        self.full = True
        values = _ValuesBox()
        values.clicked.connect(self.open_browser.emit)
        values.wheel.connect(self.currency_cycle.emit)
        values.setToolTip(tr("Click to open in browser"))
        vv = QVBoxLayout(values)
        vv.setContentsMargins(0, 0, 0, 0)
        vv.setSpacing(0)
        # in large type: what it will really sell for, not the middle of the spread
        if res.wide:
            low = res.rows[0]
            title, price, cur = tr("Cheapest"), low.price, low.currency
            if res.similar:
                title, price, cur = tr("Similar from"), res.similar[0].amount, res.similar[0].currency
            if cur not in CURRENCIES:
                price, cur = res.similar[0].amount_ex if res.similar else low.amount, "exalted" if res.similar else res.currency
            median = [CurrencyFrame(title, price, cur, font_px=22)]
        else:
            median = [CurrencyFrame(tr("Median"), res.median, res.currency, font_px=22)]
        if not res.wide and res.currency != "divine" and (hint := div_hint(res.median_div)):
            median.append(_label(f" {hint}", S.LIGHT_GREY))
        vv.addLayout(_hcenter(*median))
        frames = [CurrencyFrame(tr("Median"), res.median) if res.wide else CurrencyFrame(tr("Mean"), res.mean), CurrencyFrame(tr("Mode"), res.mode),
                  CurrencyFrame(tr("Range"), rng=(res.min, res.max))]
        vv.addLayout(_hcenter(*frames, spacing=S.z(8)))
        self.v.addWidget(values)
        # there are few similar ones, but their price is closer to the truth than the median of distant ones
        if res.closest is not None:
            need, count, lot = res.closest
            text = tr("Closer: {need} of {full} stats, {n} listed, from", need=need, full=res.matched[1], n=count)
            self.v.addLayout(_hcenter(CurrencyFrame(text, lot.amount, lot.currency) if lot.currency in CURRENCIES
                                      else CurrencyFrame(text, lot.amount_ex, "exalted")))
        if res.wide:
            text = tr("Prices differ many times over: the median is unreliable, look at the cheapest listings")
            if res.similar:
                text = tr("The cheapest lack stats that yours has. This price: only missing {stats}",
                          stats=", ".join(res.similar[1]))
            warn = _label(text, S.NEGATIVE, px=12)
            warn.setWordWrap(True)
            warn.setMaximumWidth(S.z(S.DETAIL_MIN_W))
            self.v.addLayout(_hcenter(warn))

        tools = QWidget()
        tools.setFixedWidth(S.z(S.TOOLS_W))
        th = QHBoxLayout(tools)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(0)
        th.addWidget(_label(f" {len(res.listings)}/{res.total:,} "))
        th.addStretch(1)
        if (old := self._age(res)) is not None:
            th.addWidget(old)
            th.addStretch(1)
        bar_btn, list_btn = IconButton("bar_chart"), IconButton("list")
        bar_btn.active, list_btn.active = self.graph, not self.graph
        bar_btn.clicked.connect(lambda: self._set_graph(True))
        list_btn.clicked.connect(lambda: self._set_graph(False))
        th.addWidget(bar_btn)
        th.addWidget(list_btn)
        self.v.addLayout(_hcenter(tools))

        if self.graph:
            chart = SearchBarChart(res.groups)
            chart.amount_selected.connect(lambda v: self.amount_selected.emit(v, ""))
            chart.setToolTip(tr("Click a bar to copy a price note"))
            self.v.addLayout(_hcenter(chart))
        else:
            box = QWidget()
            bv = QVBoxLayout(box)
            bv.setContentsMargins(0, 0, 0, 0)
            bv.setSpacing(0)
            bv.addWidget(TableHeader())
            table = SearchTable(res)
            table.amount_selected.connect(self.amount_selected.emit)
            area = QScrollArea()
            area.setFrameShape(QFrame.NoFrame)
            area.setWidget(table)
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            rows = len(res.rows)
            shown = S.TABLE_ROWS - 2 if res.wide else S.TABLE_ROWS       # the warning takes the place of two rows
            area.setFixedHeight(S.z(S.TABLE_ROW_H) * min(shown, rows) + 2)
            area.setStyleSheet(SCROLL_QSS)
            bv.addWidget(area)
            box.setFixedWidth(S.z(S.TOOLS_W))
            self.v.addLayout(_hcenter(box))
        self._notes(res)
        self.impact_box = QVBoxLayout()
        self.v.addLayout(self.impact_box)
        if self.impact_stats:
            w = ClickLabel(tr("Which stats drive the price? ({n} more searches)", n=self.impact_stats))
            w.clicked.connect(self.impact_clicked.emit)
            self.impact_box.addLayout(_hcenter(w))

    impact_stats = 0                    # how many stats can be checked (set by the controller)
    impact_box = None

    def _impact_lines(self, lines: list[tuple[str, str]]) -> None:
        if self.impact_box is None:
            return
        while self.impact_box.count():
            lay = self.impact_box.takeAt(0).layout()
            while lay is not None and lay.count():
                w = lay.takeAt(0).widget()
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()
        for text, color in lines:
            m = _label(text, color, px=12)
            m.setWordWrap(True)
            m.setMaximumWidth(S.z(S.DETAIL_MIN_W))
            self.impact_box.addLayout(_hcenter(m))
        self.window().refit()

    def set_impact_progress(self, done: int, total: int) -> None:
        self._impact_lines([(tr("Checking stat {i} of {n} (searching without it)…", i=done + 1, n=total), S.LIGHT_GREY)])

    def set_impact(self, rows: list) -> None:
        """rows are Impact: the more the price falls without a stat, the higher it is in the list."""
        lines = [(tr("Price without each stat (median of the cheapest 10):"), S.LIGHT_GREY)]
        for r in sorted(rows, key=lambda r: -(r.share if r.share is not None else 2)):
            if r.share is None:
                lines.append((tr("{stat}: no comparable prices without it", stat=r.label), S.LIGHT_DARK_GREY))
            else:
                pct = round(r.share * 100)
                lines.append((tr("{stat}: {sign}{pct}% without it", stat=r.label, sign="−" if pct >= 0 else "+", pct=abs(pct)),
                              S.POSITIVE if pct >= 25 else S.LIGHT_DARK_GREY))
        self._impact_lines(lines)

    def set_impact_error(self, text: str) -> None:
        self._impact_lines([(text, S.NEGATIVE)])

    def flash(self, text: str) -> None:
        """A short notification over the top edge (2 s): the window size does not change."""
        lbl = _label(text, S.WHITE, px=12)
        lbl.setParent(self)
        lbl.setStyleSheet(f"color: {S.WHITE}; background: rgb(35,35,35);")
        lbl.setGeometry(0, 0, self.width(), S.z(20))
        lbl.show()
        lbl.raise_()
        QTimer.singleShot(2000, lbl, lbl.deleteLater)

    def _set_graph(self, graph: bool):
        if self.graph != graph and self.result is not None:
            SearchSection.graph = self.graph = graph
            self.set_result(self.result)
            self.window().refit()


class _ValuesBox(_Clickable):
    wheel = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent, True)

    def wheelEvent(self, e):
        self.wheel.emit(1 if e.angleDelta().y() < 0 else -1)

    def enterEvent(self, e):
        for f in self.findChildren(CurrencyFrame):
            f.setProperty("hover_hl", True)
            f.update()

    def leaveEvent(self, e):
        for f in self.findChildren(CurrencyFrame):
            f.setProperty("hover_hl", False)
            f.update()


# ============================================================================ options popover
class OptionsPopover(QWidget):
    """app-evaluate-options .popover: background rgba(0,0,0,.97), radius 5, colour #c8c8c8."""

    changed = Signal()
    reset = Signal()

    def __init__(self, q: QueryState, leagues: list[str], fetch_count: list[int], parent=None,
                 req_level: int | None = None):
        super().__init__(parent)
        self.q, self.leagues, self.fetch_count = q, leagues or [q.league], fetch_count
        v = QVBoxLayout(self)
        v.setContentsMargins(S.z(3), S.z(3), S.z(3), S.z(3))
        v.setSpacing(0)
        self.league_lbl = self._row(v, self._league_text, lambda d: self._cycle_league(d))
        self._divider(v)
        self.status_lbl = self._row(v, self._status_text, lambda d: self._cycle_status(d))
        self._divider(v)
        for attr, title in (("corrupted", "Corrupted"), ("mirrored", "Mirrored"), ("sanctified", "Sanctified")):
            self._row(v, lambda a=attr, t=title: f"{tr(t)}: {tr(TRISTATE[getattr(self.q, a)])}",
                      lambda d, a=attr: self._cycle(a, TRISTATE, d))
        self._row(v, lambda: tr(RARITIES.get(self.q.rarity, self.q.rarity)), lambda d: self._cycle("rarity", RARITIES, d))
        self._row(v, lambda: tr(VALUE_LABELS[self.q.value_mode]), lambda d: self._cycle("value_mode", VALUE_LABELS, d))
        if req_level:
            self._row(v, lambda: tr("Required level ≤ {n}", n=req_level) if self.q.max_level else tr("Any required level"),
                      lambda d: self._flip_level())
        self._divider(v)
        self.count_lbl = _label(self._count_text(), S.LIGHT_GREY, h=24)
        v.addWidget(self.count_lbl)
        self._divider(v)
        btn = ClickLabel(tr("Reset"), S.LIGHT_GREY)
        btn.setStyleSheet("border: 1px solid rgba(200,200,200,0.3); border-radius: 4px;")
        btn.clicked.connect(self.reset.emit)
        v.addLayout(_hcenter(btn))
        self.adjustSize()

    def _row(self, v, text_fn, cycle):
        h = QHBoxLayout()
        h.setSpacing(0)
        left, right = IconButton("keyboard_arrow_left", S.LIGHT_GREY), IconButton("keyboard_arrow_right", S.LIGHT_GREY)
        lbl = _label(text_fn(), S.LIGHT_GREY, h=24)
        left.clicked.connect(lambda: (cycle(-1), lbl.setText(text_fn())))
        right.clicked.connect(lambda: (cycle(1), lbl.setText(text_fn())))
        h.addWidget(left)
        h.addWidget(lbl, 1)
        h.addWidget(right)
        v.addLayout(h)
        return lbl

    def _divider(self, v):
        line = QFrame()
        line.setFixedHeight(1)
        line.setFixedWidth(S.z(120))
        line.setStyleSheet(f"background: {S.LIGHT_GREY};")
        v.addSpacing(S.z(5))
        v.addLayout(_hcenter(line))
        v.addSpacing(S.z(5))

    def _league_text(self):
        return self.q.league

    def _status_text(self):
        return tr(STATUSES.get(self.q.status, self.q.status))

    def _count_text(self):
        return tr("{n} Results", n=self.fetch_count[0])

    def _cycle_league(self, d):
        i = self.leagues.index(self.q.league) if self.q.league in self.leagues else 0
        self.q.league = self.leagues[(i + d) % len(self.leagues)]
        self.changed.emit()

    def _cycle(self, attr: str, options: dict, d: int):
        keys = list(options)
        cur = getattr(self.q, attr)
        i = keys.index(cur) if cur in keys else 0
        setattr(self.q, attr, keys[(i + d) % len(keys)])
        self.changed.emit()

    def _flip_level(self):
        self.q.max_level = not self.q.max_level
        self.changed.emit()

    def _cycle_status(self, d):
        keys = list(STATUSES)
        i = keys.index(self.q.status) if self.q.status in keys else 0
        self.q.status = keys[(i + d) % len(keys)]
        self.changed.emit()

    def wheelEvent(self, e):
        if self.count_lbl.geometry().contains(e.position().toPoint()):
            step = 10 if e.angleDelta().y() > 0 else -10
            self.fetch_count[0] = max(10, min(100, self.fetch_count[0] + step))
            self.count_lbl.setText(self._count_text())
            self.changed.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(S.POPOVER_BG)
        p.drawRoundedRect(QRectF(self.rect()), S.z(5), S.z(5))
        p.end()


# ============================================================================ dialog
class _Frame(QWidget):
    """.frame: background rgba(0,0,0,opacity)."""

    def __init__(self, opacity: float, parent=None):
        super().__init__(parent)
        self.opacity = opacity

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, int(self.opacity * 255)))
        p.end()


class PoeDialog(QWidget):
    """Shared behaviour of the PoE Overlay style windows: the .frame background, no activation (the game keeps the
    focus), exclusion from screen capture, dragging by any point, closing on Esc / a click outside, synchronous
    resizing."""

    closed = Signal()

    def __init__(self, opacity: float = 0.8):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
                            | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.opacity = opacity
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.outer.setSizeConstraint(QVBoxLayout.SetFixedSize)     # the window always fits its contents exactly
        self.frame: _Frame | None = None
        self.dragged = False
        self._drag_from: tuple[QPoint, QPoint] | None = None
        self._shown_at = 0.0
        self._was: tuple[float, QRect] = (0.0, QRect())      # when the window changed and from which rectangle
        self._prev_lmb = False
        self._poll = QTimer(self)
        self._poll.setInterval(30)
        self._poll.timeout.connect(self._poll_close)
        QApplication.instance().installEventFilter(self)

    # --- construction ----------------------------------------------------------------
    def _new_frame(self) -> tuple[_Frame, QVBoxLayout]:
        if self.frame is not None:
            self.frame.hide()
            self.frame.setParent(None)
            self.frame.deleteLater()
        frame = self.frame = _Frame(self.opacity)
        fv = QVBoxLayout(frame)
        fv.setContentsMargins(0, 0, 0, 0)
        fv.setSpacing(0)
        self.outer.addWidget(frame)
        return frame, fv

    def refit(self) -> None:
        """Recalculate the layout synchronously (the contents of the sections change on the fly) and fit the window
        size without waiting for deferred LayoutRequests."""
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
        for w in self.findChildren(QWidget):
            w.updateGeometry()                 # resets the sizeHint cache of QWidgetItem
            if w.layout() is not None:
                w.layout().invalidate()
        self.layout().invalidate()
        self.layout().activate()
        self.adjustSize()

    def resizeEvent(self, e) -> None:
        """Qt resizes with a delay, so the screen edge is checked here, when the size is already known."""
        old = QRect(self.pos(), e.oldSize())
        super().resizeEvent(e)
        if self.isVisible() and old.isValid():
            self._was = time.monotonic(), old
        self.move(self._on_screen(self.pos()))

    MISS_S = 0.7

    def _outside(self, pos: QPoint) -> bool:
        """A click outside the window. Where the window was a moment ago, it is a miss, not a wish to close it."""
        when, old = self._was
        return not self.frameGeometry().contains(pos) and not (time.monotonic() - when < self.MISS_S and old.contains(pos))

    def _beside_tooltip(self, cursor: QPoint) -> QPoint:
        """A place next to the game's tooltip, not over it. The tooltip is centred on the item and sticks to the
        screen edge; the widest one is about 0.71 of the screen height. The window goes to the side with more room,
        always at the same height, so the eyes do not have to search for the price."""
        screen = QGuiApplication.screenAt(cursor) or QGuiApplication.primaryScreen()
        g = screen.geometry()
        tip_w = min(g.width(), int(g.height() * 0.71))
        tip_x = max(g.left(), min(cursor.x() - tip_w // 2, g.left() + g.width() - tip_w))
        gap = 8
        left_room, right_room = tip_x - g.left(), g.left() + g.width() - tip_x - tip_w
        x = tip_x - gap - self.width() if left_room >= right_room else tip_x + tip_w + gap
        return self._on_screen(QPoint(max(g.left(), x), g.top() + g.height() // 12))

    def _on_screen(self, pos: QPoint) -> QPoint:
        screen = QGuiApplication.screenAt(pos) or self.screen() or QGuiApplication.primaryScreen()
        g = screen.availableGeometry()
        return QPoint(max(g.left(), min(pos.x(), g.right() + 1 - self.width())),
                      max(g.top(), min(pos.y(), g.bottom() + 1 - self.height())))

    # --- showing / closing --------------------------------------------------------------
    def show_at(self, global_pos: QPoint) -> None:
        self.refit()
        self.move(self._beside_tooltip(global_pos))
        self.show()
        self.raise_()
        if IS_WINDOWS:
            self._apply_win_styles()
        self._shown_at = time.monotonic()
        self._poll.start()

    def _apply_win_styles(self):
        hwnd = int(self.winId())
        u = ctypes.windll.user32
        style = u.GetWindowLongW(hwnd, -20)
        u.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080)   # NOACTIVATE | TOOLWINDOW
        # 0x11: stay out of our own capture (and of screenshots), 0: an ordinary window
        u.SetWindowDisplayAffinity(hwnd, 0 if config.settings.dialog_in_screenshots else 0x11)

    def close_dialog(self):
        if self.isVisible():
            self._poll.stop()
            self.hide()
            self.closed.emit()

    def _poll_close(self):
        if not IS_WINDOWS:
            return
        u = ctypes.windll.user32
        if u.GetAsyncKeyState(0x1B) & 0x8000:                           # Esc
            self.close_dialog()
            return
        lmb = bool(u.GetAsyncKeyState(0x01) & 0x8000)
        if lmb and not self._prev_lmb and time.monotonic() - self._shown_at > 0.2:
            if self._outside(QCursor.pos()):
                self.close_dialog()
        self._prev_lmb = lmb

    # --- dragging by any point (appDrag) ---------------------------------------------
    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        t = e.type()
        if t not in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease):
            return False
        if not isinstance(obj, QWidget) or obj.window() is not self:
            return False
        if t == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
            self.dragged = False
            self._drag_from = (e.globalPosition().toPoint(), self.pos())
        elif t == QEvent.MouseMove and self._drag_from and e.buttons() & Qt.LeftButton:
            start, pos = self._drag_from
            delta = e.globalPosition().toPoint() - start
            if self.dragged or delta.manhattanLength() > 4:
                self.dragged = True
                self.move(pos + delta)
                return True
        elif t == QEvent.MouseButtonRelease:
            self._drag_from = None
            if self.dragged:
                QTimer.singleShot(0, lambda: setattr(self, "dragged", False))
        return False



class EvaluateDialog(PoeDialog):
    price_tag = Signal(float, str)
    query_changed = Signal()
    search_clicked = Signal()
    search_retry = Signal()
    refresh_clicked = Signal()
    impact_clicked = Signal()
    cancel_clicked = Signal()
    open_browser = Signal()
    open_rate_url = Signal()
    rate_currency_cycle = Signal(int)
    search_currency_cycle = Signal(int)
    options_changed = Signal()
    reset_clicked = Signal()

    def __init__(self, opacity: float = 0.8):
        super().__init__(opacity)
        self.search: SearchSection | None = None
        self.rate: ExchangeRateSection | None = None
        self.popover: OptionsPopover | None = None
        self.hint: QLabel | None = None

    def build(self, item: ParsedItem, q: QueryState, price: PriceResult | None, market: MarketService,
              rate_currency: str, searchable: bool, leagues: list[str], fetch_count: list[int],
              filter_note: tuple[str, bool] | None = None, mod_value=None) -> None:
        """The price and trade are at the top; below is only what can be included in the search. The item card is not
        repeated: the player already sees it in the game."""
        self.popover = None
        self.hint = None
        self.rarity_row: QueryLine | None = None
        self._rows: list[QueryLine] = []
        self.item, self.q = item, q
        frame, fv = self._new_frame()
        detail = QWidget()
        detail.setFixedWidth(S.z(S.DIALOG_W))
        dv = QVBoxLayout(detail)
        pad = S.z(S.DETAIL_PADDING)
        dv.setContentsMargins(pad, pad, pad, S.z(6))
        dv.setSpacing(0)
        kind = item.rarity_key

        # --- what is searched for: one row instead of the item header
        color = S.RARITY_COLORS.get(kind, S.RARITY_COLORS["normal"])
        titles = []
        if kind == "unique":
            titles.append(("name", item.name))
        if kind != "unique" or item.double_header:
            titles.append(("base_type", item.base_type))
        row = []
        for attr, text in titles:
            line = QueryLine([(text, color)], queryable=searchable, active=searchable and getattr(q, attr),
                             font_px=16, outline_color=color)
            line.toggled.connect(lambda on, a=attr: self._set(q, a, on))
            row.append(line)
        dv.addSpacing(S.z(4))
        title = _hcenter(*row, spacing=S.z(8))
        title.setContentsMargins(S.z(S.ICON_PX + 4), 0, S.z(S.ICON_PX + 4), 0)     # room for the options button
        dv.addLayout(title)
        dv.addSpacing(S.z(3))

        # --- price
        self.rate = None
        if price is not None and price.found:
            dv.addWidget(Separator(kind))
            self.rate = ExchangeRateSection(price, market, rate_currency, item.count)
            self.rate.currency_cycle.connect(self.rate_currency_cycle.emit)
            self.rate.open_url.connect(self.open_rate_url.emit)
            dv.addLayout(_hcenter(self.rate))
        self.search = None
        if searchable:
            dv.addWidget(Separator(kind))
            self.search = SearchSection()
            self.search.search_clicked.connect(self.search_clicked.emit)
            self.search.retry.connect(self.search_retry.emit)
            self.search.refresh_clicked.connect(self.refresh_clicked.emit)
            self.search.impact_clicked.connect(self.impact_clicked.emit)
            self.search.cancel_clicked.connect(self.cancel_clicked.emit)
            self.search.open_browser.connect(self.open_browser.emit)
            self.search.currency_cycle.connect(self.search_currency_cycle.emit)
            self.search.amount_selected.connect(self.price_tag.emit)
            dv.addWidget(self.search)

            # --- stats to search by
            filters: list[QWidget] = []

            def add(segments, active, outline, on_toggle, key="", value=None):
                # there are no sockets, but searching with sockets is possible
                ranged = bool(value) or key == "prop:rune_sockets"
                w = QueryLine(segments, active=active, outline_color=outline, checkbox=True,
                              bound=(lambda: _bound_text(*effective_bound(q, key, value))) if ranged else None)
                w.toggled.connect(on_toggle)
                w.key = key
                if ranged:
                    w.bound_changed.connect(lambda d, upper: self._wheel_bound(q, w, key, value, d, upper))
                    w.bound_reset.connect(lambda: self._reset_bound(q, w, key))
                    w.setToolTip(w.toolTip() + "\n" + tr("Wheel over the number: minimum. Shift + wheel: maximum. Middle click: reset"))
                filters.append(w)
            if item.rarity.lower() in RARITIES:
                self.rarity_row = self._make_rarity_row(q, item.rarity.lower())
                filters.append(self.rarity_row)
            if item.gem_level:
                add([(tr("Level: "), S.LIGHT_DARK_GREY), (str(item.gem_level), S.WHITE)], q.gem_level,
                    S.LIGHT_DARK_GREY, lambda on: self._set(q, "gem_level", on), "gem_level", item.gem_level)
            for pf in prop_filters(item):
                add([(f"{pf.label}: ", S.LIGHT_DARK_GREY), (f"{pf.value:g}", S.WHITE)], pf.id in q.props,
                    S.LIGHT_DARK_GREY, lambda on, k=pf.id: self._toggle_prop(q, k, on), f"prop:{pf.id}", pf.value)
            if item.item_level:
                add([(tr("Item Level: "), S.LIGHT_DARK_GREY), (str(item.item_level), S.WHITE)], q.item_level,
                    S.LIGHT_DARK_GREY, lambda on: self._set(q, "item_level", on), "ilvl", item.item_level)
            for ps in pseudo_stats(item):
                add([(f"Σ {ps.label}: ", S.LIGHT_DARK_GREY), (f"+{ps.value:g}", S.WHITE)], ps.id in q.pseudo,
                    S.LIGHT_DARK_GREY, lambda on, k=ps.id: self._toggle_pseudo(q, k, on), f"pseudo:{ps.id}", ps.value)
            for i, m in enumerate(item.mods):
                mc = S.MOD_COLORS.get(m.kind, S.PURPLE)
                add([(m.text.replace("\n", " "), mc)], i in q.mods, mc, lambda on, idx=i: self._toggle_mod(q, idx, on),
                    f"mod:{i}", mod_value(i) if mod_value else m.value)
            self._rows = filters
            if filters:
                dv.addWidget(Separator(kind))
                self.hint = _label("", S.LIGHT_DARK_GREY, px=12)
                self.hint.setWordWrap(True)
                self._hint_qss = self.hint.styleSheet()
                self._update_hint()
                dv.addWidget(self.hint)
                dv.addSpacing(S.z(3))
                dv.addWidget(self._filter_list(filters))
        if filter_note:                         # (text, the item is hidden by the filter)
            text, hidden = filter_note
            dv.addWidget(Separator(kind))
            note = _label(text, S.NEGATIVE if hidden else S.LIGHT_DARK_GREY, px=12)
            note.setWordWrap(True)
            note.setMaximumWidth(S.z(S.DIALOG_W - 2 * S.DETAIL_PADDING))
            dv.addWidget(note)
        fv.addWidget(detail)

        # options: .options { position: absolute; top: 3px; left: 3px }
        close = IconButton("close", parent=detail)
        close.move(S.z(S.DIALOG_W - S.ICON_PX - 3), S.z(3))
        close.raise_()
        close.clicked.connect(self.close_dialog)
        opt = IconButton("filter_list", parent=detail)
        opt.move(S.z(3), S.z(3))
        opt.raise_()
        opt.clicked.connect(lambda: self._toggle_popover(detail, opt, q, leagues, fetch_count))

        self.adjustSize()

    def _make_rarity_row(self, q: QueryState, own: str) -> QueryLine:
        """A click means only the item's own rarity; the wheel over the value on the right picks any other."""
        color = S.RARITY_COLORS[own]
        row = QueryLine([(tr("Rarity: "), S.LIGHT_DARK_GREY), (tr(own).capitalize(), color)], active=bool(q.rarity),
                        outline_color=color, checkbox=True,
                        bound=lambda: tr(q.rarity).capitalize() if q.rarity else tr("Any").lower())
        row.key = "rarity"
        row.setToolTip(row.toolTip() + "\n" + tr("Wheel over the value: another rarity. Middle click: reset"))
        keys = list(RARITIES)
        row.toggled.connect(lambda on: self._set_rarity(q, own if on else ""))
        row.bound_changed.connect(lambda d, _: self._set_rarity(q, keys[(keys.index(q.rarity) - d) % len(keys)]))
        row.bound_reset.connect(lambda: self._set_rarity(q, QueryState.default_for(self.item).rarity))
        return row

    def _set_rarity(self, q: QueryState, rarity: str) -> None:
        if q.rarity == rarity:
            return
        if self.popover is not None:             # it has the same setting, and its label is already out of date
            self.popover.deleteLater()
            self.popover = None
        self._set(q, "rarity", rarity)
        self.rarity_row.set_active(bool(rarity))

    def _filter_list(self, filters: list[QWidget]) -> QWidget:
        """Stats; if there are too many for the screen, they scroll while the price stays in view."""
        box = QWidget()
        bv = QVBoxLayout(box)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(0)
        for w in filters:
            bv.addWidget(w)
        need = sum(w.height() for w in filters)
        room = max(S.z(100), QGuiApplication.primaryScreen().availableGeometry().height() - S.z(430))
        if need <= room:
            return box
        area = QScrollArea()
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(box)
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setStyleSheet(SCROLL_QSS)
        area.setFixedHeight(room)
        return area

    def _update_hint(self, matched: tuple[int, int] = (0, 0)) -> None:
        q = self.q
        need, full = matched
        loose = q.auto and need < full
        for w in self._rows:                    # with "N of M" a ticked stat may not match: the checkbox must not mislead
            key = getattr(w, "key", "")
            w.set_loose(loose and w.active and key.startswith(("mod:", "pseudo:"))
                        and key not in {f"mod:{i}" for i in q.must})
        mode = tr({"-10%": "-10%", "exact": "same values or better", "rounded": "rounded down", "any": "any value"}[q.value_mode])
        if q.auto and full and not need:
            text = tr("No close match: price of any copy, stats ignored")
        elif q.auto and need < full:
            text = tr("No close match: items with at least {need} of {full} stats", need=need, full=full)
            # the list shows the cheapest combinations of stats, while the item has the others as well
            if need < full - 1:
                text += ". " + tr("Yours should cost more")
            if q.must & q.mods:
                text += ". " + tr("Filled boxes always match, dashed ones may be missing")
        elif q.auto and (q.mods or q.props or q.pseudo):
            text = tr("Similar items ({mode}). Untick what does not matter", mode=mode)
        elif q.mods or q.props or q.pseudo:
            text = tr("Searching with the ticked stats ({mode})", mode=mode)
        else:
            text = tr("Price ignores stats: tick the ones that matter")
        self.hint.setText(text)
        # this is not the price of this item but of similar, worse ones: it has to catch the eye
        self.hint.setStyleSheet(f"color: {S.NEGATIVE};" if q.auto and need < full else self._hint_qss)

    def refit(self) -> None:
        super().refit()
        if self.search is not None:
            self.search.hold()
        if self.hint is not None:                 # the explanation takes one line or two
            need = self.hint.heightForWidth(S.z(S.DIALOG_W - 2 * S.DETAIL_PADDING))
            self.hint.setMinimumHeight(max(self.hint.minimumHeight(), need))

    def show_matched(self, matched: tuple[int, int]) -> None:
        if self.hint is not None:
            self._update_hint(matched)

    def _wheel_bound(self, q: QueryState, row: QueryLine, key: str, value: float, d: int, upper: bool) -> None:
        upper = upper != (key in q.lower_better)      # for a harmful modifier the main bound is the upper one
        lo, hi = effective_bound(q, key, value)
        step = bound_step(value)
        if upper:
            hi = round((abs(value) if hi is None else hi) + (d * step if hi is not None else 0), 2)
            hi = max(hi, lo or 0)
        else:
            # the first step aligns to the grid: 73.8 -> 74 or 73
            start = abs(value) if lo is None else lo
            n = math.floor(start / step + 1e-6) + 1 if d > 0 else math.ceil(start / step - 1e-6) - 1
            lo = max(0, round(n * step, 2))
            if hi is not None:
                lo = min(lo, hi)
        q.bounds[key] = (lo, hi)
        self._bound_edited(q, row)

    def _reset_bound(self, q: QueryState, row: QueryLine, key: str) -> None:
        if q.bounds.pop(key, None) is not None:
            self._bound_edited(q, row)

    def _bound_edited(self, q: QueryState, row: QueryLine) -> None:
        if row.active:
            q.auto = False
            self._update_hint()
            self.query_changed.emit()
        else:                                   # changing the value means the stat matters
            row._toggle()
        row.update()

    def _options_changed(self) -> None:
        for w in self._rows:                    # the bounds depend on the value mode
            w.update()
        if self.rarity_row is not None:
            self.rarity_row.set_active(bool(self.q.rarity))
        if self.hint is not None:
            self._update_hint()
        self.options_changed.emit()

    def _toggle_prop(self, q: QueryState, key: str, on: bool) -> None:
        q.auto = False
        (q.props.add if on else q.props.discard)(key)
        self._update_hint()
        self.query_changed.emit()

    def _toggle_pseudo(self, q: QueryState, key: str, on: bool) -> None:
        q.auto = False
        (q.pseudo.add if on else q.pseudo.discard)(key)
        self._update_hint()
        self.query_changed.emit()

    def _toggle_popover(self, detail: QWidget, opt: QWidget, q, leagues, fetch_count):
        if self.popover is not None:
            self.popover.deleteLater()
            self.popover = None
            return
        pop = self.popover = OptionsPopover(q, leagues, fetch_count, parent=detail,
                                            req_level=self.item.required_level)
        pop.changed.connect(self._options_changed)
        pop.reset.connect(self.reset_clicked.emit)
        pop.move(S.z(3), opt.y() + opt.height())
        pop.show()
        pop.raise_()

    def _set(self, q: QueryState, attr: str, on: bool | str):
        setattr(q, attr, on)
        if attr == "item_level":                 # chosen by the user: no longer search without the level
            q.auto_level = False
        self.query_changed.emit()

    def _toggle_mod(self, q: QueryState, idx: int, on: bool):
        q.auto = False
        (q.mods.add if on else q.mods.discard)(idx)
        self._update_hint()
        self.query_changed.emit()

