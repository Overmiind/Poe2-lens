"""Price check by hotkey (Alt+D by default), behaves like PoE Overlay.

hotkey (hotkeys thread) -> Ctrl+C to the game -> item text -> signal to the GUI -> parse_item -> poe.ninja price from
memory (<1 ms) -> window at the cursor (~10–20 ms) -> if the item is not traded in bulk: trade search in the background
-> result in the window

Switching filter rows restarts the search with a 600 ms debounce; outdated answers are dropped by request number
(token).
"""
from __future__ import annotations

import logging
import statistics
import time
from collections import Counter

from PySide6.QtCore import QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QCursor, QDesktopServices, QGuiApplication

from core import hotkeys
from core.hotkeys import copy_item_text
from core.log_watcher import AreaGenerated
from pricing import ru_client
from pricing.item_text import ParsedItem, parse_item
from pricing.loot_filter import LootFilter
from pricing.market_service import MarketService, PriceResult
from pricing.trade_api import AsyncRunner, QueryState, RateLimited, SearchResult, TradeClient, TradeDown, analyze
from ui.evaluate.dialog import CURRENCIES, EvaluateDialog
from ui.i18n import tr

log = logging.getLogger(__name__)


class PriceCheckController(QObject):
    item_text = Signal(str)                 # from the hotkey thread
    # the hotkey was pressed but there is no item: no_response | no_item | ru_loading | ru_failed | other_language
    copy_failed = Signal(str)
    _search_done = Signal(int, object)      # token, SearchResult | Exception
    _search_progress = Signal(int, int, int)
    _impact_done = Signal(int, object)        # token, list[Impact] | Exception
    _impact_progress = Signal(int, int, int)
    UNIQUE_MIN_LISTINGS = 10
    RETRIES = 3                             # how many times to search again on our own while trade is unavailable
    RETRY_S = 10

    def __init__(self, market: MarketService, settings, trade: TradeClient | None, runner: AsyncRunner | None):
        super().__init__()
        self.market = market
        self.settings = settings
        self.trade = trade
        self.runner = runner
        self.dialog = EvaluateDialog(settings.dialog_opacity)
        self.item: ParsedItem | None = None
        self.q = QueryState()
        self.price: PriceResult | None = None
        self.rate_currency = "exalted"
        self.search_currency = "exalted"
        self.result: SearchResult | None = None
        self.fetch_count = [settings.trade_fetch_count]
        self.history: list[tuple[float, str, str, str]] = []      # (time, item, price, text), newest first
        self.loot_filter = LootFilter(settings.loot_filter_path)
        self.area_level: int | None = None       # last zone from Client.txt, for the filter's AreaLevel
        self.leagues: list[str] = []
        self._token = 0
        self._future = None
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(600)          # several ticks in a row make one search
        self._debounce.timeout.connect(self._search_now)
        self._retries = 0

        self.item_text.connect(self.evaluate)
        self._search_done.connect(self._on_done)
        self._search_progress.connect(self._on_progress)
        self._impact_done.connect(self._on_impact)
        self._impact_progress.connect(self._on_impact_progress)
        d = self.dialog
        d.query_changed.connect(self._debounce.start)
        d.search_clicked.connect(self._search_now)
        d.search_retry.connect(self.search)
        d.refresh_clicked.connect(self.refresh)
        d.impact_clicked.connect(self.impact)
        d.cancel_clicked.connect(self.cancel)
        d.open_browser.connect(self._open_trade)
        d.open_rate_url.connect(self._open_rate)
        d.rate_currency_cycle.connect(self._cycle_rate_currency)
        d.search_currency_cycle.connect(self._cycle_search_currency)
        d.options_changed.connect(self._debounce.start)
        d.reset_clicked.connect(self._reset)
        d.closed.connect(self.cancel)
        d.price_tag.connect(self._price_tag)
        self._load_leagues()
        if isinstance(self.trade, TradeClient) and self.runner is not None:
            self.runner.submit(self.trade.stats())       # the reference data is already needed by the first Alt+D

    # --- entry ----------------------------------------------------------------------
    def on_hotkey(self) -> None:
        """Called in the hotkey thread: copying takes 15–40 ms and does not block the GUI."""
        t0 = time.perf_counter()
        text = copy_item_text()
        if text:
            log.info("timing: copy %.0f ms", (time.perf_counter() - t0) * 1000)
            self.item_text.emit(text)
        else:
            reason = hotkeys.last_copy_failure or "no_item"
            log.info("price check: no item (%s)", {
                "no_response": "the game did not answer Ctrl+C: nothing under the cursor or the game lost focus",
                "ru_loading": "Russian item: name tables are still downloading",
                "ru_failed": "Russian item: name tables failed to download, retrying",
                "other_language": "only the English and Russian game clients are supported",
            }.get(reason, "clipboard text is not an item"))
            self.copy_failed.emit(reason)

    @Slot(str)
    def evaluate(self, text: str) -> None:
        item = parse_item(text)
        if item is None:
            return
        if isinstance(self.trade, TradeClient):
            self.trade.prepare(item)
        log.info("price check: %s", " | ".join([f"{item.rarity} {item.base_type}, level {item.item_level or item.gem_level}",
                                                *(f"{k}: {v}" for k, v in item.properties),
                                                *(f"[{m.kind}] {m.text}" for m in item.mods)]))
        t0 = time.perf_counter()
        self._stop()
        self._debounce.stop()
        self._retries = 0
        self.item = item
        self.result = None
        self.price = self._lookup(item)
        label = self.market.label(self.price) if self.price else ""
        self.history = [h for h in self.history if h[3] != text][:14]
        self.history.insert(0, (time.time(), item.name if item.rarity_key == "unique" else item.base_type
                                if item.rarity_key in ("rare", "magic") else item.name, label, text))
        league = self.settings.trade_league or (self.market.snapshot.league if self.market.snapshot else "Standard")
        self.q = QueryState.default_for(item)
        self.q.league = league
        self.q.status = self.settings.trade_status
        if self.price:
            self.rate_currency = self._best_currency(self.price.unit_ex)
        exchange_item = self.price is not None and self.price.confidence >= 95 and item.rarity_key in ("currency", "gem", "normal")
        # poe.ninja knows the average price of a unique, not the price of these rolls: if there are modifiers, search
        # trade with them
        if self.price is not None and item.rarity_key == "unique" and not self.q.mods:
            exchange_item = self.price.entry.volume >= self.UNIQUE_MIN_LISTINGS
        searchable = self.trade is not None and self.runner is not None and item.rarity_key != "currency"
        self.dialog.build(item, self.q, self.price, self.market, self.rate_currency, searchable,
                          self.leagues or [league], self.fetch_count, self._filter_note(item),
                          (lambda i: self.trade.mod_value(item, i)) if self.trade is not None else None)
        self.dialog.show_at(QCursor.pos())
        log.info("timing: window %.0f ms", (time.perf_counter() - t0) * 1000)
        if searchable and self.settings.trade_auto_search and not exchange_item:
            self.search()

    def _filter_note(self, item: ParsedItem) -> tuple[str, bool] | None:
        """Which loot filter rule shows or hides the item (the zone level comes from Client.txt)."""
        if not self.settings.show_loot_filter_rule:
            return None
        self.loot_filter.configured = self.settings.loot_filter_path
        try:
            m = self.loot_filter.match(item, self.area_level)
        except OSError as exc:
            log.warning("loot filter unreadable: %s", exc)
            return None
        return (m.describe(tr), not m.visible) if m else None

    def on_log_event(self, ev) -> None:
        if isinstance(ev, AreaGenerated):
            self.area_level = ev.area_level

    def _lookup(self, item: ParsedItem) -> PriceResult | None:
        if item.rarity_key in ("rare", "magic"):
            return None          # rare/magic items have no bulk price, only trade
        if item.rarity_key == "unique":
            r = self.market.get_unique(item.name, item.base_type)
            return r if r.found else None
        for name in item.lookup_names:
            r = self.market.get_price(name, item.count, item.gem_level, fuzzy=False)
            if r.found and r.confidence >= 90:
                return r
        return None

    def _best_currency(self, value_ex: float) -> str:
        return self.market.currency_for(value_ex)

    @staticmethod
    def _listed_currency(res: SearchResult) -> str:
        """The currency most listings are priced in: the median is calculated in it."""
        known = Counter(l.currency for l in res.listings if l.currency in CURRENCIES)
        return known.most_common(1)[0][0] if known else "exalted"

    # --- search -----------------------------------------------------------------------
    @Slot()
    def _search_now(self) -> None:
        """A search by a user action: the retry counter starts over."""
        self._retries = 0
        self.search()

    @Slot()
    def refresh(self) -> None:
        """"Refresh" on a cached result: ask trade again."""
        self._retries = 0
        self.search(fresh=True)

    @Slot()
    def search(self, fresh: bool = False) -> None:
        if self.item is None or self.trade is None or self.runner is None or self.dialog.search is None:
            return
        self._stop()
        self._debounce.stop()
        self._token += 1
        token = self._token
        self.trade.fetch_count = self.fetch_count[0]
        self.dialog.search.set_loading()
        t0 = time.perf_counter()
        coro = self.trade.search(self.item, self.q, self.market.currency_ex, fresh=fresh,
                                 progress=lambda total, count: self._search_progress.emit(token, total, count))
        fut = self._future = self.runner.submit(coro)

        def done(f, t=token):
            if f.cancelled():
                return
            exc = f.exception()
            log.info("timing: trade %.0f ms", (time.perf_counter() - t0) * 1000)
            self._search_done.emit(t, exc if exc else f.result())
        fut.add_done_callback(done)

    @Slot()
    def impact(self) -> None:
        """"Which stats drive the price": one search without each stat (only on click, it spends the limit)."""
        if self.result is None or self.item is None or self.trade is None or self.runner is None:
            return
        vals = sorted(l.amount_ex for l in self.result.listings if l.amount_ex is not None)[:10]
        if not vals:
            return
        self._token += 1
        token = self._token
        coro = self.trade.mod_impact(self.item, self.q, self.market.currency_ex, statistics.median(vals),
                                     progress=lambda d, t: self._impact_progress.emit(token, d, t))
        fut = self._future = self.runner.submit(coro)
        fut.add_done_callback(lambda f, t=token: None if f.cancelled() else
                              self._impact_done.emit(t, f.exception() or f.result()))

    @Slot(int, int, int)
    def _on_impact_progress(self, token: int, done: int, total: int) -> None:
        if token == self._token and self.dialog.search is not None:
            self.dialog.search.set_impact_progress(done, total)

    @Slot(int, object)
    def _on_impact(self, token: int, res) -> None:
        if token != self._token or self.dialog.search is None:
            return
        if isinstance(res, RateLimited):
            self.dialog.search.set_impact_error(tr("Trade limit reached. Try again in {n} s", n=f"{res.seconds:.0f}"))
        elif isinstance(res, Exception):
            log.warning("mod impact failed: %s", res)
            self.dialog.search.set_impact_error(tr("Could not communicate with the trade website."))
        else:
            self.dialog.search.set_impact(res)

    @Slot()
    def cancel(self) -> None:
        if self._stop() and self.dialog.search is not None and self.dialog.isVisible():
            self.dialog.search.set_canceled()
            self.dialog.refit()

    def _stop(self) -> bool:
        """Abort the current request without changing anything in the window. -> whether there was anything to abort."""
        running = self._future is not None and not self._future.done()
        if running:
            self._future.cancel()
        self._future = None
        return running

    @Slot(int, int, int)
    def _on_progress(self, token: int, total: int, count: int) -> None:
        if token == self._token and self.dialog.search is not None and total:
            self.dialog.search.set_fetching(total, count)

    @Slot(int, object)
    def _on_done(self, token: int, res) -> None:
        if token != self._token or self.dialog.search is None:
            return
        s = self.dialog.search
        if isinstance(res, RateLimited):
            s.set_wait("Trade limit reached. Searching again in {n} s", res.seconds or 10)
        elif isinstance(res, TradeDown) and self._retries < self.RETRIES:
            self._retries += 1
            s.set_wait("The trade site is not responding. Searching again in {n} s", self.RETRY_S)
        elif isinstance(res, TradeDown):
            s.set_error(tr("The trade site is not responding. This is on their side, try again later."))
        elif isinstance(res, Exception):
            log.warning("trade search failed: %s", res)
            s.set_error(tr("Could not communicate with the trade website."))
        elif res.total == 0 or not res.listings:
            self._retries = 0
            self.result = res
            s.set_empty(res)
        else:
            self._retries = 0
            self.result = res
            self.search_currency = self._listed_currency(res)
            analyze(res, self.market.currency_ex, self.search_currency)
            if self._best_currency(res.median_div * self.market.div_in_ex) == "divine" != self.search_currency:
                # above one divine, show divines whatever currency the listings use
                self.search_currency = "divine"
                analyze(res, self.market.currency_ex, self.search_currency)
            n = len(self.q.mods) + len(self.q.pseudo) + len(self.q.props)
            s.impact_stats = min(n, TradeClient.IMPACT_MAX) if n >= 2 else 0
            s.set_result(res)
            self.dialog.show_matched(res.matched)
        self.dialog.refit()

    # --- currencies / links -------------------------------------------------------------
    def _cycle(self, cur: str, step: int) -> str:
        return CURRENCIES[(CURRENCIES.index(cur) + step) % len(CURRENCIES)] if cur in CURRENCIES else CURRENCIES[0]

    @Slot(int)
    def _cycle_rate_currency(self, step: int) -> None:
        if self.dialog.rate is not None:
            self.rate_currency = self._cycle(self.rate_currency, step)
            self.dialog.rate.currency = self.rate_currency
            self.dialog.rate.rebuild()
            self.dialog.refit()

    @Slot(int)
    def _cycle_search_currency(self, step: int) -> None:
        if self.result is not None and self.dialog.search is not None:
            self.search_currency = self._cycle(self.search_currency, step)
            analyze(self.result, self.market.currency_ex, self.search_currency)
            self.dialog.search.set_result(self.result)
            self.dialog.refit()

    def _open_trade(self) -> None:
        if self.result is not None and self.result.url:
            QDesktopServices.openUrl(QUrl(self.result.url))

    def _open_rate(self) -> None:
        snap = self.market.snapshot
        if snap and self.price and self.price.entry:
            cat = "".join("-" + c.lower() if c.isupper() and i else c.lower()
                          for i, c in enumerate(self.price.entry.category))
            QDesktopServices.openUrl(QUrl(f"https://poe.ninja/poe2/economy/{snap.league_slug}/{cat}"))

    def _reset(self) -> None:
        if self.item is not None:
            league, status = self.q.league, self.q.status
            self.q.__dict__.update(QueryState.default_for(self.item).__dict__)
            self.q.league, self.q.status = league, status
            self.fetch_count[0] = self.settings.trade_fetch_count
            self.evaluate(self.item.raw)

    @Slot(float, str)
    def _price_tag(self, amount: float, currency: str = "") -> None:
        """As in PoE Overlay: a click on a column/row -> a price note on the clipboard, ready to paste into "Set
        price" of an item in the stash."""
        note = f"~price {amount:g} {currency or self.search_currency}"
        QGuiApplication.clipboard().setText(note)
        if self.dialog.search is not None:
            self.dialog.search.flash(tr("Copied: {note}", note=note))
        log.info("price note copied: %s", note)

    _CURRENCY_ALIASES = {"exa": "exalted", "ex": "exalted", "exalt": "exalted", "exalted orb": "exalted",
                         "div": "divine", "divine orb": "divine", "c": "chaos", "chaos orb": "chaos"}

    def currency_id(self, text: str) -> str | None:
        """"divine", "Divine Orb", "exa" -> currency icon id (for Trade Companion)."""
        text = ru_client.currency(text.strip())
        t = text.lower()
        if not t:
            return None
        if t in ("exalted", "divine", "chaos") or self.market.currency_entry(t):
            return t
        if t in self._CURRENCY_ALIASES:
            return self._CURRENCY_ALIASES[t]
        r = self.market.get_price(text)
        return r.entry.item_id if r.found and r.entry and r.entry.item_id else None

    def _load_leagues(self) -> None:
        if self.runner is None:
            return

        async def fetch():
            import httpx
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get("https://poe.ninja/poe2/api/data/index-state")
                return [l["name"] for l in r.json().get("economyLeagues", [])]

        fut = self.runner.submit(fetch())
        fut.add_done_callback(lambda f: setattr(self, "leagues", f.result()) if not f.exception() else None)
