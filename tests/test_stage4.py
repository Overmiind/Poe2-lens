"""Loot HUD."""
import asyncio
import time

import config
from core.geometry import Rect, UIScaler
from core.log_watcher import AreaGenerated
from modules.base import ModuleContext, Tick
from modules.loot_hud import LabelWatcher, LootLedger, MapTimer, XpTracker, _Label
from pricing.market_service import MarketService
from pricing.providers import MockProvider


def _market():
    m = MarketService(MockProvider(), None, "Mock")
    asyncio.run(m.refresh_async())
    return m


def test_gem_levels_kept_apart():                                   # № 25
    led = LootLedger(_market())
    led.add("Uncut Skill Gem", 1, 16)
    led.add("Uncut Skill Gem", 1, 20)
    led.add("Uncut Skill Gem", 1, 20)
    snap = {(e.level, e.count): e.unit_ex for e in led.snapshot()}
    assert set(snap) == {(16, 1), (20, 2)} and snap[(20, 2)] > snap[(16, 1)]


def test_xp_table_present():                                        # № 26
    xp = XpTracker()
    assert xp.table[1] == 0 and xp.table[2] == 525 and len(xp.table) == 100
    xp.level, xp.start_level, xp.start_ratio, xp.ratio = 2, 2, 0.0, 0.5
    assert xp.gain()[0] == (1760 - 525) / 2


def test_map_time_excludes_hideout(monkeypatch):                    # № 27
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    t = MapTimer()
    t.on_area(AreaGenerated(80, "MapCrypt", 1))
    now[0] += 600                                                   # 10 min on a map
    t.on_area(AreaGenerated(1, "HideoutFelled", 2))
    now[0] += 1800                                                  # 30 min in the hideout
    t.on_area(AreaGenerated(80, "MapCrypt", 3))
    now[0] += 300
    assert t.total_elapsed() == 900


def test_short_click_between_scans_counts(monkeypatch):            # № 24
    import numpy as np
    from modules import loot_hud
    from vision.capture import Frame
    m = _market()
    led = LootLedger(m)
    w = LabelWatcher(ModuleContext(ocr=None, market=m, settings=config.Settings()), led)
    w.visible = [_Label("Divine Orb", 1, None, Rect(100, 100, 80, 20), 0.0)]      # visible in the last scan
    # in this one it has already been picked up
    monkeypatch.setattr(loot_hud, "find_loot_labels", lambda *a: [])
    sc = UIScaler(1920, 1080)
    grab = lambda r: Frame(np.zeros((max(1, r.h), max(1, r.w), 3), np.uint8), r, Rect(0, 0, 1920, 1080), sc)  # noqa: E731
    t0 = time.monotonic()
    # the click was between ticks: by the tick the button is already released, but the pipeline remembered it
    w.scan(Tick(t0, Rect(0, 0, 1920, 1080), sc, grab, (500, 500), clicks=((t0 - 0.2, (120, 110)),)), [])
    w.scan(Tick(t0 + 0.5, Rect(0, 0, 1920, 1080), sc, grab, (500, 500), clicks=((t0 - 0.2, (120, 110)),)), [])
    assert [(e.name, e.count) for e in led.snapshot()] == [("Divine Orb", 1)]       # and only once
