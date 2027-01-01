"""A transparent click-through overlay above the PoE2 client area.

* Window: Frameless + StaysOnTop + Tool + WindowTransparentForInput + DoesNotAcceptFocus, WA_TranslucentBackground. In
  addition, WinAPI sets WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE and
  ``SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)``: the overlay does not get into our own screen capture (nor into
  an OBS/Discord stream).
* All modules draw in client area coordinates in physical pixels; the painter is scaled by 1/devicePixelRatio, so DPI of
  125–200% works.
* Layers by module: every module replaces only its own layer; a layer goes out by TTL.
* Redrawing happens only when the data changes (+ a 30 Hz timer for the pulsing highlight while there are gold frames),
  so the GUI thread is almost idle.
"""
from __future__ import annotations

import ctypes
import math
import sys
import time
from functools import lru_cache

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Slot
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QGuiApplication, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QWidget

import config
from core.geometry import Rect
from ui.draw_items import Badge, DebugRect, FrameBox, Grid, ModuleOutput, PriceList
from ui.styles import FONT_FAMILY

IS_WINDOWS = sys.platform == "win32"


# --- currency icons ------------------------------------------------------------
class IconCache:
    """A PNG from assets/icons/<name>.png (see tools/fetch_assets.py), or a procedural "coin" if there is no file."""

    COLORS = {"exalted": ("#E9E2D0", "#8C7A55", "E"), "divine": ("#F6E7A6", "#B08A2E", "D"),
              "chaos": ("#E8B36A", "#9A5A1C", "C")}

    def __init__(self):
        self._cache: dict[tuple[str, int], QPixmap] = {}

    def get(self, name: str, size: int) -> QPixmap | None:
        if name == "none":
            return None
        key = (name, size)
        pm = self._cache.get(key)
        if pm is None:
            path = config.ICONS_DIR / f"{name}.png"
            pm = QPixmap(str(path)) if path.exists() else QPixmap()
            if pm.isNull():
                pm = self._procedural(name, size)
            else:
                pm = pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self._cache[key] = pm
        return pm

    def _procedural(self, name: str, size: int) -> QPixmap:
        light, dark, letter = self.COLORS.get(name, ("#DDD", "#777", "?"))
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        g = QRadialGradient(QPointF(size * 0.35, size * 0.35), size * 0.7)
        g.setColorAt(0, QColor(light))
        g.setColorAt(1, QColor(dark))
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor("#2A2014"), max(1, size // 12)))
        p.drawEllipse(QRectF(1, 1, size - 2, size - 2))
        f = QFont("Georgia")
        f.setPixelSize(int(size * 0.55))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#2A2014"))
        p.drawText(QRect(0, 0, size, size), Qt.AlignCenter, letter)
        p.end()
        return pm


ICONS = IconCache()


def _qrect(r: Rect) -> QRectF:
    return QRectF(r.x, r.y, r.w, r.h)


@lru_cache(maxsize=32)
def _badge_font(px: int) -> tuple[QFont, QFontMetrics]:
    """One QFont/QFontMetrics per size, created once and not for every badge in a frame."""
    font = QFont()
    font.setFamilies([f.strip() for f in FONT_FAMILY.split(",")])
    font.setPixelSize(px)
    font.setBold(True)
    return font, QFontMetrics(font)


def paint_badge(p: QPainter, b: Badge, pulse: float = 0.0) -> QRectF:
    """Draws the badge "[icon] 14.0 Ex". Returns the rectangle it takes."""
    font, fm = _badge_font(b.font_px)
    pad_x, pad_y = max(4, b.font_px // 3), max(2, b.font_px // 6)
    icon_sz = int(b.font_px * 1.15) if b.icon != "none" else 0
    gap = pad_x // 2 if icon_sz else 0
    tw = fm.horizontalAdvance(b.text)
    w = pad_x * 2 + icon_sz + gap + tw
    h = max(fm.height(), icon_sz) + pad_y * 2
    if b.align == "right-center":
        x, y = b.x - w, b.y - h / 2
    elif b.align == "left-bottom":
        x, y = b.x, b.y - h
    elif b.align == "center-top":
        x, y = b.x - w / 2, b.y
    else:  # left-center
        x, y = b.x, b.y - h / 2
    r = QRectF(x, y, w, h)
    radius = h * 0.28

    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    grad = QLinearGradient(r.topLeft(), r.bottomLeft())
    grad.setColorAt(0, QColor(34, 27, 19, 238))
    grad.setColorAt(1, QColor(12, 9, 6, 238))
    p.fillPath(path, QBrush(grad))
    border = QColor(config.COLOR_GOLD) if b.highlight else QColor(122, 97, 54, 230)
    if b.highlight:
        border.setAlphaF(0.75 + 0.25 * pulse)
    p.setPen(QPen(border, 1.6 if b.highlight else 1.0))
    p.drawPath(path)

    if icon_sz:
        pm = ICONS.get(b.icon, icon_sz)
        if pm:
            p.drawPixmap(QPoint(int(x + pad_x), int(y + (h - icon_sz) / 2)), pm)
    p.setFont(font)
    color = QColor(config.COLOR_GOLD if b.highlight else config.COLOR_TEXT)
    if b.dim:
        color.setAlpha(150)
    p.setPen(color)
    p.drawText(QRectF(x + pad_x + icon_sz + gap, y, tw + 2, h), Qt.AlignVCenter | Qt.AlignLeft, b.text)
    return r


def paint_frame(p: QPainter, f: FrameBox, pulse: float = 0.0) -> None:
    r = _qrect(f.rect)
    color = QColor(f.color)
    if f.glow:
        # the "glow": several concentric outlines with decreasing opacity
        for i in range(6, 0, -1):
            c = QColor(color)
            c.setAlphaF(min(1.0, (0.05 + 0.03 * pulse) * (7 - i)))
            p.setPen(QPen(c, f.width + i * 2))
            p.drawRoundedRect(r, f.radius + i, f.radius + i)
    p.setPen(QPen(color, f.width))
    p.drawRoundedRect(r, f.radius, f.radius)


def paint_price_list(p: QPainter, b: PriceList) -> QRectF:
    """An "item, price" table under a title. Returns the rectangle it takes."""
    font, fm = _badge_font(b.font_px)
    head, hm = _badge_font(round(b.font_px * 1.25))
    pad, line, icon = b.font_px * 0.8, fm.height() * 1.35, int(b.font_px * 1.15)
    name_w = max((fm.horizontalAdvance(n) for n, _v, _i in b.rows), default=0)
    value_w = max((fm.horizontalAdvance(v) for _n, v, _i in b.rows), default=0)
    w = max(name_w + pad * 1.5 + icon + pad * 0.5 + value_w, hm.horizontalAdvance(b.title),
            *(fm.horizontalAdvance(n) for n in b.notes), 0) + 2 * pad
    top = hm.height() + pad * 0.6
    h = 2 * pad + top + line * (len(b.rows) + len(b.notes))
    r = QRectF(b.x, b.y, w, h)
    p.setPen(QPen(QColor(122, 97, 54, 230), 1))
    p.setBrush(QColor(12, 9, 6, 236))
    p.drawRoundedRect(r, 6, 6)
    p.setBrush(Qt.NoBrush)
    x, y = b.x + pad, b.y + pad
    p.setFont(head)
    p.setPen(QColor(config.COLOR_GOLD))
    p.drawText(QRectF(x, y, w, hm.height()), Qt.AlignVCenter | Qt.AlignLeft, b.title)
    y += top
    p.setFont(font)
    for name, value, cur in b.rows:
        p.setPen(QColor(config.COLOR_TEXT))
        p.drawText(QRectF(x, y, w, line), Qt.AlignVCenter | Qt.AlignLeft, name)
        vx = r.right() - pad - value_w
        pm = ICONS.get(cur, icon) if cur != "none" else None
        if pm:
            p.drawPixmap(QPoint(int(vx - icon - pad * 0.5), int(y + (line - icon) / 2)), pm)
        p.drawText(QRectF(vx, y, value_w + 2, line), Qt.AlignVCenter | Qt.AlignLeft, value)
        y += line
    p.setPen(QColor(config.COLOR_GOLD_DIM))
    for note in b.notes:
        p.drawText(QRectF(x, y, w, line), Qt.AlignVCenter | Qt.AlignLeft, note)
        y += line
    return r


def paint_grid(p: QPainter, g: Grid) -> None:
    r = _qrect(g.rect)
    p.fillRect(r, QColor(0, 0, 0, 40))
    line = QColor(g.color)
    line.setAlpha(140)
    p.setPen(QPen(line, 1))
    cw, ch = r.width() / g.cols, r.height() / g.rows
    for i in range(1, g.cols):
        p.drawLine(QPointF(r.x() + i * cw, r.y()), QPointF(r.x() + i * cw, r.bottom()))
    for j in range(1, g.rows):
        p.drawLine(QPointF(r.x(), r.y() + j * ch), QPointF(r.right(), r.y() + j * ch))
    p.setPen(QPen(QColor(g.outline), 2))
    p.drawRect(r)
    if g.label:
        f = QFont("Segoe UI")
        f.setPixelSize(14)
        f.setBold(True)
        p.setFont(f)
        tw = QFontMetrics(f).horizontalAdvance(g.label) + 12
        p.fillRect(QRectF(r.x(), r.y() - 22, tw, 20), QColor(20, 16, 12, 220))
        p.setPen(QColor(config.COLOR_GOLD))
        p.drawText(QRectF(r.x(), r.y() - 22, tw, 20), Qt.AlignCenter, g.label)


class OverlayWindow(QWidget):
    def __init__(self, debug: bool = False):
        super().__init__(None)
        self.debug = debug
        self.setWindowTitle("PoE2 Overlay")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
                            | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._layers: dict[str, ModuleOutput] = {}
        self._game_rect: Rect | None = None
        self.suppressed = False              # "hide all" by hotkey: the game's focus does not bring the window back
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(33)
        self._pulse_timer.timeout.connect(self.update)
        self._ttl_timer = QTimer(self)       # when the nearest layer goes out: a redraw does not happen by itself
        self._ttl_timer.setSingleShot(True)
        self._ttl_timer.timeout.connect(self._refresh)
        self._t0 = time.monotonic()

    # --- WinAPI specifics ------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        if IS_WINDOWS:
            self._apply_win_styles()

    def _apply_win_styles(self) -> None:
        hwnd = int(self.winId())
        user32 = ctypes.windll.user32
        GWL_EXSTYLE = -20
        WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x00080000, 0x00000020
        WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW = 0x08000000, 0x00000080
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                              style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        # Windows takes a monitor-sized window for a full-screen program and hides the taskbar under it, even when the
        # game is no longer active; this window property turns that behaviour off
        user32.SetPropW(ctypes.c_void_p(hwnd), "NonRudeHWND", ctypes.c_void_p(1))
        WDA_EXCLUDEFROMCAPTURE = 0x11     # Windows 10 2004+
        if not user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
            user32.SetWindowDisplayAffinity(hwnd, 0x01)   # WDA_MONITOR: at least we stay out of BitBlt

    # --- geometry -----------------------------------------------------------
    @Slot(object)
    def set_game_rect(self, r: Rect | None) -> None:
        """r is the client area of the game in physical screen pixels."""
        if r is None:
            self.hide()
            return
        if r != self._game_rect:
            self._game_rect = r
            self.setGeometry(physical_to_logical(r))
        if not self.isVisible():
            self.show()

    @Slot(bool)
    def set_game_focused(self, focused: bool) -> None:
        if self.suppressed:
            self.hide()
        elif config.settings.hide_when_game_unfocused:
            self.setVisible(focused and self._game_rect is not None)

    # --- data ----------------------------------------------------------------
    @Slot(object)
    def apply_output(self, out: ModuleOutput) -> None:
        if out.items:
            self._layers[out.module] = out
        else:
            self._layers.pop(out.module, None)
        self._refresh()

    def clear_module(self, module: str) -> None:
        if self._layers.pop(module, None) is not None:
            self._refresh()

    def _refresh(self) -> None:
        """Layers changed or went out: redraw and set the timers for what is left."""
        self._layers = {k: v for k, v in self._layers.items() if not v.expired}
        has_glow = any(isinstance(i, FrameBox) and i.glow for o in self._layers.values() for i in o.items)
        if has_glow and not self._pulse_timer.isActive():
            self._pulse_timer.start()
        elif not has_glow and self._pulse_timer.isActive():
            self._pulse_timer.stop()
        if self._layers:
            left = min(o.created + o.ttl_s for o in self._layers.values()) - time.monotonic()
            self._ttl_timer.start(max(0, int(left * 1000)) + 20)
        else:
            self._ttl_timer.stop()
        self.update()

    # --- rendering -------------------------------------------------------------
    def paintEvent(self, _e) -> None:
        expired = [k for k, v in self._layers.items() if v.expired]
        for k in expired:
            del self._layers[k]
        if not self._layers:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        dpr = self.devicePixelRatioF()
        p.scale(1.0 / dpr, 1.0 / dpr)
        pulse = 0.5 + 0.5 * math.sin((time.monotonic() - self._t0) * 4.0)
        # order: debug -> grid -> frames -> badges (badges are always on top)
        for kind in (DebugRect, Grid, FrameBox, Badge, PriceList):
            for out in self._layers.values():
                for item in out.items:
                    if not isinstance(item, kind):
                        continue
                    if kind is DebugRect:
                        if self.debug:
                            self._paint_debug(p, item)
                    elif kind is Grid:
                        paint_grid(p, item)
                    elif kind is FrameBox:
                        paint_frame(p, item, pulse)
                    elif kind is PriceList:
                        paint_price_list(p, item)
                    else:
                        paint_badge(p, item, pulse)
        p.end()

    @staticmethod
    def _paint_debug(p: QPainter, d: DebugRect) -> None:
        c = QColor(d.color)
        fill = QColor(c)
        fill.setAlpha(35)
        p.fillRect(_qrect(d.rect), fill)
        c.setAlpha(200)
        p.setPen(QPen(c, 1.5, Qt.DashLine))
        p.drawRect(_qrect(d.rect))
        if d.label:
            f = QFont("Consolas")
            f.setPixelSize(12)
            p.setFont(f)
            p.fillRect(QRectF(d.rect.x, d.rect.y - 16, QFontMetrics(f).horizontalAdvance(d.label) + 6, 16),
                       QColor(0, 0, 0, 170))
            p.setPen(QColor("#FF8080"))
            p.drawText(QPointF(d.rect.x + 3, d.rect.y - 4), d.label)


def physical_to_logical(r: Rect) -> QRect:
    """Physical screen pixels -> logical Qt coordinates.

    In Qt6 on Windows a screen's topLeft() matches the native coordinates, while sizes are divided by devicePixelRatio,
    so the conversion is relative to the screen origin.
    """
    cx, cy = r.center
    for screen in QGuiApplication.screens():
        g = screen.geometry()
        dpr = screen.devicePixelRatio()
        native_w, native_h = g.width() * dpr, g.height() * dpr
        if g.x() <= cx < g.x() + native_w and g.y() <= cy < g.y() + native_h:
            return QRect(int(g.x() + (r.x - g.x()) / dpr), int(g.y() + (r.y - g.y()) / dpr),
                         int(math.ceil(r.w / dpr)), int(math.ceil(r.h / dpr)))
    return QRect(r.x, r.y, r.w, r.h)
