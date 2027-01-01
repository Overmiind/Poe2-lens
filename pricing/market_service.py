"""MarketService: league prices, the Div/Ex/Chaos rate, normalization and fuzzy search.

Thread safety: the price index is immutable and is replaced atomically by a single reference, so ``get_price`` can be
called from any OCR worker without read locks. The network lives in a separate daemon thread with its own asyncio loop
(httpx.AsyncClient).
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from rapidfuzz import fuzz, process

from pricing.cache import PriceCache
from pricing.providers import MarketProvider, MarketSnapshot, PriceEntry
from pricing.text_normalize import normalize_name, parse_item_line

log = logging.getLogger(__name__)

# Common word-level OCR errors (after normalize_name)
WORD_FIXES = {
    "0rb": "orb", "orh": "orb", "onb": "orb", "orbs": "orb", "0f": "of", "ot": "of",
    "exaited": "exalted", "exalied": "exalted", "exa1ted": "exalted", "divlne": "divine", "dlvine": "divine",
    "chaas": "chaos", "cha0s": "chaos", "annuiment": "annulment", "jewellers": "jeweller's",
    "gemcutters": "gemcutter's", "artificers": "artificer's", "glassblowers": "glassblower's",
}


UNITS = {"exalted": "Ex", "chaos": "Chaos", "divine": "Div"}


@dataclass(frozen=True, slots=True)
class PriceResult:
    query: str
    found: bool
    name: str = ""
    count: int = 1
    level: int | None = None
    unit_ex: float = 0.0
    total_ex: float = 0.0
    total_div: float = 0.0
    confidence: float = 0.0          # 0..100 (100 = exact match)
    category: str = ""
    entry: PriceEntry | None = field(default=None, compare=False, repr=False)


def fmt_num(v: float) -> str:
    if v >= 1000:
        return f"{v / 1000:.1f}k"
    if v >= 100:
        return f"{v:.0f}"
    if v >= 10:
        return f"{v:.1f}"
    return f"{v:.2f}"


DIV_HINT_FROM = 0.5             # from what share of a divine to add "(0.6 Div)" to the price


def div_hint(div: float) -> str:
    """"(0.6 Div)" for a price in chaos or exalted; empty: it is below half a divine."""
    return f"({fmt_num(div) if div >= 10 else f'{div:.1f}'} Div)" if div >= DIV_HINT_FROM else ""


def best_known(items: list, price: Callable, count_known: Callable):
    """The most expensive of ``items`` for the gold frame, only if it is certainly more expensive. The total of a row
    with an unread count is unknown, but it is not below the price of one piece: if that price is above the best
    total, there is no frame."""
    known = [i for i in items if count_known(i)]
    best = max(known, key=lambda i: price(i).total_ex, default=None)
    if best is None or any(price(i).unit_ex > price(best).total_ex for i in items if not count_known(i)):
        return None
    return best


def _squash(key: str) -> str:
    return "".join(ch for ch in key if ch.isalnum())


class _Index:
    def __init__(self, snap: MarketSnapshot):
        self.snapshot = snap
        self.by_key: dict[str, list[PriceEntry]] = {}
        # uniques are kept separately, by "name + base": otherwise the fuzzy currency search would catch on them
        self.uniques: dict[str, PriceEntry] = {}
        for e in snap.entries:
            if e.base:
                self.uniques[normalize_name(f"{e.name} {e.base}")] = e
            else:
                self.by_key.setdefault(normalize_name(e.name), []).append(e)
        for lst in self.by_key.values():
            lst.sort(key=lambda e: (e.level or 0))
        self.keys = list(self.by_key)
        # "PerfectOrbof Transmutation": OCR loses the spaces but reads the letters correctly
        self.squashed = {_squash(k): k for k in self.keys}
        # trade API currency id -> price in Ex (for converting listings)
        self.by_id: dict[str, PriceEntry] = {e.item_id: e for e in snap.entries if e.item_id}


class MarketService:
    def __init__(self, provider: MarketProvider, cache: PriceCache | None, league: str = "auto",
                 refresh_minutes: int = 20, fuzzy_cutoff: int = 84, div_threshold_ex: float = 0.0):
        self.provider = provider
        self.cache = cache
        self.league = league
        self.refresh_s = refresh_minutes * 60
        self.fuzzy_cutoff = fuzzy_cutoff
        self._div_threshold_cfg = div_threshold_ex
        self._index: _Index | None = None
        # all item names from the trade reference data, including those without a price on poe.ninja: without them an
        # unpriced "Fox Idol" would fuzzily match "Ox Idol"
        self._known: frozenset[str] = frozenset()
        self._pool: tuple[_Index, frozenset[str], list[str]] | None = None
        self._lookup_cache: OrderedDict[tuple[str, bool], tuple[str, float] | None] = OrderedDict()
        self._lookup_lock = threading.Lock()
        self._listeners: list[Callable[[MarketSnapshot], None]] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if cache is not None:
            snap = cache.load(league)
            if snap:
                self._set_snapshot(snap)
                log.info("Prices loaded from cache: %s (%d items, %.0f min old)", snap.league,
                         len(snap.entries), (time.time() - snap.fetched_at) / 60)

    # --- data ---------------------------------------------------------------
    @property
    def ready(self) -> bool:
        return self._index is not None

    @property
    def div_in_ex(self) -> float:
        return self._index.snapshot.div_in_ex if self._index else 0.0

    @property
    def chaos_in_ex(self) -> float:
        return self._index.snapshot.chaos_in_ex if self._index else 0.0

    @property
    def div_threshold_ex(self) -> float:
        return self._div_threshold_cfg or (self.div_in_ex or 1e12)

    def on_update(self, cb: Callable[[MarketSnapshot], None]) -> None:
        self._listeners.append(cb)

    def _set_snapshot(self, snap: MarketSnapshot) -> None:
        self._index = _Index(snap)
        with self._lookup_lock:
            self._lookup_cache.clear()
        for cb in self._listeners:
            try:
                cb(snap)
            except Exception:
                log.exception("price listener failed")

    async def refresh_async(self) -> MarketSnapshot:
        snap = await self.provider.fetch(self.league)
        self._keep_failed(snap)
        self._set_snapshot(snap)
        if self.cache is not None:
            self.cache.save(snap)
        log.info("Prices refreshed: %s, %d items, 1 Div = %.1f Ex", snap.league, len(snap.entries), snap.div_in_ex)
        return snap

    def _keep_failed(self, snap: MarketSnapshot) -> None:
        """A category failed to load: keep its previous prices instead of losing them."""
        old = self._index.snapshot if self._index else None
        if not snap.failed or old is None or old.league != snap.league:
            return
        have = {(e.name, e.level, e.base) for e in snap.entries}
        kept = [e for e in old.entries if e.category in snap.failed and (e.name, e.level, e.base) not in have]
        snap.entries.extend(kept)
        for cat in {e.category for e in kept}:
            snap.stale[cat] = old.stale.get(cat, old.fetched_at)
        log.warning("kept %d old prices for: %s", len(kept), ", ".join(snap.failed))

    def set_known_names(self, names) -> None:
        self._known = frozenset(normalize_name(n) for n in names)
        with self._lookup_lock:
            self._lookup_cache.clear()
        log.info("known item names: %d", len(self._known))

    def refresh(self) -> MarketSnapshot:
        return asyncio.run(self.refresh_async())

    def start_background_refresh(self) -> None:
        if self._thread:
            return

        def _run():
            loop = asyncio.new_event_loop()
            backoff = 30.0
            while not self._stop.is_set():
                stale = (not self._index) or (time.time() - self._index.snapshot.fetched_at > self.refresh_s)
                if stale:
                    try:
                        loop.run_until_complete(self.refresh_async())
                        backoff = 30.0
                    except Exception as exc:
                        log.warning("Price refresh failed: %s (retry in %.0fs)", exc, backoff)
                        self._stop.wait(backoff)
                        backoff = min(backoff * 2, 900)
                        continue
                self._stop.wait(30)
            loop.close()

        self._thread = threading.Thread(target=_run, name="market-refresh", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # --- search -------------------------------------------------------------
    @staticmethod
    def _fix_words(key: str) -> str:
        return " ".join(WORD_FIXES.get(w, w) for w in key.split())

    FUZZY_MARGIN = 4.0      # how far the best candidate must be ahead of the second one

    def _resolve_key(self, key: str, fuzzy: bool = True) -> tuple[str, float] | None:
        idx = self._index
        if idx is None or not key:
            return None
        ck = (key, fuzzy)
        with self._lookup_lock:
            if ck in self._lookup_cache:
                self._lookup_cache.move_to_end(ck)
                return self._lookup_cache[ck]
        result: tuple[str, float] | None = None
        if key in idx.by_key:
            result = (key, 100.0)
        elif fuzzy:
            fixed = self._fix_words(key)
            if fixed in idx.by_key:
                result = (fixed, 99.0)
            elif (same := idx.squashed.get(_squash(fixed))) is not None:
                result = (same, 98.0)
            elif len(fixed) >= 4 and fixed not in self._known:
                result = self._fuzzy(fixed, idx)
        with self._lookup_lock:
            self._lookup_cache[ck] = result
            if len(self._lookup_cache) > 4096:
                self._lookup_cache.popitem(last=False)
        return result

    def _fuzzy(self, text: str, idx: _Index) -> tuple[str, float] | None:
        """Fuzzy search for OCR. The candidates are priced items and everything trade knows: if the closest item has
        no price, or the second candidate is almost as close, this is not a find but a guess, and "?" is better than
        someone else's price."""
        pool = self._pool
        if pool is None or pool[0] is not idx or pool[1] is not self._known:
            pool = self._pool = (idx, self._known, sorted(self._known.union(idx.keys)))
        top = process.extract(text, pool[2], scorer=fuzz.WRatio, score_cutoff=self.fuzzy_cutoff, limit=2)
        if not top:
            return None
        cand, score, _ = top[0]
        if cand not in idx.by_key:
            return None
        if len(top) > 1 and score - top[1][1] < self.FUZZY_MARGIN:
            return None
        # WRatio forgives substrings, so the length is also compared to keep "orb" from matching "orb of annulment"
        if fuzz.ratio(text, cand) < self.fuzzy_cutoff - 12:
            return None
        return cand, float(score)

    def get_price(self, item_name: str, count: int = 1, level: int | None = None,
                  fuzzy: bool = True) -> PriceResult:
        """Normalizes the name (including a raw OCR line like "lx Divine Orb"), looks the price up and returns the
        total in Ex and Div. Explicit count/level take precedence over the parsed ones. fuzzy=False is for exact text
        from the clipboard: only a full name match."""
        parsed = parse_item_line(item_name)
        if parsed is None:
            return PriceResult(item_name, False)
        if count == 1 and parsed.count > 1:
            count = parsed.count
        if level is None:
            level = parsed.level
        resolved = self._resolve_key(normalize_name(parsed.name), fuzzy)
        idx = self._index
        if resolved is None or idx is None:
            return PriceResult(item_name, False, parsed.name, count, level)
        key, score = resolved
        entries = idx.by_key[key]
        entry = self._pick_level(entries, level)
        div = idx.snapshot.div_in_ex or 1.0
        total = entry.value_ex * count
        conf = score if (level is None or entry.level == level or entry.level is None) else score * 0.85
        return PriceResult(item_name, True, entry.name, count, entry.level if entry.level is not None else level,
                           entry.value_ex, total, total / div, conf, entry.category, entry)

    def get_unique(self, name: str, base: str, fuzzy: bool = False) -> PriceResult:
        """Price of a unique item on a specific base. fuzzy is for text from OCR."""
        idx, key = self._index, normalize_name(f"{name} {base}")
        score = 100.0
        entry = idx.uniques.get(key) if idx else None
        if entry is None and idx and fuzzy:
            m = process.extractOne(key, list(idx.uniques), scorer=fuzz.ratio, score_cutoff=93)
            if m:
                entry, score = idx.uniques[m[0]], float(m[1])
        if entry is None:
            return PriceResult(name, False, name)
        return PriceResult(name, True, entry.name, 1, None, entry.value_ex, entry.value_ex,
                           entry.value_ex / (idx.snapshot.div_in_ex or 1.0), score, entry.category, entry)

    @staticmethod
    def _pick_level(entries: list[PriceEntry], level: int | None) -> PriceEntry:
        if len(entries) == 1 or level is None:
            return entries[0]          # without a level: the cheapest (lowest) variant
        exact = [e for e in entries if e.level == level]
        if exact:
            return exact[0]
        lower = [e for e in entries if e.level is not None and e.level <= level]
        return lower[-1] if lower else entries[0]

    @property
    def snapshot(self) -> MarketSnapshot | None:
        return self._index.snapshot if self._index else None

    def currency_ex(self, currency_id: str) -> float | None:
        """The value of 1 unit of a trade API currency ("exalted", "divine", "chaos", "alch"…) in Ex."""
        idx = self._index
        if idx is None:
            return None
        e = idx.by_id.get(currency_id)
        if e is not None:
            return e.value_ex
        r = self.get_price(currency_id.replace("-", " "))
        return r.unit_ex if r.found and r.category == "Currency" else None

    def currency_entry(self, currency_id: str) -> PriceEntry | None:
        idx = self._index
        return idx.by_id.get(currency_id) if idx else None

    STALE_S = 3600.0        # an older price: the badge is dimmed, the window shows its age

    def price_time(self, res: PriceResult) -> float | None:
        """When the price ``res`` was obtained (unix time): for a category that failed to load last time, the time of
        its last successful update."""
        snap = self.snapshot
        if snap is None or not res.found:
            return None
        return snap.stale.get(res.category, snap.fetched_at)

    def is_stale(self, res: PriceResult) -> bool:
        t = self.price_time(res)
        return t is not None and time.time() - t > self.STALE_S

    def label(self, res: PriceResult, count_known: bool = True, hint: bool = True) -> str:
        """count_known=False: the count was not read, so it is the price of one piece with the "×?" mark."""
        if not count_known and res.found:
            return f"{self.format_ex(res.unit_ex, hint)} ×?"
        return self.format_ex(res.total_ex, hint) if res.found else "?"

    def currency_for(self, value_ex: float) -> str:
        """Which currency to show the price in: mainly chaos; from one divine up, Div; below one chaos, Ex."""
        chaos = self._index.by_id.get("chaos") if self._index else None
        if self.div_in_ex and value_ex >= self.div_threshold_ex:
            return "divine"
        return "chaos" if chaos is not None and 0 < chaos.value_ex <= value_ex else "exalted"

    def div_hint(self, value_ex: float) -> str:
        return div_hint(value_ex / self.div_in_ex) if self.div_in_ex else ""

    def format_ex(self, value_ex: float, hint: bool = True) -> str:
        """"2.97 Ex" / "5.00 Chaos" / "8.00 Chaos (0.6 Div)" / "1.25 Div". hint=False: without divines in brackets,
        for tight places."""
        cur = self.currency_for(value_ex)
        rate = {"divine": self.div_in_ex, "chaos": self.chaos_in_ex}.get(cur, 1.0)
        text = f"{fmt_num(value_ex / rate)} {UNITS[cur]}"
        extra = self.div_hint(value_ex) if hint and cur != "divine" else ""
        return f"{text} {extra}" if extra else text
