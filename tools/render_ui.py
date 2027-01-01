"""Preview of the windows without the game: Trade Companion panel, Map info, settings, stash grid.

    python -m tools.render_ui out_dir/
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import config  # noqa: E402
from core.geometry import UIScaler  # noqa: E402
from core.log_watcher import PlayerArea, Whisper  # noqa: E402
from modules.stash_grid import stash_highlight  # noqa: E402
from modules.trade_companion import DEFAULT_INCOMING, DEFAULT_OUTGOING, TradeCompanion  # noqa: E402
from pricing.item_text import parse_item  # noqa: E402
from pricing.market_service import MarketService  # noqa: E402
from pricing.providers import MockProvider  # noqa: E402
from ui.evaluate.style import load_fonts  # noqa: E402
from ui.map_dialog import MapDialog  # noqa: E402
from ui.settings_window import SettingsWindow  # noqa: E402
from ui.trade_panel import TradePanel  # noqa: E402

WAYSTONE = """Item Class: Waystones
Rarity: Rare
Grim Path
Waystone (Tier 15)
--------
Waystone Tier: 15
Monster Pack Size: +25% (augmented)
Item Quantity: +40% (augmented)
Item Rarity: +30% (augmented)
Waystone Drop Chance: +150% (augmented)
--------
Item Level: 79
--------
Monsters deal 30% of Damage as Extra Fire
Players have 40% less Recovery Rate of Life and Energy Shield
Area has patches of Ignited Ground
Monsters have 20% increased Area of Effect
Players are Cursed with Elemental Weakness
--------
Corrupted"""


def save(widget, path: Path, pad: int = 16) -> None:
    widget.adjustSize()
    pm = widget.grab()
    img = QImage(pm.width() + 2 * pad, pm.height() + 2 * pad, QImage.Format_ARGB32)
    img.fill(QColor(24, 22, 20))
    p = QPainter(img)
    for i in range(0, img.width(), 24):
        p.fillRect(i, 0, 12, img.height(), QColor(48, 40, 30))
    p.drawPixmap(pad, pad, pm)
    p.end()
    img.save(str(path))
    print("saved", path, f"{pm.width()}x{pm.height()}")


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "ui_preview")
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    load_fonts()
    market = MarketService(MockProvider(), None, "Mock")
    asyncio.run(market.refresh_async())

    sent: list[str] = []
    tc = TradeCompanion(lambda t, submit: sent.append(t) or True, lambda: "MyChar")
    tc.on_log_event(Whisper(True, "SlowBuyer", 'Hi, I would like to buy your Ming\'s Heart, Amethyst Ring listed for '
                                                '2 divine in Standard (stash tab "Sale"; position: left 7, top 3)'))
    tc.on_log_event(Whisper(True, "Fast_Exile", "Hi, I'd like to buy your 40 Chaos Orb for my 2 Divine Orb in Standard."))
    tc.on_log_event(Whisper(False, "Seller42", 'Hi, I would like to buy your Grim Coil, Sapphire Ring listed for 35 '
                                               'exalted in Standard (stash tab "~price 35 exalted"; position: left 1, '
                                               'top 1)'))
    tc.on_log_event(PlayerArea("SlowBuyer", True))
    tc.items[0].created = time.time() - 95

    ids = {"divine": "divine", "exalted": "exalted", "chaos orb": "chaos", "divine orb": "divine"}
    panel = TradePanel(tc, lambda t: ids.get(t.strip().lower()), DEFAULT_INCOMING, DEFAULT_OUTGOING,
                       tc.chat, (0, 0), 1.0, 5)
    tc.items[2].collapsed = False
    panel.rebuild()
    save(panel, out / "trade_panel.png")

    d = MapDialog(0.8)
    d.build(parse_item(WAYSTONE), config.settings.map_danger_mods)
    save(d, out / "map_info.png")

    sw = SettingsWindow(config.settings)
    sw.resize(760, 560)
    save(sw, out / "settings.png", pad=0)

    # the stash grid on a 1920x1080 "screenshot" (OpenCV preview rendering)
    import cv2
    import numpy as np
    from ui.cv_preview import render
    img = np.full((1080, 1920, 3), 30, np.uint8)
    o = stash_highlight(UIScaler(1920, 1080), config.settings.roi("stash_grid"), "Sale", 7, 3)
    cv2.imwrite(str(out / "stash_grid.png"), render(img, o.items)[100:820, 0:700])
    print("saved", out / "stash_grid.png")
    app.processEvents()


if __name__ == "__main__":
    main()
