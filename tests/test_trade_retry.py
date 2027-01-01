"""Trade does not answer: retries, the countdown and a window that stays put."""
import asyncio

import httpx
import pytest

from pricing.item_text import parse_item
from pricing.trade_api import Listing, QueryState, RateLimited, SearchResult, TradeClient, TradeDown, TradeError, analyze

RING = """Item Class: Rings
Rarity: Rare
Grim Coil
Sapphire Ring
--------
Item Level: 79
--------
+82 to maximum Life
+13 to Dexterity"""


def _client(tmp_path, answers):
    """answers, in order: a response code or an exception."""
    calls = []

    def handler(request):
        a = answers[len(calls)]
        calls.append(a)
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a, json={"ok": True}, headers={"retry-after": "7"} if a == 429 else {})
    c = TradeClient(tmp_path)
    c.RETRY_S = 0
    c._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return c, calls


def _ask(c):
    return asyncio.run(c._request(c.search_limit, "POST", "https://trade/x"))


@pytest.mark.parametrize("first", [httpx.ReadTimeout(""), httpx.ConnectError(""), 503])
def test_one_lost_request_is_repeated(tmp_path, first):
    c, calls = _client(tmp_path, [first, 200])
    assert _ask(c) == {"ok": True} and len(calls) == 2
    assert len(c.search_limit.hits) == 2                       # a retry also spends the limit


def test_trade_down_and_other_errors(tmp_path):
    c, calls = _client(tmp_path, [httpx.ReadTimeout(""), 503])
    with pytest.raises(TradeDown):
        _ask(c)
    c, calls = _client(tmp_path, [429])
    with pytest.raises(RateLimited) as e:
        _ask(c)
    assert e.value.seconds == 7 and len(calls) == 1            # do not hammer the limit
    c, calls = _client(tmp_path, [400])
    with pytest.raises(TradeError) as e:
        _ask(c)
    assert not isinstance(e.value, TradeDown) and len(calls) == 1


@pytest.fixture
def dialog(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from pricing.cache import PriceCache
    from pricing.market_service import MarketService
    from pricing.providers import MockProvider
    from ui.evaluate.dialog import EvaluateDialog
    item = parse_item(RING)
    d = EvaluateDialog(0.9)
    d.build(item, QueryState.default_for(item), None, MarketService(MockProvider(), PriceCache(tmp_path / "p.sqlite"), "auto"), "exalted", True, ["x"], [20])
    d.show()
    d.refit()
    yield d
    d.hide()


def _result(n):
    return analyze(SearchResult("x", n, [Listing(2, "chaos", 24, f"S{i}", None, True) for i in range(n)], matched=(2, 2)),
                   lambda c: 12.0, "chaos")


def test_filter_rows_do_not_move(dialog):
    from PySide6.QtCore import QPoint
    s, row = dialog.search, dialog._rows[-1]

    def y(step):
        step()
        dialog.refit()
        return row.mapTo(dialog, QPoint(0, 0)).y(), dialog.height()
    s.impact_stats = 2
    place = y(s.set_loading)
    for step in (lambda: s.set_result(_result(20)), s.set_loading, lambda: s.set_fetching(100, 20), lambda: s.set_result(_result(1)),
                 s.set_loading, lambda: s.set_wait("Trade limit reached. Searching again in {n} s", 5), s.set_loading,
                 lambda: s.set_error("x"), s.set_empty, s.set_canceled, lambda: s.flash("copied")):
        assert y(step) == place


def test_saved_result_shows_its_age(dialog):
    from datetime import datetime, timedelta, timezone

    from ui.evaluate.dialog import ClickLabel
    got = []
    dialog.refresh_clicked.connect(lambda: got.append(1))

    def links():
        return [w for w in dialog.search.findChildren(ClickLabel) if "Refresh?" in w.text or "Обновить?" in w.text]
    dialog.search.set_loading()
    dialog.search.set_result(_result(20))
    dialog.refit()
    height = dialog.height()
    assert links() == []                                       # fresh from trade: nothing to say
    for show in (dialog.search.set_result, dialog.search.set_empty):
        res = _result(20)
        res.fetched = datetime.now(timezone.utc) - timedelta(minutes=5)
        show(res)
        dialog.refit()
        assert len(links()) == 1 and "5" in links()[0].text and dialog.height() == height
        links()[0].clicked.emit()
    assert got == [1, 1]


def test_miss_right_after_resize_does_not_close(dialog, monkeypatch):
    from PySide6.QtCore import QPoint, QRect
    inside_old = QPoint(dialog.frameGeometry().left() + 5, dialog.frameGeometry().bottom() + 50)
    dialog._was = 0.0, QRect()
    assert dialog._outside(inside_old)
    import time
    dialog._was = time.monotonic(), dialog.frameGeometry().adjusted(0, 0, 0, 100)
    assert not dialog._outside(inside_old)
    dialog._was = time.monotonic() - 5, dialog.frameGeometry().adjusted(0, 0, 0, 100)
    assert dialog._outside(inside_old)


def test_search_continues_by_itself(dialog, monkeypatch):
    """Trade is unavailable: three retries on our own, then a button; a user action starts the count over."""
    from modules.price_check import PriceCheckController as P

    class Fake:
        RETRIES, RETRY_S = P.RETRIES, P.RETRY_S
    f = Fake()
    f.dialog, f._token, f._retries, searches = dialog, 1, 0, []
    waits, errors = [], []
    monkeypatch.setattr(dialog.search, "set_wait", lambda text, s: waits.append((text, s)))
    monkeypatch.setattr(dialog.search, "set_error", errors.append)
    for _ in range(4):
        P._on_done(f, 1, TradeDown("ReadTimeout"))
    assert len(waits) == 3 and len(errors) == 1
    P._on_done(f, 1, RateLimited("", 42))
    assert waits[-1][1] == 42 and "{n}" in waits[-1][0]        # the limit is always waited for
    f.search = lambda: searches.append(1)
    P._search_now(f)
    assert f._retries == 0 and searches == [1]


def test_countdown_starts_search(dialog):
    from PySide6.QtTest import QTest
    got = []
    dialog.search_retry.connect(lambda: got.append(1))
    dialog.search.set_wait("Trade limit reached. Searching again in {n} s", 0.1)
    for _ in range(50):                                        # half a second is not enough on a busy PC
        if not got:
            QTest.qWait(100)
    assert got == [1]
    dialog.search.set_wait("Trade limit reached. Searching again in {n} s", 0.1)
    dialog.hide()                                              # the window was closed: no search
    QTest.qWait(500)
    assert got == [1]
