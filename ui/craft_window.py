"""Craft calculator window (Alt+C): on the left, which modifiers are wanted; on the right, the ways to get the item
from cheap to expensive, and a detailed plan of the chosen one."""
from __future__ import annotations

import html
import re
import time

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QTextBrowser, QVBoxLayout, QWidget)

from pricing.craft_data import CLASSES, MARK, PREFIX, SUFFIX, CraftClass, Line
from pricing.craft_goals import goals_for, targets
from pricing.craft_market import ANY, STRONG, best_bases, extra_sockets
from pricing.craft_quality import HIGHEST, options, pack, scaled
from pricing.craft_routes import RARE_BASE, BaseHint, Level, Route
from pricing.craft_solver import (BONES, CATALYSTS, DIRTY_P, DIRTY_S, FORGE, HIT, LOW, MARK_P, MISSING, NEW_BASE, SCRAP, Plan,
                                  State, Want)
from ui.i18n import tr
from ui.settings_window import QSS

GOLD, DIM, GREEN, RED = "#dbcfad", "#8f8f8f", "#8fd16a", "#e0533d"


def short(tpl: str) -> str:
    """«+#% to Fire Resistance» -> «Fire Resistance»."""
    return re.sub(r"^[+#%\s]*(?:to |increased )?", "", tpl) or tpl


def origin(line: Line) -> str:
    """Where a modifier comes from if it does not roll randomly."""
    who = " / ".join(line.lords)
    return {"essence": tr("  (essence / alloy only)"), "desecrated": tr("  (desecration only: {who})", who=who),
            "bloodmark": tr("  (Bloodvial only: {who})", who=who)}.get(line.source) \
        or (tr("  (weight guessed)") if line.estimated else "")


def percent(p: float) -> str:
    return f"{p * 100:.0f}%" if p >= 0.1 else f"{p * 100:.1f}%" if p >= 0.001 else "<0.1%"


def times(n: float) -> str:
    return f"{n:.0f}" if n >= 10 else f"{n:.1f}"


def change(a: State, b: State, wants: list[Want]) -> str:
    """How the item differs after a step, in words."""
    if b.rarity == SCRAP:
        return tr("ruined: a useless modifier is locked")
    if b.rarity < a.rarity:
        return tr("clean base")
    good, bad = [], []
    left = list(a.fractured)
    for p in b.fractured:
        if p in left:
            left.remove(p)
        else:
            good.append(tr("{name} locked for good", name=short(wants[p - 1].line.template) if p > 0 else tr("unwanted modifier")))
    for w, x, y in zip(wants, a.status, b.status):
        if x != y:
            name = short(w.line.template)
            if w.optional:
                bad.append(f"{'+' if y else '−'} " + tr("unwanted {name}", name=name))
            elif y == HIT:
                good.append(f"{name} ✓")
            elif y == LOW:
                bad.append(tr("{name}, but a low tier", name=name))
            elif x == HIT:
                bad.append(tr("{name} lost", name=name))
            elif y == MISSING:
                bad.append(tr("low {name} removed", name=name))
    for i, word in enumerate(("prefix", "suffix")):
        d = b.junk[i] - a.junk[i]
        if b.crafted == MARK_P - i and a.crafted != b.crafted:
            good.append(tr("a mark that desecration replaces"))
            d -= 1
        if d:
            bad.append(f"{'+' if d > 0 else '−'}{abs(d)} " + tr(f"unwanted {word}"))
    return ", ".join(good + bad) or tr("nothing changes")


ROUTES = {"ready": "Buy it ready", "half": "Buy half-made and finish", "base": "Craft from a white base",
          "own": "Finish this item, start over if it fails", "keep": "Finish this item at any cost"}
_FORGE = {name for group in FORGE.values() for name, *_ in group}


def assumptions(plan: Plan) -> list[str]:
    """Which unverified rules the plan relies on: the game does not reveal them."""
    items = {n for n, *_ in plan.usage}
    out = []
    if items & set(CATALYSTS):
        out.append(tr("Catalysts: before the Exalted Orb raise quality to 20%. By community tests this makes matching "
                      "modifiers 5 times more likely. One catalyst gives 1%."))
    if any(n.split(" ")[-1] in BONES.values() for n in items):
        out.append(tr("Desecration: at the Well of Souls take a modifier you want; if there is none, take any other, but "
                      "not a low tier of what you want. Chances follow Craft of Exile."))
    if items & _FORGE or any(n.startswith("Bloodvial") for n in items):
        out.append(tr("Forgemark: mark the modifier, then reforge it at the bench. An item can be reforged only once. "
                      "Assumed that a prefix stays a prefix and a suffix stays a suffix."))
    return out


def step(title: str) -> str:
    """The name of an action in words."""
    if title.startswith("«"):                    # another half-made item: the title holds the templates of its modifiers
        return tr("buy one more with {what}", what=", ".join(short(t) for t in title[1:-1].split("» «")))
    return tr("New base") if title == NEW_BASE else tr("one more rare base") if title == RARE_BASE else title


def marked(targets: tuple[int, ...], wants: list[Want]) -> str:
    """Which modifiers to put a Forgemark on."""
    out = []
    for t in targets:
        if t > 0:
            name = short(wants[t - 1].line.template)
            out.append(name if wants[t - 1].optional else tr("low {name}", name=name))
        elif t in (DIRTY_P, DIRTY_S):
            out.append(tr("the unwanted desecrated modifier"))
        else:
            out.append(tr("any unwanted prefix") if t == -PREFIX else tr("any unwanted suffix"))
    return " + ".join(out)


def reason(why: tuple, wants: list[Want]) -> str:
    """Why this step is good, in words."""
    if why[0] == "eraser":
        return tr("The alloy's modifier is not a goal: it only takes the place of the bad desecrated one, and the next bone "
                  "removes it. No Omen of Light needed.")
    if why[0] == "breach":
        return tr("Its modifier is locked at once and lets quality go up to 40%. Modifiers locked earlier do not get in the way.")
    if why[0] == "flux":
        return tr("A resistance of another element is not lost: the flux turns it into the one you need, same tier. "
                  "If the item has several, it picks one at random.")
    if why[0] == "rune":
        return tr("With this rune the item can have one more crafted modifier. It takes a socket and cannot be taken out.")
    if why[0] == "fill":
        return tr("Everything needed on that side is already there. Filling its empty places makes the next step land where it "
                  "should and touch the good modifiers less often.")
    if why[0] == "bone_again":
        return tr("Reforging the desecrated modifier also frees its place: a new bone can be used after it.")
    if why[0] == "pair":
        return tr("Mark both, then reforge once: both places get locked, and orbs stop touching them.")
    if why[0] == "one_slot":
        return tr("Locked prefixes: {n}. One free prefix is left, so the new modifier can only go there.", n=why[2]) if why[1] == PREFIX \
            else tr("Locked suffixes: {n}. One free suffix is left, so the new modifier can only go there.", n=why[2])
    return tr("Keep {name} for now: it cannot roll twice, so everything else on its side comes {pct} more often.",
              name=short(wants[why[1]].line.template), pct=f"{why[2]:.0%}")


def path_html(plan: Plan, wants: list[Want]) -> str:
    """The whole path if you are lucky: identical steps in a row take one line; the reason is below the step, each
    one only once."""
    if len(plan.path) < 2 and not any(s.why for s in plan.path):
        return ""
    e, told = html.escape, set()
    out = [f"<p style='color:{GOLD}'>{tr('The way there, if it goes well:')}</p><ol>"]
    for s in plan.path:
        on = f" ({e(marked(s.targets, wants))})" if s.targets else ""
        often = f" <span style='color:{DIM}'>{tr('about {n} times', n=times(s.tries))}</span>" if s.tries >= 1.5 else ""
        out.append(f"<li><b>{e(step(s.title))}</b>{on}{often} → {e(change(s.before, s.after, wants))}")
        for why in s.why:
            if why[:2] not in told:
                told.add(why[:2])
                out.append(f"<br><span style='color:{GREEN}'>{e(reason(why, wants))}</span>")
        out.append("</li>")
    return "".join(out) + "</ol>"


def plan_html(plan: Plan, wants: list[Want], fmt, extra: float = 0.0) -> str:
    """extra: how much was already spent before the first step, on a base or a bought half-made item."""
    if not plan.action:
        return f"<p style='color:{GREEN}'><b>{tr('The item already has everything you want.')}</b></p>"
    e = html.escape
    rows: dict[tuple[str, str], float] = {}
    for o in plan.outcomes:
        key = (change(plan.start, o.state, wants), o.next)
        rows[key] = rows.get(key, 0.0) + o.p
    top = sorted(rows.items(), key=lambda r: -r[1])
    odds = tr("Half of the tries cost up to ≈ {median}, 1 in 10 costs more than ≈ {p90}. About {steps} actions.",
              median=fmt(plan.median + extra), p90=fmt(plan.p90 + extra), steps=times(plan.steps))
    out = [f"<p style='color:{DIM}'>{odds}</p>", f"<p>{tr('Next step:')} <b style='color:{GOLD}'>{e(step(plan.action))}</b>"]
    if plan.targets:
        out.append(" " + tr("on: {what}", what=e(marked(plan.targets, wants))))
    if plan.chance:
        out.append(tr(" — ≈ {p} to add a modifier you want", p=percent(plan.chance)))
    out.append("</p><table cellspacing='0' cellpadding='2'>")
    for (what, nxt), p in top[:6]:
        then = f"<span style='color:{GREEN}'>{tr('done')}</span>" if not nxt else e(step(nxt))
        out.append(f"<tr><td align='right'>≈ {percent(p)}&nbsp;</td><td>{e(what)}</td>"
                   f"<td style='color:{DIM}'>&nbsp;→ {then}</td></tr>")
    out.append("</table>")
    if len(top) > 6:
        out.append(f"<p style='color:{DIM}'>{tr('…and {n} rarer results', n=len(top) - 6)}</p>")
    out.append(path_html(plan, wants))
    out.append(f"<p style='color:{DIM}'>{tr('Spent on average:')}</p><table cellspacing='0' cellpadding='2'>")
    for name, n, cost in plan.usage[:9]:
        out.append(f"<tr><td align='right'>{times(n)} ×&nbsp;</td><td>{e(step(name))}</td>"
                   f"<td align='right' style='color:{DIM}'>&nbsp;≈ {fmt(cost)}</td></tr>")
    out.append("</table>")
    out += [f"<p style='color:{DIM}'>{e(a)}</p>" for a in assumptions(plan)]
    return "".join(out)


def item_line(state: State, wants: list[Want]) -> str:
    """What the listing already has: "Life ✓, Fire ✓, junk: 1 prefix, 1 suffix"."""
    out = [f"{short(w.line.template)} ✓" for w, s in zip(wants, state.status) if s == HIT and not w.optional]
    junk = [state.junk[sd - 1] + sum(s != MISSING and w.optional and w.line.side == sd for w, s in zip(wants, state.status))
            for sd in (PREFIX, SUFFIX)]
    if any(junk):
        out.append(tr("unwanted: {p} prefixes, {s} suffixes", p=junk[0], s=junk[1]))
    return ", ".join(out)


def routes_html(routes: list[Route], chosen: str, wants: list[Want], fmt, better: Route | None = None) -> str:
    """A table of ways and the plan of the chosen one. better: a way that pays off more than investing in your own
    item."""
    e = html.escape
    if not routes:
        return ""
    ordered = sorted(routes, key=lambda r: r.cost)
    out = ["<table cellspacing='0' cellpadding='4'>"]
    for r in ordered:
        name = f"<b>{tr(ROUTES[r.kind])}</b>" if r.kind == chosen else f"<a style='color:#8888ff' href='route:{r.kind}'>{tr(ROUTES[r.kind])}</a>"
        if r.kind == "ready":
            note = tr("{n} on sale", n=r.count) + f" <a style='color:#8888ff' href='{e(r.url)}'>{tr('open on trade')}</a>"
            price = tr("from {price}", price=fmt(r.cost))
        else:
            note = tr("about {n} actions", n=times(r.plan.steps)) if r.plan and r.plan.steps else ""
            price = "≈ " + fmt(r.cost)
        color = GREEN if r is ordered[0] else GOLD
        out.append(f"<tr><td>{name}</td><td align='right' style='color:{color}'><b>{price}</b></td>"
                   f"<td style='color:{DIM}'>{note}</td></tr>")
    out.append("</table>")
    if better:
        out.append(f"<p style='color:{RED}'><b>{tr('Do not put more currency into this item: sell it as it is.')}</b> "
                   + tr("{way} costs {price} instead of {own}.", way=tr(ROUTES[better.kind]), price=fmt(better.cost),
                        own=fmt(min(r.cost for r in routes if r.kind in ("own", "keep")))) + "</p>")
    r = next((r for r in ordered if r.kind == chosen), None)
    if r is None:
        return "".join(out)
    out.append(f"<h3 style='color:{GOLD}'>{tr(ROUTES[r.kind])}</h3>")
    if r.kind == "ready":
        out.append(f"<p>{tr('The cheapest ones cost about {median} each.', median=fmt(r.median))}</p>")
        return "".join(out)
    if r.kind == "half" and r.offers:
        out.append(f"<p>{tr('Buy one of these:')}</p><table cellspacing='0' cellpadding='2'>")
        for o in r.offers[:4]:
            out.append(f"<tr><td align='right'>{fmt(o.price)}&nbsp;</td><td>{e(o.name)}</td><td style='color:{DIM}'>&nbsp;"
                       f"{e(item_line(o.state, wants))}</td><td>&nbsp;<a style='color:#8888ff' href='{e(o.url)}'>"
                       f"{tr('open on trade')}</a></td></tr>")
        out.append("</table>")
        out.append(f"<p style='color:{DIM}'>{tr('The plan below is for the first one. After buying it press the hotkey over it.')}</p>")
    if r.plan:
        out.append(plan_html(r.plan, wants, fmt, r.cost - r.plan.cost))
    if r.finish:
        out.append("<p>" + tr("Last of all raise quality to {q}%: {n} × {name}, ≈ {price}. Not earlier: Omen of Catalysing "
                              "Exaltation spends quality.", q=r.finish.quality, n=r.finish.count, name=r.finish.catalyst,
                              price=fmt(r.finish.cost)) + "</p>")
    if r.reduced:
        out.append(f"<p style='color:{DIM}'>{tr('Many modifiers at once: Forgemarks, fracturing or desecration were left out.')}</p>")
    return "".join(out)


def level_text(level: Level) -> str:
    if level.saving <= 0:
        return ""
    levels = f"{level.low}–{level.high}" if level.low < level.high else str(level.high)
    text = tr("Best item level of a white base: {levels}, about {pct} cheaper than 82: useless top tiers cannot roll.",
              levels=levels, pct=f"{level.saving:.0%}")
    return f"{html.escape(text)} <a style='color:#8888ff' href='{level.high}'>{tr('Use it')}</a>"


def cheap_text(low: int, high: int, price: float, usual: float, level: int, fmt) -> str:
    levels = f"{low}–{high}" if low < high else str(high)
    return html.escape(tr("A white base of item level {levels} is enough: it costs {price} instead of {usual} at level {level}. "
                          "The plan below is for it.", levels=levels, price=fmt(price), usual=fmt(usual), level=level))


def sockets_text(n: int, price: float, fmt) -> str:
    return html.escape(tr("The white base is searched with {n} sockets and costs {price}. Untick «Exceptional base» for a usual one.",
                          n=n, price=fmt(price)))


def base_text(hint: BaseHint, fmt) -> str:
    text = tr("{base} holds {p} prefixes and {s} suffixes: crafting on it is about {price} cheaper. Worth it if the base itself "
              "costs less than that.", base=hint.name, p=hint.limits[0], s=hint.limits[1], price=fmt(hint.saving))
    return f"{html.escape(text)} <a style='color:#8888ff' href='base:{html.escape(hint.name)}'>{tr('Use it')}</a>"


class CraftWindow(QWidget):
    changed = Signal()                           # the target or the parameters changed
    class_changed = Signal(str)
    from_scratch = Signal()
    find = Signal()                              # look for bases and half-made items on trade
    route_picked = Signal(str)
    data_changed = Signal()                      # from the data loading thread

    def __init__(self):
        super().__init__(None)
        self.setWindowTitle(tr("PoE2 Overlay — Craft"))
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(QSS + "QTableWidget { background: #2a2a2a; gridline-color: #383838; border: none; }"
                                 "QTableWidget::indicator { width: 14px; height: 14px; border: 1px solid #666;"
                                 " border-radius: 3px; background: #383838; }"
                                 "QTableWidget::indicator:checked { background: #8888ff; border-color: #8888ff; }"
                                 "QTextBrowser { background: #242424; border: none; padding: 6px; }"
                                 "QHeaderView::section { background: #313131; color: #c8c8c8; border: none; padding: 4px; }")
        self.resize(1080, 720)
        self._filling = False
        self.cls: CraftClass | None = None
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.addItems(list(CLASSES))
        self.kind.setMaxVisibleItems(30)
        self.kind.currentTextChanged.connect(lambda t: None if self._filling else self.class_changed.emit(t))
        self.ilvl = QSpinBox()
        self.ilvl.setRange(1, 100)
        self.ilvl.setValue(82)
        self.base = QDoubleSpinBox()
        self.base.setRange(0, 1_000_000)
        self.base.setDecimals(2)
        self.base.setSingleStep(0.1)
        self.effort = QDoubleSpinBox()
        self.effort.setRange(0, 1000)
        self.effort.setDecimals(2)
        self.effort.setSingleStep(0.1)
        self.effort.setToolTip(tr(
            "What one action of yours is worth, in Chaos. 0 = the cheapest plan, even with thousands of clicks.\n"
            "Buying one more item on trade counts as 10 actions.\n"
            "It only affects the choice of the plan and is not included in the price."))
        self.goal = QComboBox()
        self.goal.setToolTip(tr("Ticks the usual modifiers for this item; then adjust tiers on the left"))
        self.goal.activated.connect(self._goal_picked)
        self.base_type = QComboBox()
        self.base_type.setMaxVisibleItems(30)
        self.base_type.setToolTip(tr("Which bases to look for on trade. Strong: at least 85% of the best defence or DPS"))
        self.exceptional = QCheckBox(tr("Exceptional base"))
        self.exceptional.setToolTip(tr("A white base with one more socket than usual"))
        for w, label in ((self.kind, "Item"), (self.goal, "Goal"), (self.base_type, "Base")):
            top.addWidget(QLabel(tr(label)))
            top.addWidget(w)
        top.addWidget(self.exceptional)
        top.addStretch(1)
        scratch = QPushButton(tr("White base"))
        scratch.setToolTip(tr("Forget the item from the game and plan from a white base"))
        scratch.clicked.connect(self.from_scratch.emit)
        top.addWidget(scratch)
        root.addLayout(top)
        row = QHBoxLayout()
        for w, label in ((self.ilvl, "Item level"), (self.base, "New base, Chaos"), (self.effort, "My time, Chaos per action")):
            row.addWidget(QLabel(tr(label)))
            row.addWidget(w)
        self.hint = QLabel("")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        self.hint.linkActivated.connect(self._use_hint)
        row.addStretch(1)
        self.search_button = QPushButton(tr("Find on trade"))
        self.search_button.setToolTip(tr("Looks for a white base and for half-made items with free slots, up to 9 searches"))
        self.search_button.clicked.connect(self.find.emit)
        row.addWidget(self.search_button)
        root.addLayout(row)
        root.addWidget(self.hint)
        self.hint.hide()
        self.item_label = QLabel("")
        self.item_label.setWordWrap(True)
        root.addWidget(self.item_label)
        mid = QHBoxLayout()
        left = QVBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search modifiers"))
        self.search.textChanged.connect(self._filter)
        left.addWidget(self.search)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels((tr("I want"), tr("This tier or better")))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setColumnWidth(1, 210)
        self.table.itemChanged.connect(self._edited)
        left.addWidget(self.table, 1)
        mid.addLayout(left, 5)
        self.result = QTextBrowser()
        self.result.setOpenLinks(False)
        self.result.anchorClicked.connect(self._link)
        mid.addWidget(self.result, 6)
        root.addLayout(mid, 1)
        self.status = QLabel("")
        self.status.setObjectName("Hint")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        for sig in (self.ilvl.valueChanged, self.base.valueChanged, self.effort.valueChanged, self.exceptional.toggled,
                    self.base_type.currentIndexChanged):
            sig.connect(self._edited)

    def _edited(self, *_a) -> None:
        if not self._filling:
            self.changed.emit()

    def set_hint(self, text: str) -> None:
        self.hint.setText(text)
        self.hint.setVisible(bool(text))

    def _use_hint(self, link: str) -> None:
        if link.startswith("base:"):
            self.base_type.setCurrentIndex(max(0, self.base_type.findData(link[5:])))
        else:
            self.ilvl.setValue(int(link))

    def _link(self, url: QUrl) -> None:
        if url.scheme() == "route":
            self.route_picked.emit(url.path())
        else:
            QDesktopServices.openUrl(url)

    def _goal_picked(self, i: int) -> None:
        goal = self.goal.itemData(i)
        if goal is not None and self.cls is not None:
            self.set_class(self.cls.name, self.cls, targets(goal, self.cls, self.ilvl.value()) or [], self.base_type.currentData())
            self.goal.setCurrentIndex(i)
            self._edited()

    # --- modifier list ----------------------------------------------------------------
    def set_class(self, name: str, cls: CraftClass | None, targets: list, base: str | None = None) -> None:
        """targets: [[modifier key, tier level], …]; base: the chosen base (None is the default)."""
        self._filling = True
        try:
            self.kind.setCurrentText(name)
            self.cls = cls
            self.goal.clear()
            self.goal.addItem(tr("Pick a goal…"), None)
            for g in goals_for(cls) if cls else ():
                self.goal.addItem(tr(g.title), g)
            self._fill_bases(cls, targets, base)
            self.table.setRowCount(0)
            chosen = {k: lv for k, lv in targets}
            for side, title in ((PREFIX, "Prefixes"), (SUFFIX, "Suffixes")) if cls else ():
                r = self.table.rowCount()
                self.table.insertRow(r)
                head = QTableWidgetItem(tr(title))
                head.setFlags(Qt.ItemIsEnabled)
                head.setForeground(Qt.lightGray)
                self.table.setItem(r, 0, head)
                self.table.setSpan(r, 0, 1, 2)
                lines = sorted((l for l in cls.lines if l.side == side and l.template != MARK), key=lambda l: (l.key not in chosen, l.guaranteed_only, short(l.template)))
                for line in lines:
                    r = self.table.rowCount()
                    self.table.insertRow(r)
                    it = QTableWidgetItem(line.template + origin(line))
                    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                    it.setCheckState(Qt.Checked if line.key in chosen else Qt.Unchecked)
                    it.setData(Qt.UserRole, line.key)
                    it.setToolTip(it.text())
                    self.table.setItem(r, 0, it)
                    combo = QComboBox()
                    n = len(line.tiers)
                    for i, t in enumerate(reversed(line.tiers)):
                        nums = re.findall(r"\([^)]*\)|\d+(?:\.\d+)?", t.text)
                        combo.addItem(f"T{i + 1}  {' / '.join(nums)}  (lvl {t.level})", t.level)
                    for quality, t in options(cls, line):
                        nums = " / ".join(dict.fromkeys(f"{scaled(x, quality):g}" for lo_hi in t.ranges for x in lo_hi))
                        need = tr("{q}% quality and Essence of the Breach", q=quality) if quality > HIGHEST / 2 else tr("{q}% quality", q=quality)
                        combo.addItem(f"T1 + {need}: {nums}", pack(t.level, quality))
                    want = chosen.get(line.key)
                    idx = combo.findData(want) if want is not None else -1
                    combo.setCurrentIndex(idx if idx >= 0 else min(2, n - 1))
                    combo.wheelEvent = lambda e: e.ignore()       # scrolling the list must not change the tiers
                    combo.currentIndexChanged.connect(self._edited)
                    self.table.setCellWidget(r, 1, combo)
        finally:
            self._filling = False
        self._filter()

    def _fill_bases(self, cls: CraftClass | None, chosen: list, base: str | None) -> None:
        self.base_type.clear()
        self.base_type.addItem(tr("Any base"), ANY)
        if cls is None:
            return
        wants = [Want(l, lv) for k, lv in chosen if (l := cls.line(k)) is not None]
        strong = best_bases(cls, wants)
        if strong:
            self.base_type.addItem(tr("Strong bases"), STRONG)
        for b in strong or sorted(cls.bases, key=lambda b: b.name):
            if b.limits != (3, 3):
                self.base_type.addItem(tr("{base}  (prefixes {p}, suffixes {s})", base=b.name, p=b.limits[0], s=b.limits[1]), b.name)
                continue
            stats = ", ".join(f"{k} {v}" for k, v in b.stats.items() if k in ("Armour", "Evasion Rating", "Energy Shield")
                              or k.endswith("Damage"))
            self.base_type.addItem(f"{b.name}  ({stats})" if stats else b.name, b.name)
        at = self.base_type.findData((STRONG if strong else ANY) if base is None else base)
        self.base_type.setCurrentIndex(max(at, 0))
        self.exceptional.setVisible(extra_sockets(cls.name) > 0)

    def targets(self) -> list[list]:
        out = []
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it.data(Qt.UserRole) and it.checkState() == Qt.Checked:
                out.append([it.data(Qt.UserRole), self.table.cellWidget(r, 1).currentData()])
        return out

    def _filter(self) -> None:
        words = self.search.text().lower().split()
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            self.table.setRowHidden(r, bool(it.data(Qt.UserRole)) and it.checkState() != Qt.Checked
                                    and not all(w in it.text().lower() for w in words))

    # --- display ------------------------------------------------------------------------
    def set_status(self, fetched_at: float, league: str, error: str, guessed: float = 0.0) -> None:
        if not fetched_at:
            self.status.setText(tr("Could not download modifiers from poe2db, will retry: {error}", error=error) if error
                                else tr("Downloading modifiers from poe2db…"))
            return
        age = (time.time() - fetched_at) / 3600
        when = tr("{n} h ago", n=f"{age:.0f}") if age < 48 else tr("{n} days ago", n=f"{age / 24:.0f}")
        text = tr("Weights: poe2db, updated {when}, league {league}. They are community estimates: the game does not "
                  "publish them, so every chance here is approximate.", when=when, league=league or "?")
        if guessed > 0.2:
            rough = tr("Rough numbers for this item type: {pct} of its pool has no published weight, it is taken from "
                       "similar modifiers.", pct=f"{guessed:.0%}")
            text += f"  <b style='color:{RED}'>{rough}</b>"
        if error:
            text += "  " + tr("Last update failed, using the old data: {error}", error=error)
        self.status.setText(text)

    def present(self) -> None:
        """Show without taking the focus away from the game."""
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.show()
        self.raise_()

    def toggle(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.setAttribute(Qt.WA_ShowWithoutActivating, False)
            self.show()
            self.raise_()
