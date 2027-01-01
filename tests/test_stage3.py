"""Input and settings."""
import json
import threading

import config
from pricing import ru_client
from core.hotkeys import item_text_problem
from core.log_watcher import ClientLogWatcher


def test_settings_types_checked(tmp_path):                         # № 20
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"idle_fps": 3, "enable_hud": "yes", "hotkey_scan": 5, "dialog_zoom": 1.5}))
    s = config.Settings.load(p)
    assert s.idle_fps == 3.0 and isinstance(s.idle_fps, float)        # an int for a float is fine
    assert s.enable_hud is True and s.hotkey_scan == "alt+s"          # wrong types fall back to the default
    assert s.dialog_zoom == 1.5


def test_settings_saved_atomically(tmp_path):                      # № 20
    p = tmp_path / "s.json"
    s = config.Settings()
    s.trade_poesessid = "abc"
    s.save(p)
    assert not (tmp_path / "s.json.tmp").exists()
    assert config.Settings.load(p).trade_poesessid == "abc"           # on Windows the file has dpapi:…


def test_cli_override_not_saved(tmp_path):                         # № 19
    p = tmp_path / "s.json"
    s = config.Settings()
    s.override(enable_hud=False)
    s.save(p)
    assert json.loads(p.read_text())["enable_hud"] is True
    s.enable_hud = True                                               # the user turned the HUD on
    s.enable_hud = False                                              # and turned it off: now it is the user's choice
    s._overrides.clear()
    s.save(p)
    assert json.loads(p.read_text())["enable_hud"] is False


def test_item_text_problem(monkeypatch):                           # № 22
    monkeypatch.setattr(ru_client, "_tables", None)
    monkeypatch.setattr(ru_client, "request", lambda: None)
    monkeypatch.setattr(ru_client, "failed", False)
    assert item_text_problem("Item Class: Rings\nRarity: Rare\nA\nB") == ""
    assert item_text_problem("Класс предмета: Кольца\nРедкость: Редкий\nA\n--------\nB") == "ru_loading"
    assert item_text_problem("Klasse: Ringe\nSeltenheit: Selten\nA\n--------\nB") == "other_language"
    assert item_text_problem("some text") == "no_item" and item_text_problem(None) == "no_item"


def test_log_events_in_order(tmp_path):                            # № 21
    log = tmp_path / "Client.txt"
    log.write_text("")
    seen = []
    w = ClientLogWatcher(log, lambda ev: seen.append(ev.name))
    lines = [f"2026/12/22 10:00:{i:02d} 1 2 [INFO Client 1] : You have entered Zone{i}." for i in range(40)]
    with open(log, "a") as fh:
        for chunk in range(0, 40, 4):
            fh.write("\n".join(lines[chunk:chunk + 4]) + "\n")
            fh.flush()
            ts = [threading.Thread(target=w._read_new) for _ in range(3)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
    assert seen == [f"Zone{i}" for i in range(40)]


def test_price_check_history():                                     # price check history
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import asyncio
    from PySide6.QtWidgets import QApplication
    from modules.price_check import PriceCheckController
    from pricing.market_service import MarketService
    from pricing.providers import MockProvider
    from tools.render_evaluate import CURRENCY, RARE
    QApplication.instance() or QApplication([])
    m = MarketService(MockProvider(), None, "Mock")
    asyncio.run(m.refresh_async())
    pc = PriceCheckController(m, config.Settings(), None, None)
    for t in (CURRENCY, RARE, CURRENCY):
        pc.evaluate(t)
    assert [h[1] for h in pc.history] == ["Divine Orb", "Sapphire Ring"]       # a repeated one moves to the top
    assert pc.history[0][2].endswith("Div") or pc.history[0][2].endswith("Ex")
    pc.dialog.close_dialog()


def test_price_sheet_search():                                      # price sheet
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import asyncio
    from PySide6.QtWidgets import QApplication
    from pricing.market_service import MarketService
    from pricing.providers import MockProvider
    from ui.price_sheet import PriceSheet
    QApplication.instance() or QApplication([])
    m = MarketService(MockProvider(), None, "Mock")
    asyncio.run(m.refresh_async())
    sheet = PriceSheet(m)
    t = sheet.table
    assert t.rowCount() == len(m.snapshot.entries)
    sheet.search.setText("divine")
    shown = [t.item(r, 0).text() for r in range(t.rowCount()) if not t.isRowHidden(r)]
    assert shown == ["Divine Orb"]


def test_first_run_wizard(tmp_path, monkeypatch):                    # first-run wizard
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.first_run import FirstRunWizard
    QApplication.instance() or QApplication([])
    log = tmp_path / "Client.txt"
    log.write_text("")
    s = config.Settings()
    s.client_log_path = str(tmp_path / "missing.txt")          # the game may be installed on a developer's computer
    monkeypatch.setattr(config, "USER_SETTINGS_FILE", tmp_path / "user_settings.json")
    w = FirstRunWizard(s)
    assert "Not found" in w.log_state.text()
    w.log_path.setText(str(log))
    assert w.log_state.text() == "Found."
    w.mode.setCurrentIndex(1)
    w._save()
    saved = json.loads((tmp_path / "user_settings.json").read_text())
    assert saved["client_log_path"] == str(log) and saved["scan_mode"] == "auto"
