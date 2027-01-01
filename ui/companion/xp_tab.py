"""XP tab: the experience multiplier in the current zone, the full experience range, waystone tiers."""
from __future__ import annotations

import html

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QHBoxLayout, QScrollArea, QSpinBox, QVBoxLayout, QWidget

from companion import xp
from companion.xp import ZoneLevels
from ui.companion import theme
from ui.companion.widgets import card, label


class XpBars(QWidget):
    """"% of experience" bars for zone levels around the character; the current zone is highlighted."""

    def __init__(self):
        super().__init__()
        self.level, self.area = 0, 0
        self.rows: list[tuple[int, float]] = []

    def set(self, level: int, area: int | None) -> None:
        self.level, self.area = level, area or 0
        s = xp.safe_range(level)
        self.rows = [(a, xp.multiplier(level, a)) for a in range(max(1, level - s - 6), min(100, level + s + 6) + 1)]
        self.setFixedHeight(len(self.rows) * 15 + 4)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        f = QFont("Segoe UI")
        f.setPixelSize(11)
        p.setFont(f)
        w = self.width()
        for i, (a, m) in enumerate(self.rows):
            y = 2 + i * 15
            cur = a == self.area
            if cur:
                p.fillRect(QRectF(0, y - 1, w, 15), QColor(255, 215, 0, 28))
            p.setPen(QColor(theme.GOLD if cur else theme.TEXT_DIM))
            p.drawText(QRectF(0, y, 28, 13), Qt.AlignRight | Qt.AlignVCenter, str(a))
            track = QRectF(36, y + 3, w - 84, 8)
            p.fillRect(track, QColor(theme.CARD))
            p.fillRect(QRectF(track.x(), track.y(), max(1.0, track.width() * m), track.height()),
                       QColor(theme.GRADE[xp.grade(m)]))
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(w - 44, y, 44, 13), Qt.AlignRight | Qt.AlignVCenter, f"{round(m * 100)}%")
        p.end()


class XpTab(QWidget):
    def __init__(self, levels: ZoneLevels):
        super().__init__()
        self.levels = levels
        self.char: dict | None = None       # {name, level}
        self.area: dict | None = None       # {level, id, name}
        self.log_ok: bool | None = None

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
        self.source = label(name="Muted")
        v.addWidget(self.source)

        c, cv = card()
        top = QHBoxLayout()
        left = QVBoxLayout()
        self.who = label()
        self.where = label()
        left.addWidget(self.who)
        left.addWidget(self.where)
        top.addLayout(left, 1)
        self.pct = label("—", "Big", wrap=False)
        top.addWidget(self.pct)
        cv.addLayout(top)
        self.verdict = label()
        cv.addWidget(self.verdict)
        v.addWidget(c)

        ins = QHBoxLayout()
        ins.addWidget(label("Plan: my level", "Muted", wrap=False))
        self.lvl_in = QSpinBox()
        self.lvl_in.setRange(0, 100)
        self.lvl_in.setSpecialValueText("auto")
        ins.addWidget(self.lvl_in)
        ins.addWidget(label("area level", "Muted", wrap=False))
        self.area_in = QSpinBox()
        self.area_in.setRange(0, 100)
        self.area_in.setSpecialValueText("auto")
        ins.addWidget(self.area_in)
        ins.addStretch(1)
        self.lvl_in.valueChanged.connect(lambda _v: self.render())
        self.area_in.valueChanged.connect(lambda _v: self.render())
        v.addLayout(ins)

        self.rule = label()
        v.addWidget(self.rule)
        self.range = label()
        v.addWidget(self.range)
        self.bars = XpBars()
        v.addWidget(self.bars)
        v.addWidget(label("Waystones", "H2"))
        self.maps = label()
        v.addWidget(self.maps)
        v.addStretch(1)
        self.render()

    # --- data -----------------------------------------------------------------------------------
    def level(self) -> int | None:
        return self.lvl_in.value() or (self.char or {}).get("level")

    def area_level(self) -> int | None:
        return self.area_in.value() or (self.area or {}).get("level")

    def render(self) -> None:
        if self.log_ok is False:
            self.source.setText(f"<span style='color:{theme.RED}'>○ Game log not found</span> — set the Client.txt "
                                "path in Settings (F7) so level and area level update by themselves.")
        else:
            ch = (self.char or {}).get("level")
            ar = (self.area or {}).get("level")
            self.source.setText(f"<span style='color:{theme.GREEN}'>● Reading from the game log</span> — "
                                + (f"level {ch}" if ch else "no level-up found yet") + " · "
                                + (f"area {ar}" if ar else "enter any area"))
        L, A = self.level(), self.area_level()
        name = (self.char or {}).get("name") if not self.lvl_in.value() else ""
        self.who.setText(f"<span style='color:{theme.TEXT_DIM}'>Character</span> "
                         + (f"<b>{html.escape(name + ' · ' if name else '')}Lv {L}</b>" if L
                            else "unknown — level up once or type it below"))
        an = (self.area or {}).get("name") if not self.area_in.value() else ""
        self.where.setText(f"<span style='color:{theme.TEXT_DIM}'>Area</span> "
                           + (f"<b>{html.escape(an + ' · ' if an else '')}Lv {A}</b>" if A else "enter an area"))
        if L and A:
            m = xp.multiplier(L, A)
            col = theme.GRADE[xp.grade(m)]
            self.pct.setText(f"<span style='color:{col}'>{round(m * 100)}%</span>")
            self.verdict.setText(html.escape(xp.verdict(L, A)))
        else:
            self.pct.setText("—")
            self.verdict.setText("")
        bands = " ".join(
            f"<span style='color:{theme.GOLD if L and a <= L <= b else theme.TEXT_DIM}'>"
            f"<b>±{xp.safe_range(a)}</b> Lv {a}{'–' + str(b) if b > a else '+'}</span>" for a, b in xp.RULE_BANDS)
        self.rule.setText("Full-XP range by level: " + bands)
        if not L:
            self.range.setText("<span style='color:#9C927E'>Needs your character level.</span>")
            self.bars.hide()
            self.maps.setText("")
            return
        s = xp.safe_range(L)
        lo, hi = max(1, L - s), min(100, L + s)
        g = self.levels.get(an) if an else None
        extra = ""
        if g and g.get("lvl"):
            st = self.levels.status(g, L)
            extra = f" · guide: be Lv {g['lvl']} here <span style='color:{theme.GRADE[st]}'>●</span>"
            if g.get("great"):
                extra += f" <span style='color:{theme.AMBER}'>⚡ great EXP</span>"
        self.range.setText(f"<b>Area level {lo} – {hi}</b> <span style='color:{theme.TEXT_DIM}'>(±{s} around Lv {L})"
                           f"</span>{extra}")
        self.bars.show()
        self.bars.set(L, A)
        tiers = xp.waystone_tiers(L)
        chips = " ".join(f"<span style='color:{theme.GRADE[xp.grade(m)]}'>T{t}</span>" for t, _a, m in tiers)
        ok = [x for x in tiers if x[2] >= 0.999]
        if L < 55:
            self.maps.setText("<span style='color:#9C927E'>Comes into play in the endgame (area level 65+).</span>")
        elif ok:
            self.maps.setText(f"Full XP: <b>Tier {ok[0][0]}–{ok[-1][0]}</b> <span style='color:{theme.TEXT_DIM}'>"
                              f"(area {ok[0][1]}–{ok[-1][1]})</span><br>{chips}")
        else:
            self.maps.setText(f"<span style='color:{theme.RED}'>No waystone tier gives full XP at Lv {L}.</span><br>{chips}")

    def multiplier_now(self) -> float | None:
        L, A = (self.char or {}).get("level"), (self.area or {}).get("level")
        return xp.multiplier(L, A) if L and A else None
