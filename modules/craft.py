"""Craft calculator by hotkey (Alt+C).

hotkey -> Ctrl+C to the game -> item -> its modifiers and tiers -> solver in the background -> window with the ways

Ways (``pricing/craft_routes.py``): buy a finished item, finish your own item, craft from a white base; the "Find on
trade" button adds buying a half-made item and finishing it. After every step in the game the hotkey is pressed again:
the plan is recalculated from what came out.
"""
from __future__ import annotations

import ctypes
import html
import logging
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from core import hotkeys
from core.hotkeys import copy_item_text
from pricing.craft_data import CLASSES, CraftData, class_of
from pricing.craft_item import FoundMod, RARITY, Start, has_craft_rune, recognize, start_state, why_not
from pricing.craft_market import (EXCEPTIONAL_ILVL, BaseChoice, Offer, Search, base_choice, base_search,
                                  extra_sockets, half_search, min_ilvl, read_offer, ready_search, typical_price)
from pricing.craft_quality import wants_of
from pricing.craft_routes import NO_WHITE, Job, Route, advice, best_level, better_base, from_base, from_offers, keep_item, lower_level, rarest, ready, same_pool, subsets
from pricing.craft_solver import NORMAL_LIMITS, Solver, TooBig, Unreachable, Want, blockers, flux_source
from pricing.item_text import ParsedItem, parse_item
from pricing.market_service import MarketService
from pricing.trade_api import AsyncRunner, RateLimited, TradeClient
from ui.craft_window import DIM, GOLD, RED, CraftWindow, base_text, cheap_text, level_text, routes_html, sockets_text
from ui.i18n import tr

log = logging.getLogger(__name__)


def _quiet_thread() -> None:
    """The calculation takes seconds: let it give way to the game."""
    if sys.platform == "win32":
        k = ctypes.windll.kernel32
        k.GetCurrentThread.restype = ctypes.c_void_p
        k.SetThreadPriority(ctypes.c_void_p(k.GetCurrentThread()), -2)      # THREAD_PRIORITY_LOWEST


class Cancelled(Exception):
    """The target changed while we were calculating."""


class CraftController(QObject):
    item_text = Signal(str)                      # from the hotkey thread
    copy_failed = Signal(str)
    _update = Signal(int, str, object)           # token, what happened, data; from worker threads

    def __init__(self, data: CraftData, market: MarketService, settings, trade: TradeClient | None = None,
                 runner: AsyncRunner | None = None):
        super().__init__()
        self.data, self.market, self.s = data, market, settings
        self.trade, self.runner = trade, runner
        self.window = w = CraftWindow()
        w.base.setValue(settings.craft_base_chaos)
        w.effort.setValue(settings.craft_effort_chaos)
        w.exceptional.setChecked(settings.craft_extra_socket)
        w.search_button.setVisible(trade is not None and runner is not None)
        self.item: ParsedItem | None = None
        self.mods: list[FoundMod] = []
        self.cls_name = next(iter(CLASSES))
        self._token = 0
        self._shown_at = 0.0
        self._routes: dict[str, Route] = {}
        self._chosen = ""                        # the way picked by the user ("" is the cheapest craft)
        self._busy = self._note = self._ready_note = ""
        self._wants_now: list[Want] = []
        self._missing: list[str] = []
        self._base_solver: tuple[Job, Solver] | None = None
        self._start: Start | None = None
        self._choice = BaseChoice()
        self._hints: dict[str, str] = {}
        self._base_ready = threading.Event()
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="craft", initializer=_quiet_thread)
        self._market_pool = ThreadPoolExecutor(1, thread_name_prefix="craft-market", initializer=_quiet_thread)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(400)
        self._debounce.timeout.connect(self.calculate)
        self.item_text.connect(self.open_item)
        self._update.connect(self._on_update)
        w.changed.connect(self._edited)
        w.class_changed.connect(self._class_picked)
        w.from_scratch.connect(self._scratch)
        w.data_changed.connect(self._data_changed)
        w.find.connect(self.find)
        w.route_picked.connect(self._pick)
        data.listeners.append(w.data_changed.emit)
        self._reload()

    # --- entry ------------------------------------------------------------------------
    def on_hotkey(self) -> None:
        """Hotkey thread."""
        text = copy_item_text()
        if text:
            self.item_text.emit(text)
        else:
            self.copy_failed.emit(hotkeys.last_copy_failure or "no_item")

    @Slot(str)
    def open_item(self, text: str) -> None:
        item = parse_item(text)
        if item is None:
            return
        name = class_of(item.item_class, item.properties)
        problem = why_not(item) if name else \
            tr("Only equipment is supported (jewellery, armour, weapons), this is: {cls}", cls=item.item_class or "?")
        if problem:
            self._token += 1
            self._debounce.stop()
            self.window.item_label.setText(f"<span style='color:{RED}'>{html.escape(problem)}</span>")
            self.window.result.setHtml("")
            self.window.present()
            return
        self.item, self.cls_name = item, name
        if item.item_level:
            self.window.ilvl.blockSignals(True)
            self.window.ilvl.setValue(item.item_level)
            self.window.ilvl.blockSignals(False)
        self.window.present()
        self._reload()

    def toggle(self) -> None:
        self.window.toggle()
        self._reload()

    def _class_picked(self, name: str) -> None:
        self.cls_name, self.item = name, None
        self._reload()

    def _scratch(self) -> None:
        self.item = None
        self._reload()

    @Slot()
    def _data_changed(self) -> None:
        """Loading comes in parts: recalculate only if the open class was updated."""
        if self.data.updated_at(self.cls_name) != self._shown_at:
            self._reload()
        else:
            self._status()

    def _status(self) -> None:
        cls = self.data.classes.get(self.cls_name)
        self.window.set_status(self.data.updated_at(self.cls_name) if cls else 0, self.data.meta.get("league", ""),
                               self.data.errors.get(self.cls_name, ""), cls.guessed if cls else 0.0)

    def _reload(self) -> None:
        cls = self.data.classes.get(self.cls_name)
        self._shown_at = self.data.updated_at(self.cls_name)
        if self.window.isVisible():
            self.data.need(self.cls_name)
        self._status()
        self.window.set_class(self.cls_name, cls, self.s.craft_targets.get(self.cls_name, []), self.s.craft_bases.get(self.cls_name))
        self.mods, notes = [], []
        if cls and self.item:
            found = recognize(self.item, cls)
            self.mods, notes = found.mods, found.notes
        if self.item:
            title = " ".join(dict.fromkeys((self.item.name, self.item.base_type)))
            text = f"<b style='color:{GOLD}'>{html.escape(title)}</b>, {tr(self.item.rarity.lower())}, " \
                   + tr("{n} modifiers", n=len(self.mods))
        else:
            text = f"<b style='color:{GOLD}'>{tr('White base.')}</b> " \
                   + tr("Hover an item in the game and press {key} to start from it.", key=html.escape(self.s.hotkey_craft))
        for n in notes:
            text += f"<br><span style='color:{DIM}'>{html.escape(n)}</span>"
        self.window.item_label.setText(text)
        self.calculate()

    def _edited(self) -> None:
        w = self.window
        self.s.craft_targets = {**self.s.craft_targets, self.cls_name: w.targets()}
        if w.cls is not None:                    # modifiers are still downloading: the list of bases is empty
            self.s.craft_bases = {**self.s.craft_bases, self.cls_name: w.base_type.currentData()}
        self.s.craft_base_chaos = float(w.base.value())
        self.s.craft_effort_chaos = float(w.effort.value())
        self.s.craft_extra_socket = w.exceptional.isChecked()
        self.s.save()
        self._debounce.start()

    # --- calculation ------------------------------------------------------------------
    def _price(self, name: str) -> float | None:
        r = self.market.get_price(name, fuzzy=False)
        return r.unit_ex if r.found else None

    def _wants(self, cls) -> tuple[list[Want], BaseChoice]:
        """The targets from the window (and common junk modifiers worth tracking) and the base they fit on."""
        wants = wants_of(cls, self.window.targets())
        key = self.window.base_type.currentData() or ""
        if self.item and cls.limits(self.item.base_type) != NORMAL_LIMITS:       # your own item is on an unusual base
            key = next(b.name for b in sorted(cls.bases, key=lambda b: -len(b.name)) if b.name in self.item.base_type)
        choice = base_choice(cls, wants, key)
        wants = wants + flux_source(cls, wants)
        return wants + (blockers(cls, wants, self.window.ilvl.value(), choice.limits) if wants else []), choice

    def _job(self, cls, wants: list[Want], choice: BaseChoice) -> Job:
        # the window shows chaos, the calculation inside is in Ex
        w, chaos = self.window, self.market.currency_ex("chaos") or 1.0
        return Job(cls, wants, w.ilvl.value(), self._price, w.base.value() * chaos, w.effort.value() * chaos, choice.limits)

    def calculate(self) -> None:
        self._debounce.stop()
        self._token += 1
        self._routes, self._chosen = {}, ""
        self._busy = self._note = self._ready_note = ""
        self._base_solver = None
        self._base_ready = threading.Event()
        self._hints = {}
        self.window.set_hint("")
        self.window.search_button.setEnabled(False)
        if not self.window.isVisible():          # the data was updated in the background: do not spend the trade limit
            return None
        cls, self._wants_now = self.data.classes.get(self.cls_name), []
        if cls is None:
            return self.window.result.setHtml(f"<p>{tr('Modifiers are still downloading…')}</p>")
        try:
            wants, self._choice = self._wants(cls)
        except ValueError as exc:
            return self.window.result.setHtml(f"<p>{html.escape(tr(str(exc)))}</p>")
        self._wants_now = wants
        if not self.market.ready:
            return self.window.result.setHtml(f"<p>{tr('Prices are still loading, try again in a few seconds.')}</p>")
        if not wants:
            return self.window.result.setHtml(f"<p>{tr('Pick a goal above or tick the modifiers you want on the left.')}</p>")
        self._busy = tr("Calculating…")
        self.window.search_button.setEnabled(True)
        self._render()
        self._start = None
        if self.item and cls.limits(self.item.base_type) == self._choice.limits:
            self._start = start_state(RARITY[self.item.rarity_key], self.mods, wants, self._choice.limits, has_craft_rune(self.item))
        elif self.item:
            self._note = tr("These modifiers do not fit on this item: planning for {base}.", base=self._choice.name)
        self._pool.submit(self._solve, self._token, self._job(cls, wants, self._choice), self._start, self._base_ready,
                          self._exceptional(cls))
        self._search_ready(cls, wants, self._token)
        return None

    def _exceptional(self, cls) -> bool:
        return self.window.exceptional.isChecked() and extra_sockets(cls.name) > 0

    def _solve(self, token: int, job: Job, start, done: threading.Event, exceptional: bool) -> None:
        """Worker thread: every way is shown as soon as it is calculated."""
        failed: Exception | None = None
        known: float | None = None
        try:
            if token != self._token:
                return                           # the target changed while waiting in the queue
            for kind in ("base", "keep") if start else ("base",):
                try:
                    if kind == "keep":
                        self._update.emit(token, "routes", ([keep_item(job, start)], []))
                        continue
                    routes, solver = from_base(job, start)
                    known = routes[0].cost
                    if token == self._token:
                        self._base_solver = job, solver
                        done.set()
                    self._update.emit(token, "routes", (routes, sorted(solver.missing_prices)))
                    if any(r.kind == "own" and not r.plan.action for r in routes):
                        break                    # the item already has everything
                except (Unreachable, ValueError, TooBig) as exc:
                    failed = exc
                if token != self._token:
                    return
            done.set()
            self._update.emit(token, "solved", failed)
            if token == self._token:
                self._update.emit(token, "level", best_level(job, exceptional, known))
            if token == self._token and known is not None and not start:
                self._update.emit(token, "base", better_base(job, known))
        except Exception as exc:
            log.exception("craft solver failed")
            self._update.emit(token, "solved", exc)
        finally:
            done.set()

    # --- trade ------------------------------------------------------------------------
    def _league(self) -> str:
        return self.s.trade_league or self.market.snapshot.league

    def _search_ready(self, cls, wants: list[Want], token: int) -> None:
        """Price of a finished item: one request, right away."""
        if self.trade is None or self.runner is None or not self.market.snapshot:
            return
        choice, status, league = self._choice, self.s.trade_status, self._league()
        self._ready_note = tr("Looking for a ready item on trade…")

        async def go():
            search = ready_search(cls.name, wants, await self.trade.stats(), choice, status)
            return await self.trade.offers(league, search.body, self.market.currency_ex, max_wait=None)

        def done(f) -> None:
            if not f.cancelled():
                self._update.emit(token, "ready", f.exception() or self._offers(f.result(), cls, wants, choice))
        self.runner.submit(go()).add_done_callback(done)

    @staticmethod
    def _offers(res, cls, wants: list[Want], choice: BaseChoice) -> tuple[list[Offer], int, str]:
        total, url, items = res
        out = [o for item, listing in items if (o := read_offer(item, listing, cls, wants, url)) and choice.fits(o.base)]
        return out, total, url

    def find(self) -> None:
        """The button: white base, half-made items and items with a fractured modifier."""
        cls, wants = self.data.classes.get(self.cls_name), self._wants_now
        if self.trade is None or self.runner is None or not cls or not wants or not self.market.snapshot:
            return
        self.window.search_button.setEnabled(False)
        self._note = tr("Searching trade…")
        self._render()
        self._market_pool.submit(self._find, self._token, self._base_ready, cls, wants, self._choice,
                                 self.s.trade_status, self._league(), self._exceptional(cls), self._start)

    def _find(self, token: int, solved: threading.Event, cls, wants, choice: BaseChoice, status: str, league: str,
              exceptional: bool, start: Start | None) -> None:
        """Search thread: it waits for the trade limit, so it may take up to a minute."""
        def alive() -> None:
            if token != self._token:
                raise Cancelled

        def look(search: Search) -> tuple[list[Offer], int, str]:
            alive()
            f = self.runner.submit(self.trade.offers(league, search.body, self.market.currency_ex))
            return self._offers(f.result(timeout=120), cls, wants, choice)
        try:
            solved.wait(120)
            alive()
            if self._base_solver is None:
                raise Unreachable
            job, solver = self._base_solver
            levels = same_pool(cls, job.ilvl)    # a higher-level base could also roll other modifiers
            exceptional = exceptional and levels[1] >= EXCEPTIONAL_ILVL
            whites, count, url = look(base_search(cls.name, levels, choice, status, exceptional))
            cost = typical_price(whites)
            if cost:
                self._update.emit(token, "white", (cost, count, url))
                if abs(cost - job.base_cost) > 0.2 * max(cost, job.base_cost):
                    job = replace(job, base_cost=cost)
                    routes, solver = from_base(job, start)
                    self._update.emit(token, "routes", (routes, sorted(solver.missing_prices)))
            low = max(min_ilvl(wants), EXCEPTIONAL_ILVL if exceptional else 1)
            if cost and start is None and low < levels[0]:
                offers = look(base_search(cls.name, (low, levels[0] - 1), choice, status, exceptional))[0]
                alive()
                cheap = lower_level(job, solver, offers)
                if cheap:
                    self._update.emit(token, "cheap", (low, cheap[0].ilvl, cheap[0].base_cost, cost, job.ilvl))
                    job, routes, solver = cheap
                    levels = low, job.ilvl
                    self._update.emit(token, "routes", (routes, sorted(solver.missing_prices)))
            if cost and exceptional:
                self._update.emit(token, "sockets", (extra_sockets(cls.name), job.base_cost))
            stats = self.runner.submit(self.trade.stats()).result(timeout=60)
            searches = []
            if not whites and choice.limits != NORMAL_LIMITS:      # Penumbra Ring and others are not sold as white items
                searches.append(base_search(cls.name, levels, choice, status, False, rarity="rare"))
                self._update.emit(token, "no_white", choice.name)
                job = replace(job, base_cost=NO_WHITE)
            searches += [half_search(cls.name, wants, have, stats, choice, status, top=levels[1]) for have in subsets(solver)]
            rare = rarest(solver)
            if rare is not None and len(job.goals) > 1:
                searches.append(half_search(cls.name, wants, (rare,), stats, choice, status, fractured=True,
                                            top=levels[1]))
            found, limit = [], ""
            for n, search in enumerate(searches):
                self._update.emit(token, "note", tr("Searching trade: {n} of {all}…", n=n + 1, all=len(searches)))
                try:
                    found.append((search, look(search)[0]))
                except RateLimited as exc:       # trade limit: calculate from what was found so far
                    if not any(offers for _, offers in found):
                        raise
                    limit = tr("Trade limit: {n} of {all} searches done. Repeat in {s} s for the rest.", n=n, all=len(searches),
                               s=round(exc.seconds))
                    break
            alive()
            self._update.emit(token, "note", tr("Calculating…"))
            self._update.emit(token, "routes", (from_offers(job, found, solver.value(job.white), start), []))
            self._update.emit(token, "note", limit)
        except Cancelled:
            pass
        except Unreachable:
            self._update.emit(token, "note", tr("Nothing half-made that suits is on sale."))
        except RateLimited as exc:
            self._update.emit(token, "note", tr("Trade limit reached, try again in {s} s.", s=round(exc.seconds)))
        except Exception as exc:
            log.warning("craft market search failed: %s", exc, exc_info=True)
            self._update.emit(token, "note", tr("Trade search failed: {error}", error=exc))
        finally:
            self._update.emit(token, "found", None)

    # --- display ----------------------------------------------------------------------
    @Slot(int, str, object)
    def _on_update(self, token: int, what: str, data) -> None:
        if token != self._token:
            return
        if what == "routes":
            routes, missing = data
            self._routes.update({r.kind: r for r in routes})
            self._missing = missing or self._missing
            for route in routes:
                log.info("craft route %s: %.1f Ex, next: %s", route.kind, route.cost, route.plan.action)
        elif what == "solved":
            self._busy = ""
            if data is not None and not self._routes:
                self._note = str(data) if isinstance(data, ValueError) else \
                    tr("No way to get there with the currency that has a price. Pick lower tiers.") \
                    if isinstance(data, Unreachable) else tr("Too many modifiers at once, untick some.") \
                    if isinstance(data, TooBig) else tr("Calculation failed: {error}", error=data)
        elif what == "level" and "cheap" in self._hints:
            return                               # the level was already chosen by live base prices
        elif what in ("cheap", "sockets"):
            if what == "cheap":
                self._hints.pop("level", None)
            self._hints[what] = cheap_text(*data, self.market.format_ex) if what == "cheap" else sockets_text(*data, self.market.format_ex)
            self.window.set_hint("<br>".join(x for x in self._hints.values() if x))
        elif what in ("level", "base"):
            self._hints[what] = level_text(data) if what == "level" else base_text(data, self.market.format_ex) if data else ""
            self.window.set_hint("<br>".join(x for x in self._hints.values() if x))
        elif what == "no_white":
            self._routes.pop("base", None)       # such a base cannot be bought: there is no "from a white base" way
            self._hints.pop("level", None)
            self._hints["white"] = html.escape(tr("White {base} is not on sale: only rare ones to start from.", base=data))
            self.window.set_hint("<br>".join(x for x in self._hints.values() if x))
        elif what == "ready":
            if isinstance(data, Exception):
                self._ready_note = tr("Ready item: trade search failed ({error})", error=data)
            else:
                route = ready(*data)
                self._ready_note = "" if route else tr("Buy ready: none listed")
                if route:
                    self._routes["ready"] = route
        elif what == "white":
            cost, count, url = data
            chaos = self.market.currency_ex("chaos") or 1.0
            self.window.base.blockSignals(True)
            self.window.base.setValue(cost / chaos)
            self.window.base.blockSignals(False)
            self.s.craft_base_chaos = float(self.window.base.value())
        elif what == "note":
            self._note = data
        elif what == "found":
            self.window.search_button.setEnabled(True)
        self._render()

    def _pick(self, kind: str) -> None:
        self._chosen = kind
        self._render()

    def _render(self) -> None:
        routes = list(self._routes.values())
        crafts = [r for r in routes if r.plan]
        chosen = self._chosen if self._chosen in self._routes else \
            min(crafts, key=lambda r: r.cost).kind if crafts else ""
        text = routes_html(routes, chosen, self._wants_now, self.market.format_ex, advice(routes))
        for note in (self._busy, self._ready_note, self._note):
            if note:
                text += f"<p style='color:{DIM}'>{html.escape(note)}</p>"
        if self._missing and crafts:
            text += f"<p style='color:{DIM}'>{tr('No price, so not used: {names}', names=html.escape(', '.join(self._missing)))}</p>"
        self.window.result.setHtml(text)

    def stop(self) -> None:
        self._token += 1
        self._base_ready.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._market_pool.shutdown(wait=False, cancel_futures=True)
