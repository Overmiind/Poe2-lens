"""Alt+D, the extended item text and applying the settings without a restart."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

import config  # noqa: E402
from pricing.item_text import parse_item  # noqa: E402

ADVANCED = """Item Class: Rings
Rarity: Rare
Grim Coil
Sapphire Ring
--------
Item Level: 79
--------
{ Implicit Modifier — Elemental, Cold, Resistance }
+19(16-20)% to Cold Resistance (implicit)
--------
{ Prefix Modifier "Rotund" (Tier: 5) — Life }
+82(80-99) to maximum Life
{ Suffix Modifier "of X" (Tier: 4) }
Adds 3(2-4) to 7(6-9) Fire Damage
"""


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_advanced_description_matches_plain():
    it = parse_item(ADVANCED)
    assert [m.text for m in it.mods] == ["+19% to Cold Resistance", "+82 to maximum Life", "Adds 3 to 7 Fire Damage"]
    assert it.mods[0].kind == "implicit" and it.item_level == 79


def test_default_price_hotkey():
    assert config.Settings().price_check_hotkey == "alt+d"


def test_settings_save_and_reload(app, tmp_path, monkeypatch):
    from ui.settings_window import SettingsWindow
    monkeypatch.setattr(config, "USER_SETTINGS_FILE", tmp_path / "s.json")
    s = config.Settings()
    w = SettingsWindow(s)
    w.editors["enable_hud"][1].setChecked(False)
    w.save()
    assert s.enable_hud is False and config.Settings.load().enable_hud is False
    # the value changed outside the window -> opening it again and pressing Save must not roll it back
    s.enable_hover = False
    w.toggle()
    w.save()
    assert s.enable_hover is False


def test_module_follows_setting():
    from types import SimpleNamespace
    from modules.hover_checker import HoverChecker
    s = config.Settings()
    m = HoverChecker(SimpleNamespace(settings=s))
    assert m.enabled
    s.enable_hover = False
    assert not m.enabled


def test_hud_close_button(app):
    from ui.hud_window import HudWindow
    hud, hits = HudWindow(), []
    hud.close_requested.connect(lambda: hits.append(1))
    hud.close_btn.click()
    assert hits == [1]


WAYSTONE = """Item Class: Waystones
Rarity: Rare
Warped Vector
Waystone (Tier 15)
--------
Monster Level: 79
Revives Available: 0 (augmented)
Item Rarity: +15% (augmented)
Pack Size: +19% (augmented)
Waystone Drop Chance: +85% (augmented)
--------
Item Level: 81
--------
Monsters have 235% increased Critical Hit Chance
Monsters take 30% reduced Extra Damage from Critical Hits
-8% maximum Player Resistances
--------
Corrupted
"""


@pytest.mark.parametrize("corner", [(0.02, 0.02), (0.98, 0.98), (0.5, 0.98), (0.7, 0.5)])
def test_price_window_stays_on_screen(app, corner):
    import asyncio
    import random
    from PySide6.QtCore import QPoint
    from pricing.market_service import MarketService
    from pricing.providers import MockProvider
    from pricing.trade_api import QueryState, analyze
    from tools.render_evaluate import fake_result
    from ui.evaluate import style
    from ui.evaluate.dialog import EvaluateDialog
    from ui.evaluate.widgets import QueryLine
    market = MarketService(MockProvider(), None, "Mock")
    asyncio.run(market.refresh_async())
    item = parse_item(WAYSTONE)
    d, q = EvaluateDialog(), QueryState.default_for(item)
    d.build(item, q, None, market, "exalted", True, [], [20])
    g = app.primaryScreen().availableGeometry()
    d.show_at(QPoint(int(g.width() * corner[0]), int(g.height() * corner[1])))
    app.processEvents()
    d.search.set_result(analyze(fake_result(random.Random(2), 300, 20, 50), market.currency_ex, "exalted"))
    d.refit()
    for _ in range(3):
        app.processEvents()                 # the size is final only after Qt events
    assert d.height() == d.sizeHint().height() > 300
    assert d.width() == style.z(style.DIALOG_W)
    assert g.contains(d.frameGeometry())
    stats = [w for w in d.findChildren(QueryLine) if w.checkbox]
    y = lambda w: w.mapTo(d, QPoint(0, 0)).y()  # noqa: E731
    assert min(map(y, stats)) > y(d.search)      # the price is above the stats
    d.close_dialog()


def test_default_filters():
    from pricing.trade_api import QueryState, build_query, prop_filters
    it = parse_item(WAYSTONE)
    q = QueryState.default_for(it)
    assert q.props == {"map_bonus", "map_iir", "map_packsize"} and not q.mods
    f = build_query(it, q, None)["query"]
    assert f["status"] == {"option": "securable"}
    assert f["filters"]["map_filters"]["filters"]["map_bonus"] == {"min": 85}
    bow = parse_item("Item Class: Bows\nRarity: Rare\nA\nB Bow\n--------\nPhysical Damage: 50-100 (augmented)\n"
                     "Fire Damage: 10-20\nCritical Hit Chance: 5.00%\nAttacks per Second: 1.20\n--------\n+5 to Dexterity")
    props = {p.id: p.value for p in prop_filters(bow)}
    assert props["dps"] == 126 and props["pdps"] == 108 and props["edps"] == 18
    assert QueryState.default_for(bow).props == {"dps"}


def test_stat_lookup_sign_and_local():
    from pricing.item_text import ItemMod
    from pricing.trade_api import StatIndex
    s = StatIndex({"result": [{"entries": [
        {"id": "e.life", "text": "#% increased maximum Life", "type": "explicit"},
        {"id": "e.res", "text": "#% maximum Player Resistances", "type": "explicit"},
        {"id": "e.arm", "text": "#% increased Armour", "type": "explicit"},
        {"id": "e.armlocal", "text": "#% increased Armour (Local)", "type": "explicit"}]}]})
    assert s.lookup(ItemMod("6% reduced maximum Life")) == ("e.life", -1)
    assert s.lookup(ItemMod("-8% maximum Player Resistances")) == ("e.res", -1)
    assert s.lookup(ItemMod("20% increased Armour")) == ("e.arm", 1)
    assert s.lookup(ItemMod("20% increased Armour"), local=True) == ("e.armlocal", 1)


@pytest.mark.parametrize("auto,needs,matched", [(True, [None, 5, 4], (4, 6)), (False, [None], (6, 6))])
def test_auto_search_relaxes(tmp_path, monkeypatch, auto, needs, matched):
    import asyncio
    from pricing import trade_api as T
    item = parse_item("Item Class: Rings\nRarity: Rare\nA\nSapphire Ring\n--------\n"
                      + "\n".join(f"+{i + 5} to s{'abcdef'[i]}" for i in range(6)))
    c = T.TradeClient(tmp_path)
    c._stats = T.StatIndex({"result": [{"entries": [
        {"id": f"x{l}", "text": f"# to s{l}", "type": "explicit"} for l in "abcdef"]}]})
    seen = []

    async def fake(_lim, method, url, **kw):
        g = kw["json"]["query"]["stats"][0]
        seen.append(g.get("value", {}).get("min"))
        return {"id": "s", "result": [], "total": 9 if seen[-1] == 4 else 0}
    monkeypatch.setattr(c, "_request", fake)
    q = T.QueryState.default_for(item)
    q.auto = auto
    r = asyncio.run(c.search(item, q, lambda _c: 1.0))
    assert seen == needs and r.matched == matched


def test_magic_item_base_type():
    from pricing.trade_api import find_base_type
    bases = {"Ring", "Sapphire Ring", "Waystone (Tier 1)", "Waystone (Tier 15)"}
    assert find_base_type("Seething Sapphire Ring of the Drake", bases) == "Sapphire Ring"
    assert find_base_type("Burning Waystone (Tier 15) of Haste", bases) == "Waystone (Tier 15)"
    assert find_base_type("Unknown Thing", bases) == "Unknown Thing"
