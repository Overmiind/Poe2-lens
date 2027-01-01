"""Basic elements of the evaluation window (counterparts of PoE Overlay's Angular components):

    ItemHeader      <- app-item-frame-header    (left/middle/right sprites, the name in the rarity colour)
    Separator       <- app-item-frame-separator (220x2, a gradient by rarity)
    QueryLine       <- app-item-frame-query     (a clickable row: in/out of the search)
    CurrencyFrame   <- app-currency-frame       ("Label: 1.23 [img32]")
    IconButton      <- mat-icon                 (Material Icons)
    ProgressBar     <- mat-progress-bar         (indeterminate, primary #88f)
"""
from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

import config
from pricing.item_text import ParsedItem
from ui.evaluate import style as S

# ============================================================================ pixmaps
_pix_cache: dict[tuple[str, int], QPixmap] = {}


def header_pixmaps(kind: str, double: bool) -> tuple[QPixmap, QPixmap, QPixmap] | None:
    prefix = f"header-double-{kind}" if double else f"header-{kind}"
    base = config.ASSETS_DIR / "poe_overlay" / "item"
    out = []
    for part in ("left", "middle", "right"):
        key = (f"{prefix}-{part}", 0)
        pm = _pix_cache.get(key)
        if pm is None:
            pm = QPixmap(str(base / f"{prefix}-{part}.png"))
            _pix_cache[key] = pm
        if pm.isNull():
            return None
        out.append(pm)
    return out[0], out[1], out[2]


def currency_pixmap(currency_id: str, size: int) -> QPixmap:
    """Currency icon: assets/icons/<id>.png or .cache/icons/<id>.png (downloaded from poe.ninja), otherwise a
    procedural coin from ui/overlay_window.IconCache."""
    key = (currency_id, size)
    pm = _pix_cache.get(key)
    if pm is not None:
        return pm
    for p in (config.ICONS_DIR / f"{currency_id}.png", config.CACHE_DIR / "icons" / f"{currency_id}.png"):
        if p.exists():
            raw = QPixmap(str(p))
            if not raw.isNull():
                pm = raw.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                break
    if pm is None:
        from ui.overlay_window import ICONS
        pm = ICONS.get(currency_id if currency_id in ("exalted", "divine", "chaos") else "exalted", size)
    _pix_cache[key] = pm
    return pm


def item_pixmap(path: str) -> QPixmap:
    key = (path, -1)
    if key not in _pix_cache:
        _pix_cache[key] = QPixmap(str(config.ASSETS_DIR / "poe_overlay" / "item" / path))
    return _pix_cache[key]


# ============================================================================ helpers
def paint_query_active(p: QPainter, r: QRectF, color: str) -> None:
    """.query.active: background rgba(170,158,130,.3); outline 1px solid currentColor; radius 2px."""
    path = QPainterPath()
    path.addRoundedRect(r, S.z(2), S.z(2))
    p.fillPath(path, S.QUERY_ACTIVE_BG)
    p.setPen(QPen(QColor(color), 1))
    p.drawRect(r.adjusted(-0.5, -0.5, 0.5, 0.5))


class _Clickable(QWidget):
    clicked = Signal()

    def __init__(self, parent=None, clickable: bool = True):
        super().__init__(parent)
        self._clickable = clickable
        self._press: QPointF | None = None
        if clickable:
            self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, e):
        if self._clickable and e.button() == Qt.LeftButton:
            self._press = e.globalPosition()
            e.accept()
        else:
            e.ignore()

    def mouseReleaseEvent(self, e):
        # the dialog's eventFilter handles window dragging and sets window().dragged
        if self._clickable and self._press is not None and e.button() == Qt.LeftButton:
            if not getattr(self.window(), "dragged", False) and self.rect().contains(e.position().toPoint()):
                self.clicked.emit()
        self._press = None


# ============================================================================ header
class ItemHeader(QWidget):
    """Item header. The name and the base type are query elements (a click includes them in the search)."""

    name_toggled = Signal(bool)
    type_toggled = Signal(bool)

    def __init__(self, item: ParsedItem, queryable: bool, parent=None):
        super().__init__(parent)
        self.item = item
        self.kind = item.rarity_key
        self.double = item.double_header
        self.queryable = queryable
        self.name_active = False
        self.type_active = False
        self.font = S.fontin(S.HEADER_FONT_PX)
        self.color = S.RARITY_COLORS.get(self.kind, S.RARITY_COLORS["normal"])
        self.setFixedHeight(S.z(S.HEADER_DOUBLE_H if self.double else S.HEADER_H))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if queryable:
            self.setCursor(Qt.PointingHandCursor)
        self._press = None

    def _lines(self) -> list[tuple[str, str]]:
        if self.double:
            return [("name", self.item.name), ("type", self.item.base_type)]
        return [("type" if self.kind != "unique" else "name", self.item.name)]

    def _rects(self) -> list[tuple[str, QRectF]]:
        fm = QFontMetricsF(self.font)
        out = []
        for i, (key, text) in enumerate(self._lines()):
            y = S.z(7.23428) + i * S.z(22)
            w = fm.horizontalAdvance(text) + S.z(4)
            out.append((key, QRectF((self.width() - w) / 2, y - S.z(1), w, S.z(S.QUERY_LINE_H) + S.z(3))))
        return out

    def minimum_text_width(self) -> int:
        fm = QFontMetricsF(self.font)
        return int(max(fm.horizontalAdvance(t) for _, t in self._lines()) + 2 * S.z(S.HEADER_PAD_X) + 8)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        pms = header_pixmaps(self.kind, self.double)
        if pms:
            left, mid, right = pms
            sh = S.z(mid.height())
            # background: middle repeat-x (below), left/right on top at the edges
            p.drawTiledPixmap(QRectF(0, 0, w, h), mid.scaledToHeight(sh, Qt.SmoothTransformation))
            lw = S.z(left.width())
            p.drawPixmap(QRectF(0, 0, lw, sh), left, QRectF(left.rect()))
            p.drawPixmap(QRectF(w - S.z(right.width()), 0, S.z(right.width()), sh), right, QRectF(right.rect()))
        else:
            g = QLinearGradient(0, 0, 0, h)
            g.setColorAt(0, QColor(40, 34, 26))
            g.setColorAt(1, QColor(14, 12, 10))
            p.fillRect(self.rect(), g)
        p.setFont(self.font)
        for (key, text), (_, r) in zip(self._lines(), self._rects()):
            active = (key == "name" and self.name_active) or (key == "type" and self.type_active)
            if active:
                paint_query_active(p, r, self.color)
            p.setPen(QColor(self.color))
            p.drawText(r, Qt.AlignCenter, text)
        p.end()

    def mousePressEvent(self, e):
        self._press = e.globalPosition()
        e.accept()

    def mouseReleaseEvent(self, e):
        if self.queryable and self._press is not None and not getattr(self.window(), "dragged", False):
            for key, r in self._rects():
                if r.contains(e.position()):
                    if key == "name":
                        self.name_active = not self.name_active
                        self.name_toggled.emit(self.name_active)
                    else:
                        self.type_active = not self.type_active
                        self.type_toggled.emit(self.type_active)
                    self.update()
        self._press = None


# ============================================================================ separator
class Separator(QWidget):
    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.stops = S.SEPARATOR_GRADIENTS.get(kind, S.SEPARATOR_GRADIENTS["normal"])
        self.setFixedHeight(S.z(S.SEPARATOR_H + 2 * S.SEPARATOR_MARGIN))

    def paintEvent(self, _):
        p = QPainter(self)
        w = S.z(S.SEPARATOR_W)
        x = (self.width() - w) / 2
        g = QLinearGradient(x, 0, x + w, 0)
        for pos, r, gg, b, a in self.stops:
            g.setColorAt(pos, QColor(r, gg, b, int(a * 255)))
        p.fillRect(QRectF(x, S.z(S.SEPARATOR_MARGIN), w, S.z(S.SEPARATOR_H)), g)
        p.end()


# ============================================================================ query line
class QueryLine(_Clickable):
    """A centred row with coloured segments [(text, color)], line-height 17px."""

    toggled = Signal(bool)
    bound_changed = Signal(int, bool)         # wheel direction, whether to change the upper bound
    bound_reset = Signal()
    BOUND_W = 74

    def __init__(self, segments: list[tuple[str, str]], queryable: bool = True, active: bool = False,
                 font_px: float = S.BODY_FONT_PX, outline_color: str = S.LIGHT_DARK_GREY, parent=None,
                 checkbox: bool = False, bound: Callable[[], str] | None = None):
        super().__init__(parent, clickable=queryable)
        self.bound = bound                    # on the right, the value's bound ("≥ 74"), changed with the wheel
        self.checkbox = checkbox              # a checkbox on the left, text aligned to the left
        self.segments = segments
        self.active = active
        self.loose = False                    # ticked, but the listings found may lack it
        self.outline_color = outline_color
        self.font = S.fontin(font_px)
        fm = QFontMetricsF(self.font)
        self._text_w = sum(fm.horizontalAdvance(t) for t, _ in segments)
        # .query: line-height 17px, padding 0 2px, margin-bottom 2px
        self.setFixedHeight(S.z(S.QUERY_LINE_H) + S.z(2))
        if checkbox:
            self.setToolTip("".join(t for t, _ in segments))        # a long modifier is cut off with an ellipsis
        else:
            self.setMinimumWidth(int(self._text_w + S.z(8)))
        if queryable:
            self.clicked.connect(self._toggle)

    def _on_bound(self, pos) -> bool:
        return self.bound is not None and pos.x() >= self.width() - S.z(self.BOUND_W)

    def wheelEvent(self, e):
        if not self._on_bound(e.position()):
            e.ignore()                        # the rest of the row scrolls the list
            return
        # with Alt held, Qt reports the vertical wheel as horizontal
        d = e.angleDelta().y() or e.angleDelta().x()
        if d:
            self.bound_changed.emit(1 if d > 0 else -1, bool(e.modifiers() & Qt.ShiftModifier))
        e.accept()

    def mousePressEvent(self, e):
        if e.button() == Qt.MiddleButton and self._on_bound(e.position()):
            self.bound_reset.emit()
            e.accept()
            return
        super().mousePressEvent(e)

    def set_active(self, on: bool) -> None:
        self.active = on
        self.update()

    def set_loose(self, on: bool) -> None:
        self.loose = on
        self.update()

    def _toggle(self):
        self.active = not self.active
        self.toggled.emit(self.active)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(self.font)
        fm = QFontMetricsF(self.font)
        lh = S.z(S.QUERY_LINE_H)
        right = self.width() - (S.z(self.BOUND_W) if self.bound is not None else 0)
        x = S.z(26) if self.checkbox else (self.width() - self._text_w) / 2
        sure = self.active and not self.loose
        if sure:
            paint_query_active(p, QRectF(x - S.z(2), 0, min(self._text_w, right - x - S.z(4)) + S.z(4), lh),
                               self.outline_color)
        if self.checkbox:
            side = S.z(11)
            box = QRectF(S.z(8), (lh - side) / 2, side, side)
            p.setPen(QPen(QColor(self.outline_color), 1))
            p.setBrush(QColor(self.outline_color) if sure else Qt.NoBrush)
            p.drawRect(box)
            if self.active and self.loose:    # a dash instead of a tick: "preferred"
                p.fillRect(QRectF(box.x() + side * 0.2, box.center().y() - side * 0.12, side * 0.6, side * 0.24),
                           QColor(self.outline_color))
        base = (lh - fm.height()) / 2 + fm.ascent()
        for text, color in self.segments:
            p.setPen(QColor(color))
            if self.checkbox:
                text = fm.elidedText(text, Qt.ElideRight, max(0.0, right - x - S.z(4)))
            p.drawText(QPointF(x, base), text)
            x += fm.horizontalAdvance(text)
        if self.bound is not None:
            text = self.bound()
            p.setPen(QColor(S.WHITE if self.active else S.LIGHT_DARK_GREY))
            p.setOpacity(1.0 if self.active else 0.5)
            p.drawText(QPointF(self.width() - S.z(6) - fm.horizontalAdvance(text), base), text)
        p.end()


# ============================================================================ currency frame
class CurrencyFrame(_Clickable):
    """app-currency-frame: inline-flex, height/line-height 32px, .amount #c8c8c8, img 32px."""

    def __init__(self, label: str = "", amount: float | None = None, currency: str | None = None,
                 rng: tuple[float, float] | None = None, count: int | None = None, clickable: bool = False,
                 font_px: float = S.BODY_FONT_PX, parent=None):
        super().__init__(parent, clickable)
        self.font = S.fontin(font_px)
        self.set(label, amount, currency, rng, count)

    def set(self, label="", amount=None, currency=None, rng=None, count=None):
        self.parts: list[tuple[str, str]] = []
        if label:
            self.parts.append((f"{label}: ", S.LIGHT_DARK_GREY))
        if amount is not None:
            self.parts.append((f"{fmt2(amount)} ", S.LIGHT_GREY))
        if count:
            self.parts.append((f"{count:,} ", S.LIGHT_GREY))
        if rng is not None:
            self.parts.append((f"{fmt2(rng[0])} - {fmt2(rng[1])} ", S.LIGHT_GREY))
        self.currency = currency
        fm = QFontMetricsF(self.font)
        self._tw = sum(fm.horizontalAdvance(t) for t, _ in self.parts)
        img = S.z(S.CURRENCY_IMG) if currency else 0
        self.setFixedSize(QSize(int(self._tw + img + 1), S.z(S.CURRENCY_IMG)))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setFont(self.font)
        fm = QFontMetricsF(self.font)
        h = self.height()
        x = 0.0
        base = (h - fm.height()) / 2 + fm.ascent()
        for text, color in self.parts:
            p.setPen(QColor(color))
            p.drawText(QPointF(x, base), text)
            x += fm.horizontalAdvance(text)
        if self.currency:
            hov = self.property("hover_hl")
            img = S.z(S.CURRENCY_IMG)
            r = QRectF(x, 0, img, img)
            if hov:   # :hover .currency { background rgba(170,158,130,.3); outline 1px }
                p.fillRect(r, S.QUERY_ACTIVE_BG)
                p.setPen(QPen(QColor(S.LIGHT_DARK_GREY), 1))
                p.drawRect(r)
            p.drawPixmap(r.toRect(), currency_pixmap(self.currency, img))
        p.end()


def fmt2(v: float) -> str:
    """Angular number:'1.2-2' -> «1,234.50»."""
    return f"{v:,.2f}"


# ============================================================================ icon button
class IconButton(_Clickable):
    """mat-icon 24px; active: color #c8c8c8 + bg rgba(170,158,130,.3) + outline."""

    def __init__(self, icon: str, color: str = S.LIGHT_DARK_GREY, px: int = S.ICON_PX, parent=None,
                 clickable: bool = True):
        super().__init__(parent, clickable)
        self.icon = icon
        self.color = color
        self.active = False
        self.px = px
        self.setFixedSize(S.z(px), S.z(px))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        color = S.LIGHT_GREY if self.active else self.color
        if self.active:
            p.fillRect(r, S.QUERY_ACTIVE_BG)
            p.setPen(QPen(QColor(color), 1))
            p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))
        p.setPen(QColor(color))
        if S.has_material():
            p.setFont(S.material(self.px))
            p.drawText(r, Qt.AlignCenter, S.MI[self.icon])
        else:
            draw_icon_fallback(p, self.icon, r, QColor(color))
        p.end()


def draw_icon_fallback(p: QPainter, icon: str, r: QRectF, c: QColor) -> None:
    """Vector replacements if the Material Icons font is missing."""
    p.setPen(QPen(c, max(1.5, r.width() / 12)))
    cx, cy, s = r.center().x(), r.center().y(), r.width() * 0.32
    if icon == "filter_list":
        for i, k in enumerate((1.0, 0.65, 0.3)):
            p.drawLine(QPointF(cx - s * k, cy - s * 0.6 + i * s * 0.6), QPointF(cx + s * k, cy - s * 0.6 + i * s * 0.6))
    elif icon == "list":
        for i in range(3):
            p.drawLine(QPointF(cx - s, cy - s * 0.6 + i * s * 0.6), QPointF(cx + s, cy - s * 0.6 + i * s * 0.6))
    elif icon == "bar_chart":
        for i, hh in enumerate((0.6, 1.0, 0.4)):
            x = cx - s + i * s
            p.drawLine(QPointF(x, cy + s), QPointF(x, cy + s - 2 * s * hh))
    elif icon == "compare_arrows":
        p.drawLine(QPointF(cx - s, cy - s * 0.4), QPointF(cx + s, cy - s * 0.4))
        p.drawLine(QPointF(cx - s, cy + s * 0.4), QPointF(cx + s, cy + s * 0.4))
    elif icon.startswith("trending"):
        dy = {"trending_up": -s, "trending_down": s}.get(icon, 0)
        p.drawLine(QPointF(cx - s, cy - dy * 0.5), QPointF(cx + s, cy + dy * 0.5))
    elif icon.startswith("keyboard_arrow"):
        d = -1 if icon.endswith("left") else 1
        p.drawLine(QPointF(cx - d * s * 0.4, cy - s * 0.6), QPointF(cx + d * s * 0.4, cy))
        p.drawLine(QPointF(cx + d * s * 0.4, cy), QPointF(cx - d * s * 0.4, cy + s * 0.6))


# ============================================================================ progress
class ProgressBar(QWidget):
    """mat-progress-bar: 4px, primary #88f, a transparent buffer. mode: indeterminate | determinate."""

    def __init__(self, parent=None, indeterminate: bool = True):
        super().__init__(parent)
        self.indeterminate = indeterminate
        self.value = 0.0
        self.setFixedHeight(S.z(4))
        self._t0 = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self.update)

    def showEvent(self, e):
        if self.indeterminate:
            self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        c = QColor(S.PURPLE)
        if not self.indeterminate:
            p.fillRect(QRectF(0, 0, w * self.value / 100, h), c)
        else:
            # two "waves" as in MDC linear-progress (a period of 2 s)
            t = ((time.monotonic() - self._t0) % 2.0) / 2.0
            for start, length, delay in ((-0.35, 0.9, 0.0), (-1.0, 0.6, 0.4)):
                tt = (t + delay) % 1.0
                x1 = (start + tt * 1.6) * w
                p.fillRect(QRectF(x1, 0, length * w * (0.4 + tt * 0.6), h), c)
        p.end()
