"""Global overlay configuration.

The defaults can be overridden by ``user_settings.json`` next to ``main.py`` (created automatically when the HUD
position etc. is saved). ROIs are given in normalized coordinates of a 1920x1080 reference canvas, see
``core/geometry.py``. The easiest way to calibrate them is ``python -m tools.calibrate screenshot.png`` with
``SHOW_DEBUG_BOUNDS = True``.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from core.geometry import NormRect

if getattr(sys, "frozen", False):
    # built by PyInstaller (--onedir): settings and cache next to the .exe, assets inside the build
    BASE_DIR = Path(sys.executable).resolve().parent
    ASSETS_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR)) / "assets"
else:
    BASE_DIR = Path(__file__).resolve().parent
    ASSETS_DIR = BASE_DIR / "assets"
ICONS_DIR = ASSETS_DIR / "icons"
TEMPLATES_DIR = ASSETS_DIR / "templates"
DATA_DIR = ASSETS_DIR / "data"
CACHE_DIR = BASE_DIR / ".cache"
USER_SETTINGS_FILE = BASE_DIR / "user_settings.json"

# --- Debug -----------------------------------------------------------------
SHOW_DEBUG_BOUNDS = False          # red frames over the OCR / window search areas
DEBUG_DUMP_CROPS = False           # save OCR crops to .cache/debug/
LOG_LEVEL = logging.INFO

# --- Game window -------------------------------------------------------------
GAME_WINDOW_TITLES = ("Path of Exile 2",)
GAME_WINDOW_CLASS = "POEWindowClass"


def _default_client_log() -> str:
    candidates = [
        r"C:\Program Files (x86)\Steam\steamapps\common\Path of Exile 2\logs\Client.txt",
        r"C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2\logs\Client.txt",
        r"D:\SteamLibrary\steamapps\common\Path of Exile 2\logs\Client.txt",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return candidates[0]


_DEFAULT_DANGER = [
    "Cursed with", "less Recovery Rate of Life", "reduced Flask Charges",
    "maximum Player Resistances", "Monsters deal #% of Damage as Extra", "Monsters fire # additional Projectiles",
    "Monsters have #% increased Critical Hit Chance", "Monsters' skills Chain", "Monsters Break Armour",
    "Monsters have #% chance to Poison on Hit", "Players have #% less Cooldown Recovery Rate",
]
# the previous default list: "Players are Cursed with" missed "Players are periodically Cursed with", and "to maximum
# Player Resistances" missed the modifier "-10% maximum Player Resistances"
_OLD_DEFAULT_DANGER = [
    "Players are Cursed with", "less Recovery Rate of Life", "reduced Flask Charges",
    "to maximum Player Resistances", "Monsters deal #% of Damage as Extra", "Monsters fire # additional Projectiles",
    "Monsters have #% increased Critical Hit Chance", "Monsters' skills Chain", "Monsters Break Armour",
    "Monsters have #% chance to Poison on Hit", "Players have #% less Cooldown Recovery Rate",
]


# /reloaditemfilter re-reads the loot filter after an edit, without the game's options window
_OLD_DEFAULT_COMMANDS = [["f5", "/hideout"], ["f6", "/dnd"]]
_DEFAULT_COMMANDS = [*_OLD_DEFAULT_COMMANDS, ["ctrl+f5", "/reloaditemfilter"]]


# [name, regex, hotkey, note]. Expedition tablets: the four modifiers people pay for are additional Verisium Remnant
# (ant$), additional random Modifier (ndo), Monsters have increased Effectiveness (^monsters h), number of Rare Monsters
# (r of ra). The second regex highlights a tablet with a Verisium Remnant or with any two of the other three
_DEFAULT_REGEXES = [
    ["Expedition tablets: before Alchemy", '"^monsters h|r of ra|ant$|ndo"', "",
     "After Transmutation and Augmentation. Highlighted: Regal, then Exalted. The rest: Alchemy"],
    ["Expedition tablets: after Alchemy", '"ant$|^monsters h|r of ra" "ant$|^monsters h|ndo" "ant$|r of ra|ndo"', "",
     "Highlighted: price check. The rest: sell in bulk or use"],
]


_DPAPI_PREFIX = "dpapi:"


def protect(secret: str) -> str:
    """The secret (POESESSID) in the settings file is encrypted with Windows DPAPI for the current user: a file
    copied to another computer does not reveal it."""
    if not secret or sys.platform != "win32":
        return secret
    import base64
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    raw = secret.encode("utf-8")
    src, out = Blob(len(raw), ctypes.create_string_buffer(raw, len(raw))), Blob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        logging.getLogger(__name__).warning("DPAPI encryption failed; the secret is not saved")
        return ""
    try:
        return _DPAPI_PREFIX + base64.b64encode(ctypes.string_at(out.pbData, out.cbData)).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def unprotect(value: str) -> str:
    if not value.startswith(_DPAPI_PREFIX):
        return value                  # old file: plain text, it will be encrypted on the next save
    if sys.platform != "win32":
        return ""
    import base64
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    raw = base64.b64decode(value[len(_DPAPI_PREFIX):])
    src, out = Blob(len(raw), ctypes.create_string_buffer(raw, len(raw))), Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        logging.getLogger(__name__).warning("POESESSID could not be decrypted (another Windows user?)")
        return ""
    try:
        return ctypes.string_at(out.pbData, out.cbData).decode("utf-8")
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


@dataclass
class Settings:
    # Capture
    capture_backend: str = "auto"          # auto | dxcam | mss
    idle_fps: float = 2.0                  # how often the "cheap" trigger checks run
    active_fps: float = 6.0                # while the Expedition/Ritual window is open
    ocr_workers: int = 2                   # ThreadPoolExecutor threads for OCR/CV
    hide_when_game_unfocused: bool = True
    ui_scale: float = 1.0                  # set this if UI Scale is changed in the game

    above_normal_priority: bool = True     # ABOVE_NORMAL process priority (OCR does not starve next to the game)

    # OCR
    ocr_backend: str = "auto"              # auto (winrt -> winocr -> rapidocr) | winrt | winocr | rapidocr
    ocr_lang: str = "en"
    ui_language: str = "auto"              # window language: auto (follows Windows) | en | ru
    client_language: str = "auto"          # auto: Russian is detected from the first copied item | ru
    ocr_upscale: float = 2.0

    # Prices
    league: str = "auto"                   # auto -> the current indexed softcore league
    price_provider: str = "poe.ninja"      # poe.ninja | mock
    price_refresh_min: int = 20
    fuzzy_cutoff: int = 84
    show_div_threshold_ex: float = 0.0     # 0 -> auto (from 1 Div up, prices are shown in Div)

    # Modules
    enable_expedition: bool = True
    enable_ritual: bool = True
    enable_hover: bool = True
    enable_stash: bool = True              # stash: prices on the cells and the total of the open tab (Alt+S)
    enable_well: bool = True               # Well of Souls: lord and tier of the offered modifiers
    enable_hud: bool = True
    hover_debounce_ms: int = 130
    # hotkey: the screen is read only when hotkey_scan is pressed, once (Hover, Expedition, Ritual); auto: background
    # scanning. Until GGG's rules on reading the screen are clear, hotkey is the main mode
    scan_mode: str = "hotkey"
    hotkey_scan: str = "alt+s"
    # the "press the hotkey" hint when Ritual, Expedition and Well of Souls are opened for the first time. Until it has
    # been shown, the overlay checks once a second whether the window is open; this is the only background screen
    # reading in hotkey mode
    show_first_hints: bool = True
    hints_seen: list = field(default_factory=list)         # windows that no longer need the hint
    scan_show_s: float = 20.0              # how long the price tags stay if the window is not closed earlier
    hover_badge_position: str = "below_header"   # below_header | right_of_header
    clipboard_fallback: bool = False             # open the evaluation window on a manual Ctrl+C too (no hotkey)
    show_loot_filter_rule: bool = True           # in the Alt+D window: which loot filter rule shows or hides the item
    loot_filter_path: str = ""                   # empty: the newest .filter in Documents/My Games/Path of Exile 2
    loot_source: str = "labels"                  # labels | inventory_diff

    # Price check (PoE Overlay style window)
    price_check_hotkey: str = "alt+d"
    dialog_opacity: float = 0.95           # window background rgba(0,0,0,opacity), like dialogOpacity in PoE Overlay
    dialog_in_screenshots: bool = False    # show the price window in screenshots (otherwise it is hidden from capture)
    dialog_zoom: float = 1.0               # window scale (same as Zoom)
    trade_enabled: bool = True
    trade_auto_search: bool = True         # search trade right away (like "Run initial search")
    trade_fetch_count: int = 20
    trade_status: str = "securable"        # securable (instant buyout) | available | online | any
    trade_league: str = ""                 # empty -> the league from poe.ninja
    trade_contact: str = ""                # e-mail/nickname in the User-Agent (GGG recommends it for third-party tools)
    trade_poesessid: str = ""              # optional; needed only if trade asks for a login

    # Hotkeys (as in PoE Overlay); they work only while the game is focused
    hotkey_wiki: str = "alt+w"             # item under the cursor -> poe2wiki
    hotkey_poedb: str = "alt+g"            # item under the cursor -> poe2db
    hotkey_map_info: str = "alt+q"         # waystone under the cursor -> Map info
    hotkey_stash_search: str = "alt+f"     # highlight the item in the stash (Ctrl+F search)
    hotkey_regex: str = "alt+r"            # your own stash regexes: a list at the cursor, a click copies
    hotkey_settings: str = "f7"
    hotkey_craft: str = "alt+c"            # item under the cursor -> craft calculator
    hotkey_hide_all: str = "ctrl+shift+h"  # hide / restore all overlay windows (screenshot, stream)
    commands: list = field(default_factory=lambda: list(_DEFAULT_COMMANDS))
    bookmarks: list = field(default_factory=lambda: [["ctrl+alt+1", "https://poe2db.tw/us/"],
                                                     ["ctrl+alt+2", "https://poe.ninja/poe2/economy"]])
    stash_wheel_nav: bool = True           # Ctrl + wheel = switch stash tabs
    wiki_url: str = "https://www.poe2wiki.net/index.php?search={query}"
    poedb_url: str = "https://poe2db.tw/us/{page}"

    # Trade Companion
    trade_companion: bool = True
    trade_panel_pos: list = field(default_factory=lambda: [420, 40])
    trade_panel_opacity: float = 1.0
    trade_max_visible: int = 5
    character_name: str = ""               # for "leave party"; empty -> taken from Client.txt
    trade_incoming_buttons: list = field(default_factory=lambda: [
        ["1 min", "@{player} 1 minute please", False, False],
        ["Thanks", "@{player} Thank you, good luck & have fun!", True, True],
        ["Sold", "@{player} Sorry, my {item} is already sold", False, True],
        ["Busy", "@{player} I'm busy right now, I will invite you when I'm done", False, False]])
    trade_outgoing_buttons: list = field(default_factory=lambda: [
        ["Thanks", "@{player} Thank you, good luck & have fun!", False, True]])
    stash_highlight_seconds: float = 20.0

    # Craft calculator
    craft_base_chaos: float = 0.5          # price of a new white base, in chaos
    # how much one action is worth to you, in chaos (affects the choice of plan, not the price)
    craft_effort_chaos: float = 0.1
    craft_targets: dict = field(default_factory=dict)      # class -> [[modifier, tier level], …]
    # class -> base to search for: "" is any, "strong" is strong ones, or a name
    craft_bases: dict = field(default_factory=dict)
    # look for a white base with an extra socket (can be tens of times more expensive)
    craft_extra_socket: bool = False

    # Map info (waystones): substrings of dangerous modifiers, # = number
    map_danger_mods: list = field(default_factory=lambda: list(_DEFAULT_DANGER))

    tablet_wanted_mods: list = field(default_factory=list)        # tablet modifiers for the "show wanted" regex (Alt+Q)

    regexes: list = field(default_factory=lambda: [list(r) for r in _DEFAULT_REGEXES])      # see modules/saved_regex.py

    # Guide (Companion): campaign, build, XP, regex, speedrun timer
    enable_companion: bool = True
    companion_show_on_start: bool = True
    companion_toasts: bool = True          # pop-up hints (zone, skipped bonus, XP, build)
    companion_hotkey: str = "ctrl+shift+space"
    timer_pause_hotkey: str = "ctrl+shift+p"
    route_prev_hotkey: str = "ctrl+shift+left"
    route_next_hotkey: str = "ctrl+shift+right"
    companion_pos: list = field(default_factory=lambda: [60, 80])
    companion_opacity: float = 0.96

    # Performance monitor (perf/): FPS, load, temperatures, ping, causes of drops
    enable_perf: bool = False              # panel and recording; turned on with the hotkey or in F7
    hotkey_perf: str = "alt+p"
    perf_pos: list = field(default_factory=lambda: [40, 40])

    # Files
    client_log_path: str = field(default_factory=_default_client_log)

    # HUD
    hud_pos: list = field(default_factory=lambda: [40, 260])
    hud_opacity: float = 0.88

    # ROIs (overridden by calibration)
    rois: dict = field(default_factory=dict)

    # ---------------------------------------------------------------------
    SECRET_FIELDS = ("trade_poesessid",)

    def override(self, **values) -> None:
        """A value for this run only (command line flags): it is not written to the file until the user changes it in
        the settings."""
        overrides = self.__dict__.setdefault("_overrides", {})
        for k, v in values.items():
            overrides.setdefault(k, (getattr(self, k), v))
            setattr(self, k, v)

    def save(self, path: Path | None = None) -> None:
        """Atomic: write to a temporary file and replace the old one with it, so a crash in the middle of a write
        does not leave a broken user_settings.json."""
        path = path or USER_SETTINGS_FILE
        data = asdict(self)
        for k, (original, temp) in list(self.__dict__.get("_overrides", {}).items()):
            if data[k] == temp:
                data[k] = original
            else:
                del self._overrides[k]
        for k in self.SECRET_FIELDS:
            data[k] = protect(data[k])
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or USER_SETTINGS_FILE
        s = cls()
        log = logging.getLogger(__name__)
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                log.warning("user_settings.json ignored: %s", exc)
                return s
            defaults = {f.name: getattr(s, f.name) for f in fields(cls)}
            for k, v in raw.items():
                if k not in defaults:
                    continue
                d = defaults[k]
                if k in cls.SECRET_FIELDS and isinstance(v, str):
                    v = unprotect(v)
                if isinstance(d, float) and isinstance(v, int) and not isinstance(v, bool):
                    v = float(v)
                if type(v) is not type(d):
                    log.warning("setting %s ignored: expected %s, got %r", k, type(d).__name__, v)
                    continue
                setattr(s, k, v)
        if s.map_danger_mods == _OLD_DEFAULT_DANGER:         # the list was not edited: update it to the corrected one
            s.map_danger_mods = list(_DEFAULT_DANGER)
        if s.commands == _OLD_DEFAULT_COMMANDS:
            s.commands = list(_DEFAULT_COMMANDS)
        return s

    def roi(self, name: str) -> NormRect:
        """ROI with the user's calibration applied."""
        if name in self.rois:
            x, y, w, h, *rest = self.rois[name]
            return NormRect(x, y, w, h, rest[0] if rest else DEFAULT_ROIS[name].anchor)
        return DEFAULT_ROIS[name]


# The initial ROIs were measured on 1920x1080 screenshots (UI Scale 100%). PoE2 windows may move between patches:
# calibrate with tools/calibrate.py.
DEFAULT_ROIS: dict[str, NormRect] = {
    # Expedition: the "Runeshape Combinations" window (on the left; the list starts at y=142 with a keyboard, at y=259
    # with a gamepad, where it also ends lower)
    "expedition_list": NormRect.from_ref_px(52, 142, 503, 676, "left"),
    # Ritual: the "FAVOURS" window. This is the strip where the title plate is searched for: the window shifts
    # horizontally when the inventory is open and sits lower with a gamepad. The grid position is measured from the
    # plate that was found
    "ritual_title": NormRect.from_ref_px(200, 125, 1520, 100),
    # The Well of Souls: where to look for the title plate; modifier rows are measured from it
    "well_title": NormRect.from_ref_px(360, 20, 1200, 560),
    # Character inventory (right panel)
    "inventory_title": NormRect.from_ref_px(1440, 36, 300, 64, "right"),
    "inventory_grid": NormRect.from_ref_px(1271, 588, 632, 264, "right"),
    # digits only: the icon and the frame get in the way of OCR
    "inventory_gold": NormRect.from_ref_px(1299, 868, 75, 28, "right"),
    # Stash grid (left panel), 12x12 regular / 24x24 quad tab. This is the fallback position: while the stash is open,
    # the grid is found on the screen (vision.detectors.find_stash_grid)
    "stash_grid": NormRect.from_ref_px(16, 125, 633, 633, "left"),
    # Experience bar at the bottom of the screen
    "xp_bar": NormRect.from_ref_px(577, 1069, 766, 5, "bottom"),
    # Search area for loot labels on the ground (without the HUD panels at the bottom)
    "loot_labels": NormRect(0.12, 0.06, 0.76, 0.74, "stretch"),
}

# Inventory/altar cell size in 1080p pixels
CELL_SIZE_REF = 52.6
INVENTORY_COLS, INVENTORY_ROWS = 12, 5

# Colours (used both in Qt and in the cv2 preview)
COLOR_GOLD = "#FFD700"
COLOR_GOLD_DIM = "#C8AA6E"
COLOR_BADGE_BG = "#14110D"
COLOR_TEXT = "#E8DFC9"
COLOR_DEBUG = "#FF2020"

settings = Settings.load()
