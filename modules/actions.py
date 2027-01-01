"""PoE Overlay's "Other features" hotkeys + Trade Companion + Map info.

| hotkey        | action                                                  |
|---------------|---------------------------------------------------------|
| Alt+D         | item evaluation (modules/price_check.py)                |
| Alt+W         | item under the cursor -> poe2wiki                       |
| Alt+G         | item under the cursor -> poe2db                         |
| Alt+Q         | waystone or tablet -> Map info (dangerous mods, regex)  |
| Alt+R         | your own stash regexes: a list, a click copies          |
| Alt+C         | craft calculator (modules/craft.py)                     |
| Alt+F         | highlight the item in the open stash (Ctrl+F + name)    |
| F5 / F6       | /hideout, /dnd (the command list is configurable)       |
| Ctrl+F5       | /reloaditemfilter: re-read the loot filter              |
| bookmarks     | hotkey -> URL in the browser                            |
| Ctrl+wheel    | switch stash tabs                                       |
| Alt+P         | performance monitor: on / off                           |
| F7            | settings window                                         |

Hotkey handlers run in the hotkey thread; everything that touches Qt is passed to the GUI thread by signals.
"""
from __future__ import annotations

import logging
from typing import Callable
from urllib.parse import quote, quote_plus

from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtGui import QCursor, QDesktopServices, QGuiApplication

import config
from core import game_input
from core.hotkeys import copy_item_text
from modules.saved_regex import SavedRegex, load as load_regexes
from modules.stash_grid import stash_highlight
from modules.trade_companion import TradeNotification
from modules.waystone_regex import (danger_regex, danger_regex_ru, map_mod_texts, tablet_mod_texts, wanted_regex,
                                    wanted_regex_ru)
from pricing import ru_client
from pricing.item_text import ParsedItem, parse_item
from ui.draw_items import ModuleOutput
from ui.i18n import tr
from ui.map_dialog import MapDialog, is_tablet, is_waystone
from ui.regex_window import RegexDialog
from vision.detectors import find_stash_grid

log = logging.getLogger(__name__)


class OverlayActions(QObject):
    _open_url = Signal(str)
    _show_map = Signal(str)
    _show_settings = Signal()
    _show_regexes = Signal()
    _copy_regex = Signal(object)             # SavedRegex
    hint = Signal(str, float)                # a short label at the cursor: text, seconds
    regex_edit = Signal()                    # open the regex editor in the settings
    overlay_output = Signal(object)          # ModuleOutput -> OverlayWindow

    def __init__(self, settings, hwnd: Callable[[], int], scaler: Callable[[], object],
                 grab: Callable[[], object] | None = None):
        super().__init__()
        self.s = settings
        self.hwnd = hwnd
        self.scaler = scaler
        self.grab = grab                      # a game frame, to find the grid of the open stash
        self.settings_requested: Callable[[], None] | None = None
        self.map_dialog = MapDialog(settings.dialog_opacity)
        self.map_dialog.open_wiki.connect(lambda: self._open_url.emit(self._wiki_url(self._map_item)))
        self.map_dialog.mod_wanted.connect(self._want_tablet_mod)
        self.regex_dialog = RegexDialog(settings.dialog_opacity)
        self.regex_dialog.picked.connect(self._copy)
        self.regex_dialog.edit_requested.connect(self.regex_edit)
        self._show_regexes.connect(self._regex_list)
        self._copy_regex.connect(self._copy)
        self._map_item: ParsedItem | None = None
        self._regexes: dict[tuple, str] = {}
        self._open_url.connect(self._open)
        self._show_map.connect(self._map)
        self._show_settings.connect(lambda: self.settings_requested and self.settings_requested())

    # --- bindings -------------------------------------------------------------------------
    def bindings(self, price_check: Callable[[], None], scan: Callable[[], None] | None = None,
                 hide_all: Callable[[], None] | None = None, craft: Callable[[], None] | None = None,
                 perf: Callable[[], None] | None = None) -> dict[str, Callable[[], None]]:
        s = self.s
        b: dict[str, Callable[[], None]] = {
            s.price_check_hotkey: price_check,
            s.hotkey_hide_all if hide_all is not None else "": hide_all,
            s.hotkey_scan if scan is not None else "": scan,      # the stash needs it in background mode
            s.hotkey_craft if craft is not None else "": craft,
            s.hotkey_perf if perf is not None else "": perf,
            s.hotkey_wiki: self.wiki,
            s.hotkey_poedb: self.poedb,
            s.hotkey_map_info: self.map_info,
            s.hotkey_stash_search: self.stash_search,
            s.hotkey_regex: self._show_regexes.emit,
            s.hotkey_settings: self._show_settings.emit,
        }
        for key, cmd in s.commands:
            b[key] = lambda c=cmd: game_input.send_chat(self.hwnd(), c, True)
        for key, url in s.bookmarks:
            b[key] = lambda u=url: self._open_url.emit(u)
        for item in load_regexes(s.regexes):      # a taken hotkey stays with the other feature: the editor says so
            b.setdefault(item.hotkey, lambda i=item: self._copy_regex.emit(i))
        return {k: v for k, v in b.items() if k}

    # --- handlers (hotkey thread) -------------------------------------------------------------
    def _item(self) -> ParsedItem | None:
        text = copy_item_text()
        return parse_item(text) if text else None

    @staticmethod
    def _query_name(item: ParsedItem) -> str:
        # for rare/magic items only the base makes sense, for uniques the name does
        return item.name if item.rarity_key in ("unique", "currency", "gem", "normal") else item.base_type

    def _wiki_url(self, item: ParsedItem | None) -> str:
        q = self._query_name(item) if item else "Waystone"
        return self.s.wiki_url.format(query=quote_plus(q))

    def wiki(self) -> None:
        item = self._item()
        if item:
            self._open_url.emit(self._wiki_url(item))

    def poedb(self) -> None:
        item = self._item()
        if item:
            page = quote(self._query_name(item).replace(" ", "_"))
            self._open_url.emit(self.s.poedb_url.format(page=page))

    def map_info(self) -> None:
        text = copy_item_text()
        if text:
            self._show_map.emit(text)

    def stash_search(self) -> None:
        item = self._item()
        if item:
            game_input.stash_search(self.hwnd(), item.local_name or self._query_name(item))

    def stash_wheel(self, direction: int) -> None:
        game_input.stash_tab(direction)
        self.overlay_output.emit(ModuleOutput("stash", []))       # the prices belonged to the previous tab

    # --- GUI thread ----------------------------------------------------------------------------
    @Slot(str)
    def _open(self, url: str) -> None:
        QDesktopServices.openUrl(QUrl(url))

    @Slot()
    def _regex_list(self) -> None:
        if self.regex_dialog.isVisible():         # a second press closes it
            self.regex_dialog.close_dialog()
            return
        self.regex_dialog.build(load_regexes(self.s.regexes))
        self.regex_dialog.show_at(QCursor.pos())

    @Slot(object)
    def _copy(self, item: SavedRegex) -> None:
        QGuiApplication.clipboard().setText(item.regex)
        self.hint.emit(tr("Copied: {note}", note=item.title), 2.0)

    @Slot(str)
    def _map(self, text: str) -> None:
        item = parse_item(text)
        if item is None:
            return
        if not is_waystone(item) and not is_tablet(item):
            log.info("Map info: not a waystone or a tablet (%s)", item.item_class)
        self._map_item = item
        self._build_map(item)
        self.map_dialog.show_at(QCursor.pos())

    def _build_map(self, item: ParsedItem) -> None:
        russian = bool(item.local_name)
        if is_tablet(item):
            wanted = self.s.tablet_wanted_mods
            self.map_dialog.build(item, [], self._stash_regex(wanted, russian, tablet=True), wanted)
        else:
            self.map_dialog.build(item, self.s.map_danger_mods, self._stash_regex(self.s.map_danger_mods, russian))

    @Slot(str, bool)
    def _want_tablet_mod(self, template: str, on: bool) -> None:
        """A modifier was ticked on a tablet: the list is shared by all tablets and kept in the settings."""
        mods = [m for m in self.s.tablet_wanted_mods if m != template] + ([template] if on else [])
        self.s.tablet_wanted_mods = mods
        self.s.save()
        if self._map_item is not None:
            self._build_map(self._map_item)

    def _stash_regex(self, patterns: list[str], russian: bool = False, tablet: bool = False) -> str:
        """Regex for the stash search; recalculated only if the list of modifiers has changed."""
        key = (russian, tablet, *patterns)
        if key not in self._regexes:
            tables = ru_client.tables() if russian else None
            path = config.CACHE_DIR / "trade_stats.json"
            corpus = tablet_mod_texts(path) if tablet else map_mod_texts(path)
            if tables:
                make = wanted_regex_ru if tablet else danger_regex_ru
                regex = make(list(patterns), corpus, tables.stats)
            else:
                regex = (wanted_regex if tablet else danger_regex)(list(patterns), corpus)
            self._regexes = {key: regex}
        return self._regexes[key]

    @Slot(object)
    def highlight_trade_item(self, n: TradeNotification) -> None:
        if n.left is None or n.top is None:
            return
        sc = self.scaler()
        if sc is None:
            return
        frame = self.grab() if self.grab is not None else None
        found = find_stash_grid(frame.image, sc.scale * sc.ui_scale) if frame is not None else None
        self.overlay_output.emit(stash_highlight(sc, self.s.roi("stash_grid"), n.tab, n.left, n.top,
                                                 ttl=self.s.stash_highlight_seconds, found=found))
