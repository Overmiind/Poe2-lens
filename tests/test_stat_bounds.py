"""Custom bounds for every stat: the mouse wheel in the evaluation window."""
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from pricing import trade_api as T
from pricing.item_text import parse_item
from pricing.market_service import MarketService
from pricing.providers import MockProvider
from ui.evaluate.dialog import EvaluateDialog, _bound_text
from ui.evaluate.widgets import QueryLine

STATS = T.StatIndex({"result": [{"entries": [
    {"id": "e.life", "text": "+# to maximum Life", "type": "explicit"},
    {"id": "e.as", "text": "#% increased Attack Speed", "type": "explicit"}]}]})
RING = "Item Class: Rings\nRarity: Rare\nA\nSapphire Ring\n--------\nItem Level: 79\n--------\n+82 to maximum Life\n12% reduced Attack Speed"


def filters(q, item):
    return {f["id"]: f.get("value") for f in T.build_query(item, q, STATS)["query"]["stats"][0]["filters"]}


def test_query_uses_own_bounds():
    it = parse_item(RING)
    q = T.QueryState.default_for(it)
    assert filters(q, it) == {"e.life": {"min": 82}, "e.as": {"min": -12}}
    q.bounds = {"mod:0": (80, 90), "mod:1": (5, 20)}
    assert filters(q, it) == {"e.life": {"min": 80, "max": 90}, "e.as": {"max": -5, "min": -20}}
    q.item_level, q.bounds = True, {"ilvl": (75, None)}
    assert T.build_query(it, q, STATS)["query"]["filters"]["type_filters"]["filters"]["ilvl"] == {"min": 75}


@pytest.mark.parametrize("v,step", [(4.5, 0.1), (7, 1), (82, 1), (345.6, 5), (2500, 50)])
def test_step(v, step):
    assert T.bound_step(v) == step


def test_bound_text():
    assert [_bound_text(*b) for b in ((None, None), (73.8, None), (0, 9), (5, 9))] == ["any", "≥ 73.8", "≤ 9", "5–9"]


def wheel(w, d, x, mod=Qt.NoModifier):
    p = QPointF(x, 5)
    e = QWheelEvent(p, QPointF(w.mapToGlobal(p.toPoint())), QPoint(), QPoint(0, 120 * d), Qt.NoButton, mod,
                    Qt.NoScrollPhase, False)
    QApplication.sendEvent(w, e)


def test_wheel_in_dialog():
    QApplication.instance() or QApplication([])
    it = parse_item(RING)
    q = T.QueryState.default_for(it)
    d = EvaluateDialog()
    d.build(it, q, None, MarketService(MockProvider(), None, "Mock"), "exalted", True, ["L"], [20])
    d.show()
    changes = []
    d.query_changed.connect(lambda: changes.append(1))
    row = next(w for w in d.findChildren(QueryLine) if "maximum Life" in w.toolTip())
    wheel(row, 1, 20)                                    # not over the number: the list scrolls, the bound stays the same
    assert not q.bounds and not changes
    wheel(row, 1, row.width() - 5)
    assert q.bounds["mod:0"] == (83, None) and changes and not q.auto
    for _ in range(10):
        wheel(row, -1, row.width() - 5)
    assert q.bounds["mod:0"] == (73, None)
    wheel(row, 1, row.width() - 5, Qt.ShiftModifier)
    assert q.bounds["mod:0"] == (73, 82)
    wheel(row, 1, row.width() - 5, Qt.ShiftModifier)
    assert q.bounds["mod:0"] == (73, 83)
    level = next(w for w in d.findChildren(QueryLine) if "Item Level" in w.toolTip())
    assert not level.active
    wheel(level, -1, level.width() - 5)                  # a stat that is off turns itself on
    assert q.item_level and level.active and q.bounds["ilvl"] == (78, None)
    row.bound_reset.emit()
    assert "mod:0" not in q.bounds
    d.close()
