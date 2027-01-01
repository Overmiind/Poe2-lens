"""Guide (ported from P4wny PoE2 Companion): campaign, XP, build, regex, timer, log."""
from __future__ import annotations

import pytest

from companion import data, logscan, xp
from companion.buildguide import BuildGuide, priorities, slots_for_class
from companion.campaign import Campaign, norm
from companion.regex_builder import RegexBuilder
from companion.speedrun import SpeedrunTimer, act_of, fmt
from companion.store import Store
from core.log_watcher import NpcSpoke, RewardReceived, ServerConnect, ZoneEntered, line_time, parse_line

P = "2026/12/20 20:00:00 1 a [INFO Client 1] "


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "state.json")


def test_log_lines_for_companion():
    assert parse_line(P + "Renly: hello there") == NpcSpoke("Renly")
    assert parse_line(P + ": You have received 2 Passive Skill Points.") == RewardReceived("passive", 2)
    assert parse_line(P + ": Hero has received +30 to [Spirit|Spirit]") == RewardReceived("spirit", 30)
    assert parse_line(P + ": You have entered The Grelwood.") == ZoneEntered("The Grelwood")
    assert parse_line(P + ": Bob has joined the area.").__class__.__name__ == "PlayerArea"
    # not an NPC line
    assert parse_line(P + "Connecting to instance server at 1.2.3.4:6112") == ServerConnect("1.2.3.4")
    assert line_time(P) > 0


def test_campaign_follows_log(store):
    msgs = []
    c = Campaign(data.load_json("route.json"), store, lambda m, _ms: msgs.append(m))
    assert c.flat and c.zone.name == "Riverbank"
    c.on_zone("Clearfell Encampment")
    c.on_npc("Renly")
    assert any("Talk to Renly" in m for m in msgs)
    c.on_zone("Clearfell")
    c.on_zone("The Grelwood")
    assert c.zone.name == "The Grelwood"
    # Beira did not speak in Clearfell -> her bonus stays "possibly skipped"
    missed = dict(c.missed_all())
    clearfell = next(z.gi for z in c.flat if z.name == "Clearfell")
    assert any("Cold Res" in c.reward_text(t) for t in missed[clearfell])
    # going back to town does not move the route forward; a manual step works
    c.on_zone("Clearfell Encampment")
    assert c.zone.name == "Clearfell Encampment"
    c.step(+1)
    assert c.zone.name == "Clearfell"


def test_campaign_boss_proof_and_reward(store):
    c = Campaign(data.load_json("route.json"), store)
    c.on_zone("Clearfell")
    c.on_npc("Beira of the Rotten Pack")
    c.on_zone("The Grelwood")
    clearfell = next(z for z in c.flat if z.name == "Clearfell")
    beira = next(t for t in clearfell.tasks if "Beira" in t["text"])
    assert c.done.get(beira["id"]) == "auto"
    before = sum(1 for v in c.done.values() if v)
    c.on_reward("passive", 2)
    assert sum(1 for v in c.done.values() if v) >= before


def test_campaign_state_persists(store):
    c = Campaign(data.load_json("route.json"), store)
    c.go(5)
    c.toggle(c.flat[5].tasks[0]["id"])
    store.flush()
    c2 = Campaign(data.load_json("route.json"), Store(store.path))
    assert c2.cur == 5 and c2.done.get(c.flat[5].tasks[0]["id"])


def test_norm():
    assert norm("The Grelwood (Act 1) — side") == "grelwood"


def test_xp_formula():
    assert xp.safe_range(1) == 3 and xp.safe_range(32) == 5
    assert xp.multiplier(30, 32) == 1.0
    assert 0 < xp.multiplier(30, 40) < 0.5
    assert xp.grade(1.0) == "good" and xp.grade(0.5) == "bad"
    assert "too high" in xp.verdict(30, 40)
    ok = [t for t, _a, m in xp.waystone_tiers(75) if m >= 0.999]
    assert ok and ok[0] <= 11 <= ok[-1]


def test_build_guide(store):
    g = BuildGuide(data.load_json("build.json"), store)
    early, late = g.for_level(5), g.for_level(30)
    assert early["levels"]["from"] == 1 and late["levels"]["from"] == 22
    assert g.next_campaign(early) is late
    d = g.diff(early, late)
    assert d.added and d.removed
    w = g.wanted("Gloves", late)
    assert w and "life" in w["fams"]
    g.mode = g.endgame_variants()[0]["id"]
    assert g.current(5) is g.endgame_variants()[0]


def test_build_priorities_and_slots():
    pr = priorities("<p>Gloves - flat damage, life, attack speed</p><p>Rings - life and resistances</p>")
    assert pr["gloves"]["fams"][:3] == ["flat", "life", "aspd"]
    assert "res" in pr["leftRing"]["fams"]
    assert slots_for_class("Two Hand Maces") == ["mainHand"]


def test_regex_builder(store):
    rx = RegexBuilder(data.load_json("vendor.json"), data.load_json("relics.json"), store)
    rx.apply_preset("Act 1")
    assert rx.active_preset() == "Act 1"
    s = rx.build()
    assert s.startswith('"') and "lacquered" in s and len(s) <= 250
    rx.apply_preset("Act 1")          # a second click removes the preset
    assert rx.build() == ""
    rx.set_text("excl", "quiver")
    assert rx.build() == '"!quiver"'
    rx.mode = "relic"
    rx.toggle_relic(0)
    rx.toggle_relic(1)
    assert rx.build().count('"') == 2
    rx.set_join("all")
    assert rx.build().count('"') == 4


def test_speedrun_timer(store):
    t = SpeedrunTimer(store)
    t.on_area("G1_town")
    t.start(0)
    t.run["start"] = 0
    t.on_area("G2_1", 60.0)          # act 1 in a minute (log time, s)
    assert t.run["act"] == 2 and t.run["splits"]["1"] == pytest.approx(60000, abs=1)
    t.on_area("G3_1", 150.0, quiet=True)
    t.on_area("G4_1", 200.0, quiet=True)
    t.on_area("MapCrypt", 300.0, quiet=True)
    assert t.run["end"] == pytest.approx(300000, abs=1) and t.pb["total"] == t.run["end"]
    assert act_of("G6_town") == 6 and act_of("MapX") is None
    assert fmt(3_723_450, cs=True) == "1:02:03.45" and fmt(-5000, signed=True) == "−0:05"


def test_logscan(tmp_path):
    p = tmp_path / "Client.txt"
    lines = ["2026/12/20 10:00:00 1 a [INFO Client 1] : Hero (Warrior) is now level 7",
             '2026/12/20 10:05:00 1 a [INFO Client 1] Generating level 9 area "G2_1" with seed 5',
             "2026/12/20 10:06:00 1 a [INFO Client 1] : Hero (Warrior) is now level 8",
             '2026/12/20 10:07:00 1 a [INFO Client 1] Generating level 9 area "G2_2" with seed 6']
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert logscan.last_level(p) == ("Hero", "Warrior", 8)
    since = line_time(lines[1])
    assert [a for _t, a, _l in logscan.areas_since(p, since)] == ["G2_2"]
