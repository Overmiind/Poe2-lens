"""Charts of the evaluation window (a replacement for PoE Overlay's ngx-charts, drawn with QPainter).

* ``RateAreaChart``: ngx-charts-area-chart, 110x40, no axes or grid, colour nightLights[0], fill opacity 0.8,
  curveNatural (a natural spline).
* ``SearchBarChart``: ngx-charts-bar-vertical, 396x200, an X axis with (white) labels, no Y axis, barPadding 4,
  roundEdges, colours in nightLights order, a tooltip with the value and the average, labels "12*", "12**", "12***" for
  groups with "hidden" listings (like format() in PoE Overlay).
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from pricing.trade_api import Group
from ui.evaluate import style as S


def natural_spline(points: list[QPointF]) -> QPainterPath:
    """d3.curveNatural: a cubic natural spline through all points."""
    path = QPainterPath()
    n = len(points)
    if n == 0:
        return path
    path.moveTo(points[0])
    if n < 3:
        for pt in points[1:]:
            path.lineTo(pt)
        return path

    def ctrl(vals: list[float]) -> tuple[list[float], list[float]]:
        m = len(vals) - 1
        a, b, r = [0.0] * m, [0.0] * m, [0.0] * m
        a[0], b[0], r[0] = 0.0, 2.0, vals[0] + 2 * vals[1]
        for i in range(1, m - 1):
            a[i], b[i], r[i] = 1.0, 4.0, 4 * vals[i] + 2 * vals[i + 1]
        a[m - 1], b[m - 1], r[m - 1] = 2.0, 7.0, 8 * vals[m - 1] + vals[m]
        for i in range(1, m):
            k = a[i] / b[i - 1]
            b[i] -= k
            r[i] -= k * r[i - 1]
        c1 = [0.0] * m
        c1[m - 1] = r[m - 1] / b[m - 1]
        for i in range(m - 2, -1, -1):
            c1[i] = (r[i] - c1[i + 1]) / b[i]
        c2 = [0.0] * m
        c2[m - 1] = (vals[m] + c1[m - 1]) / 2
        for i in range(m - 1):
            c2[i] = 2 * vals[i + 1] - c1[i + 1]
        return c1, c2

    xs1, xs2 = ctrl([p.x() for p in points])
    ys1, ys2 = ctrl([p.y() for p in points])
    for i in range(n - 1):
        path.cubicTo(QPointF(xs1[i], ys1[i]), QPointF(xs2[i], ys2[i]), points[i + 1])
    return path


class RateAreaChart(QWidget):
    def __init__(self, values: list[float], parent=None):
        super().__init__(parent)
        self.values = values
        self.setFixedSize(S.z(S.RATE_CHART_W), S.z(S.RATE_CHART_H))
        self.setVisible(len(values) >= 2)
        if values:
            self.setToolTip("\n".join(f"{('now' if i == len(values) - 1 else f'-{len(values) - 1 - i} d')}: "
                                      f"{v:,.2f}" for i, v in enumerate(values)))

    def paintEvent(self, _):
        if len(self.values) < 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        lo, hi = min(self.values) * 0.9, max(self.values) * 1.1     # yScaleMin/Max as in PoE Overlay
        span = (hi - lo) or 1.0
        pts = [QPointF(i * (w - 1) / (len(self.values) - 1), h - (v - lo) / span * h)
               for i, v in enumerate(self.values)]
        line = natural_spline(pts)
        area = QPainterPath(line)
        area.lineTo(QPointF(w - 1, h))
        area.lineTo(QPointF(0, h))
        area.closeSubpath()
        c = QColor(S.NIGHT_LIGHTS[0])
        fill = QColor(c)
        fill.setAlphaF(S.AREA_OPACITY)
        p.fillPath(area, fill)
        p.setPen(QPen(c, 1.5))
        p.drawPath(line)
        p.end()


class SearchBarChart(QWidget):
    amount_selected = Signal(float)

    MARGIN_TOP, MARGIN_SIDE, AXIS_H = 10, 10, 24

    def __init__(self, groups: list[Group], means: dict[float, float] | None = None, parent=None):
        super().__init__(parent)
        self.groups = groups
        self.means = means or {}
        self.font = S.roboto(11)
        self.setFixedSize(S.z(S.SEARCH_CHART_W), S.z(S.SEARCH_CHART_H))
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self._bars: list[tuple[QRectF, Group]] = []

    @staticmethod
    def label(g: Group) -> str:
        v = f"{g.value:g}"
        length = g.count
        if g.hidden >= length * 0.75:
            return v + "***"
        if g.hidden >= length * 0.5:
            return v + "**"
        if g.hidden >= length * 0.25:
            return v + "*"
        return v

    def _layout(self) -> None:
        self._bars = []
        n = len(self.groups)
        if not n:
            return
        x0, x1 = S.z(self.MARGIN_SIDE), self.width() - S.z(self.MARGIN_SIDE)
        top, bottom = S.z(self.MARGIN_TOP), self.height() - S.z(self.AXIS_H)
        band = (x1 - x0) / n
        pad = min(S.z(4), band * 0.3)
        vmax = max(g.count for g in self.groups) or 1
        # roundDomains: the top of the axis is rounded to a "nice" number
        nice = _nice_ceil(vmax)
        for i, g in enumerate(self.groups):
            hgt = (bottom - top) * g.count / nice
            self._bars.append((QRectF(x0 + i * band + pad / 2, bottom - hgt, band - pad, hgt), g))

    def paintEvent(self, _):
        self._layout()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self.font)
        fm = QFontMetricsF(self.font)
        bottom = self.height() - S.z(self.AXIS_H)
        # X axis labels: if they do not fit, show every second/third one (like trimTicks in ngx)
        band = self._bars[0][0].width() + S.z(4) if self._bars else 1
        widest = max((fm.horizontalAdvance(self.label(g)) for _, g in self._bars), default=0)
        step = max(1, int(widest // max(1, band)) + 1)
        for i, (r, g) in enumerate(self._bars):
            color = QColor(S.NIGHT_LIGHTS[i % len(S.NIGHT_LIGHTS)])
            p.fillPath(_top_rounded(r, min(S.z(5), r.width() / 2, r.height())), color)
            if i % step == 0:
                p.setPen(QColor(S.WHITE))
                text = self.label(g)
                tw = fm.horizontalAdvance(text)
                p.drawText(QPointF(r.center().x() - tw / 2, bottom + S.z(6) + fm.ascent()), text)
        p.end()

    def mouseMoveEvent(self, e):
        for r, g in self._bars:
            if r.adjusted(-2, -200, 2, 0).contains(e.position()):
                hidden = f" (+{g.hidden})" if g.hidden else ""
                mean = self.means.get(g.value, g.value)
                QToolTip.showText(e.globalPosition().toPoint(), f"{g.count}{hidden}\n{mean:g}", self)
                return
        QToolTip.hideText()

    def mouseReleaseEvent(self, e):
        for r, g in self._bars:
            if r.adjusted(-2, -200, 2, 0).contains(e.position()):
                self.amount_selected.emit(g.value)
                return


def _top_rounded(r: QRectF, rad: float) -> QPainterPath:
    """roundEdges in ngx-charts rounds only the top corners of a column."""
    path = QPainterPath()
    path.moveTo(r.left(), r.bottom())
    path.lineTo(r.left(), r.top() + rad)
    path.quadTo(r.left(), r.top(), r.left() + rad, r.top())
    path.lineTo(r.right() - rad, r.top())
    path.quadTo(r.right(), r.top(), r.right(), r.top() + rad)
    path.lineTo(r.right(), r.bottom())
    path.closeSubpath()
    return path


def _nice_ceil(v: float) -> float:
    if v <= 5:
        return float(v)
    for step in (2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if v <= step * 5:
            return float(-(-v // step) * step)
    return float(v)
