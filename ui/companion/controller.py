"""Connects the guide to the overlay: ``Client.txt`` events (from a background thread) → GUI thread, hotkeys, pop-up
messages, window visibility together with the game."""
from __future__ import annotations

import threading
from typing import Callable

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QApplication

import config
from companion import data, logscan
from companion.buildguide import BuildGuide
from companion.campaign import Campaign, norm
from companion.regex_builder import RegexBuilder
from companion.speedrun import SpeedrunTimer
from companion.store import Store
from companion.xp import ZoneLevels, multiplier
from core.log_watcher import AreaGenerated, LevelUp, LogEvent, NpcSpoke, RewardReceived, ZoneEntered
from ui.companion.build_tab import BuildTab
from ui.companion.campaign_tab import CampaignTab, mini_route_html
from ui.companion.regex_tab import RegexTab
from ui.companion.timer_tab import TimerTab
from ui.companion.widgets import Toast
from ui.companion.window import CompanionWindow
from ui.companion.xp_tab import XpTab


class CompanionController(QObject):
    _log = Signal(object, bool, float)           # event, whether it is catching up on the log tail, line time
    _cmd = Signal(str)                           # commands from the hotkey thread
    _level_found = Signal(object)
    _areas_found = Signal(object)

    def __init__(self, settings):
        super().__init__()
        self.s = settings
        self.store = Store(config.CACHE_DIR / "companion_state.json")
        self.toast = Toast()
        self._quiet = False
        self._pending_zone_name = False

        self.levels = ZoneLevels(data.load_json("levels.json", {}))
        self.campaign = Campaign(data.load_json("route.json", []), self.store, self.notify, self._campaign_changed)
        self.guide = BuildGuide(data.load_json("build.json"), self.store)
        self.regex = RegexBuilder(data.load_json("vendor.json"), data.load_json("relics.json", []), self.store)
        self.timer = SpeedrunTimer(self.store, self.notify, self._timer_changed)

        self.xp_tab = XpTab(self.levels)
        self.xp_tab.char = self.store.get("xp.char")
        self.xp_tab.area = self.store.get("xp.area")
        self.campaign_tab = CampaignTab(self.campaign, self.levels, self.level, self.store)
        self.build_tab = BuildTab(self.guide, self.level)
        self.regex_tab = RegexTab(self.regex, self.notify)
        self.timer_tab = TimerTab(self.timer, self._hotkeys_text)
        self.xp_tab.render()
        self.xp_tab.lvl_in.valueChanged.connect(lambda _v: self._level_changed())

        self.window = CompanionWindow([("Campaign", self.campaign_tab), ("Build", self.build_tab),
                                       ("XP", self.xp_tab), ("Regex", self.regex_tab), ("Timer", self.timer_tab)],
                                      tuple(settings.companion_pos), settings.companion_opacity)
        self.window.strip_source = self._strip
        self.window.moved.connect(self._moved)
        self.window.compact_changed.connect(lambda on: self.store.set("ui.compact", on))
        self.window.show_tab(self.store.get("ui.tab", "Campaign"))
        self.window.tabs.currentChanged.connect(
            lambda i: self.store.set("ui.tab", self.window.tabs.tabText(i)))
        self.stage = self.store.get("build.stage")
        self.user_visible = bool(settings.companion_show_on_start)
        self._update_pill()

        self._log.connect(self._on_log)
        self._cmd.connect(self._on_cmd)
        self._level_found.connect(self._on_level_found)
        self._areas_found.connect(self._on_areas_found)

    # --- start ----------------------------------------------------------------------------------
    def start(self, log_path: str) -> None:
        """Catching up from the log in the background: the last level and the zones of the run if the timer was
        running."""
        since = (self.timer.run or {}).get("last") if self.timer.running else None

        def run():
            lv = logscan.last_level(log_path)
            if lv:
                self._level_found.emit(lv)
            if since:
                self._areas_found.emit(logscan.areas_since(log_path, since / 1000))

        threading.Thread(target=run, name="companion-catchup", daemon=True).start()
        if self.store.get("ui.compact", False):
            self.window.set_compact(True)
        if self.user_visible:
            self.window.show()

    def stop(self) -> None:
        self.store.flush()

    # --- entry from other threads -------------------------------------------------------------
    def feed(self, ev: LogEvent, replaying: bool, ts: float) -> None:
        """ClientLogWatcher listener (the log thread, or the main one while catching up)."""
        if isinstance(ev, (ZoneEntered, AreaGenerated, LevelUp, NpcSpoke, RewardReceived)):
            self._log.emit(ev, replaying, ts)

    def bindings(self) -> dict[str, Callable[[], None]]:
        s = self.s
        b = {s.companion_hotkey: "toggle", s.timer_pause_hotkey: "timer", s.route_prev_hotkey: "prev",
             s.route_next_hotkey: "next"}
        return {k: (lambda c=c: self._cmd.emit(c)) for k, c in b.items() if k}

    # --- notifications ----------------------------------------------------------------------------
    def notify(self, text: str, ms: int = 2200) -> None:
        if self._quiet or not self.s.companion_toasts:
            return
        self.toast.show_message(text, ms)

    def _hotkeys_text(self) -> str:
        s = self.s
        return (f"Hotkeys: {s.timer_pause_hotkey or '—'} start / pause · {s.companion_hotkey or '—'} show / hide "
                "(change in Settings → Companion)")

    def level(self) -> int | None:
        return self.xp_tab.level()

    # --- handlers (GUI thread) -------------------------------------------------------------------
    @Slot(object, bool, float)
    def _on_log(self, ev: LogEvent, replaying: bool, ts: float) -> None:
        self._quiet = replaying
        try:
            if isinstance(ev, ZoneEntered):
                self.campaign.on_zone(ev.name, catchup=replaying)
                if self._pending_zone_name and self.xp_tab.area is not None:
                    self._pending_zone_name = False
                    self.xp_tab.area["name"] = ev.name
                    self.store.set("xp.area", self.xp_tab.area)
                    self.xp_tab.render()
                    if not replaying:
                        self._xp_warn()
                if not replaying and self.guide.b:
                    hints = self.guide.quest_hints(ev.name, norm)
                    if hints:
                        self.notify("🛠 Build pick here: " + " · ".join(hints), 9000)
            elif isinstance(ev, AreaGenerated):
                self.xp_tab.area = {"level": ev.area_level, "id": ev.area_id, "name": ""}
                self._pending_zone_name = True
                self.store.set("xp.area", self.xp_tab.area)
                self.xp_tab.render()
                self.timer.on_area(ev.area_id, ts, quiet=replaying)
                self._update_pill()
            elif isinstance(ev, LevelUp):
                self._set_char(ev.character, ev.level, announce=not replaying)
                self.timer.on_level(ev.character)
            elif isinstance(ev, NpcSpoke) and not replaying:
                self.campaign.on_npc(ev.name)
            elif isinstance(ev, RewardReceived) and not replaying:
                self.campaign.on_reward(ev.kind, ev.amount)
        finally:
            self._quiet = False

    def _set_char(self, name: str, level: int, announce: bool) -> None:
        self.xp_tab.char = {"name": name, "level": level}
        self.store.set("xp.char", self.xp_tab.char)
        self.xp_tab.render()
        self._level_changed(announce)

    def _level_changed(self, announce: bool = False) -> None:
        lvl = self.level()
        v = self.guide.for_level(lvl) if self.guide.b else None
        if v and announce and self.stage and self.stage != v["id"] and self.guide.mode == "auto":
            self.notify(f"🛠 Level {lvl}: time for the “{v['title']}” setup — see the Build tab", 7000)
        if v:
            self.stage = v["id"]
            self.store.set("build.stage", self.stage)
        self.build_tab.render()
        self.campaign_tab.render(keep_act=True)
        self._update_pill()

    def _xp_warn(self) -> None:
        L, A = (self.xp_tab.char or {}).get("level"), (self.xp_tab.area or {}).get("level")
        if not L or not A:
            return
        m = multiplier(L, A)
        if m < 0.999:
            self.notify(f"⚠ XP {round(m * 100)}% here — area {A} vs your level {L} "
                        f"({'too high' if A > L else 'too low'})", 4000)

    @Slot(object)
    def _on_level_found(self, lv) -> None:
        name, _cls, level = lv
        cur = self.xp_tab.char or {}
        if cur.get("level") != level or cur.get("name") != name:
            self._set_char(name, level, announce=False)

    @Slot(object)
    def _on_areas_found(self, areas) -> None:
        for t, area_id, _lvl in areas:
            self.timer.on_area(area_id, t, quiet=True)

    @Slot(str)
    def _on_cmd(self, cmd: str) -> None:
        if cmd == "toggle":
            self.user_visible = not self.window.isVisible()
            self.window.toggle()
        elif cmd == "timer":
            self.timer.toggle_pause()
        elif cmd == "prev":
            self.campaign.step(-1)
        elif cmd == "next":
            self.campaign.step(+1)

    def show(self, tab: str = "") -> None:
        self.user_visible = True
        if tab:
            self.window.set_compact(False)
            self.window.show_tab(tab)
        self.window.show()
        self.window.raise_()

    def on_game_focus(self, focused: bool) -> None:
        """The window is visible together with the game; it is not hidden while the user is working in it."""
        if not self.user_visible:
            return
        if focused or not self.s.hide_when_game_unfocused:
            self.window.show()
        elif QApplication.activeWindow() is None and not self.window.underMouse():
            self.window.hide()

    # --- redrawing -----------------------------------------------------------------------------
    def _campaign_changed(self) -> None:
        self.campaign_tab.follow()
        self.window.refresh_strip()

    def _timer_changed(self) -> None:
        self.timer_tab.render()
        self.window.refresh_strip()

    def _update_pill(self) -> None:
        m = self.xp_tab.multiplier_now()
        if m is None:
            self.window.pill.setText("")
            return
        from ui.companion import theme
        from companion.xp import grade
        self.window.pill.setText(f"<span style='color:{theme.GRADE[grade(m)]}'>XP {round(m * 100)}%</span>")

    def _strip(self) -> tuple[str, str, str, str]:
        head, step, warn = mini_route_html(self.campaign) if self.campaign.active() or self.campaign.visited \
            else ("", "", "")
        return head, step, warn, self.timer_tab.mini_text()

    def _moved(self, x: int, y: int) -> None:
        self.s.companion_pos = [x, y]
        self.s.save()
