"""Palette and QSS of the guide, matching the HUD (Dark Fantasy / PoE2): dark background, gold, muted text."""
from __future__ import annotations

from ui.styles import FONT_FAMILY, GOLD, GOLD_DARK, GOLD_DIM, GREEN, RED, TEXT, TEXT_DIM

BG = "#120E0A"
PANEL = "#1A150F"
CARD = "#211A12"
LINE = "#3A2E1C"
BLUE = "#9FC7FF"
AMBER = "#E8B04A"
PURPLE = "#D9A8FF"
BODY_FONT = "'Segoe UI', Roboto, sans-serif"

GRADE = {"good": GREEN, "warn": AMBER, "bad": RED, "": TEXT_DIM}
KIND_COLOR = {"perm": GOLD, "gem": BLUE, "item": "#C9B78F", "currency": "#B7A98C", "unlock": "#A8C99A"}
MARK_COLOR = {"npc": "#9FD4FF", "boss": "#FF8F70", "loc": "#C8E68A", "item": "#E6C98A"}

QSS = f"""
#CompanionRoot {{ background: {BG}; border: 1px solid {GOLD_DARK}; border-radius: 6px; }}
QWidget {{ color: {TEXT}; font-family: {BODY_FONT}; font-size: 12px; }}
QLabel {{ background: transparent; }}
QLabel#Title {{ font-family: {FONT_FAMILY}; font-size: 15px; color: {GOLD}; }}
QLabel#H2 {{ font-family: {FONT_FAMILY}; font-size: 14px; color: {GOLD_DIM}; padding-top: 4px; }}
QLabel#Muted {{ color: {TEXT_DIM}; font-size: 11px; }}
QLabel#Big {{ font-family: {FONT_FAMILY}; font-size: 34px; color: {GOLD}; }}
QFrame#Card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 5px; }}
QFrame#Strip {{ background: {BG}; border: 1px solid {GOLD_DARK}; border-radius: 6px; }}
QFrame#Sep {{ min-height: 1px; max-height: 1px; border: none;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 rgba(200,170,110,0), stop:0.5 {GOLD_DIM},
    stop:1 rgba(200,170,110,0)); }}
QTabBar::tab {{ background: transparent; color: {TEXT_DIM}; padding: 6px 10px; border: none;
    font-family: {FONT_FAMILY}; font-size: 13px; }}
QTabBar::tab:selected {{ color: {GOLD}; border-bottom: 2px solid {GOLD_DIM}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {LINE}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 4px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QPushButton {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 4px; padding: 4px 10px; color: {TEXT}; }}
QPushButton:hover {{ border-color: {GOLD_DIM}; }}
QPushButton:checked {{ background: #3A2E1C; border-color: {GOLD}; color: {GOLD}; }}
QPushButton:disabled {{ color: {TEXT_DIM}; }}
QPushButton#Primary {{ background: #5A4320; border-color: {GOLD_DIM}; color: {GOLD}; font-weight: 600; }}
QPushButton#Flat {{ background: transparent; border: none; padding: 2px 6px; color: {TEXT_DIM}; font-size: 14px; }}
QPushButton#Flat:hover {{ color: {GOLD}; }}
QPushButton#Chip {{ border-radius: 10px; padding: 2px 9px; font-size: 11px; }}
QPushButton#Chip[inPreset="true"] {{ border-color: {GOLD_DARK}; }}
QLineEdit, QSpinBox, QComboBox {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 3px; padding: 3px 6px;
    color: {TEXT}; selection-background-color: {GOLD_DARK}; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {GOLD_DIM}; }}
QComboBox QAbstractItemView {{ background: {PANEL}; color: {TEXT}; selection-background-color: #3A2E1C; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ width: 0; border: none; }}
QTableWidget {{ background: transparent; gridline-color: {LINE}; border: none; }}
QHeaderView::section {{ background: transparent; color: {TEXT_DIM}; border: none; border-bottom: 1px solid {LINE};
    padding: 3px; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {GOLD_DARK}; }}
QMenu {{ background: {PANEL}; color: {TEXT}; border: 1px solid {GOLD_DARK}; }}
QMenu::item:selected {{ background: #3A2E1C; }}
"""


def markup(text: str) -> str:
    """"Talk to {npc:Renly}" → coloured HTML for QLabel (rich text)."""
    import html
    import re

    s = html.escape(str(text))
    return re.sub(r"\{(npc|boss|loc|item):([^}]+)\}",
                  lambda m: f"<span style='color:{MARK_COLOR[m.group(1)]}'>{m.group(2)}</span>", s)
