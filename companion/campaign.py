"""Campaign route: where you are, what makes the character stronger in this zone, what was left behind.

It advances by itself from ``Client.txt``: "You have entered …" moves to the next stop of the route, NPC lines tick the
"Talk to …" steps, passive books and Spirit tick their own rewards. Optional content and permanent boss bonuses are
ticked only if the boss spoke in the zone: what was skipped stays visible as "possibly skipped".

The data is ``route.json`` (adapted from ExileXP, MIT): acts → zones → steps (``{npc:…}``, ``{boss:…}``, ``{loc:…}``,
``{item:…}`` in the text, rewards by kind).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable

from companion.store import Store

_MARK = re.compile(r"\{(\w+):([^}]+)\}")
RANK = {"perm": 0, "gem": 1, "item": 2, "unlock": 3}
KIND_ORDER = {"perm": 0, "gem": 1, "item": 2, "currency": 3, "unlock": 4}
ALERT_S = 180.0                       # "skipped in …" stays visible for 3 minutes


def norm(name: str) -> str:
    """"The Grelwood (Act 1) — side" → "grelwood": the zone name to compare with the log."""
    s = str(name).lower()
    s = re.sub(r"\s*\(.*?\)\s*", " ", s)
    s = re.sub(r"\s*—.*$", "", s)
    s = re.sub(r"^the\s+", "", s)
    s = re.sub(r"[^a-z0-9' ]", "", s)
    return s.strip()


def plain(text: str) -> str:
    """Step text without markup: "Talk to {npc:Renly}" → "Talk to Renly"."""
    return _MARK.sub(r"\2", text)


def names_in(text: str, kind: str) -> list[str]:
    return [norm(m.group(2)) for m in _MARK.finditer(text) if m.group(1) == kind]


def rank(task: dict) -> int:
    return min([9] + [RANK.get(r.get("kind"), 9) for r in task.get("rewards") or []])


@dataclass
class Zone:
    gi: int            # number in the overall list
    act: int
    data: dict

    @property
    def name(self) -> str:
        return self.data["name"]

    @property
    def tasks(self) -> list[dict]:
        return self.data.get("tasks") or []

    @property
    def tags(self) -> list[str]:
        return self.data.get("tags") or []

    @property
    def level(self) -> str:
        return str(self.data.get("level") or "")

    @property
    def town(self) -> bool:
        return "town" in self.tags


class Campaign:
    """notify(text, ms) shows a pop-up message; changed() redraws the interface."""

    def __init__(self, acts: list[dict], store: Store, notify: Callable[[str, int], None] | None = None,
                 changed: Callable[[], None] | None = None):
        self.acts = acts or []
        self.store = store
        self.notify = notify or (lambda _m, _ms: None)
        self.changed = changed or (lambda: None)
        self.flat: list[Zone] = []
        for ai, a in enumerate(self.acts):
            for z in a.get("zones") or []:
                self.flat.append(Zone(len(self.flat), ai, z))
        p = store.get("campaign", {}) or {}
        self.cur = min(int(p.get("cur", 0)), max(0, len(self.flat) - 1))
        self.done: dict[str, str | bool] = dict(p.get("done", {}))
        self.visited: set[int] = set(p.get("visited", []))
        self.passed: set[int] = set(p.get("passed", []))
        self.spoke: dict[int, set[str]] = {}        # who spoke in the zone (this session only)
        self.alert: tuple[int, float] | None = None  # (zone, time) for "skipped in …"

    # --- state -----------------------------------------------------------------------------
    def save(self) -> None:
        self.store.set("campaign", {"cur": self.cur, "done": self.done, "visited": sorted(self.visited),
                                    "passed": sorted(self.passed)})

    @property
    def zone(self) -> Zone | None:
        return self.flat[self.cur] if self.flat else None

    def next_zone(self, gi: int | None = None) -> Zone | None:
        i = (self.cur if gi is None else gi) + 1
        return self.flat[i] if i < len(self.flat) else None

    def act_label(self, ai: int) -> str:
        return self.acts[ai].get("label", f"Act {ai + 1}") if 0 <= ai < len(self.acts) else ""

    def active(self) -> bool:
        """A playthrough is under way: the log has moved along the route and the campaign is not finished."""
        return bool(self.visited) and self.cur < len(self.flat) - 1

    def reset(self) -> None:
        self.cur, self.done, self.visited, self.passed = 0, {}, set(), set()
        self.spoke, self.alert = {}, None
        self.save()
        self.changed()

    # --- log events ------------------------------------------------------------------------
    def heard(self, gi: int) -> set[str]:
        return self.spoke.setdefault(gi, set())

    def on_zone(self, name: str, catchup: bool = False) -> None:
        """The line "You have entered X.": pick the matching next stop."""
        n = norm(name)
        idx = [z.gi for z in self.flat if norm(z.name) == n]
        if not idx:          # side zone, hideout, maps: stay here, remember the visit
            self.heard(self.cur).add(n)
            return
        if self.cur in idx:
            return
        pick = next((i for i in idx if self.cur < i <= self.cur + 8), None)     # normal progress forward
        if pick is None and catchup:
            pick = next((i for i in idx if i > self.cur), idx[-1])
        if pick is None:     # going back (to town, for example): the nearest stop behind
            back = [i for i in idx if i < self.cur]
            pick = back[-1] if back else next((i for i in idx if i > self.cur), None)
        if pick is None:
            return
        self.visited.add(self.cur)
        if pick > self.cur:  # all zones you have been to that are now behind
            for gi in sorted(self.visited):
                if gi < pick:
                    self.leave_zone(gi)
        self.visited.add(pick)
        self.go(pick, auto=not catchup)

    def _proof_needed(self, t: dict) -> bool:
        return bool(t.get("optional")) or (rank(t) == 0 and bool(names_in(t["text"], "boss")))

    def _fought(self, gi: int, t: dict) -> bool:
        bosses, h = names_in(t["text"], "boss"), self.heard(gi)
        return (bool(bosses) and all(b in h for b in bosses)) or any(n in h for n in names_in(t["text"], "loc"))

    def leave_zone(self, gi: int) -> None:
        """Left the zone going forward: the story steps are behind. Optional steps and boss bonuses count only if the
        boss spoke (or the log has a reward line)."""
        z = self.flat[gi]
        self.mark([t["id"] for t in z.tasks if not self._proof_needed(t) or self._fought(gi, t)])
        if gi in self.passed:
            return
        self.passed.add(gi)
        self.save()
        left = self.missed_in(gi)
        if left:
            self.alert = (gi, time.time())
            self.notify(f"⚠ Skipped in {z.name}? " + " · ".join(self.reward_text(t) for t in left)
                        + " — tick it in the list if you did it", 7000)

    def on_npc(self, name: str) -> None:
        """"Renly: …" in the log → the step "Talk to {npc:Renly}" of this zone is done."""
        z = self.zone
        if z is None:
            return
        heard = self.heard(self.cur)
        heard.add(norm(name))
        pool = list(z.tasks)
        if z.town:           # in town, also the "return to town, talk to Una" steps from the act's zones
            here = norm(z.name)
            for x in self.flat:
                if x.gi != self.cur and x.act == z.act and x.gi in self.visited:
                    pool += [t for t in x.tasks
                             if here in names_in(t["text"], "loc") or re.search(r"\btown\b", t["text"], re.I)]
        for t in pool:
            npcs = names_in(t["text"], "npc")
            if (not self.done.get(t["id"]) and re.search(r"\b(talk|speak)\b", t["text"], re.I)
                    and "{boss:" not in t["text"] and npcs and all(n in heard for n in npcs)):
                self.mark([t["id"]], plain(t["text"]))
                return

    def on_reward(self, kind: str, amount: int) -> None:
        """"You have received 2 Passive Skill Points" / "+30 to Spirit" → the step with this reward: first in this
        zone, then in the nearest one behind (a book can be read later)."""
        pat = re.compile(r"Skill Points" if kind == "passive" else r"Spirit$")

        def has(t: dict) -> bool:
            return not self.done.get(t["id"]) and any(
                r.get("kind") == "perm" and pat.search(r.get("text", "")) for r in t.get("rewards") or [])

        z = self.zone
        if z is None:
            return
        ahead = sorted((gi for gi in self.visited if gi > self.cur and self.flat[gi].act == z.act),
                       reverse=True) if z.town else []
        for gi in ahead + list(range(self.cur, -1, -1)):
            t = next((t for t in self.flat[gi].tasks if has(t)), None)
            if t:
                what = "Passive Skill Points" if kind == "passive" else "Spirit"
                self.mark([t["id"]], f"+{amount} {what} — {self.flat[gi].name}")
                return

    # --- ticks --------------------------------------------------------------------------------
    def mark(self, ids: list[str], why: str = "") -> int:
        add = [i for i in ids if not self.done.get(i)]
        for i in add:
            self.done[i] = "auto"
        if add:
            self.save()
            self.changed()
            if why:
                self.notify("✓ " + why, 2200)
        return len(add)

    def toggle(self, task_id: str) -> None:
        if self.done.get(task_id):
            del self.done[task_id]
        else:
            self.done[task_id] = True
        self.save()
        self.changed()

    def go(self, gi: int, auto: bool = False) -> None:
        if not self.flat:
            return
        self.cur = max(0, min(len(self.flat) - 1, gi))
        self.save()
        self.changed()
        if auto:
            here = [t for t in self.missed_in(self.cur) if rank(t) == 0]
            msg = "▶ " + self.flat[self.cur].name
            if here:
                msg += " · ★ " + " · ".join(self.reward_text(t) for t in here)
            self.notify(msg, 5000 if here else 2200)

    def step(self, d: int) -> None:
        self.go(self.cur + d)

    # --- what to show -----------------------------------------------------------------------
    def zone_is_done(self, gi: int) -> bool:
        z = self.flat[gi]
        return gi < self.cur or (bool(z.tasks) and all(self.done.get(t["id"]) for t in z.tasks))

    @staticmethod
    def zone_power(z: Zone) -> str:
        kinds = {r.get("kind") for t in z.tasks for r in t.get("rewards") or []}
        return "perm" if "perm" in kinds else "loot" if kinds else ""

    def missed_in(self, gi: int) -> list[dict]:
        """Unticked power-ups of the zone: permanent bonuses first, then gems (rings and the like are noise)."""
        tasks = [t for t in self.flat[gi].tasks if not self.done.get(t["id"]) and rank(t) <= 1]
        return sorted(tasks, key=rank)

    def missed_all(self) -> list[tuple[int, list[dict]]]:
        out = []
        for gi in sorted(self.passed):
            if gi != self.cur:
                m = self.missed_in(gi)
                if m:
                    out.append((gi, m))
        return out

    def recent_alert(self) -> list[dict]:
        if self.alert and time.time() - self.alert[1] < ALERT_S:
            return self.missed_in(self.alert[0])
        return []

    @staticmethod
    def reward_text(t: dict) -> str:
        r = ", ".join(plain(x["text"]) for x in t.get("rewards") or [] if x.get("kind") != "currency")
        boss = re.search(r"\{boss:([^}]+)\}", t["text"])
        who = boss.group(1) if boss else plain(t["text"])
        if len(who) > 28:
            who = who[:27] + "…"
        return f"{r} ({who})"

    @staticmethod
    def power_tasks(z: Zone) -> list[dict]:
        tasks = [t for t in z.tasks if t.get("rewards")]
        return sorted(tasks, key=lambda t: min(KIND_ORDER.get(r.get("kind"), 9) for r in t["rewards"]))

    @staticmethod
    def route_tasks(z: Zone) -> list[dict]:
        """Steps in game order; only optional power-ups live separately, in the list above."""
        return [t for t in z.tasks if not (t.get("rewards") and t.get("optional"))]

    def next_step(self) -> dict | None:
        z = self.zone
        if z is None:
            return None
        open_ = [t for t in z.tasks if not self.done.get(t["id"])]
        return next((t for t in open_ if not t.get("optional")), open_[0] if open_ else None)

    def act_summary(self, ai: int) -> list[str]:
        """All permanent bonuses of the act: "+4 Passive Skill Points", "+30 Spirit", …"""
        sums: dict[tuple[str, str], int] = {}
        other: list[str] = []
        for z in self.acts[ai].get("zones") or []:
            for t in z.get("tasks") or []:
                for r in t.get("rewards") or []:
                    if r.get("kind") != "perm" or "(alt)" in r["text"]:
                        continue
                    m = re.match(r"^\+(\d+)(%?) (.+?)(?: \(.*\))?$", r["text"])
                    if m:
                        k = (m.group(2), m.group(3))
                        sums[k] = sums.get(k, 0) + int(m.group(1))
                    elif r["text"] not in other:
                        other.append(r["text"])

        def order(k: tuple[str, str]) -> int:
            lab = k[1]
            return 0 if "Skill Points" in lab else 1 if "Spirit" in lab else 2 if "Life" in lab else 3

        return [f"+{v}{k[0]} {k[1]}" for k, v in sorted(sums.items(), key=lambda kv: order(kv[0]))] + other
