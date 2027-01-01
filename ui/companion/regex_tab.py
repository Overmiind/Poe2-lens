"""Regex tab: a search string for vendors/stash/relics, copied to the clipboard."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from companion.regex_builder import LIMIT, RegexBuilder
from ui.companion import theme
from ui.companion.widgets import FlowLayout, card, chip, clear_layout, label


class RegexTab(QWidget):
    def __init__(self, rx: RegexBuilder, notify):
        super().__init__()
        self.rx, self.notify = rx, notify
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 6, 8, 8)
        v.setSpacing(6)

        seg = QHBoxLayout()
        self.b_vendor = chip("Vendor / stash")
        self.b_relic = chip("Relics")
        self.b_vendor.clicked.connect(lambda: self._mode("vendor"))
        self.b_relic.clicked.connect(lambda: self._mode("relic"))
        seg.addWidget(self.b_vendor)
        seg.addWidget(self.b_relic)
        seg.addStretch(1)
        v.addLayout(seg)

        c, cv = card()
        self.out = label(rich=False)
        self.out.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.out.setStyleSheet(f"font-family: Consolas, monospace; color: {theme.GOLD}; font-size: 13px;")
        cv.addWidget(self.out)
        row = QHBoxLayout()
        self.len = label(name="Muted")
        row.addWidget(self.len, 1)
        clr = QPushButton("Clear")
        clr.clicked.connect(self._clear)
        cp = QPushButton("Copy")
        cp.setObjectName("Primary")
        cp.clicked.connect(self._copy)
        row.addWidget(clr)
        row.addWidget(cp)
        cv.addLayout(row)
        v.addWidget(c)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        v.addWidget(scroll, 1)
        body = QWidget()
        scroll.setWidget(body)
        self.lists = QVBoxLayout(body)
        self.lists.setContentsMargins(0, 0, 4, 0)
        self.lists.setSpacing(4)
        self.render()

    def _mode(self, m: str) -> None:
        self.rx.mode = m
        self.rx.save()
        self.render()

    def _clear(self) -> None:
        self.rx.clear()
        self.render()

    def _copy(self) -> None:
        s = self.rx.build()
        if s:
            QGuiApplication.clipboard().setText(s)
            self.notify("Copied — paste into the in-game search (Ctrl+F)", 2200)

    def _flow(self) -> FlowLayout:
        w = QWidget()
        f = FlowLayout(w, 4)
        self.lists.addWidget(w)
        return f

    def render(self) -> None:
        rx = self.rx
        self.b_vendor.setChecked(rx.mode == "vendor")
        self.b_relic.setChecked(rx.mode == "relic")
        clear_layout(self.lists)
        if rx.mode == "vendor":
            active = rx.active_preset()
            self.lists.addWidget(label("Act presets <span style='color:#9C927E'>(click again to clear)</span>", "H2"))
            f = self._flow()
            for name in rx.presets:
                b = chip(name)
                b.setChecked(name == active)
                b.clicked.connect(lambda _=False, n=name: (rx.apply_preset(n), self.render()))
                f.addWidget(b)
            in_preset = set(rx.preset_keys(active)) if active else set()
            for gi, g in enumerate(rx.groups):
                single = " <span style='color:#9C927E'>(pick one)</span>" if g.get("type") == "single" else ""
                self.lists.addWidget(label(html.escape(g["name"]) + single, "H2"))
                f = self._flow()
                for oi, o in enumerate(g["options"]):
                    b = chip(o["label"], tip=o["re"])
                    b.setChecked(rx.is_on(gi, oi))
                    b.setProperty("inPreset", f"{gi}:{oi}" in in_preset)
                    b.clicked.connect(lambda _=False, a=gi, o2=oi: (rx.toggle_option(a, o2), self.render()))
                    f.addWidget(b)
            for key, title, ph in (("custom", "Custom terms", "e.g. lacquered|ruby  (separate with |)"),
                                   ("excl", "Exclude", "e.g. quiver  → adds a !quiver filter")):
                self.lists.addWidget(label(title, "H2"))
                ed = QLineEdit(str(rx.sv.get(key, "")))
                ed.setPlaceholderText(ph)
                ed.textChanged.connect(lambda t, k=key: (rx.set_text(k, t), self._update()))
                self.lists.addWidget(ed)
        else:
            self.lists.addWidget(label("Pick the relic mods you want. “Any of” highlights relics with at least one; "
                                       "“All of” needs every pick on the same relic. S/M/L = relic size.", "Muted"))
            f = self._flow()
            for j, t in (("any", "Any of"), ("all", "All of")):
                b = chip(t)
                b.setChecked((rx.sr.get("_join") == "all") == (j == "all"))
                b.clicked.connect(lambda _=False, jj=j: (rx.set_join(jj), self.render()))
                f.addWidget(b)
            for kind, title in (("prefix", "Prefixes"), ("suffix", "Suffixes")):
                self.lists.addWidget(label(title, "H2"))
                f = self._flow()
                for i, m in enumerate(rx.relics):
                    if m.get("kind") != kind:
                        continue
                    sizes = "/".join(s[0] for s in m.get("sizes") or [])
                    b = chip(m["mod"].replace("#", "x") + f"  {sizes}", tip=m["re"])
                    b.setChecked(rx.relic_on(i))
                    b.clicked.connect(lambda _=False, k=i: (rx.toggle_relic(k), self._update()))
                    f.addWidget(b)
        self.lists.addStretch(1)
        self._update()

    def _update(self) -> None:
        s = self.rx.build()
        self.out.setText(s or "Pick options below…")
        over = len(s) > LIMIT
        self.len.setText(f"<span style='color:{theme.RED if over else theme.TEXT_DIM}'>{len(s)} / {LIMIT} characters"
                         f"{' — too long for the game' if over else ''}</span>" if s else "")
