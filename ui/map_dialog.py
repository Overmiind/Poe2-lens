"""Map info (Alt+Q) for PoE2 waystones and tablets, a window in the style of PoE Overlay's item frame.

Properties (Tier, Quantity, Rarity, Pack Size…) and waystone modifiers; modifiers from the "dangerous" list (the
``map_danger_mods`` setting) are red, with a summary and a wiki link at the bottom. Templates: a case-insensitive
substring, ``#`` = any number.

On a tablet the modifiers are clickable: the ticked ones accumulate in ``tablet_wanted_mods``, and the window gives a
regex that highlights tablets with any of them in the stash.
"""
from __future__ import annotations

import re

from PySide6.QtCore import Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QVBoxLayout, QWidget

from config import _DEFAULT_DANGER as DEFAULT_DANGER
from pricing.item_text import ParsedItem
from pricing.trade_api import is_tablet
from ui.evaluate import style as S
from ui.evaluate.dialog import ClickLabel, PoeDialog, _hcenter
from ui.evaluate.widgets import ItemHeader, QueryLine, Separator
from ui.i18n import tr


__all__ = ["DEFAULT_DANGER", "MapDialog", "compile_patterns", "dangerous", "is_tablet", "is_waystone"]


def compile_patterns(patterns: list[str]) -> list[re.Pattern]:
    out = []
    for p in patterns:
        p = p.strip()
        if p:
            out.append(re.compile(re.escape(p).replace(r"\#", r"[+-]?\d+(?:\.\d+)?"), re.IGNORECASE))
    return out


def dangerous(item: ParsedItem, patterns: list[re.Pattern]) -> list[int]:
    return [i for i, m in enumerate(item.mods) if any(p.search(m.text) for p in patterns)]


def is_waystone(item: ParsedItem) -> bool:
    return "waystone" in item.item_class.lower() or "waystone" in item.base_type.lower()


class MapDialog(PoeDialog):
    open_wiki = Signal()
    mod_wanted = Signal(str, bool)        # tablet: modifier template, whether it is ticked

    REGEX_LIMIT = 250             # the stash search field; poe2.re and poe2-regex-ru count it the same way

    def build(self, item: ParsedItem, danger_patterns: list[str], regex: str = "",
              wanted: list[str] | None = None) -> list[int]:
        """wanted: the ticked tablet modifiers (None: this is a waystone, look for dangerous modifiers)."""
        frame, fv = self._new_frame()
        kind = item.rarity_key
        header = ItemHeader(item, queryable=False)
        fv.addWidget(header)
        detail = QWidget()
        detail.setMinimumSize(S.z(S.DETAIL_MIN_W), S.z(60))
        dv = QVBoxLayout(detail)
        pad = S.z(S.DETAIL_PADDING)
        dv.setContentsMargins(pad, pad, pad, pad)
        dv.setSpacing(0)

        def block(lines):
            for w in lines:
                dv.addWidget(w)
            dv.addWidget(Separator(kind))

        if item.properties:
            block([QueryLine([(f"{k}: ", S.LIGHT_DARK_GREY), (v, S.WHITE)], queryable=False)
                   for k, v in item.properties])
        if item.item_level:
            block([QueryLine([(tr("Item Level: "), S.LIGHT_DARK_GREY), (str(item.item_level), S.WHITE)],
                             queryable=False)])
        tablet = wanted is not None
        bad = [] if tablet else dangerous(item, compile_patterns(danger_patterns))
        if item.mods:
            lines = []
            for i, m in enumerate(item.mods):
                color = S.RED if i in bad else S.MOD_COLORS.get(m.kind, S.PURPLE)
                line = QueryLine([(m.text, color)], queryable=tablet, active=tablet and m.template in wanted)
                if tablet:
                    line.toggled.connect(lambda on, t=m.template: self.mod_wanted.emit(t, on))
                lines.append(line)
            block(lines)
        if item.states:
            block([QueryLine([(s, S.CORRUPTED if s == "Corrupted" else S.LIGHT_DARK_GREY)], queryable=False)
                   for s in item.states])
        if tablet:
            summary = QueryLine([(tr("Click the modifiers you want. Picked: "), S.LIGHT_DARK_GREY), (str(len(wanted)), S.WHITE)],
                                queryable=False)
        elif bad:
            summary = QueryLine([(tr("Dangerous modifiers: "), S.LIGHT_DARK_GREY), (str(len(bad)), S.RED)],
                                queryable=False)
        else:
            summary = QueryLine([(tr("No dangerous modifiers"), S.POSITIVE)], queryable=False)
        block([summary])
        if regex:
            over = len(regex) > self.REGEX_LIMIT
            what = tr("show tablets with any picked modifier") if tablet else tr("hide dangerous waystones")
            hint = tr("Copy stash regex: {what} ({n} chars, over {limit}: shorten the list)" if over else
                      "Copy stash regex: {what} ({n} chars)", what=what, n=len(regex), limit=self.REGEX_LIMIT)
            copy = ClickLabel(hint, S.RED if over else S.LIGHT_DARK_GREY)
            copy.setToolTip(regex)
            copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(regex))
            dv.addLayout(_hcenter(copy))
        wiki = ClickLabel(tr("Open in wiki?"))
        wiki.clicked.connect(self.open_wiki.emit)
        dv.addLayout(_hcenter(wiki))
        fv.addWidget(detail)
        w = max(S.z(S.DETAIL_MIN_W + 2 * S.DETAIL_PADDING), header.minimum_text_width(),
                max((l.minimumWidth() + 2 * pad for l in detail.findChildren(QueryLine)), default=0))
        frame.setMinimumWidth(w)
        self.refit()
        return bad
