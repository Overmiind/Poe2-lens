"""PoE Overlay features: Trade Companion, Map info, stash grid, hotkeys/commands, settings."""
from __future__ import annotations

import importlib.util
import os

import pytest

import config
from core.geometry import UIScaler
from core.log_watcher import PlayerArea, Whisper, parse_line
from modules.stash_grid import stash_highlight
from modules.trade_companion import TradeButton, TradeCompanion, parse_trade
from pricing.item_text import parse_item
from tools.render_ui import WAYSTONE
from ui.draw_items import FrameBox, Grid

HAS_QT = importlib.util.find_spec("PySide6") is not None
P = "2025/01/01 12:00:00 123456 abcdef [INFO Client 1234] "


def test_log_whispers():
    ev = parse_line(P + '@From <GG> Buyer_1: Hi, I would like to buy your Divine Orb listed for 300 exalted in '
                        'Standard (stash tab "Cur"; position: left 2, top 5)')
    assert isinstance(ev, Whisper) and ev.incoming and ev.player == "Buyer_1"
    ev = parse_line(P + "@To Seller: hi")
    assert isinstance(ev, Whisper) and not ev.incoming
    assert parse_line(P + ": Buyer_1 has joined the area.") == PlayerArea("Buyer_1", True)
    assert parse_line(P + ": Buyer_1 has left the area.") == PlayerArea("Buyer_1", False)


def test_parse_trade_item_and_bulk():
    n = parse_trade('Hi, I would like to buy your Ming\'s Heart, Amethyst Ring listed for 2 divine in Standard '
                    '(stash tab "Sale"; position: left 7, top 3) offer 1.5?', True, "A")
    assert (n.item, n.price_amount, n.price_currency, n.tab, n.left, n.top) == \
        ("Ming's Heart, Amethyst Ring", "2", "divine", "Sale", 7, 3)
    assert n.offer == "offer 1.5?"
    b = parse_trade("Hi, I'd like to buy your 40 Chaos Orb for my 2 Divine Orb in Standard.", True, "B")
    assert (b.item_amount, b.item, b.price_amount, b.price_currency, b.left) == ("40", "Chaos Orb", "2", "Divine Orb", None)
    assert parse_trade("hello there", True, "C") is None


def test_companion_flow():
    sent = []
    tc = TradeCompanion(lambda t, submit: sent.append((t, submit)) or True, lambda: "Me")
    msg = 'Hi, I would like to buy your Grim Coil listed for 5 exalted in Standard (stash tab "1"; position: left 1, top 1)'
    tc.on_log_event(Whisper(True, "Buyer", msg))
    tc.on_log_event(Whisper(True, "Buyer", msg))                 # a duplicate
    assert len(tc.items) == 1
    n = tc.items[0]
    tc.on_log_event(PlayerArea("Buyer", True))
    assert n.in_area is True
    tc.invite(n)
    tc.trade(n)
    tc.whisper(n)
    thanks = TradeButton("Thanks", "@{player} ty for {item}", kick=True, dismiss=True)
    tc.button(n, thanks)                                          # one click only sends the message
    assert sent[-1] == ("@Buyer ty for Grim Coil", True) and tc.items and "Thanks" in n.kick_armed
    tc.button(n, thanks)                                          # the second click kicks
    assert sent == [("/invite Buyer", True), ("/tradewith Buyer", True), ("@Buyer ", False),
                    ("@Buyer ty for Grim Coil", True), ("/kick Buyer", True)]
    assert not tc.items                                           # dismiss


def test_waystone_and_danger():
    from ui.map_dialog import compile_patterns, dangerous, is_waystone
    it = parse_item(WAYSTONE)
    assert is_waystone(it)
    assert ("Item Quantity", "+40%") in it.properties and it.item_level == 79
    assert len(it.mods) == 5
    bad = dangerous(it, compile_patterns(config.settings.map_danger_mods))
    assert [it.mods[i].text.split()[0] for i in bad] == ["Monsters", "Players", "Players"]


@pytest.mark.parametrize("w,h", [(1920, 1080), (2560, 1440)])
def test_stash_highlight(w, h):
    out = stash_highlight(UIScaler(w, h), config.settings.roi("stash_grid"), "Sale", 7, 3)
    grid = next(i for i in out.items if isinstance(i, Grid))
    cell = next(i for i in out.items if isinstance(i, FrameBox)).rect.inflate(-2)
    cw = grid.rect.w / 12
    assert grid.cols == 12 and abs(cell.x - (grid.rect.x + 6 * cw)) <= 1
    quad = stash_highlight(UIScaler(w, h), config.settings.roi("stash_grid"), "Q", 20, 3)
    assert next(i for i in quad.items if isinstance(i, Grid)).cols == 24


def _stash(size, top, n):
    """A stash tab: the frame and lines of an n x n grid; top is where it starts (px 1080p)."""
    import cv2
    import numpy as np
    k = size[1] / 1080
    img = np.full((size[1], size[0], 3), 12, np.uint8)
    p = lambda v: int(round(v * k))  # noqa: E731
    for i in range(n + 1):
        at = 633 / n * i
        cv2.line(img, (p(16 + at), p(top)), (p(16 + at), p(top + 633)), (45, 60, 70), 1)
        cv2.line(img, (p(16), p(top + at)), (p(649), p(top + at)), (45, 60, 70), 1)
    cv2.rectangle(img, (p(14.5), p(top - 1.5)), (p(650.5), p(top + 634.5)), (60, 200, 60), max(1, p(2)))
    return img


@pytest.mark.parametrize("size", [(1920, 1080), (2560, 1440), (3440, 1440)])
@pytest.mark.parametrize("top,n", [(125, 12), (125, 24), (159, 12), (118, 12)])     # regular, quad, in a folder, guild
def test_stash_grid_is_found_on_screen(size, top, n):
    from vision.detectors import find_stash_grid
    sc = UIScaler(*size)
    area, cells = find_stash_grid(_stash(size, top, n), sc.scale)
    assert cells == n and abs(area.y / sc.scale - top) <= 1.5 and abs(area.x / sc.scale - 16) <= 1.5
    out = stash_highlight(sc, config.settings.roi("stash_grid"), "Sale", 7, 3, found=(area, cells))
    grid = next(i for i in out.items if isinstance(i, Grid))
    assert grid.rect == area and grid.cols == n


def test_stash_grid_needs_a_stash():
    import numpy as np
    from vision.detectors import find_stash_grid
    rng = np.random.default_rng(1)
    assert find_stash_grid(np.zeros((1080, 1920, 3), np.uint8), 1.0) is None
    assert find_stash_grid(rng.integers(0, 255, (1080, 1920, 3), np.uint8), 1.0) is None


def test_reload_filter_command_reaches_old_settings(tmp_path):
    import json
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"commands": [["f5", "/hideout"], ["f6", "/dnd"]]}))
    assert ["ctrl+f5", "/reloaditemfilter"] in config.Settings.load(f).commands
    f.write_text(json.dumps({"commands": [["f5", "/hideout"]]}))          # a custom list is left alone
    assert config.Settings.load(f).commands == [["f5", "/hideout"]]


def test_settings_text_roundtrip():
    from ui.settings_window import _buttons_to_text, _pairs_to_text, _text_to_buttons, _text_to_pairs
    pairs = [["f5", "/hideout"], ["ctrl+alt+1", "https://poe2db.tw/us/"]]
    assert _text_to_pairs(_pairs_to_text(pairs)) == pairs
    btns = [["Thanks", "@{player} ty", True, True], ["1 min", "@{player} 1 min", False, False]]
    assert _text_to_buttons(_buttons_to_text(btns)) == btns


@pytest.mark.skipif(not HAS_QT, reason="PySide6 not installed")
def test_action_bindings_cover_poe_overlay_hotkeys():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.hotkeys import parse_hotkey
    from modules.actions import OverlayActions
    app = QApplication.instance() or QApplication([])
    a = OverlayActions(config.settings, lambda: 0, lambda: None)
    b = a.bindings(lambda: None)
    for k in ("alt+d", "alt+w", "alt+g", "alt+q", "alt+f", "f5", "f6", "f7"):
        assert k in b, k
        parse_hotkey(k)
    app.processEvents()
