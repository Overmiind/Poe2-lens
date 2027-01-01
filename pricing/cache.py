"""SQLite cache of the price snapshot: an instant start without a network, and offline use."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from pricing.providers import MarketSnapshot, PriceEntry

_SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    league TEXT NOT NULL, name TEXT NOT NULL, level INTEGER, category TEXT,
    value_ex REAL NOT NULL, volume REAL, icon_url TEXT, extra TEXT
);
CREATE INDEX IF NOT EXISTS ix_prices_league ON prices(league);
CREATE TABLE IF NOT EXISTS meta (league TEXT PRIMARY KEY, data TEXT NOT NULL);
"""


class PriceCache:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        with self._connect() as db:
            db.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    def save(self, snap: MarketSnapshot) -> None:
        rows = [(snap.league, e.name, e.level, e.category, e.value_ex, e.volume, e.icon_url,
                 json.dumps([e.item_id, e.details_id, e.change, e.history, e.base])) for e in snap.entries]
        meta = json.dumps({"div_in_ex": snap.div_in_ex, "chaos_in_ex": snap.chaos_in_ex,
                           "fetched_at": snap.fetched_at, "source": snap.source, "stale": snap.stale})
        with self._lock, self._connect() as db:
            db.execute("DELETE FROM prices WHERE league = ?", (snap.league,))
            db.executemany("INSERT INTO prices VALUES (?,?,?,?,?,?,?,?)", rows)
            db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (snap.league, meta))
            db.execute("INSERT OR REPLACE INTO meta VALUES ('__last__', ?)", (json.dumps({"league": snap.league}),))

    def load(self, league: str) -> MarketSnapshot | None:
        with self._lock, self._connect() as db:
            if league.lower() == "auto":
                row = db.execute("SELECT data FROM meta WHERE league='__last__'").fetchone()
                if not row:
                    return None
                league = json.loads(row[0])["league"]
            m = db.execute("SELECT data FROM meta WHERE league = ?", (league,)).fetchone()
            if not m:
                return None
            meta = json.loads(m[0])
            rows = db.execute("SELECT name, value_ex, category, level, volume, icon_url, extra FROM prices "
                              "WHERE league = ?", (league,)).fetchall()
        entries = []
        for n, v, c, lvl, vol, icon, extra in rows:
            iid, did, change, hist, *rest = json.loads(extra) if extra else ("", "", 0.0, [])
            entries.append(PriceEntry(n, v, c or "", lvl, vol or 0.0, icon or "", iid, did, change, hist,
                                      rest[0] if rest else ""))
        return MarketSnapshot(league, entries, meta["div_in_ex"], meta["chaos_in_ex"],
                              meta.get("fetched_at", time.time()), meta.get("source", "cache"),
                              stale=meta.get("stale", {}))
