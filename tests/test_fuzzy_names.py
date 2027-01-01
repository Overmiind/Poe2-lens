"""The fuzzy search does not replace an item with a similar one (Fox Idol → Ox Idol)."""
import asyncio

import pytest

from pricing.market_service import MarketService
from pricing.providers import MarketProvider, MarketSnapshot, PriceEntry


class _Static(MarketProvider):
    async def fetch(self, league):
        return MarketSnapshot("L", [PriceEntry(n, v, "Currency") for n, v in
                                    (("Ox Idol", 5), ("Orb of Extraction", 7), ("Divine Orb", 300),
                                     ("Ancient Rune of Extraction", 40))], 300, 10)


KNOWN = ("Ox Idol", "Fox Idol", "Owl Idol", "Orb of Extraction", "Ancient Rune of Extraction", "Divine Orb")


@pytest.fixture
def market():
    m = MarketService(_Static(), None, "L")
    asyncio.run(m.refresh_async())
    m.set_known_names(KNOWN)
    return m


def test_unpriced_known_item_is_not_replaced(market):
    assert not market.get_price("Fox Idol").found
    assert not market.get_price("Fx Idol").found          # equally close to Fox and Ox: do not guess
    assert market.get_price("Ox Idol").unit_ex == 5


def test_ambiguous_ocr_is_rejected(market):
    assert not market.get_price("Extraction").found


def test_ocr_typos_still_match(market):
    assert market.get_price("Orb of Extractlon").name == "Orb of Extraction"
    assert market.get_price("Dlvine Orb").name == "Divine Orb"


def test_clipboard_needs_exact_name(market):
    assert market.get_price("Orb of Extraction", fuzzy=False).found
    assert not market.get_price("Orb of Extractlon", fuzzy=False).found
