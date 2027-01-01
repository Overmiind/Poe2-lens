"""An unread count: the price of one piece with "×?", and the row is not the best one."""
import asyncio
import time

import pytest

import config
from core.geometry import Rect, UIScaler
from modules.base import ModuleContext, Tick
from modules.expedition import ExpeditionModule
from modules.ritual import AltarItem, RitualModule
from pricing.market_service import MarketService
from pricing.providers import MockProvider
from pricing.text_normalize import parse_item_line
from ui.draw_items import Badge, FrameBox


class _Ocr:
    def __init__(self, text=""):
        self.text = text

    def read_text(self, *a, **kw):
        return self.text


@pytest.fixture(scope="module")
def market():
    m = MarketService(MockProvider(), None, "Mock")
    asyncio.run(m.refresh_async())
    return m


def _tick():
    sc = UIScaler(1920, 1080)
    return Tick(time.monotonic(), Rect(0, 0, 1920, 1080), sc, lambda r: None)


def test_parse_marks_read_count():
    assert parse_item_line("3x Chaos Orb").count_read
    assert parse_item_line("Chaos Orb x3").count_read
    assert not parse_item_line("Chaos Orb").count_read


def test_expedition_row_without_count(market):
    mod = ExpeditionModule(ModuleContext(ocr=_Ocr(), market=market, settings=config.Settings()))
    rows = [mod._row(Rect(100, 100 + 30 * i, 300, 24), t)
            for i, t in enumerate(("Chaos Orb", "2x Exalted Orb", "Uncut Skill Gem (Level 16)"))]
    assert [r.count_known for r in rows] == [False, True, True]
    out = mod.render(rows, Rect(100, 100, 300, 100), _tick())
    badges = [b for b in out if isinstance(b, Badge)]
    assert badges[0].text.endswith(" ×?") and badges[0].dim and not badges[0].highlight
    assert not badges[1].text.endswith("×?")


def test_ritual_unread_digits(market):
    mod = RitualModule(ModuleContext(ocr=_Ocr("~"), market=market, settings=config.Settings()))
    divine = market.get_price("Divine Orb")
    mod._items = [AltarItem(Rect(0, 0, 52, 52), "Divine Orb", 1, divine, count_known=False),
                  AltarItem(Rect(60, 0, 52, 52), "Chaos Orb", 3, market.get_price("Chaos Orb", 3))]
    out = mod.render(_tick())
    badges = [b for b in out if isinstance(b, Badge)]
    assert badges[0].text.endswith(" ×?") and badges[0].dim and not badges[0].highlight
    assert not any(isinstance(i, FrameBox) for i in out)          # the only "exact" one gets no frame


def test_hover_unread_stack(market):
    """Stack Size was not read: the price of one piece with "×?", not the total for a made-up one."""
    from modules.hover_checker import HoverInfo
    assert HoverInfo.from_ocr(["Chaos Orb"], "STAcKS1ZE:15/20").count == 15           # this is how OCR reads it
    assert HoverInfo.from_ocr(["Chaos Orb"], "Stack Size: 1/20").stack_read
    assert not HoverInfo.from_ocr(["Chaos Orb"], "").stack_read
