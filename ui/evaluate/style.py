"""Visual constants of the evaluation window, 1:1 with PoE Overlay (Community Fork, MIT): src/styles/_variables.scss,
item-frame*.scss, evaluate-*.scss, ngx-charts nightLights.

Sizes are in CSS pixels; Qt scales them to the monitor's DPI, and ``settings.dialog_zoom`` scales them further (like the
Zoom setting in PoE Overlay).
"""
from __future__ import annotations

import logging

from PySide6.QtGui import QColor, QFont, QFontDatabase

import config

log = logging.getLogger(__name__)

# --- _variables.scss -------------------------------------------------------
RARITY_COLORS = {
    "normal": "#c8c8c8", "magic": "#8888ff", "rare": "#ffff77", "unique": "#af6025",
    "uniquefoil": "#82ad6a", "currency": "#aa9e82", "gem": "#1ba29b",
}
WHITE = "#ffffff"
LIGHT_GREY = "#c8c8c8"        # $light-grey: totals, active elements
LIGHT_DARK_GREY = "#7f7f7f"   # $light-dark-grey: main text of the frame
PURPLE = "#8888ff"            # $purple: explicit/implicit modifiers, the theme's primary
BLUE = "#b4b4ff"              # $blue: crafted/enchant/rune
FRACTURED = "#a29162"
RED = "#e63244"               # $red: "fixer" table rows
CORRUPTED = "#d20000"
POSITIVE = "#90ee90"          # CSS lightgreen
NEGATIVE = "#ff0000"          # CSS red
QUERY_ACTIVE_BG = QColor(170, 158, 130, int(0.3 * 255))
POPOVER_BG = QColor(0, 0, 0, int(0.97 * 255))
TOOLTIP_BG = QColor(35, 35, 35)

MOD_COLORS = {"explicit": PURPLE, "implicit": PURPLE, "rune": BLUE, "enchant": BLUE, "crafted": BLUE,
              "fractured": FRACTURED, "desecrated": PURPLE}

# --- ngx-charts colorSets 'nightLights' --------------------------------------
NIGHT_LIGHTS = ["#4e31a5", "#9c25a7", "#3065ab", "#57468b", "#904497", "#46648b", "#32118d", "#a00fb3",
                "#1052a2", "#6e51bd", "#b63cc3", "#6c97cb", "#8671c1", "#b455be", "#7496c3"]
AREA_OPACITY = 0.8

# --- sizes (CSS px) ------------------------------------------------------------
DETAIL_MIN_W = 396
DETAIL_MIN_H = 115
DETAIL_PADDING = 2
HEADER_H = 33
HEADER_DOUBLE_H = 53
HEADER_PAD_X = 20
HEADER_FONT_PX = 19
BODY_FONT_PX = 14
QUERY_LINE_H = 17
SEPARATOR_W, SEPARATOR_H, SEPARATOR_MARGIN = 220, 2, 3
CURRENCY_IMG = 32
RATE_MAX_W, RATE_PAD_LEFT = 340, 60
RATE_HINT_W = 64              # room for "(0.6 Div)"
RATE_CHART_W, RATE_CHART_H = 110, 40
SEARCH_CHART_W, SEARCH_CHART_H = 396, 130
DIALOG_W = 420                # constant width: the window does not jump with the length of the modifiers
TABLE_ROWS = 8                # list rows without scrolling
TOOLS_W = 360
# the price, the summary and the whole list: this much room is kept while waiting for the answer
RESULT_H = 266
TABLE_ROW_H = 19
ICON_PX = 24

# --- item-frame-separator.component.scss (exact gradients) -------------------------
SEPARATOR_GRADIENTS: dict[str, list[tuple[float, int, int, int, float]]] = {
    "normal": [
        (0.0, 0, 0, 0, 0.0), (0.06, 4, 3, 3, 0.04), (0.07, 5, 4, 4, 0.06),
        (0.11, 13, 11, 9, 0.12), (0.13, 17, 15, 12, 0.17), (0.19, 36, 30, 25, 0.31),
        (0.2, 39, 33, 27, 0.35), (0.27, 65, 55, 45, 0.64), (0.28, 69, 58, 48, 0.67),
        (0.3, 73, 62, 51, 0.72), (0.33, 80, 68, 56, 0.78), (0.38, 86, 72, 59, 0.87),
        (0.41, 89, 75, 61, 0.9), (0.45, 89, 75, 61, 0.93), (0.51, 88, 75, 62, 0.93),
        (0.54, 90, 77, 63, 0.93), (0.55, 90, 77, 63, 0.93), (0.63, 86, 73, 59, 0.87),
        (0.64, 86, 73, 59, 0.85), (0.66, 83, 71, 57, 0.8), (0.68, 80, 68, 55, 0.76),
        (0.72, 70, 60, 49, 0.68), (0.73, 68, 58, 48, 0.64), (0.82, 34, 29, 25, 0.31),
        (0.83, 30, 26, 22, 0.28), (0.88, 15, 13, 10, 0.14), (0.93, 6, 5, 5, 0.06),
        (0.95, 4, 4, 4, 0.03), (1.0, 0, 0, 0, 0.0),
    ],
    "magic": [
        (0.0, 0, 0, 0, 0.0), (0.06, 3, 2, 5, 0.04), (0.11, 10, 8, 16, 0.12),
        (0.13, 13, 10, 21, 0.17), (0.19, 27, 20, 44, 0.31), (0.27, 51, 39, 86, 0.64),
        (0.28, 54, 41, 91, 0.67), (0.3, 58, 43, 97, 0.72), (0.33, 63, 47, 107, 0.78),
        (0.38, 69, 51, 116, 0.87), (0.4, 71, 52, 120, 0.89), (0.45, 74, 55, 121, 0.93),
        (0.46, 75, 56, 121, 0.93), (0.51, 73, 56, 120, 0.93), (0.54, 75, 55, 122, 0.93),
        (0.55, 74, 55, 121, 0.93), (0.63, 69, 51, 117, 0.87), (0.66, 65, 49, 110, 0.8),
        (0.68, 63, 47, 106, 0.76), (0.72, 56, 42, 93, 0.68), (0.73, 54, 41, 90, 0.64),
        (0.81, 29, 22, 48, 0.35), (0.82, 27, 20, 44, 0.31), (0.88, 13, 9, 21, 0.14),
        (0.95, 3, 2, 5, 0.03), (1.0, 0, 0, 0, 0.0),
    ],
    "rare": [
        (0.0, 1, 0, 0, 0.0), (0.05, 6, 4, 2, 0.03), (0.06, 9, 6, 3, 0.04),
        (0.11, 22, 16, 7, 0.12), (0.12, 24, 18, 8, 0.14), (0.19, 55, 40, 18, 0.31),
        (0.27, 105, 76, 33, 0.64), (0.28, 111, 81, 35, 0.67), (0.3, 118, 87, 37, 0.72),
        (0.33, 129, 95, 40, 0.78), (0.38, 139, 102, 43, 0.87), (0.4, 143, 105, 44, 0.89),
        (0.45, 144, 106, 45, 0.93), (0.47, 145, 107, 46, 0.93), (0.48, 143, 105, 46, 0.93),
        (0.54, 145, 107, 46, 0.93), (0.55, 145, 107, 46, 0.93), (0.6, 143, 105, 44, 0.89),
        (0.63, 138, 101, 43, 0.87), (0.66, 133, 97, 41, 0.8), (0.68, 129, 94, 40, 0.76),
        (0.72, 114, 84, 36, 0.68), (0.73, 110, 81, 35, 0.64), (0.8, 64, 47, 21, 0.38),
        (0.82, 54, 40, 18, 0.31), (0.84, 44, 32, 15, 0.25), (0.88, 24, 17, 8, 0.14),
        (0.95, 6, 5, 2, 0.03), (1.0, 1, 0, 0, 0.0),
    ],
    "unique": [
        (0.0, 1, 0, 0, 0.0), (0.05, 6, 3, 2, 0.03), (0.06, 9, 4, 3, 0.04),
        (0.11, 22, 11, 7, 0.12), (0.12, 24, 12, 8, 0.14), (0.17, 47, 24, 16, 0.26),
        (0.19, 59, 30, 19, 0.31), (0.27, 105, 53, 33, 0.64), (0.28, 111, 56, 35, 0.67),
        (0.3, 120, 60, 38, 0.72), (0.32, 128, 64, 40, 0.76), (0.38, 139, 70, 43, 0.87),
        (0.4, 143, 72, 44, 0.89), (0.45, 145, 74, 46, 0.93), (0.46, 145, 74, 46, 0.93),
        (0.55, 144, 73, 45, 0.93), (0.6, 143, 72, 44, 0.89), (0.63, 138, 69, 43, 0.87),
        (0.66, 133, 67, 41, 0.8), (0.68, 129, 65, 40, 0.76), (0.72, 114, 58, 36, 0.68),
        (0.73, 110, 56, 35, 0.64), (0.82, 52, 27, 17, 0.31), (0.83, 46, 24, 15, 0.28),
        (0.88, 24, 12, 8, 0.14), (0.95, 6, 3, 2, 0.03), (1.0, 1, 0, 0, 0.0),
    ],
    "uniquefoil": [
        (0.0, 0, 0, 0, 0.0), (0.06, 0, 0, 0, 0.04), (0.07, 0, 0, 0, 0.06),
        (0.08, 16, 16, 0, 0.08), (0.1, 19, 19, 0, 0.11), (0.11, 25, 16, 0, 0.12),
        (0.12, 28, 21, 0, 0.14), (0.13, 26, 20, 0, 0.16), (0.14, 32, 27, 0, 0.19),
        (0.15, 36, 25, 5, 0.21), (0.17, 46, 39, 4, 0.26), (0.18, 56, 42, 3, 0.29),
        (0.19, 57, 44, 6, 0.31), (0.25, 103, 80, 9, 0.56), (0.26, 103, 81, 9, 0.6),
        (0.27, 109, 86, 9, 0.64), (0.28, 115, 91, 9, 0.67), (0.3, 123, 96, 12, 0.72),
        (0.31, 127, 99, 13, 0.74), (0.35, 129, 108, 25, 0.81), (0.37, 123, 106, 35, 0.85),
        (0.38, 119, 107, 39, 0.87), (0.42, 102, 109, 54, 0.9), (0.45, 91, 111, 61, 0.93),
        (0.46, 87, 111, 63, 0.93), (0.5, 87, 116, 68, 0.93), (0.54, 84, 111, 77, 0.93),
        (0.55, 81, 109, 84, 0.93), (0.57, 74, 104, 97, 0.92), (0.63, 48, 88, 130, 0.87),
        (0.64, 43, 83, 133, 0.85), (0.66, 38, 80, 134, 0.8), (0.67, 35, 79, 135, 0.78),
        (0.7, 29, 72, 129, 0.72), (0.72, 30, 68, 119, 0.68), (0.73, 31, 66, 114, 0.64),
        (0.78, 28, 49, 67, 0.46), (0.79, 30, 45, 62, 0.42), (0.81, 25, 37, 46, 0.35),
        (0.82, 23, 33, 44, 0.31), (0.83, 22, 30, 37, 0.28), (0.84, 24, 27, 35, 0.25),
        (0.85, 20, 24, 24, 0.22), (0.86, 17, 22, 22, 0.19), (0.87, 13, 19, 19, 0.17),
        (0.88, 15, 15, 15, 0.14), (0.89, 16, 16, 16, 0.12), (0.9, 9, 9, 9, 0.11),
        (0.91, 13, 13, 13, 0.09), (0.92, 0, 0, 0, 0.08), (0.95, 0, 0, 0, 0.03),
        (1.0, 0, 0, 0, 0.0),
    ],
    "currency": [
        (0.0, 0, 0, 0, 0.0), (0.06, 5, 4, 3, 0.04), (0.07, 6, 5, 4, 0.06),
        (0.11, 15, 14, 10, 0.12), (0.12, 17, 16, 11, 0.14), (0.19, 41, 37, 28, 0.31),
        (0.2, 44, 40, 30, 0.35), (0.27, 74, 68, 49, 0.64), (0.28, 78, 72, 52, 0.67),
        (0.3, 83, 76, 55, 0.72), (0.33, 91, 83, 60, 0.78), (0.38, 98, 90, 65, 0.87),
        (0.4, 101, 93, 67, 0.89), (0.45, 102, 94, 68, 0.93), (0.54, 104, 96, 69, 0.93),
        (0.55, 104, 96, 69, 0.93), (0.6, 101, 93, 67, 0.89), (0.63, 97, 89, 64, 0.87),
        (0.66, 93, 85, 62, 0.8), (0.68, 90, 83, 60, 0.76), (0.72, 80, 73, 53, 0.68),
        (0.73, 77, 71, 51, 0.64), (0.8, 45, 41, 30, 0.38), (0.82, 38, 35, 26, 0.31),
        (0.88, 18, 16, 12, 0.14), (0.93, 6, 6, 4, 0.06), (0.95, 4, 4, 3, 0.03),
        (1.0, 0, 0, 0, 0.0),
    ],
    "gem": [
        (0.0, 0, 0, 0, 0.0), (0.06, 3, 4, 4, 0.04), (0.07, 3, 5, 5, 0.06),
        (0.11, 8, 14, 13, 0.12), (0.13, 10, 18, 17, 0.17), (0.19, 20, 38, 35, 0.31),
        (0.27, 38, 73, 68, 0.64), (0.28, 40, 77, 72, 0.67), (0.3, 43, 83, 77, 0.72),
        (0.32, 46, 88, 82, 0.76), (0.38, 50, 96, 90, 0.87), (0.4, 51, 99, 92, 0.89),
        (0.45, 52, 100, 93, 0.93), (0.47, 53, 100, 94, 0.93), (0.55, 52, 99, 93, 0.93),
        (0.6, 51, 99, 92, 0.89), (0.63, 49, 95, 89, 0.87), (0.66, 47, 91, 85, 0.8),
        (0.68, 46, 88, 83, 0.76), (0.72, 41, 78, 73, 0.68), (0.73, 40, 76, 71, 0.64),
        (0.82, 20, 37, 35, 0.31), (0.88, 9, 16, 15, 0.14), (0.94, 3, 5, 5, 0.05),
        (0.95, 3, 4, 4, 0.03), (1.0, 0, 0, 0, 0.0),
    ],
}

# --- Material Icons (codepoints) ------------------------------------------------
MI = {"filter_list": "", "compare_arrows": "", "trending_up": "", "trending_down": "",
      "trending_flat": "", "bar_chart": "", "list": "", "keyboard_arrow_left": "",
      "keyboard_arrow_right": ""}

MI.update({
    "close": chr(0xe5cd),
    "keyboard_arrow_down": chr(0xe313),
    "forward": chr(0xe154),
    "add_circle_outline": chr(0xe148),
    "title": chr(0xe264),
    "remove_circle_outline": chr(0xe15d),
    "home": chr(0xe88a),
    "directions_run": chr(0xe566),
    "person_outline": chr(0xe7ff),
    "textsms": chr(0xe0d8),
    "help_outline": chr(0xe8fd),
    "refresh": chr(0xe5d5),
    "lock": chr(0xe897),
    "lock_open": chr(0xe898),
    "open_with": chr(0xe89f),
    "settings": chr(0xe8b8),
    "power_settings_new": chr(0xe8ac),
    "warning": chr(0xe002),
    "content_copy": chr(0xe14d),
})

_families: dict[str, str] = {}


def load_fonts() -> None:
    """Registers FontinSmallCaps and Material Icons from assets/fonts (call after QApplication is created)."""
    for key, file in (("fontin", "FontinSmallCaps.ttf"), ("material", "MaterialIcons-Regular.ttf")):
        path = config.ASSETS_DIR / "fonts" / file
        if not path.exists():
            log.warning("font missing: %s (run tools.fetch_assets)", path)
            continue
        fid = QFontDatabase.addApplicationFont(str(path))
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        if fams:
            _families[key] = fams[0]


def zoom() -> float:
    return float(getattr(config.settings, "dialog_zoom", 1.0) or 1.0)


def z(px: float) -> int:
    return max(1, int(round(px * zoom())))


def fontin(px: float) -> QFont:
    f = QFont(_families.get("fontin", "Georgia"))
    f.setPixelSize(z(px))
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def roboto(px: float) -> QFont:
    """Font of the Material elements (table, chart axes): Roboto, with Segoe UI as the fallback on Windows."""
    f = QFont()
    f.setFamilies(["Roboto", "Segoe UI", "Helvetica Neue", "Arial"])
    f.setPixelSize(z(px))
    return f


def material(px: float = ICON_PX) -> QFont:
    f = QFont(_families.get("material", "Material Icons"))
    f.setPixelSize(z(px))
    return f


def has_material() -> bool:
    return "material" in _families
