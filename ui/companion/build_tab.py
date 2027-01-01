"""Build tab: the guide follows the character level: gems of the stage, what changes next, the tree, the ascendancy,
gear stats, quest reward choices. "📖 Full guide" shows the whole guide in a window."""
from __future__ import annotations

import html
import re
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QPushButton, QScrollArea, QTextBrowser, QVBoxLayout,
                               QWidget)

from companion.buildguide import SLOT_LABEL, BuildGuide
from ui.companion import theme
from ui.companion.tree_view import TreeView
from ui.companion.widgets import ClickLabel, FlowLayout, card, clear_layout, label


def _gem_html(g: dict) -> str:
    sups = ", ".join(html.escape(s["name"]) for s in g.get("supports") or []) or "<i>no supports</i>"
    lvl = f" <span style='color:{theme.TEXT_DIM}'>lvl {g['level']}</span>" if g.get("level") else ""
    ws = f" <span style='color:{theme.TEXT_DIM}'>set {html.escape(str(g['weaponSet']).replace('set', ''))}</span>" \
        if g.get("weaponSet") else ""
    return (f"<b style='color:{theme.BLUE}'>{html.escape(g['name'])}</b>{lvl}{ws}<br>"
            f"<span style='color:{theme.TEXT_DIM}'>{sups}</span>")


class BuildTab(QWidget):
    def __init__(self, guide: BuildGuide, level_fn):
        super().__init__()
        self.g, self.level_fn = guide, level_fn
        self._tree_for = None
        self.guide_win: GuideWindow | None = None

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

        head = QHBoxLayout()
        self.head = label()
        head.addWidget(self.head, 1)
        full = QPushButton("📖 Full guide")
        full.setObjectName("Primary")
        full.clicked.connect(self.open_guide)
        head.addWidget(full)
        v.addLayout(head)
        self.mode = QComboBox()
        self.mode.activated.connect(self._mode_changed)
        v.addWidget(self.mode)

        c, self.gems = card()
        v.addWidget(c)
        self.next_card, self.next = card()
        v.addWidget(self.next_card)
        v.addWidget(label("Passive tree", "H2"))
        self.tree = TreeView(with_big=True)
        self.tree.setMinimumHeight(300)
        self.tree.big.connect(lambda: self.open_guide(tree=True))
        v.addWidget(self.tree)
        v.addWidget(label("Ascendancy — in this order", "H2"))
        self.asc = label()
        v.addWidget(self.asc)
        v.addWidget(label("Gear — stats to look for", "H2"))
        self.gear_box = QWidget()
        self.gear = QVBoxLayout(self.gear_box)
        self.gear.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.gear_box)
        v.addWidget(label("Quest rewards the build picks", "H2"))
        self.quests_box = QWidget()
        self.quests = QVBoxLayout(self.quests_box)
        self.quests.setContentsMargins(0, 0, 0, 0)
        self.quests.setSpacing(3)
        v.addWidget(self.quests_box)
        v.addStretch(1)
        self.render()

    def _mode_changed(self, _i: int) -> None:
        self.g.mode = self.mode.currentData() or "auto"
        self.render()

    def render(self) -> None:
        g = self.g
        if not g.b:
            self.head.setText("No build guide (assets/companion/build.json).")
            return
        b, lvl = g.b, self.level_fn()
        v = g.current(lvl)
        mode = g.mode
        cls = " ".join(x for x in (b.get("ascendancy"), b.get("class")) if x)
        self.head.setText(f"<b style='color:{theme.GOLD}'>{html.escape(cls)}</b> "
                          f"<span style='color:{theme.TEXT_DIM}'>by {html.escape(b.get('author', ''))}</span><br>"
                          f"<span style='color:{theme.TEXT_DIM}'>{f'Level {lvl} · ' if lvl else ''}showing</span> "
                          f"<b>{html.escape(v['title'] if v else '—')}</b>"
                          f"<span style='color:{theme.TEXT_DIM}'>{' (auto by level)' if mode == 'auto' else ''}</span>")
        self.mode.blockSignals(True)
        self.mode.clear()
        self.mode.addItem("Auto: campaign stage by my level", "auto")
        for x in g.campaign_variants():
            self.mode.addItem("Campaign: " + x["title"], x["id"])
        for x in g.endgame_variants():
            self.mode.addItem("Endgame: " + x["title"], x["id"])
        i = self.mode.findData(mode)
        self.mode.setCurrentIndex(max(0, i))
        self.mode.blockSignals(False)

        clear_layout(self.gems)
        for gem in (v or {}).get("gems") or []:
            self.gems.addWidget(label(_gem_html(gem)))
        if not (v or {}).get("gems"):
            self.gems.addWidget(label("No gems listed for this setup.", "Muted"))

        clear_layout(self.next)
        nxt = g.next_campaign(v) if mode == "auto" else None
        if nxt:
            d = g.diff(v, nxt)
            left = nxt["levels"]["from"] - (lvl or 0)
            self.next.addWidget(label(f"<b>At level {nxt['levels']['from']}</b> → {html.escape(nxt['title'])}"
                                      + (f" <span style='color:{theme.TEXT_DIM}'>({left} level{'s' if left > 1 else ''}"
                                         f" to go)</span>" if lvl and left > 0 else "")))
            if d.added:
                self.next.addWidget(label("New skills: " + ", ".join(
                    f"<span style='color:{theme.GREEN}'>{html.escape(x['name'])}</span>" for x in d.added)))
            if d.removed:
                self.next.addWidget(label("Drop: " + ", ".join(
                    f"<span style='color:{theme.RED}'>{html.escape(x['name'])}</span>" for x in d.removed)))
            if d.changed:
                self.next.addWidget(label("New supports: " + ", ".join(
                    f"<span style='color:{theme.GREEN}'>{html.escape(s['name'])}</span> → {html.escape(gem['name'])}"
                    for gem, plus in d.changed for s in plus)))
            self.next_card.show()
        elif mode == "auto" or (v or {}).get("campaign"):
            self.next.addWidget(label("<b>After the campaign</b> → pick your endgame setup "
                                      "(the price check uses it as the gear goal):"))
            box = QComboBox()
            goal = g.endgame
            for x in g.endgame_variants():
                box.addItem(x["title"], x["id"])
                if x is goal:
                    box.setCurrentIndex(box.count() - 1)
            box.activated.connect(lambda _i, bx=box: (g.set_endgame(bx.currentData()), self.render()))
            self.next.addWidget(box)
            self.next_card.show()
        else:
            self.next_card.hide()

        key = (id(b), (v or {}).get("id"))
        if key != self._tree_for:
            self._tree_for = key
            self.tree.show_variant(v, b.get("ascendancy", ""))

        asc = g.ascendancy(v)
        self.asc.setText(" → ".join(f"<b style='color:{theme.PURPLE}'>{i + 1}</b> {html.escape(n['name'])}"
                                    for i, n in enumerate(asc)) or "—")

        clear_layout(self.gear)
        rows = g.gear_rows(v)
        for slots, text in rows:
            self.gear.addWidget(label(f"<b style='color:{theme.GOLD_DIM}'>{html.escape(slots)}</b> {html.escape(text)}"))
        if not rows:
            from companion.buildguide import html_to_text
            self.gear.addWidget(label(html.escape(html_to_text(g.gear_notes(v)).strip()[:400])
                                      or "No gear notes in this guide.", "Muted"))

        clear_layout(self.quests)
        for q in g.quest_picks():
            pick = (html.escape(q["pick"]) + ": ") if q.get("pick") else ""
            mark = "☑" if q["done"] else "☐"
            body = (f"{mark} <span style='color:{theme.TEXT_DIM}'>{html.escape(q['act'])} · {html.escape(q['area'])}</span> "
                    f"<b>{html.escape(q['quest'])}</b> → <span style='color:{theme.GOLD}'>{pick}{html.escape(q['reward'])}</span>")
            if q["done"]:
                body = f"<s style='color:{theme.TEXT_DIM}'>{body}</s>"
            row = ClickLabel(body)
            row.clicked.connect(lambda k=q["k"]: (self.g.toggle_quest(k), self.render()))
            self.quests.addWidget(row)

    def open_guide(self, tree: bool = False) -> None:
        if self.guide_win is None:
            self.guide_win = GuideWindow(self.g, self.level_fn)
        self.guide_win.open_variant((self.g.current(self.level_fn()) or {}).get("id"), tree)


def _date(iso: str) -> str:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).strftime("%d %b %Y")
    except ValueError:
        return ""


def _clean(h: str) -> str:
    """Guide HTML for QTextBrowser: without CDN images (avif), links open outside."""
    s = re.sub(r"<img[^>]*>", "", str(h or ""))
    s = re.sub(r'<a href="#" data-url="([^"]+)">', r'<a href="\1">', s)
    return s


class GuideWindow(QWidget):
    """The whole guide on one page: overview, variant, gems, gear, tree, how to play, quests."""

    def __init__(self, guide: BuildGuide, level_fn):
        super().__init__(None)
        self.g, self.level_fn = guide, level_fn
        self.setWindowTitle("Build guide")
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(theme.QSS + f"QWidget#GuideRoot {{ background: {theme.BG}; }}")
        self.setObjectName("GuideRoot")
        self.resize(1100, 820)
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 10)
        self.bar_box = QWidget()
        self.bar = FlowLayout(self.bar_box, 4)
        v.addWidget(self.bar_box)
        row = QHBoxLayout()
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(True)
        self.text.setStyleSheet(f"QTextBrowser {{ background: {theme.PANEL}; border: 1px solid {theme.LINE}; "
                                f"padding: 8px; font-size: 13px; }}")
        row.addWidget(self.text, 3)
        self.tree = TreeView()
        row.addWidget(self.tree, 2)
        v.addLayout(row, 1)
        self.vid = None

    def open_variant(self, vid: str | None, tree: bool = False) -> None:
        self.vid = vid or (self.g.variants[0]["id"] if self.g.variants else None)
        self.render()
        self.show()
        self.raise_()
        self.activateWindow()

    def render(self) -> None:
        g, b = self.g, self.g.b or {}
        v = g.variant(self.vid) or (g.variants[0] if g.variants else None)
        if not v:
            self.text.setHtml("No build guide.")
            return
        clear_layout(self.bar)
        from ui.companion.widgets import chip
        for x in g.variants:
            c = chip(x["title"])
            c.setChecked(x is v)
            c.clicked.connect(lambda _=False, i=x["id"]: (setattr(self, "vid", i), self.render()))
            self.bar.addWidget(c)
        self.tree.show_variant(v, b.get("ascendancy", ""))
        G, D = theme.GOLD, theme.TEXT_DIM
        h = [f"<h1 style='color:{G}'>{html.escape(b.get('title', ''))}</h1>",
             f"<p style='color:{D}'>{html.escape(' · '.join(x for x in (b.get('class'), b.get('ascendancy')) if x))}"
             f" · by <b>{html.escape(b.get('author', ''))}</b> · updated {_date(b.get('updatedAt', ''))}"
             f" · <a href='{html.escape(b.get('source', ''))}'>original on Mobalytics</a>"
             + (f" · <a href='{html.escape(b['video'])}'>video</a>" if b.get("video") else "") + "</p>"]

        def sec(title: str, body: str) -> None:
            if body:
                h.append(f"<h2 style='color:{theme.GOLD_DIM}'>{html.escape(title)}</h2>{body}")

        if b.get("strengths") or b.get("weaknesses"):
            sec("Strengths & weaknesses",
                "".join(f"<p style='color:{theme.GREEN}'>+ {html.escape(s)}</p>" for s in b.get("strengths") or [])
                + "".join(f"<p style='color:{theme.RED}'>− {html.escape(s)}</p>" for s in b.get("weaknesses") or []))
        sec(v["title"], _clean(v.get("desc")))
        gems = "".join(f"<p>{i + 1}. {_gem_html(gm)}</p>" for i, gm in enumerate(v.get("gems") or []))
        r = v.get("gemReq")
        if r:
            gems = (f"<p style='color:{D}'>Support gem requirements: Str {r.get('str')} · Dex {r.get('dex')} · "
                    f"Int {r.get('int')}</p>") + gems
        if v.get("gemPriority"):
            gems += "<p><b>Gem priority:</b> " + " → ".join(
                html.escape(x["name"]) + (f" <span style='color:{D}'>({html.escape(x['on'])})</span>" if x.get("on") else "")
                for x in v["gemPriority"]) + "</p>"
        sec("Skill gems", gems + _clean(v.get("gemNotes")))
        gear = []
        for slot, s in (v.get("equipment") or {}).items():
            for setk in ("set1", "set2"):
                it = s.get(setk)
                if not it:
                    continue
                col = "#af6025" if it.get("unique") else theme.TEXT
                mods = "".join(f"<br>&nbsp;&nbsp;{html.escape(m['t'])}" for m in it.get("mods") or [])
                ws = " (weapon set 2)" if setk == "set2" else ""
                gear.append(f"<p><span style='color:{D}'>{html.escape(SLOT_LABEL.get(slot, slot))}{ws}</span> "
                            f"<b style='color:{col}'>{html.escape(it['name'])}</b>{mods}</p>")
        sec("Equipment", "".join(gear) + _clean(g.gear_notes(v)))
        t = v.get("tree") or {}
        tree = ""
        if t.get("points"):
            tree += f"<p>{t['points']} passive points · weapon sets {t.get('weaponSet1', 0)}/{t.get('weaponSet2', 0)}" \
                    f" · {t.get('ascPoints', 0)} ascendancy points</p>"
        if t.get("ascendancy"):
            tree += "<p><b>Ascendancy:</b> " + " → ".join(html.escape(n["name"]) for n in t["ascendancy"]) + "</p>"
        if t.get("notables"):
            tree += "<p><b>Key passives in order:</b> " + " → ".join(
                f"{i + 1}. {html.escape(n['name'])}" for i, n in enumerate(t["notables"])) + "</p>"
        sec("Passive tree", tree + _clean(v.get("treeNotes")))
        sec("How it plays", _clean(b.get("howItPlays")))
        sec("Build overview", _clean(b.get("overview")))
        qs = "".join(f"<p>{'✔' if q['done'] else '☐'} <span style='color:{D}'>{html.escape(q['act'])} · "
                     f"{html.escape(q['area'])}</span> {html.escape(q['quest'])} → "
                     f"<b style='color:{G}'>{html.escape(q.get('pick') or '')} {html.escape(q['reward'])}</b></p>"
                     for q in g.quest_picks())
        sec("Quest reward picks", qs)
        h.append(f"<p style='color:{D}'>Guide by {html.escape(b.get('author', ''))} from Mobalytics, downloaded "
                 f"{_date(b.get('fetchedAt', ''))}. Game pictures © Grinding Gear Games.</p>")
        y = self.text.verticalScrollBar().value()
        self.text.setHtml(f"<div style='color:{theme.TEXT}'>{''.join(h)}</div>")
        self.text.verticalScrollBar().setValue(y)
