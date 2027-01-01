"""Campaign speedrun timer: splits by act from ``Client.txt`` (G1_… = act 1, G2_… = act 2…).

The timer does not start by itself: the player starts it (button or hotkey). After that it splits the acts on its own
and finishes on the first endgame map. Time is in ms; pauses do not count.
"""
from __future__ import annotations

import re
import time
from typing import Callable

from companion.store import Store

ACTS = 6
_ACT = re.compile(r"^G(\d+)_")


def now_ms() -> float:
    return time.time() * 1000


def act_of(area_id: str) -> int | None:
    m = _ACT.match(area_id or "")
    return int(m.group(1)) if m else None


def fmt(ms: float, signed: bool = False, cs: bool = False) -> str:
    neg, a = ms < 0, abs(ms)
    t = int(a // 1000)
    h, m, s = t // 3600, t % 3600 // 60, t % 60
    body = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
    if cs:
        body += f".{int(a % 1000 // 10):02d}"
    return (("−" if neg else "+") if signed else "") + body


class SpeedrunTimer:
    def __init__(self, store: Store, notify: Callable[[str, int], None] | None = None,
                 changed: Callable[[], None] | None = None):
        self.store = store
        self.notify = notify or (lambda _m, _ms: None)
        self.changed = changed or (lambda: None)
        self.run: dict | None = store.get("timer.run", None)
        self.pb: dict | None = store.get("timer.pb", None)
        self.best: dict[str, float] = dict(store.get("timer.best", {}) or {})
        self.seen_act: int | None = None
        # an abandoned run (silent for more than 12 hours and not paused)
        r = self.run
        if r and r.get("end") is None and not r.get("pausedAt") and r.get("last") \
                and now_ms() - r["last"] > 12 * 3600e3:
            self.run = None
            self.save()

    def save(self) -> None:
        self.store.set("timer.run", self.run)
        self.store.set("timer.pb", self.pb)
        self.store.set("timer.best", self.best)

    # --- time ----------------------------------------------------------------------------------
    def elapsed(self, t: float | None = None) -> float:
        r = self.run
        if not r:
            return 0.0
        if r.get("end") is not None:
            return r["end"]
        t = now_ms() if t is None else t
        at = r["pausedAt"] if r.get("pausedAt") else t
        return max(0.0, at - r["start"] - (r.get("paused") or 0))

    @property
    def running(self) -> bool:
        return bool(self.run) and self.run.get("end") is None

    @property
    def paused(self) -> bool:
        return self.running and bool(self.run.get("pausedAt"))

    # --- controls ------------------------------------------------------------------------------
    def start(self, t: float | None = None) -> None:
        act = self.seen_act or 1
        t = now_ms() if t is None else t
        self.run = {"start": t, "act": act, "splits": {}, "end": None, "char": None, "last": t,
                    "paused": 0, "pausedAt": None}
        self.save()
        self.changed()
        self.notify(f"⏱ Timer started — Act {act}", 2200)

    def reset(self) -> None:
        self.run = None
        self.save()
        self.changed()
        self.notify("⏱ Timer reset", 2200)

    def clear_pb(self) -> None:
        self.pb, self.best = None, {}
        self.save()
        self.changed()

    def toggle_pause(self) -> None:
        """Pause / resume; if nothing is running, start a run."""
        r = self.run
        if not self.running:
            self.start()
            return
        t = now_ms()
        if r.get("pausedAt"):
            r["paused"] = (r.get("paused") or 0) + (t - r["pausedAt"])
            r["pausedAt"] = None
            self.notify("▶ Timer resumed", 2200)
        else:
            r["pausedAt"] = t
            self.notify("⏸ Timer paused", 2200)
        self.save()
        self.changed()

    def _close_act(self, act: int, e: float) -> float:
        r = self.run
        r["splits"][str(act)] = e
        seg = e - (r["splits"].get(str(act - 1), 0) if act > 1 else 0)
        if not self.best.get(str(act)) or seg < self.best[str(act)]:
            self.best[str(act)] = seg
        return seg

    def advance(self, to_act: int, t: float, quiet: bool = False) -> None:
        r, e = self.run, self.elapsed(t)
        while r["act"] < to_act and r["act"] <= ACTS:
            seg = self._close_act(r["act"], e)
            if not quiet:
                self.notify(f"⏱ Act {r['act']} done in {fmt(seg)} — total {fmt(e)}", 4000)
            r["act"] += 1
        if r["act"] > ACTS:
            self.finish(t, quiet)
            return
        self.save()
        self.changed()

    def split(self) -> None:
        if self.running:
            self.advance(self.run["act"] + 1, now_ms())

    def finish(self, t: float | None = None, quiet: bool = False) -> None:
        r = self.run
        if not self.running:
            return
        t = now_ms() if t is None else t
        e = self.elapsed(t)
        if r["act"] <= ACTS and str(r["act"]) not in r["splits"]:
            self._close_act(r["act"], e)
        r["end"], r["pausedAt"] = e, None
        new_pb = e < 24 * 3600e3 and (not self.pb or e < self.pb["total"])
        if new_pb:
            self.pb = {"total": e, "splits": dict(r["splits"]), "char": r.get("char")}
        self.save()
        self.changed()
        if not quiet:
            self.notify(f"🏆 New personal best: {fmt(e)}" if new_pb else f"⏹ Finished in {fmt(e)}", 6000)

    # --- log events ----------------------------------------------------------------------------
    def on_area(self, area_id: str, log_time_s: float = 0.0, quiet: bool = False) -> None:
        log_ms = log_time_s * 1000 if log_time_s else 0.0
        # live events use the moment of arrival (fractions of a second); catching up uses whole seconds from the log
        t = now_ms() if (not quiet or not log_ms) else log_ms
        if not quiet and log_ms and abs(now_ms() - log_ms) > 3000:
            t = log_ms
        n = act_of(area_id)
        if n:
            self.seen_act = n
        if not self.running:
            return
        self.run["last"] = max(self.run.get("last") or 0, t)
        if n and n > self.run["act"]:
            self.advance(n, t, quiet)
        elif re.match(r"^Map", area_id or "", re.I) and self.run["act"] >= 4:
            self.finish(t, quiet)                   # first endgame map
        else:
            self.save()

    def on_level(self, character: str) -> None:
        if self.running and not self.run.get("char"):
            self.run["char"] = character
            self.save()

    # --- split table ---------------------------------------------------------------------------
    def rows(self) -> list[dict]:
        """Per act: segment, cumulative, delta to PB, flags cur/done/gold."""
        r, total, out = self.run, self.elapsed(), []
        for a in range(1, ACTS + 1):
            key = str(a)
            done = bool(r) and key in r["splits"]
            cur = self.running and r["act"] == a
            prev = (r["splits"].get(str(a - 1)) if a > 1 else 0) if r else None
            cum = r["splits"][key] if done else total if cur else None
            seg = cum - prev if cum is not None and prev is not None else None
            pbc = (self.pb or {}).get("splits", {}).get(key)
            delta = None
            if cum is not None and pbc is not None and (done or cum > pbc - 60000):
                delta = cum - pbc
            gold = done and seg is not None and self.best.get(key) and abs(seg - self.best[key]) < 1000
            out.append({"act": a, "seg": seg, "cum": cum, "pb": pbc, "delta": delta, "cur": cur,
                        "done": done, "gold": bool(gold)})
        return out

    def sum_of_best(self) -> float:
        return sum(self.best.values())
