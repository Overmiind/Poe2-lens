"""Campaign tab: act map, power-ups in the zone, route steps, what was skipped behind."""
from __future__ import annotations

import html
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget

from companion import data
from companion.campaign import Campaign, plain, rank
from companion.xp import ZoneLevels
from ui.companion import theme
from ui.companion.widgets import (ClickLabel, Collapsible, FlowLayout, PictureThumb, card, chip, clear_layout,
                                  label)

W, COLS, PAD_X, PAD_Y, ROW_H = 460.0, 4, 62.0, 34.0, 74.0


class RouteMap(QWidget):
    """Zones of the act in a snake: ★ permanent bonus, ◆ gem/item, ⚡ great XP, ✓ done. A click shows the zone, a
    double click makes it the current one."""

    picked = Signal(int)
    set_current = Signal(int)

    def __init__(self, camp: Campaign, levels: ZoneLevels):
        super().__init__()
        self.c, self.levels = camp, levels
        self.act, self.sel = 0, None
        self.setMouseTracking(True)
        self._pos: list[tuple[int, QPointF]] = []

    def zones(self):
        return [z for z in self.c.flat if z.act == self.act]

    def _logical_h(self) -> float:
        rows = max(1, math.ceil(len(self.zones()) / COLS))
        return PAD_Y * 2 + (rows - 1) * ROW_H + 22

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w: int) -> int:
        return int(self._logical_h() * w / W)

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(460, int(self._logical_h()))

    def refresh(self) -> None:
        self.updateGeometry()
        self.setMinimumHeight(self.heightForWidth(max(1, self.width())))
        self.update()

    def resizeEvent(self, e):
        self.setMinimumHeight(self.heightForWidth(e.size().width()))

    def paintEvent(self, _e):
        zs = self.zones()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        k = self.width() / W
        p.scale(k, k)
        col_w = (W - PAD_X * 2) / (COLS - 1)
        pos = []
        for i, _ in enumerate(zs):
            r, c = divmod(i, COLS)
            cc = COLS - 1 - c if r % 2 else c
            pos.append(QPointF(PAD_X + cc * col_w, PAD_Y + r * ROW_H))
        self._pos = [(z.gi, pt) for z, pt in zip(zs, pos)]
        cur = self.c.cur
        # links
        for i in range(len(zs) - 1):
            a, b = pos[i], pos[i + 1]
            path = QPainterPath(a)
            if a.y() == b.y():
                path.lineTo(b)
            else:
                da = 46 if a.x() > W / 2 else -46
                db = 46 if b.x() > W / 2 else -46
                path.cubicTo(QPointF(a.x() + da, a.y()), QPointF(b.x() + db, b.y()), b)
            done = zs[i + 1].gi <= cur
            p.setPen(QPen(QColor(theme.GOLD_DIM if done else theme.LINE), 2.2 if done else 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        small = QFont("Segoe UI", 1)
        small.setPixelSize(10)
        for i, (z, pt) in enumerate(zip(zs, pos)):
            is_cur, power = z.gi == cur, self.c.zone_power(z)
            done = self.c.zone_is_done(z.gi) and not is_cur
            rim = QColor(theme.GOLD if is_cur else theme.GOLD_DIM if power == "perm" else theme.LINE)
            if z.gi == self.sel:
                p.setPen(QPen(QColor(theme.BLUE), 1.6))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(pt, 20, 20)
            if is_cur:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 215, 0, 50))
                p.drawEllipse(pt, 22, 22)
            fill = QColor("#3A2E1C" if done else theme.CARD)
            if is_cur:
                fill = QColor("#5A4320")
            p.setBrush(fill)
            p.setPen(QPen(rim, 2 if is_cur or power == "perm" else 1.2))
            if z.town:
                p.drawRoundedRect(QRectF(pt.x() - 14, pt.y() - 14, 28, 28), 6, 6)
            else:
                p.drawEllipse(pt, 15, 15)
            f = QFont("Segoe UI", 1)
            f.setPixelSize(12)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(theme.GOLD if is_cur else theme.GREEN if done else theme.TEXT))
            p.drawText(QRectF(pt.x() - 15, pt.y() - 15, 30, 30), Qt.AlignCenter, "✓" if done else str(i + 1))
            p.setFont(small)
            if "waypoint" in z.tags:
                p.setPen(QColor(theme.BLUE))
                p.drawText(QPointF(pt.x() + 13, pt.y() - 13), "WP")
            g = self.levels.get(z.name)
            if g and g.get("great"):
                p.setPen(QColor(theme.AMBER))
                p.drawText(QPointF(pt.x() + 14, pt.y() + 14), "⚡")
            if power:
                p.setPen(QColor(theme.GOLD if power == "perm" else theme.BLUE))
                p.drawText(QPointF(pt.x() - 22, pt.y() - 11), "★" if power == "perm" else "◆")
            name = z.name.replace("The ", "", 1) if z.name.startswith("The ") else z.name
            name = name.split(" — ")[0]
            if len(name) > 17:
                name = name[:16] + "…"
            p.setPen(QColor(theme.TEXT if is_cur else theme.TEXT_DIM))
            p.drawText(QRectF(pt.x() - 55, pt.y() + 18, 110, 14), Qt.AlignHCenter | Qt.AlignTop, name)
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QPointF(8, self._logical_h() - 6),
                   "★ permanent buff  ◆ free gem/item  ⚡ great EXP  WP waypoint · double-click = I'm here")
        p.end()

    def _hit(self, e) -> int | None:
        k = self.width() / W
        x, y = e.position().x() / k, e.position().y() / k
        for gi, pt in self._pos:
            if (pt.x() - x) ** 2 + (pt.y() - y) ** 2 < 22 ** 2:
                return gi
        return None

    def mouseMoveEvent(self, e):
        gi = self._hit(e)
        self.setCursor(Qt.PointingHandCursor if gi is not None else Qt.ArrowCursor)
        if gi is not None:
            z = self.c.flat[gi]
            self.setToolTip(z.name + (f" — lvl {z.level}" if z.level else ""))
        else:
            self.setToolTip("")

    def mouseReleaseEvent(self, e):
        gi = self._hit(e)
        if gi is not None:
            self.picked.emit(gi)

    def mouseDoubleClickEvent(self, e):
        gi = self._hit(e)
        if gi is not None:
            self.set_current.emit(gi)


class CampaignTab(QWidget):
    def __init__(self, camp: Campaign, levels: ZoneLevels, level_fn, store):
        super().__init__()
        self.c, self.levels, self.level_fn, self.store = camp, levels, level_fn, store
        self.view_act = camp.zone.act if camp.zone else 0
        self.sel: int | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        v = QVBoxLayout(body)
        v.setContentsMargins(8, 6, 8, 8)
        v.setSpacing(6)

        self.acts_box = QWidget()
        self.acts = FlowLayout(self.acts_box, 4)
        v.addWidget(self.acts_box)
        self.map = RouteMap(camp, levels)
        self.map.picked.connect(self._pick)
        self.map.set_current.connect(lambda gi: self.c.go(gi))
        v.addWidget(self.map)

        self.missed = Collapsible("Possibly skipped", store.get("ui.missedOpen", True))
        self.missed.toggled.connect(lambda on: store.set("ui.missedOpen", on))
        v.addWidget(self.missed)

        self.act_sum = label(name="Muted")
        v.addWidget(self.act_sum)
        self.title = label(name="Title")
        v.addWidget(self.title)
        self.guide = label()
        v.addWidget(self.guide)

        pw, self.power = card()
        v.addWidget(pw)
        self.route = Collapsible("Route steps", store.get("ui.routeOpen", False))
        self.route.toggled.connect(lambda on: store.set("ui.routeOpen", on))
        v.addWidget(self.route)

        nav = QHBoxLayout()
        prev = QPushButton("◀ Prev")
        nxt = QPushButton("Next ▶")
        prev.clicked.connect(lambda: self.c.step(-1))
        nxt.clicked.connect(lambda: self.c.step(+1))
        self.up_next = ClickLabel()
        self.up_next.setObjectName("Muted")
        self.up_next.clicked.connect(self._set_sel_current)
        nav.addWidget(prev)
        nav.addWidget(self.up_next, 1)
        nav.addWidget(nxt)
        v.addLayout(nav)
        v.addStretch(1)
        self.render()

    # --- actions -------------------------------------------------------------------------------
    def _pick(self, gi: int) -> None:
        self.sel = None if gi == self.c.cur else gi
        self.render()

    def _set_sel_current(self) -> None:
        if self.sel is not None:
            self.c.go(self.sel)

    def _show_act(self, ai: int) -> None:
        self.view_act, self.sel = ai, None
        self.render(keep_act=True)

    def follow(self) -> None:
        """After the current zone changes, show its act."""
        if self.c.zone:
            self.view_act, self.sel = self.c.zone.act, None
        self.render(keep_act=True)

    # --- drawing -------------------------------------------------------------------------------
    def render(self, keep_act: bool = False) -> None:
        c = self.c
        if not c.flat:
            self.title.setText("No route data (assets/companion/route.json).")
            return
        clear_layout(self.acts)
        for ai, a in enumerate(c.acts):
            b = chip(a.get("label", f"Act {ai + 1}"))
            b.setChecked(ai == self.view_act)
            b.clicked.connect(lambda _=False, i=ai: self._show_act(i))
            self.acts.addWidget(b)
        self.map.act, self.map.sel = self.view_act, self.sel
        self.map.refresh()
        self._render_missed()
        gi = self.sel if self.sel is not None else (
            c.cur if c.flat[c.cur].act == self.view_act else next(z.gi for z in c.flat if z.act == self.view_act))
        self._render_zone(gi)

    def _render_missed(self) -> None:
        allm = self.c.missed_all()
        n = sum(len(t) for _, t in allm)
        perm = sum(1 for _, ts in allm for t in ts if rank(t) == 0)
        self.missed.setVisible(bool(n))
        if not n:
            return
        self.missed.set_title(f"⚠ Possibly skipped: {n} power-up{'s' if n > 1 else ''}"
                              + (f" ({perm} permanent)" if perm else ""))
        lay = self.missed.body_layout
        clear_layout(lay)
        lay.addWidget(label("Not seen in the game log — open the zone and tick what you did.", "Muted"))
        for gi, tasks in allm:
            parts = " ".join(
                f"<span style='color:{theme.GOLD if rank(t) == 0 else theme.BLUE}'>"
                f"{'★' if rank(t) == 0 else '◆'} {html.escape(self.c.reward_text(t))}</span>" for t in tasks)
            row = ClickLabel(f"<b>{html.escape(self.c.flat[gi].name)}</b> {parts}")
            row.clicked.connect(lambda g=gi: (setattr(self, "view_act", self.c.flat[g].act), self._pick(g)))
            lay.addWidget(row)

    def _task_row(self, t: dict) -> QWidget:
        done = self.c.done.get(t["id"])
        rw = " ".join(f"<span style='color:{theme.KIND_COLOR.get(r.get('kind'), theme.TEXT)}'>"
                      f"{theme.markup(r['text'])}</span>" for r in t.get("rewards") or [])
        text = theme.markup(t["text"])
        if done:
            text = f"<s style='color:{theme.TEXT_DIM}'>{text}</s>"
        box = "☑" if done else "☐"
        auto = " <span style='color:#7d7462'>· log</span>" if done == "auto" else ""
        opt = " <span style='color:#7d7462'>(optional)</span>" if t.get("optional") else ""
        notes = [t["note"]] if t.get("note") else []
        notes += [n["text"] for n in t.get("notesAfter") or []]
        tip = "".join(f"<br><span style='color:{theme.TEXT_DIM}'>💡 {theme.markup(n)}</span>" for n in notes)
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        row = ClickLabel(f"{box} {(rw + ' — ') if rw else ''}{text}{opt}{auto}{tip}")
        row.setToolTip("Ticked from the game log — click to undo" if done == "auto" else "Click to tick / untick")
        row.clicked.connect(lambda i=t["id"]: self.c.toggle(i))
        v.addWidget(row)
        img = t.get("img")
        if img and not done:
            p = data.wiki_picture(img["file"])
            if p:
                v.addWidget(PictureThumb(p, img.get("cap", "")))
        return w

    def _render_zone(self, gi: int) -> None:
        c = self.c
        z = c.flat[gi]
        is_cur = gi == c.cur
        chips = c.act_summary(z.act)
        self.act_sum.setText(("Permanent in this act: " + " · ".join(
            f"<span style='color:{theme.GOLD}'>{html.escape(x)}</span>" for x in chips)) if chips else "")
        lvl = f" <span style='color:{theme.TEXT_DIM};font-size:12px'>lvl {html.escape(z.level)}</span>" if z.level else ""
        here = f" <span style='color:{theme.GREEN};font-size:11px'>YOU ARE HERE</span>" if is_cur else ""
        self.title.setText(html.escape(z.name) + lvl + here)
        self.guide.setText(self._guide_html(z.name))
        self.guide.setVisible(bool(self.guide.text()))

        clear_layout(self.power)
        self.power.addWidget(label("Power-ups here", "H2"))
        pw = c.power_tasks(z)
        for t in pw:
            self.power.addWidget(self._task_row(t))
        if not pw:
            self.power.addWidget(label("Nothing to pick up here — just pass through.", "Muted"))

        route = c.route_tasks(z)
        lay = self.route.body_layout
        clear_layout(lay)
        self.route.set_title(f"Route steps ({len(route)})")
        for t in route:
            lay.addWidget(self._task_row(t))
        for n in z.data.get("notes") or []:
            lay.addWidget(label(f"<span style='color:{theme.TEXT_DIM}'>💡 {theme.markup(n.get('text', ''))}</span>"))
        self.route.setVisible(bool(route or z.data.get("notes")))

        nx = c.next_zone(gi)
        if nx:
            t = f"Next: <b>{html.escape(nx.name)}</b>"
            if nx.act != z.act:
                t += " — " + html.escape(c.act_label(nx.act))
        else:
            t = "Campaign complete — off to the Atlas!"
        if not is_cur:
            t += f" · <span style='color:{theme.BLUE}'>set this zone as current</span>"
        self.up_next.setText(t)

    def _guide_html(self, name: str) -> str:
        g = self.levels.get(name)
        if not g:
            return ""
        lvl = self.level_fn()
        out = []
        if g.get("great"):
            out.append(f"<span style='color:{theme.AMBER}'>⚡ great EXP zone</span>")
        if g.get("lvl"):
            s = f"<b>Guide: be Lv {g['lvl']}</b>"
            st = self.levels.status(g, lvl)
            if lvl:
                msg = {"good": f"✓ you are {lvl}", "warn": f"you are {lvl} — close",
                       "bad": f"you are {lvl} — level a bit first"}[st]
                s += f" <span style='color:{theme.GRADE[st]}'>{msg}</span>"
            out.append(s)
        if g.get("note"):
            out.append(f"<span style='color:{theme.TEXT_DIM}'>{html.escape(g['note'])}</span>")
        return " · ".join(out)


def mini_route_html(c: Campaign) -> tuple[str, str, str]:
    """Collapsed strip: (where you are + ★, next step, warning)."""
    z = c.zone
    if z is None:
        return "", "", ""
    act = c.act_label(z.act)
    lvl = f" <span style='color:{theme.TEXT_DIM}'>lvl {html.escape(z.level)}</span>" if z.level else ""
    pw = c.missed_in(c.cur)
    power = " ".join(f"<span style='color:{theme.GOLD if rank(t) == 0 else theme.BLUE}'>"
                     f"{'★' if rank(t) == 0 else '◆'} {html.escape(c.reward_text(t))}</span>" for t in pw)
    head = f"<span style='color:{theme.GOLD}'>{html.escape(act)}</span> · <b>{html.escape(z.name)}</b>{lvl}"
    if power:
        head += "<br>" + power
    t = c.next_step()
    nx = c.next_zone()
    step = f"▸ {theme.markup(t['text'])}" if t else f"<span style='color:{theme.TEXT_DIM}'>✓ route done here</span>"
    step += f"<br><span style='color:{theme.TEXT_DIM}'>then → {html.escape(nx.name) if nx else 'campaign complete'}</span>"
    al = c.recent_alert()
    warn = ""
    if al:
        warn = f"⚠ Skipped in {html.escape(c.flat[c.alert[0]].name)}? " + " · ".join(
            html.escape(c.reward_text(x)) for x in al)
    else:
        old = [(gi, t) for gi, ts in c.missed_all() for t in ts if rank(t) == 0]
        if old:
            warn = "⚠ Still open behind you: " + " · ".join(
                f"★ {html.escape(', '.join(plain(r['text']) for r in t.get('rewards') or [] if r.get('kind') == 'perm'))}"
                f" in {html.escape(c.flat[gi].name)}" for gi, t in old[:3])
    return head, step, warn
