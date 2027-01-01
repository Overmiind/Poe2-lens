"""Which loot filter rule shows or hides the item."""
from pricing.item_text import parse_item
from pricing.loot_filter import LootFilter, match, parse_filter

FILTER = """
# style rule — continue
Show
\tRarity Rare
\tSetFontSize 40
\tContinue

Show # $tier->divine
\tBaseType == "Divine Orb"
\tSetTextColor 255 0 0

Show # $tier->alwaysshow
\tAlwaysShow True
\tClass == "Rings"

Hide # $tier->lowmagic
\tRarity <= Magic
\tClass "Ring" "Amulet"
\tAreaLevel >= 65

Hide # $tier->id
\tUnidentifiedItemTier >= 3

Show # $tier->rest
"""
RING = "Item Class: Rings\nRarity: {r}\nSapphire Ring of Life\n--------\nItem Level: {lvl}\n--------\n+50 to maximum Life"


def test_parse():
    blocks = parse_filter(FILTER)
    assert [b.action for b in blocks] == ["Show", "Show", "Show", "Hide", "Hide", "Show"]
    assert blocks[0].cont and blocks[3].conditions[0].op == "<=" and blocks[3].conditions[1].values == ["Ring", "Amulet"]


def test_first_definite_rule_wins():
    blocks = parse_filter(FILTER)
    m = match(blocks, parse_item(RING.format(r="Magic", lvl=80)))
    assert not m.visible and m.block.line == 16                       # hidden: a magic ring, zone 80
    assert m.unless and m.unless[0][0].comment == "$tier->alwaysshow"  # shown if AlwaysShow is set
    assert "but shown by line 12 if AlwaysShow True" in m.describe()
    assert match(blocks, parse_item(RING.format(r="Magic", lvl=40))).visible       # zone 40: not hidden
    assert match(blocks, parse_item(RING.format(r="Magic", lvl=80)), area_level=40).visible
    m = match(blocks, parse_item("Item Class: Stackable Currency\nRarity: Currency\nDivine Orb"))
    assert m.block.comment == "$tier->divine"


def test_identified_item_has_no_unid_tier():
    blocks = parse_filter(FILTER)
    m = match(blocks, parse_item(RING.format(r="Rare", lvl=80)))
    assert m.visible and m.block.comment == "$tier->rest"


def test_newest_filter_file(tmp_path, monkeypatch):
    import pricing.loot_filter as lf
    monkeypatch.setattr(lf, "default_filter_dir", lambda: tmp_path)
    (tmp_path / "old.filter").write_text("Hide\n")
    lf_ = LootFilter()
    assert not lf_.match(parse_item(RING.format(r="Rare", lvl=80))).visible
    assert LootFilter(str(tmp_path / "missing.filter")).match(parse_item(RING.format(r="Rare", lvl=80))) is None
