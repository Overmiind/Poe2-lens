"""Price providers. All prices are converted to Exalted Orbs.

To add a new source (poe2scout, your own backend, ...), subclass ``MarketProvider`` and return a ``MarketSnapshot``.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import httpx

log = logging.getLogger(__name__)

_LEVEL_IN_NAME = re.compile(r"\s*\(\s*level\s*(\d+)\s*\)\s*$", re.IGNORECASE)


@dataclass(slots=True)
class PriceEntry:
    name: str
    value_ex: float
    category: str = ""
    level: int | None = None
    volume: float = 0.0
    icon_url: str = ""
    item_id: str = ""              # poe.ninja id == currency id in the trade API ("exalted", "divine", "alch"...)
    details_id: str = ""
    change: float = 0.0            # change over 7 days, %
    history: list[float] = field(default_factory=list)   # 7 points, % relative to 7 days ago
    base: str = ""                 # base of a unique item: the price can differ hundreds of times between bases


@dataclass(slots=True)
class MarketSnapshot:
    league: str
    entries: list[PriceEntry]
    div_in_ex: float              # how many Ex 1 Divine costs
    chaos_in_ex: float            # how many Ex 1 Chaos costs
    fetched_at: float = field(default_factory=time.time)
    source: str = ""
    failed: tuple[str, ...] = ()  # categories that failed to load this time
    # category -> when its prices were really obtained (if they come from the previous snapshot)
    stale: dict[str, float] = field(default_factory=dict)

    @property
    def league_slug(self) -> str:
        return re.sub(r"[^a-z0-9]", "", self.league.lower())


def split_level(name: str) -> tuple[str, int | None]:
    m = _LEVEL_IN_NAME.search(name)
    if m:
        return name[:m.start()].strip(), int(m.group(1))
    return name, None


class MarketProvider(ABC):
    name = "base"

    @abstractmethod
    async def fetch(self, league: str) -> MarketSnapshot: ...

    async def resolve_league(self, league: str) -> str:
        return league


class PoeNinjaProvider(MarketProvider):
    """poe.ninja PoE2 exchange API.

    Format: ``core.primary`` is the currency of ``lines[].primaryValue`` (``divine`` or ``exalted``, depending on the
    league); ``core.rates[x]`` is how many x one primary buys. Names are in ``items[]`` by ``id``.
    """

    name = "poe.ninja"
    BASE = "https://poe.ninja/poe2/api"
    CATEGORIES = ("Currency", "Fragments", "Runes", "Expedition", "Ritual", "UncutGems", "Essences",
                  "SoulCores", "Breach", "Delirium", "Abyss", "Idols", "LineageSupportGems", "Verisium", "Forgemarks")
    UNIQUE_CATEGORIES = ("UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks", "UniqueJewels",
                         "UniqueCharms", "UniqueSanctumRelics", "UniqueTablets")

    def __init__(self, timeout: float = 20.0, concurrency: int = 4):
        self.timeout = timeout
        self.concurrency = concurrency
        self.headers = {"User-Agent": "poe2-overlay/0.1 (+price cache, polls every 20 min)"}

    async def resolve_league(self, league: str) -> str:
        if league and league.lower() != "auto":
            return league
        async with httpx.AsyncClient(timeout=self.timeout, headers=self.headers) as client:
            r = await client.get(f"{self.BASE}/data/index-state")
            r.raise_for_status()
            leagues = r.json().get("economyLeagues", [])
        for lg in leagues:
            if lg.get("indexed") and not lg.get("hardcore"):
                return lg["name"]
        return "Standard"

    async def _category(self, client: httpx.AsyncClient, league: str, cat: str, sem: asyncio.Semaphore) -> dict:
        path = "stash/current/item" if cat in self.UNIQUE_CATEGORIES else "exchange/current"
        async with sem:
            r = await client.get(f"{self.BASE}/economy/{path}/overview",
                                 params={"league": league, "type": cat})
            r.raise_for_status()
            return r.json()

    async def fetch(self, league: str) -> MarketSnapshot:
        league = await self.resolve_league(league)
        sem = asyncio.Semaphore(self.concurrency)
        cats = self.CATEGORIES + self.UNIQUE_CATEGORIES
        failed: list[str] = []
        async with httpx.AsyncClient(timeout=self.timeout, headers=self.headers) as client:
            results = await asyncio.gather(*(self._category(client, league, c, sem) for c in cats),
                                           return_exceptions=True)
        entries: list[PriceEntry] = []
        div_in_ex = chaos_in_ex = 0.0
        for cat, data in zip(cats, results):
            if isinstance(data, Exception):
                log.warning("poe.ninja %s failed: %s", cat, data)
                failed.append(cat)
                continue
            core = data.get("core", {})
            primary = core.get("primary", "exalted")
            rates = core.get("rates", {})
            # 1 primary = k Ex
            if primary == "exalted":
                k = 1.0
            elif "exalted" in rates and rates["exalted"]:
                k = float(rates["exalted"])
            else:
                failed.append(cat)
                continue
            if not div_in_ex:
                if primary == "divine":
                    div_in_ex = k
                elif rates.get("divine"):
                    div_in_ex = k / float(rates["divine"])
                if rates.get("chaos"):
                    chaos_in_ex = k / float(rates["chaos"])
            if cat in self.UNIQUE_CATEGORIES:
                entries += [e for line in data.get("lines", []) if (e := self._unique(line, cat, k))]
                continue
            meta = {it["id"]: it for it in data.get("items", [])}
            for line in data.get("lines", []):
                it = meta.get(line.get("id"))
                pv = line.get("primaryValue")
                if not it or pv is None:
                    continue
                base, level = split_level(it["name"])
                spark = line.get("sparkline") or {}
                hist = [float(v) for v in (spark.get("data") or []) if v is not None]
                entries.append(PriceEntry(base, float(pv) * k, cat, level,
                                          float(line.get("volumePrimaryValue") or 0.0), it.get("image", ""),
                                          it.get("id", ""), it.get("detailsId", ""),
                                          float(spark.get("totalChange") or 0.0), hist))
        if not entries:
            raise RuntimeError("poe.ninja returned no prices")
        # the basic currencies are guaranteed to be in the dictionary
        have = {e.item_id for e in entries}
        if "exalted" not in have:
            entries.append(PriceEntry("Exalted Orb", 1.0, "Currency", item_id="exalted"))
        if div_in_ex and "divine" not in have:
            entries.append(PriceEntry("Divine Orb", div_in_ex, "Currency", item_id="divine"))
        if chaos_in_ex and "chaos" not in have:
            entries.append(PriceEntry("Chaos Orb", chaos_in_ex, "Currency", item_id="chaos"))
        return MarketSnapshot(league, entries, div_in_ex or 1.0, chaos_in_ex or 1.0, source=self.name,
                              failed=tuple(failed))

    @staticmethod
    def _unique(line: dict, cat: str, k: float) -> PriceEntry | None:
        pv, name = line.get("primaryValue"), line.get("name")
        if pv is None or not name or line.get("corrupted"):
            return None
        spark = line.get("sparkLine") or line.get("sparkline") or {}
        return PriceEntry(name, float(pv) * k, cat, volume=float(line.get("listingCount") or 0),
                          icon_url=line.get("icon") or "", details_id=line.get("detailsId") or "",
                          change=float(spark.get("totalChange") or 0.0),
                          history=[float(v) for v in (spark.get("data") or []) if v is not None],
                          base=line.get("baseType") or "")


class MockProvider(MarketProvider):
    """Static prices for tests and offline mode."""

    name = "mock"
    DATA = {
        "Exalted Orb": 1.0, "Divine Orb": 300.0, "Chaos Orb": 13.0, "Orb of Annulment": 6.5,
        "Orb of Alchemy": 0.6, "Regal Orb": 0.4, "Vaal Orb": 1.2, "Gemcutter's Prism": 2.1,
        "Greater Jeweller's Orb": 9.0, "Perfect Jeweller's Orb": 45.0, "Mirror of Kalandra": 90000.0,
        "Orb of Chance": 0.8, "Artificer's Orb": 0.15, "Glassblower's Bauble": 0.2,
        "Exotic Coinage": 3.0, "Broken Circle Artifact": 0.3, "Sun Artifact": 0.5,
        "Order Artifact": 0.25, "Black Scythe Artifact": 0.6, "Perfect Flux": 14.0,
        "Omen of Light": 120.0, "Omen of Whittling": 35.0, "Omen of Dextral Annulment": 28.2,
        "Omen of Sinistral Exaltation": 9.5, "Soul Core of Tacati": 2.0, "Greater Rune of Leadership": 22.0,
    }
    GEMS = {("Uncut Skill Gem", lvl): 0.5 * 1.35 ** (lvl - 10) for lvl in range(10, 21)}

    async def fetch(self, league: str) -> MarketSnapshot:
        ids = {"Exalted Orb": "exalted", "Divine Orb": "divine", "Chaos Orb": "chaos", "Orb of Alchemy": "alch",
               "Regal Orb": "regal", "Vaal Orb": "vaal", "Orb of Annulment": "annul"}
        hist = [0.0, 2.1, 1.4, 3.9, 5.2, 4.4, 6.3]
        entries = [PriceEntry(n, v, "Currency", item_id=ids.get(n, ""), change=hist[-1], history=hist)
                   for n, v in self.DATA.items()]
        entries += [PriceEntry(n, v, "UncutGems", lvl) for (n, lvl), v in self.GEMS.items()]
        return MarketSnapshot(league or "Mock", entries, self.DATA["Divine Orb"], self.DATA["Chaos Orb"],
                              source=self.name)


def create_provider(name: str) -> MarketProvider:
    return {"poe.ninja": PoeNinjaProvider, "mock": MockProvider}[name]()
