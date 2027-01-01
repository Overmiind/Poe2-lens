"""PoE2 Overlay: entry point.

    python main.py                 # normal start
    python main.py --debug         # red ROI/OCR frames (SHOW_DEBUG_BOUNDS)
    python main.py --mock-prices   # no network, static prices
    python main.py --league "Standard"

Threads: GUI (Qt, drawing only) | vision-pipeline (QThread, scheduler) | cv-N (ThreadPoolExecutor, capture + OCR) |
market-refresh (asyncio/httpx) | trade (asyncio, trade search) | hotkeys (RegisterHotKey) | client-log (watchdog +
poll).

Price check: hover an item in the game and press Alt+D. Log: .cache/overlay.log. Guide (campaign, build, XP, regex,
speedrun timer): Ctrl+Shift+Space.
"""
from __future__ import annotations

import argparse
import ctypes
import logging
import logging.handlers
import os
import signal
import sys
import threading
import time

# only the craft calculator needs numpy's linear algebra; on all cores at once it would slow the game down
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from PySide6.QtCore import QEventLoop, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import config
from core.game_input import send_chat
from core.geometry import UIScaler
from core.hotkeys import GlobalHotkeys, own_copy_active
from core.mouse_hook import CtrlWheelHook
from core.log_watcher import ClientLogWatcher
from core.pipeline import VisionPipeline
from core.single_instance import SingleInstance
from core.win_perf import apply_windows_optimizations
from modules.actions import OverlayActions
from modules.base import ModuleContext
from modules.craft import CraftController
from modules.expedition import ExpeditionModule
from modules.first_hints import FirstUseHints
from modules.hover_checker import HoverChecker
from modules.loot_hud import LootHudModule
from modules.price_check import PriceCheckController
from modules.ritual import RitualModule
from modules.stash_value import StashValueModule
from modules.well_of_souls import WellOfSoulsModule
from modules.trade_companion import OwnCharacter, TradeButton, TradeCompanion
from perf.monitor import PerfMonitor
from pricing import ru_client
from pricing.cache import PriceCache
from pricing.craft_data import CraftData
from pricing.loot_filter import default_filter_dir
from pricing.market_service import MarketService
from pricing.providers import create_provider
from pricing.trade_api import AsyncRunner, TradeClient
from tools.fetch_assets import start_icon_templates
from ui.draw_items import Badge, ModuleOutput
from ui.evaluate.style import load_fonts
from ui.first_run import FirstRunWizard
from ui.hud_window import HudWindow
from ui import i18n
from ui.i18n import tr
from ui.overlay_window import ICONS, OverlayWindow
from ui.perf_panel import PerfPanel
from ui.perf_window import PerfWindow
from ui.price_sheet import PriceSheet
from ui.settings_window import SettingsWindow
from ui.trade_panel import TradePanel
from vision.capture import WindowCapture, enable_dpi_awareness, window_process
from vision.cyrillic_ocr import create_russian_backend, start_row_reader
from vision.ocr_engine import OcrEngine, create_ocr_backend
from vision.templates import IconMatcher, IconMemory

log = logging.getLogger("poe2overlay")


def buttons(rows: list) -> list[TradeButton]:
    return [TradeButton(r[0], r[1], bool(r[2]) if len(r) > 2 else False, bool(r[3]) if len(r) > 3 else False)
            for r in rows]



class GuiRelay(QObject):
    """Moves the game focus signal from the vision-pipeline thread to the GUI thread.

    VisionPipeline lives in its own QThread, and Qt calls plain functions connected to its signals right in that
    thread. On Windows, show()/hide() of a window from another thread waits for the GUI thread, which in turn waits
    for the GIL, and the whole application hangs. A slot of a QObject from the GUI thread is delivered by Qt through
    the main thread's event queue."""

    def __init__(self) -> None:
        super().__init__()
        self.focus_handlers: list = []

    @Slot(bool)
    def on_focus(self, focused: bool) -> None:
        for fn in self.focus_handlers:
            fn(focused)

def make_tray(app: QApplication, open_settings, panel, quit_fn, companion=None, price_check=None,
              price_sheet=None, craft=None, perf_report=None) -> QSystemTrayIcon:
    """A tray icon instead of the "PoE Overlay" label in the corner of the screen: settings, trade panel, guide,
    exit."""
    tray = QSystemTrayIcon(QIcon(ICONS.get("divine", 32)), app)
    tray.setToolTip("PoE2 Overlay")
    menu = QMenu()
    menu.addAction(tr("Settings (F7)"), open_settings)
    menu.addAction(tr("Trade panel"), lambda: panel.setVisible(not panel.isVisible()))
    if price_sheet is not None:
        menu.addAction(tr("Price sheet (all poe.ninja prices)"), price_sheet.toggle)
    if craft is not None:
        menu.addAction(tr("Craft calculator"), craft.toggle)
    if perf_report is not None:
        menu.addAction(tr("Performance report"), perf_report)
    if price_check is not None:
        recent = menu.addMenu(tr("Recent price checks"))

        def _fill() -> None:
            recent.clear()
            for t, name, label, text in price_check.history:
                when = time.strftime("%H:%M", time.localtime(t))
                recent.addAction(f"{when}  {name}" + (f"  —  {label}" if label else ""),
                                 lambda tx=text: price_check.evaluate(tx))
            if not price_check.history:
                recent.addAction(tr("Nothing yet")).setEnabled(False)
        recent.aboutToShow.connect(_fill)
    if companion is not None:
        menu.addSeparator()
        menu.addAction(tr("Companion: campaign route"), lambda: companion.show("Campaign"))
        menu.addAction(tr("Companion: build guide"), lambda: companion.show("Build"))
        menu.addAction(tr("Companion: full build guide"), companion.build_tab.open_guide)
        menu.addAction(tr("Companion: speedrun timer"), lambda: companion.show("Timer"))
    menu.addSeparator()
    menu.addAction(tr("Quit"), quit_fn)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda reason: open_settings() if reason == QSystemTrayIcon.DoubleClick else None)
    tray._menu = menu          # keep a reference
    tray.show()
    return tray


class Bridge(QObject):
    """Signals from background threads to the GUI thread (queued connection)."""

    hud_state = Signal(object)
    hotkey_taken = Signal(str)
    hide_all = Signal()
    toggle_perf = Signal()
    save_settings = Signal()


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Path of Exile 2 price & loot overlay")
    p.add_argument("--debug", action="store_true", help="draw ROI / OCR bounds")
    p.add_argument("--mock-prices", action="store_true")
    p.add_argument("--league", default=None)
    p.add_argument("--no-hud", action="store_true")
    return p.parse_args()


def setup_logging(debug: bool) -> None:
    """run.bat starts pythonw without a console: without a file the errors would be invisible."""
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.handlers.RotatingFileHandler(
        config.CACHE_DIR / "overlay.log", maxBytes=1_000_000, backupCount=1, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.DEBUG if debug else config.LOG_LEVEL, handlers=handlers,
                        format="%(asctime)s %(levelname)-7s %(threadName)-14s %(name)s: %(message)s")
    # with --debug, network libraries write a dozen lines per request and used to flood the log
    for noisy in ("httpcore", "hpack", "urllib3", "watchdog", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.INFO if debug else logging.WARNING)
    sys.excepthook = lambda *exc: log.critical("unhandled exception", exc_info=exc)


def only_copy() -> bool:
    """Take the single-copy slot; if it is taken, offer to close the previous copy."""
    only_copy.lock = lock = SingleInstance(config.CACHE_DIR / "overlay.pid")
    if lock.acquire():
        return True
    log.warning("another copy is already running")
    ask = ctypes.windll.user32.MessageBoxW
    if ask(None, tr("The overlay is already running. Its icon may be hidden under the ^ arrow next to the clock.\n\n"
                    # Yes / No, on top of other windows
                    "Close that copy and start again?"), "PoE2 Overlay", 0x40024) != 6:
        return False
    if lock.close_other() and lock.acquire():
        log.info("the other copy was closed")
        return True
    ask(None, tr("Could not close it. End «pythonw.exe» in Task Manager and start the overlay again."), "PoE2 Overlay", 0x40030)
    return False


def leave_anyway(seconds: float) -> None:
    """Exiting must not hang together with a thread that waits for something: such a process is invisible, and a new
    one cannot be started."""
    def _leave() -> None:
        log.warning("shutdown took longer than %.0f s, leaving anyway", seconds)
        logging.shutdown()
        os._exit(1)
    timer = threading.Timer(seconds, _leave)
    timer.daemon = True
    timer.start()


def main() -> int:
    args = parse_args()
    s = config.settings
    debug = args.debug or config.SHOW_DEBUG_BOUNDS
    setup_logging(debug)
    i18n.setup(s.ui_language)
    if not only_copy():
        return 1
    enable_dpi_awareness()
    apply_windows_optimizations(s.above_normal_priority)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    load_fonts()
    if not config.USER_SETTINGS_FILE.exists() and not args.mock_prices:
        # first run: the Client.txt path and the scan mode, before the services read them
        wizard = FirstRunWizard(s)
        loop = QEventLoop()
        wizard.destroyed.connect(loop.quit)
        wizard.setAttribute(Qt.WA_DeleteOnClose)
        wizard.show()
        loop.exec()

    # --- services -------------------------------------------------------------
    source = WindowCapture(s.capture_backend, s.ui_scale, config.GAME_WINDOW_TITLES, config.GAME_WINDOW_CLASS)
    ocr = OcrEngine(create_ocr_backend(s.ocr_backend, s.ocr_lang), s.ocr_upscale,
                    dump_dir=config.CACHE_DIR / "debug" if config.DEBUG_DUMP_CROPS else None)
    provider = create_provider("mock" if args.mock_prices else s.price_provider)
    market = MarketService(provider, PriceCache(config.CACHE_DIR / "prices_v2.sqlite"), args.league or s.league,
                           s.price_refresh_min, s.fuzzy_cutoff, s.show_div_threshold_ex)
    market.start_background_refresh()
    # the client turned out to be Russian (a Russian item was copied, or the tables are already cached): read the screen
    # in Russian
    ru_client.on_ready.append(lambda: ocr.set_backend(create_russian_backend(s.ocr_backend, config.CACHE_DIR)))
    ru_client.configure(config.CACHE_DIR, russian=s.client_language == "ru")
    ocr.warmup_async()          # models/WinRT are loaded right away, not when the first window opens

    ctx = ModuleContext(ocr=ocr, market=market, settings=s,
                        icon_matcher=IconMatcher(config.TEMPLATES_DIR / "icons"),
                        icon_memory=IconMemory(config.CACHE_DIR / "icon_memory.json"), debug=debug)
    # PP-OCR reads Expedition rows more accurately; Windows OCR works while the model is loading
    start_row_reader(s.ocr_backend, ocr.backend, lambda b: setattr(ctx, "row_ocr", OcrEngine(b, s.ocr_upscale)),
                     config.CACHE_DIR)
    if not args.mock_prices:
        start_icon_templates(ctx.icon_matcher, args.league or s.league)

    # --- UI ----------------------------------------------------------------------
    overlay = OverlayWindow(debug=debug)
    bridge = Bridge()

    # all modules are always created and are switched by the enable_* flags on the fly
    if args.no_hud:
        s.override(enable_hud=False)             # for this run only
    loot = LootHudModule(ctx, bridge.hud_state.emit)
    expedition, ritual = ExpeditionModule(ctx), RitualModule(ctx)
    craft_data = CraftData(config.CACHE_DIR)          # poe2db modifiers: craft calculator and Well of Souls
    well = WellOfSoulsModule(ctx, lambda: craft_data.classes)
    stash = StashValueModule(ctx)
    hints = FirstUseHints(ctx, [ritual, expedition, well, stash], bridge.save_settings.emit)
    bridge.save_settings.connect(s.save)
    modules = [HoverChecker(ctx), expedition, ritual, well, stash, loot, hints]
    hud = HudWindow(tuple(s.hud_pos), s.hud_opacity, s.loot_source, debug)
    bridge.hud_state.connect(hud.apply_state)
    hud.reset_requested.connect(loot.reset_session)

    def _source(k: str) -> None:
        loot.set_source(k)
        s.loot_source = k
        s.save()

    def _moved(x: int, y: int) -> None:
        s.hud_pos = [x, y]
        s.save()

    def _hud_closed() -> None:
        s.enable_hud = False
        hud.hide()
        s.save()

    hud.source_changed.connect(_source)
    hud.moved.connect(_moved)
    hud.close_requested.connect(_hud_closed)
    hud.quit_requested.connect(app.quit)

    pipeline = VisionPipeline(source, modules, s.ocr_workers, s.hover_debounce_ms,
                              on_demand=lambda: s.scan_mode == "hotkey", scan_ttl=lambda: s.scan_show_s)
    pipeline.output_ready.connect(overlay.apply_output)
    pipeline.game_rect_changed.connect(overlay.set_game_rect)
    pipeline.game_focus_changed.connect(overlay.set_game_focused)
    relay = GuiRelay()                      # all focus handlers run in the GUI thread
    pipeline.game_focus_changed.connect(relay.on_focus)

    def _hud_vis(focused: bool) -> None:
        # the HUD stays visible if the focus moved to the HUD itself
        if not s.enable_hud:
            hud.hide()
        elif focused or not s.hide_when_game_unfocused:
            hud.show()
        elif not hud.underMouse():
            hud.hide()
    relay.focus_handlers.append(_hud_vis)
    _hud_vis(False)

    # --- performance monitor: panel, session recording, report ----------------------------------
    def _game() -> tuple[int, bool]:
        hwnd = source.window.hwnd                # the vision-pipeline thread looks for the window
        return (window_process(hwnd) if hwnd else 0), source.is_foreground()

    perf = PerfMonitor(_game, config.CACHE_DIR / "perf", config.CACHE_DIR / "tools",
                       default_filter_dir() / "poe2_production_Config.ini")
    perf_panel = PerfPanel(tuple(s.perf_pos), s.hud_opacity)
    perf_window = PerfWindow(perf.folder)
    perf.updated.connect(perf_panel.apply)
    pipeline.on_module_run = perf.on_scan

    def _perf_vis(focused: bool) -> None:
        if s.enable_perf and (focused or not s.hide_when_game_unfocused):
            perf_panel.show()
        elif not s.enable_perf or not perf_panel.underMouse():
            perf_panel.hide()
    relay.focus_handlers.append(_perf_vis)

    def _perf_apply() -> None:
        (perf.start if s.enable_perf else perf.stop)()
        _perf_vis(source.is_foreground())

    def _perf_toggle() -> None:
        s.enable_perf = not s.enable_perf
        s.save()
        _perf_apply()

    def _perf_moved(x: int, y: int) -> None:
        s.perf_pos = [x, y]
        s.save()
    bridge.toggle_perf.connect(_perf_toggle)
    perf_panel.close_requested.connect(_perf_toggle)
    perf_panel.report_requested.connect(perf_window.open)
    perf_panel.moved.connect(_perf_moved)
    _perf_apply()

    def _debug(on: bool) -> None:
        ctx.debug = on
        overlay.debug = on
        overlay.update()
    hud.debug_toggled.connect(_debug)

    # --- price check by hotkey (a window like in PoE Overlay) --------------------------
    runner = AsyncRunner("trade")
    trade = TradeClient(config.CACHE_DIR, s.trade_contact, s.trade_poesessid, s.trade_fetch_count) \
        if s.trade_enabled else None
    price_check = PriceCheckController(market, s, trade, runner)
    if trade is not None:
        def _known(f) -> None:
            if f.exception() is None:
                market.set_known_names(f.result())
            else:
                log.warning("trade item names: %s", f.exception())
        runner.submit(trade.base_types()).add_done_callback(_known)
    # the window also opens on a manual Ctrl+C in the game (without the hotkey)
    clipboard = app.clipboard()

    def _clip() -> None:
        if s.clipboard_fallback and not own_copy_active() and source.is_foreground() \
                and not price_check.dialog.isVisible():
            price_check.evaluate(clipboard.text())
    clipboard.dataChanged.connect(_clip)

    def _hint(text: str, secs: float) -> None:
        """A short label at the cursor."""
        pos = source.cursor_client()
        if pos is not None:
            overlay.apply_output(ModuleOutput("hint", [Badge(pos[0], pos[1] + 24, text, "none", "center-top", 15)], secs))
            QTimer.singleShot(int(secs * 1000), lambda: overlay.clear_module("hint"))

    def _no_item(reason: str) -> None:
        """A key press must not vanish silently: show a hint at the cursor."""
        text, secs = {
            "ru_loading": ("Downloading Russian item names, try again in a few seconds", 4.0),
            "ru_failed": ("Could not download Russian item names, retrying", 4.0),
            "other_language": ("Only the English and Russian game clients are supported", 4.0),
        }.get(reason, ("No item under the cursor", 1.5))
        _hint(tr(text), secs)
    price_check.copy_failed.connect(_no_item)

    # --- craft calculator: modifiers and weights refresh themselves when the league changes ----
    craft = CraftController(craft_data, market, s, trade, runner)
    craft.copy_failed.connect(_no_item)
    if not args.mock_prices:
        market.on_update(lambda snap: craft_data.on_league(snap.league))
        if market.snapshot:
            craft_data.on_league(market.snapshot.league)
        craft_data.start()

    # --- other PoE Overlay features -------------------------------------------------------
    def _scaler():
        cr = source.client_rect()
        return UIScaler(cr.w, cr.h, s.ui_scale) if cr else None

    actions = OverlayActions(s, lambda: source.window.hwnd, _scaler, source.grab)
    actions.overlay_output.connect(overlay.apply_output)
    actions.hint.connect(_hint)
    # --- guide: campaign, build, XP, regex, speedrun timer (from P4wny PoE2 Companion) -----
    guide = None
    if s.enable_companion:
        from ui.companion.controller import CompanionController
        guide = CompanionController(s)
        relay.focus_handlers.append(guide.on_game_focus)

    def _scan() -> None:
        hints.scan_pressed()
        pipeline.output_ready.emit(ModuleOutput(hints.name, []))      # remove the hint at once
        pipeline.request_scan()

    def _bindings() -> dict:
        b = actions.bindings(price_check.on_hotkey, _scan, bridge.hide_all.emit, craft.on_hotkey,
                             bridge.toggle_perf.emit)
        if guide is not None:
            b = {**guide.bindings(), **b}           # if a hotkey matches, the overlay feature wins
        return b

    hotkeys = GlobalHotkeys(_bindings())
    hotkeys.on_taken = bridge.hotkey_taken.emit
    hotkeys.enabled = False                 # _focus turns it on when the game becomes active
    hotkeys.start()

    def _focus(focused: bool) -> None:
        # hotkeys (F5, Alt+W…) are intercepted only while the game is active
        hotkeys.set_enabled(focused)
    relay.focus_handlers.append(_focus)

    wheel = CtrlWheelHook(lambda: s.stash_wheel_nav and source.is_foreground(), actions.stash_wheel)
    wheel.start()

    own = OwnCharacter(s.character_name)
    log_listeners = [own.on_log_event, loot.on_log_event, price_check.on_log_event]
    companion = TradeCompanion(lambda text, submit: send_chat(source.window.hwnd, text, submit),
                               lambda: s.character_name or own.name)
    log_listeners.append(companion.on_log_event)
    log_listeners.append(lambda ev: perf.on_log_event(ev, log_watcher.replaying, log_watcher.last_time))
    if guide is not None:
        log_listeners.append(lambda ev: guide.feed(ev, log_watcher.replaying, log_watcher.last_time))
    panel = TradePanel(companion, price_check.currency_id, buttons(s.trade_incoming_buttons),
                       buttons(s.trade_outgoing_buttons), companion.chat, tuple(s.trade_panel_pos),
                       s.trade_panel_opacity, s.trade_max_visible)
    panel.highlight.connect(actions.highlight_trade_item)

    def _panel_moved(x: int, y: int) -> None:
        s.trade_panel_pos = [x, y]
        s.save()
    panel.moved.connect(_panel_moved)

    def _panel_vis(focused: bool) -> None:
        if s.trade_companion and (focused or not s.hide_when_game_unfocused):
            panel.show()
        elif not panel.underMouse():
            panel.hide()
    relay.focus_handlers.append(_panel_vis)

    log_watcher = ClientLogWatcher(s.client_log_path, log_listeners[0])
    log_watcher.listeners.extend(log_listeners[1:])
    log_watcher.start()
    if guide is not None:
        guide.start(s.client_log_path)

    # --- settings (F7) and tray --------------------------------------------------------------
    settings_win = SettingsWindow(s)
    actions.settings_requested = settings_win.toggle
    actions.regex_edit.connect(lambda: settings_win.open_page("Regex"))
    panel.open_settings.connect(settings_win.toggle)

    def _applied() -> None:
        hotkeys.rebind(_bindings())
        panel.incoming_buttons = buttons(s.trade_incoming_buttons)
        panel.outgoing_buttons = buttons(s.trade_outgoing_buttons)
        panel.opacity, panel.max_visible = s.trade_panel_opacity, s.trade_max_visible
        panel.rebuild()
        panel.setVisible(s.trade_companion)
        for m in modules:
            if not m.enabled:
                overlay.clear_module(m.name)
        for m in (expedition, ritual):
            m.idle_interval, m.active_interval = 1.0 / max(0.5, s.idle_fps), 1.0 / max(1.0, s.active_fps)
        if loot.source != s.loot_source:
            loot.set_source(s.loot_source)
        hud._source = s.loot_source
        source.ui_scale = s.ui_scale
        source._scaler = pipeline._cached_scaler = None
        _hud_vis(source.is_foreground())
        _perf_apply()
        price_check.dialog.opacity = actions.map_dialog.opacity = actions.regex_dialog.opacity = s.dialog_opacity
    settings_win.saved.connect(_applied)
    sheet = PriceSheet(market)
    tray = make_tray(app, settings_win.toggle, panel, app.quit, guide, price_check, sheet, craft, perf_window.open)

    hidden: list = []                       # windows hidden by the "hide all" hotkey

    def _hide_all() -> None:
        if hidden:
            overlay.suppressed = False
            for w in hidden:
                w.show()
            hidden.clear()
            return
        overlay.suppressed = True
        price_check.dialog.close_dialog()
        # the overlay is brought back in any case: it is hidden anyway when the game loses focus
        hidden.extend(dict.fromkeys([overlay] + [w for w in (hud, panel, perf_panel) if w.isVisible()]))
        for w in (overlay, hud, panel, perf_panel):
            w.hide()
    bridge.hide_all.connect(_hide_all)

    def _keep_hidden(_focused: bool) -> None:
        if hidden:
            hud.hide()
            panel.hide()
            perf_panel.hide()
    relay.focus_handlers.append(_keep_hidden)

    warned: set[str] = set()

    def _taken(spec: str) -> None:
        if spec not in warned:              # hotkeys are registered again every time the game gets the focus back
            warned.add(spec)
            tray.showMessage("PoE2 Overlay", tr("Hotkey {key} is taken by another program. Change it: tray → Settings.", key=spec),
                             QSystemTrayIcon.Warning)
    bridge.hotkey_taken.connect(_taken)
    tray.showMessage(tr("PoE2 Overlay is running"),
                     tr("Price check: {key}. ", key=s.price_check_hotkey)
                     + (tr("Screen scan: {key}. ", key=s.hotkey_scan) if s.scan_mode == "hotkey" else "")
                     + tr("Settings: {key}.", key=s.hotkey_settings))

    pipeline.start()
    log.info("Overlay running. Debug=%s, provider=%s", debug, provider.name)
    code = app.exec()

    leave_anyway(10)
    hotkeys.stop()
    wheel.stop()
    tray.hide()
    pipeline.stop()
    perf.stop()
    market.stop()
    craft_data.stop()
    craft.stop()
    runner.stop()
    log_watcher.stop()
    if guide is not None:
        guide.stop()
    source.close()
    log.info("Overlay closed")
    return code


if __name__ == "__main__":
    exit_code = main()
    logging.shutdown()
    # do not wait for pool threads: a hung one would keep the process alive forever
    os._exit(exit_code)
