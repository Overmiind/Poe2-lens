"""Preview of the evaluation window without the game and the network (rendered to PNG).

    python -m tools.render_evaluate out_dir/

Scenarios: a currency stack (rate + 7-day chart), a unique item with trade results (histogram), a rare ring (table of
listings).
"""
from __future__ import annotations

import asyncio
import os
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pricing.item_text import parse_item  # noqa: E402
from pricing.market_service import MarketService  # noqa: E402
from pricing.providers import MockProvider  # noqa: E402
from pricing.trade_api import Listing, QueryState, SearchResult, analyze  # noqa: E402
from ui.evaluate.dialog import EvaluateDialog  # noqa: E402
from ui.evaluate.style import load_fonts  # noqa: E402

CURRENCY = """Item Class: Stackable Currency
Rarity: Currency
Divine Orb
--------
Stack Size: 3/20
--------
Randomises the numeric values of the random modifiers on an item
--------
Right click this item then left click a magic, rare or unique item to apply it."""

UNIQUE = """Item Class: Rings
Rarity: Unique
Ming's Heart
Amethyst Ring
--------
Requires: Level 44
--------
Item Level: 81
--------
+11% to Chaos Resistance (implicit)
--------
6% reduced maximum Life
+29% to Chaos Resistance
Gain 10% of Damage as Extra Chaos Damage
--------
The heart of a god, in the hand of a mortal"""

RARE = """Item Class: Rings
Rarity: Rare
Grim Coil
Sapphire Ring
--------
Requires: Level 40
--------
Item Level: 79
--------
+19% to Cold Resistance (implicit)
--------
+82 to maximum Life
+31% to Fire Resistance
+24% to Lightning Resistance
Adds 3 to 7 Physical Damage to Attacks
+13 to Dexterity
--------
Corrupted"""


def fake_result(rng: random.Random, center_ex: float, n: int, total: int) -> SearchResult:
    now = datetime.now(timezone.utc)
    sellers = [f"Exile_{i}" for i in range(12)] + ["PriceFixer"] * 4
    listings = []
    for _ in range(n):
        cur = "divine" if center_ex > 150 else "exalted"
        ex = max(1.0, rng.gauss(center_ex, center_ex * 0.18))
        amount = round(ex / 300, 1) if cur == "divine" else round(ex)
        listings.append(Listing(amount, cur, amount * (300 if cur == "divine" else 1), rng.choice(sellers),
                                now - timedelta(minutes=rng.randint(1, 60 * 72)), rng.random() < 0.6))
    return SearchResult("abc123", total, listings, url="https://example.invalid")


def compose(dialog: EvaluateDialog, path: Path, bg=(24, 22, 20)) -> None:
    dialog.refit()
    pm = dialog.grab()
    img = QImage(pm.width() + 40, pm.height() + 40, QImage.Format_ARGB32)
    img.fill(QColor(*bg))
    p = QPainter(img)
    # a "game" background, so that the window's transparency is visible
    for i in range(0, img.width(), 24):
        p.fillRect(i, 0, 12, img.height(), QColor(48, 40, 30))
    p.drawPixmap(20, 20, pm)
    p.end()
    img.save(str(path))
    print("saved", path, f"{pm.width()}x{pm.height()}")


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "evaluate_preview")
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    load_fonts()
    market = MarketService(MockProvider(), None, "Mock")
    asyncio.run(market.refresh_async())
    rng = random.Random(7)
    leagues = ["Mock", "Standard"]

    # 1) currency: rate + trend + chart
    item = parse_item(CURRENCY)
    price = market.get_price(item.name, item.count)
    d = EvaluateDialog(0.8)
    d.build(item, QueryState(league="Mock"), price, market, "exalted", False, leagues, [20])
    d.move(QPoint(0, 0))
    compose(d, out / "evaluate_currency.png")

    # 2) unique: trade, histogram
    item = parse_item(UNIQUE)
    q = QueryState.default_for(item)
    q.league = "Mock"
    d = EvaluateDialog(0.8)
    d.build(item, q, None, market, "exalted", True, leagues, [20])
    res = analyze(fake_result(rng, 60, 20, 137), market.currency_ex, "exalted")
    d.search.set_result(res)
    compose(d, out / "evaluate_unique_graph.png")

    # 3) rare: 2 modifiers selected, table
    item = parse_item(RARE)
    q = QueryState.default_for(item)
    q.league, q.mods = "Mock", {1, 2}
    d = EvaluateDialog(0.8)
    d.build(item, q, None, market, "exalted", True, leagues, [20])
    d.search.graph = False
    d.search.set_result(analyze(fake_result(rng, 450, 20, 1234), market.currency_ex, "divine"))
    compose(d, out / "evaluate_rare_list.png")

    # 4) loading state
    d = EvaluateDialog(0.8)
    d.build(item, q, None, market, "exalted", True, leagues, [20])
    d.search.set_fetching(1234, 20)
    compose(d, out / "evaluate_loading.png")
    app.processEvents()


if __name__ == "__main__":
    main()
