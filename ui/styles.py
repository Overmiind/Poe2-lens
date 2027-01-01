"""Palette and QSS in the Dark Fantasy / PoE2 style."""
from __future__ import annotations

GOLD = "#FFD700"
GOLD_DIM = "#C8AA6E"
GOLD_DARK = "#7A6136"
BG = "rgba(14, 11, 8, 224)"
TEXT = "#E8DFC9"
TEXT_DIM = "#9C927E"
GREEN = "#8FD16A"
RED = "#E0533D"

FONT_FAMILY = "Fontin SmallCaps, Fontin, Cinzel, Georgia, serif"

HUD_QSS = f"""
#HudRoot {{
    background-color: {BG};
    border: 1px solid {GOLD_DARK};
    border-radius: 6px;
}}
QLabel {{
    color: {TEXT};
    font-family: {FONT_FAMILY};
    font-size: 13px;
    background: transparent;
}}
QLabel#Timer {{ color: {TEXT}; font-size: 17px; font-weight: 600; }}
QLabel#Gold  {{ color: {GOLD}; font-size: 13px; }}
QLabel#Xp    {{ color: #9FC7FF; font-size: 13px; }}
QLabel#Profit {{ color: {GOLD}; font-size: 16px; font-weight: 600; }}
QLabel#ProfitRate {{ color: {TEXT_DIM}; font-size: 12px; }}
QLabel#LootName {{ color: {TEXT}; font-size: 12px; }}
QLabel#LootValue {{ color: {GOLD_DIM}; font-size: 12px; }}
QLabel#LootCount {{ color: {GREEN}; font-size: 12px; }}
QLabel#Status {{ color: {TEXT_DIM}; font-size: 11px; }}
QPushButton#HudClose {{
    color: {TEXT_DIM}; background: transparent; border: none; font-size: 18px; padding: 0;
}}
QPushButton#HudClose:hover {{ color: {RED}; }}
QFrame#GoldSeparator {{
    min-height: 1px; max-height: 1px; border: none;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 rgba(200,170,110,0), stop:0.5 {GOLD_DIM}, stop:1 rgba(200,170,110,0));
}}
QMenu {{
    background-color: #17130E; color: {TEXT}; border: 1px solid {GOLD_DARK};
    font-family: {FONT_FAMILY};
}}
QMenu::item:selected {{ background-color: #3A2E1C; }}
"""
