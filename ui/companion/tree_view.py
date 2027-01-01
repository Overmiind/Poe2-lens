"""The build's passive tree: the whole PoE2 tree with the build's nodes highlighted (gold is the tree, blue/red are
weapon set points 1/2, lilac is the ascendancy in the centre); key passives are numbered in the author's order. Wheel
zooms, dragging pans, a double click fits the tree, hovering shows the description.

Links and nodes that are not highlighted are collected into a QPainterPath once (nodes, once per zoom level), so
dragging only shifts ready-made paths.
"""
from __future__ import annotations

import html
import logging
import math
import threading

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QToolTip, QVBoxLayout, QWidget

import config
from companion import data
from ui.companion import theme

log = logging.getLogger(__name__)

COL = {"main": "#f0c766", "set1": "#6fb7ff", "set2": "#ff8466", "asc": "#e6b3ff"}
R = {"small": 22, "attr": 20, "notable": 40, "keystone": 56, "jewel": 34, "ascstart": 30}
ASC_FIT = 1250.0
BIG = ("notable", "keystone", "jewel")
SHEET_FILE = config.CACHE_DIR / "companion" / "passive_icons.webp"


class _Sheet(QObject):
    """Passive icons from the Mobalytics CDN sprite (webp, ~4.5 MB; ~90 MB unpacked in memory).

    The sprite is downloaded once to .cache. Only the icons of highlighted nodes are cut out of it (dozens of 88×88
    ones), and the sprite itself is unloaded right away, so the overlay's memory does not grow.
    """

    downloaded = Signal()
    _inst: "_Sheet | None" = None

    def __init__(self):
        super().__init__()
        self.icons: dict[int, QImage] = {}
        self.loading = False
        self.waiting: list = []
        self.downloaded.connect(self._flush)

    @classmethod
    def get(cls) -> "_Sheet":
        if cls._inst is None:
            cls._inst = _Sheet()
        return cls._inst

    def request(self, tree: dict, ids, on_ready) -> None:
        """Icons of the nodes ids; on_ready() is called when they are cut out (at once or after the download)."""
        want = [i for i in ids if i not in self.icons and (tree["byId"].get(i) or {}).get("ic")
                and tree["byId"][i].get("k") in BIG]
        if not want:
            return
        if SHEET_FILE.exists():
            self._crop(tree, want)
            on_ready()
            return
        self.waiting.append((tree, want, on_ready))
        url = tree.get("iconSheet", "")
        if self.loading or not url:
            return
        self.loading = True

        def run():
            try:
                import httpx
                r = httpx.get(url, timeout=30, follow_redirects=True)
                r.raise_for_status()
                SHEET_FILE.parent.mkdir(parents=True, exist_ok=True)
                SHEET_FILE.write_bytes(r.content)
            except Exception as exc:          # the network is optional: the tree is drawn without icons too
                log.info("passive icon sheet not downloaded: %s", exc)
            finally:
                self.loading = False
                self.downloaded.emit()

        threading.Thread(target=run, name="tree-icons", daemon=True).start()

    def _crop(self, tree: dict, ids) -> None:
        img = QImage(str(SHEET_FILE))
        if img.isNull():
            return
        for i in ids:
            x, y, w, h = tree["byId"][i]["ic"]
            self.icons[i] = img.copy(x, y, w, h)

    def _flush(self) -> None:
        waiting, self.waiting = self.waiting, []
        if not SHEET_FILE.exists():
            return
        for tree, want, on_ready in waiting:
            self._crop(tree, want)
            try:
                on_ready()
            except RuntimeError:            # the widget is already deleted
                pass


class TreeCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumHeight(220)
        self.t = data.passive_tree()
        self.v: dict | None = None
        self.state: dict[int, str] = {}
        self.pos: dict[int, tuple[float, float]] = {}
        self.asc_id: int | None = None
        self.asc_k = 1.0
        self.order: dict[int, int] = {}
        self.asc_order: dict[int, int] = {}
        self.view = [0.0, 0.0, 0.02]                  # centre x, y and the scale
        self._drag = None
        self._touched = False                         # the user has panned or zoomed: do not fit automatically
        self._edges: QPainterPath | None = None
        self._lit: dict[str, QPainterPath] = {}
        self._nodes_cache: tuple[float, QPainterPath, QPainterPath] | None = None

    # --- data --------------------------------------------------------------------------------
    def show_variant(self, v: dict | None, asc_name: str = "") -> None:
        self.v = v
        if not self.t:
            self.update()
            return
        a = ((v or {}).get("tree") or {}).get("alloc") or {}
        t = self.t
        st: dict[int, str] = {}
        for i in a.get("main") or []:
            n = t["byId"].get(i)
            st[i] = "asc" if n and n.get("asc") is not None else "main"
        for key in ("set1", "set2", "asc"):
            for i in a.get(key) or []:
                st[i] = key
        self.state = st
        asc_id = next((t["byId"][i].get("asc") for i, s in st.items() if s == "asc" and i in t["byId"]), None)
        if asc_id is None and asc_name:
            asc_id = next((int(k) for k, n in (t.get("ascNames") or {}).items() if n.lower() == asc_name.lower()), None)
        self.asc_id = asc_id
        self.pos = {}
        if asc_id is not None:
            nodes = [n for n in t["nodes"] if n.get("asc") == asc_id]
            xs, ys = [n["x"] for n in nodes], [n["y"] for n in nodes]
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            half = max([1.0] + [math.hypot(n["x"] - cx, n["y"] - cy) for n in nodes])
            self.asc_k = min(1.6, ASC_FIT * 0.85 / half)
            for n in nodes:
                self.pos[n["id"]] = ((n["x"] - cx) * self.asc_k, (n["y"] - cy) * self.asc_k)
            if "asc" in st.values():           # the ascendancy's start node, so that the branches connect
                for n in nodes:
                    if n.get("k") == "ascstart" and n["id"] not in st:
                        st[n["id"]] = "asc"
        tree = (v or {}).get("tree") or {}
        self.order, self.asc_order = {}, {}
        for n in tree.get("notables") or []:
            i = n.get("id")
            if i is not None and i in t["byId"] and t["byId"][i].get("asc") is None and i not in self.order:
                self.order[i] = len(self.order) + 1
        for n in tree.get("ascendancy") or []:
            i = n.get("id")
            if i is not None and i not in self.asc_order:
                self.asc_order[i] = len(self.asc_order) + 1
        self._build_paths()
        _Sheet.get().request(t, list(st), self.update)
        self._touched = False
        self.fit()
        self.update()

    def at(self, n: dict) -> tuple[float, float]:
        return self.pos[n["id"]] if n.get("asc") is not None else (n["x"], n["y"])

    def visible(self, n: dict | None) -> bool:
        if not n or n.get("k") in ("mastery", "root"):
            return False
        a = n.get("asc")
        return a is None or (a == self.asc_id and n["id"] in self.pos)

    def radius(self, n: dict) -> float:
        return R.get(n.get("k"), R["small"]) * (self.asc_k if n.get("asc") is not None else 1.0)

    def _edge(self, path: QPainterPath, a: dict, b: dict) -> None:
        ax, ay = self.at(a)
        bx, by = self.at(b)
        path.moveTo(ax, ay)
        if a.get("g") == b.get("g") and a.get("o") == b.get("o") and (a.get("o") or 0) > 0 and a.get("asc") is None:
            cx, cy = self.t["groups"][a["g"]]
            r = self.t["radii"][a["o"]]
            a1 = math.atan2(ay - cy, ax - cx)
            d = math.atan2(by - cy, bx - cx) - a1
            while d > math.pi:
                d -= 2 * math.pi
            while d < -math.pi:
                d += 2 * math.pi
            # Qt: angles are in degrees, counter-clockwise with y pointing up -> minus
            path.arcTo(QRectF(cx - r, cy - r, 2 * r, 2 * r), -math.degrees(a1), -math.degrees(d))
        else:
            path.lineTo(bx, by)

    def _build_paths(self) -> None:
        t, st = self.t, self.state
        self._edges = QPainterPath()
        self._lit = {k: QPainterPath() for k in COL}
        for e in t["edges"]:
            a, b = t["byId"].get(e[0]), t["byId"].get(e[1])
            if not self.visible(a) or not self.visible(b):
                continue
            sa, sb = st.get(a["id"]), st.get(b["id"])
            if sa and sb:
                self._edge(self._lit[sb if sa == "main" else sa], a, b)
            else:
                self._edge(self._edges, a, b)
        self._nodes_cache = None

    def _unlit_nodes(self, s: float) -> tuple[QPainterPath, QPainterPath]:
        if self._nodes_cache and abs(self._nodes_cache[0] - s) < 1e-9:
            return self._nodes_cache[1], self._nodes_cache[2]
        small, big = QPainterPath(), QPainterPath()
        for n in self.t["nodes"]:
            if n["id"] in self.state or not self.visible(n):
                continue
            x, y = self.at(n)
            b = n.get("k") in BIG
            min_px = 1.8 if n.get("asc") is not None else 2.2 if b else 1.1
            r = max(self.radius(n), min_px / s)
            (big if b else small).addEllipse(QPointF(x, y), r, r)
        self._nodes_cache = (s, small, big)
        return small, big

    # --- view --------------------------------------------------------------------------------
    def fit(self) -> None:
        if not self.t:
            return
        pts = [self.at(self.t["byId"][i]) for i in self.state if self.visible(self.t["byId"].get(i))]
        pts += [(-ASC_FIT, -ASC_FIT), (ASC_FIT, ASC_FIT)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        w, h = max(1, self.width()), max(1, self.height())
        s = min(w / (max(xs) - min(xs) + 1600), h / (max(ys) - min(ys) + 1600))
        self.view = [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, s]

    def resizeEvent(self, e):
        if not self._touched and self.state:
            self.fit()

    def to_screen(self, x: float, y: float) -> tuple[float, float]:
        cx, cy, s = self.view
        return (x - cx) * s + self.width() / 2, (y - cy) * s + self.height() / 2

    def to_tree(self, sx: float, sy: float) -> tuple[float, float]:
        cx, cy, s = self.view
        return (sx - self.width() / 2) / s + cx, (sy - self.height() / 2) / s + cy

    def zoom(self, f: float, sx: float | None = None, sy: float | None = None) -> None:
        if sx is None:
            sx, sy = self.width() / 2, self.height() / 2
        x, y = self.to_tree(sx, sy)
        self._touched = True
        self.view[2] = min(0.6, max(0.008, self.view[2] * f))
        x2, y2 = self.to_tree(sx, sy)
        self.view[0] += x - x2
        self.view[1] += y - y2
        self.update()

    # --- painting ------------------------------------------------------------------------------
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        g = QRadialGradient(w / 2, h / 2, max(w, h) * 0.75)
        g.setColorAt(0, QColor("#16110b"))
        g.setColorAt(1, QColor("#050403"))
        p.fillRect(self.rect(), QBrush(g))
        if not self.t:
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(self.rect(), Qt.AlignCenter, "Passive tree data is missing (assets/companion/passivetree.json)")
            return
        if not ((self.v or {}).get("tree") or {}).get("alloc"):
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(self.rect(), Qt.AlignCenter, "This setup has no passive tree in the guide")
            return
        cx, cy, s = self.view
        p.save()
        p.translate(w / 2, h / 2)
        p.scale(s, s)
        p.translate(-cx, -cy)
        if self.asc_id is not None:
            rg = QRadialGradient(0, 0, ASC_FIT + 160)
            rg.setColorAt(0.2, QColor(60, 35, 80, 90))
            rg.setColorAt(1, QColor(60, 35, 80, 13))
            p.setBrush(QBrush(rg))
            p.setPen(QPen(QColor(200, 160, 255, 64), 2 / s))
            p.drawEllipse(QPointF(0, 0), ASC_FIT + 160, ASC_FIT + 160)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(150, 128, 92, 56), max(6, 1.2 / s), Qt.SolidLine, Qt.RoundCap))
        p.drawPath(self._edges)
        for kind, path in self._lit.items():
            if path.isEmpty():
                continue
            glow = QColor(COL[kind])
            glow.setAlpha(70)
            p.setPen(QPen(glow, max(30, 7 / s), Qt.SolidLine, Qt.RoundCap))
            p.drawPath(path)
            p.setPen(QPen(QColor(COL[kind]), max(12, 2.6 / s), Qt.SolidLine, Qt.RoundCap))
            p.drawPath(path)
        small, big = self._unlit_nodes(s)
        p.setBrush(QColor("#2b241b"))
        p.setPen(QPen(QColor(160, 138, 100, 115), max(3, 0.8 / s)))
        p.drawPath(small)
        p.setPen(QPen(QColor(200, 170, 120, 140), max(3, 1.4 / s)))
        p.drawPath(big)
        icons = _Sheet.get().icons
        p.setPen(Qt.NoPen)
        for i, kind in self.state.items():
            n = self.t["byId"].get(i)
            if not self.visible(n):
                continue
            x, y = self.at(n)
            b = n.get("k") in BIG
            min_px = 3.6 if n.get("asc") is not None else 5 if b else 2.6
            r = max(self.radius(n), min_px / s)
            col = QColor(COL[kind])
            if b:
                halo = QColor(col)
                halo.setAlpha(80)
                p.setBrush(halo)
                p.drawEllipse(QPointF(x, y), r * 1.35, r * 1.35)
            p.setBrush(col)
            p.drawEllipse(QPointF(x, y), r, r)
            icon = icons.get(i)
            if b and icon is not None and r * s > 7:
                clip = QPainterPath()
                clip.addEllipse(QPointF(x, y), r * 0.78, r * 0.78)
                p.save()
                p.setClipPath(clip)
                p.drawImage(QRectF(x - r * 0.8, y - r * 0.8, r * 1.6, r * 1.6), icon)
                p.restore()
        p.restore()
        # labels are in screen coordinates, readable at any zoom
        if self.asc_id is not None and (self.t.get("ascNames") or {}).get(str(self.asc_id)):
            name = self.t["ascNames"][str(self.asc_id)].upper()
            sx, sy = self.to_screen(0, -(ASC_FIT + 160))
            f = QFont("Segoe UI")
            f.setPixelSize(10)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(COL["asc"]))
            p.drawText(QRectF(sx - 100, sy - 16, 200, 14), Qt.AlignCenter, name)
        f = QFont("Segoe UI")
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        for orders, col in ((self.order, COL["main"]), (self.asc_order, COL["asc"])):
            for i, num in orders.items():
                n = self.t["byId"].get(i)
                if not self.visible(n):
                    continue
                x, y = self.to_screen(*self.at(n))
                r = max(self.radius(n) * s, 2.2)
                bx, by = x + r * 0.75 + 6, y - r * 0.75 - 6
                p.setPen(QPen(QColor("#120d07"), 1.5))
                p.setBrush(QColor(col))
                p.drawEllipse(QPointF(bx, by), 8, 8)
                p.drawText(QRectF(bx - 8, by - 8, 16, 16), Qt.AlignCenter, str(num))
        if s > 0.07:
            f.setPixelSize(11)
            f.setBold(False)
            p.setFont(f)
            for i, kind in self.state.items():
                n = self.t["byId"].get(i)
                if not self.visible(n) or n.get("k") not in ("notable", "keystone"):
                    continue
                x, y = self.to_screen(*self.at(n))
                r = self.radius(n) * s
                p.setPen(QColor(COL["asc"] if kind == "asc" else theme.TEXT))
                p.drawText(QRectF(x - 90, y + r + 3, 180, 14), Qt.AlignHCenter | Qt.AlignTop, n.get("n", ""))
        p.end()

    # --- mouse --------------------------------------------------------------------------------
    def node_at(self, sx: float, sy: float) -> dict | None:
        if not self.t:
            return None
        x, y = self.to_tree(sx, sy)
        best, bd = None, float("inf")
        for n in self.t["nodes"]:
            if not self.visible(n):
                continue
            nx, ny = self.at(n)
            d = math.hypot(nx - x, ny - y)
            if d < max(self.radius(n), 7 / self.view[2]) and d < bd:
                best, bd = n, d
        return best

    def wheelEvent(self, e):
        pt = e.position()
        self.zoom(1.2 if e.angleDelta().y() > 0 else 1 / 1.2, pt.x(), pt.y())

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = (e.position().x(), e.position().y(), self.view[0], self.view[1])
            self.setCursor(Qt.ClosedHandCursor)

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.setCursor(Qt.ArrowCursor)

    def mouseDoubleClickEvent(self, e):
        self._touched = False
        self.fit()
        self.update()

    def mouseMoveEvent(self, e):
        x, y = e.position().x(), e.position().y()
        if self._drag:
            x0, y0, vx, vy = self._drag
            self._touched = True
            self.view[0] = vx - (x - x0) / self.view[2]
            self.view[1] = vy - (y - y0) / self.view[2]
            self.update()
            return
        n = self.node_at(x, y)
        if not n or (n.get("k") == "small" and n["id"] not in self.state and self.view[2] < 0.05):
            QToolTip.hideText()
            return
        on = self.state.get(n["id"])
        num = self.order.get(n["id"]) or self.asc_order.get(n["id"])
        tag = {"set1": "weapon set 1", "set2": "weapon set 2", "asc": "ascendancy", "main": "taken"}.get(on, "not taken")
        tip = (f"<b>{f'#{num} ' if num else ''}{html.escape(n.get('n') or 'Passive')}</b> "
               f"<span style='color:{COL.get(on, theme.TEXT_DIM)}'>{tag}</span>"
               + "".join(f"<br>{html.escape(d)}" for d in n.get("d") or []))
        QToolTip.showText(e.globalPosition().toPoint(), tip, self)


class TreeView(QWidget):
    """Canvas + buttons ⤢ + − (and ⛶ if big is given) + legend."""

    big = Signal()

    def __init__(self, with_big: bool = False):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        self.canvas = TreeCanvas()
        v.addWidget(self.canvas, 1)
        bar = QHBoxLayout()
        legend = " ".join(f"<span style='color:{c}'>●</span> {t}" for t, c in
                          (("tree", COL["main"]), ("weapon set 1", COL["set1"]), ("weapon set 2", COL["set2"]),
                           ("ascendancy", COL["asc"])))
        from ui.companion.widgets import label
        bar.addWidget(label(legend + " · <b>1</b> order", "Muted"), 1)
        for txt, tip, fn in (("⤢", "Fit the build (double-click)", self._fit),
                             ("+", "Zoom in", lambda: self.canvas.zoom(1.4)),
                             ("−", "Zoom out", lambda: self.canvas.zoom(1 / 1.4))):
            b = QPushButton(txt)
            b.setObjectName("Flat")
            b.setToolTip(tip)
            b.clicked.connect(fn)
            bar.addWidget(b)
        if with_big:
            b = QPushButton("⛶")
            b.setObjectName("Flat")
            b.setToolTip("Open big")
            b.clicked.connect(self.big.emit)
            bar.addWidget(b)
        v.addLayout(bar)

    def _fit(self) -> None:
        self.canvas._touched = False
        self.canvas.fit()
        self.canvas.update()

    def show_variant(self, v: dict | None, asc_name: str = "") -> None:
        self.canvas.show_variant(v, asc_name)
