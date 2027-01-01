"""Trade Companion: trade notifications from Client.txt (as in PoE Overlay / MercuryTrade).

Incoming (@From) and outgoing (@To) trade messages turn into cards: player, item, price, stash tab and position, time.
The buttons send standard commands (/invite, /tradewith, /kick, /hideout, /whois) and configurable replies to the chat.
Everything is sent only on a user click.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from core.log_watcher import LevelUp, LogEvent, PlayerArea, Whisper

_NUM = r"[\d][\d.,]*"
RE_ITEM = re.compile(
    rf"^Hi, I would like to buy your (?P<item>.+?)(?: listed for (?P<amount>{_NUM}) (?P<currency>.+?))?"
    r" in (?P<league>.+?) \(stash tab \"(?P<tab>.*?)\"; position: left (?P<x>\d+), top (?P<y>\d+)\)(?P<offer>.*)$")
RE_ITEM_NOPOS = re.compile(
    rf"^Hi, I would like to buy your (?P<item>.+?) listed for (?P<amount>{_NUM}) (?P<currency>.+?)"
    r" in (?P<league>[^()]+?)\.?(?P<offer>(?: .*)?)$")
RE_BULK = re.compile(
    rf"^Hi, I'd like to buy your (?P<amount>{_NUM}) (?P<item>.+?) for my (?P<pamount>{_NUM}) (?P<pcurrency>.+?)"
    r" in (?P<league>[^.]+)(?:\.(?P<offer>.*))?$")

# the same messages from a buyer to a seller with the Russian client
RE_ITEM_RU = re.compile(
    rf"^Здравствуйте, хочу купить у вас (?P<item>.+?)(?: за (?P<amount>{_NUM}) (?P<currency>.+?))?"
    r" в лиге (?P<league>.+?) \(секция \"(?P<tab>.*?)\"; позиция: (?P<x>\d+) столбец, (?P<y>\d+) ряд\)(?P<offer>.*)$")
RE_BULK_RU = re.compile(
    rf"^Здравствуйте, хочу купить у вас (?P<amount>{_NUM}) (?P<item>.+?) за (?P<pamount>{_NUM}) (?P<pcurrency>.+?)"
    r" в лиге (?P<league>[^.]+)(?:\.(?P<offer>.*))?$")


@dataclass
class TradeNotification:
    incoming: bool
    player: str
    item: str
    price_amount: str = ""
    price_currency: str = ""
    league: str = ""
    tab: str = ""
    left: int | None = None
    top: int | None = None
    offer: str = ""
    raw: str = ""
    item_amount: str = ""            # for currency exchange: "10 Chaos Orb"
    created: float = field(default_factory=time.time)
    in_area: bool | None = None      # True: came to us, False: left
    collapsed: bool = False
    id: int = 0
    kick_armed: set = field(default_factory=set)   # buttons whose message has already been sent; the next click kicks

    @property
    def price(self) -> str:
        return f"{self.price_amount} {self.price_currency}".strip()

    @property
    def location(self) -> str:
        return f'{self.tab} @ {self.left}, {self.top}' if self.tab else ""

    def elapsed(self, now: float | None = None) -> str:
        s = int((now or time.time()) - self.created)
        if s < 60:
            return f"{s}s"
        if s < 3600:
            return f"{s // 60}m"
        return f"{s // 3600}h"

    def fill(self, template: str) -> str:
        return template.format(player=self.player, item=self.item, price=self.price, league=self.league)


def parse_trade(text: str, incoming: bool, player: str) -> TradeNotification | None:
    if m := RE_ITEM.match(text) or RE_ITEM_RU.match(text):
        return TradeNotification(incoming, player, m["item"], m["amount"] or "", (m["currency"] or "").strip(),
                                 m["league"], m["tab"], int(m["x"]), int(m["y"]), m["offer"].strip(), text)
    if m := RE_BULK.match(text) or RE_BULK_RU.match(text):
        return TradeNotification(incoming, player, m["item"], m["pamount"], m["pcurrency"].strip(), m["league"],
                                 offer=(m["offer"] or "").strip(), raw=text, item_amount=m["amount"])
    if m := RE_ITEM_NOPOS.match(text):
        return TradeNotification(incoming, player, m["item"], m["amount"], m["currency"].strip(), m["league"].strip(),
                                 offer=m["offer"].strip(), raw=text)
    return None


@dataclass
class TradeButton:
    label: str
    message: str                     # template: {player} {item} {price} {league}
    kick: bool = False               # kick from the party after the message (/kick)
    dismiss: bool = False            # close the notification


DEFAULT_INCOMING = [
    TradeButton("1 min", "@{player} 1 minute please"),
    TradeButton("Thanks", "@{player} Thank you, good luck & have fun!", kick=True, dismiss=True),
    TradeButton("Sold", "@{player} Sorry, my {item} is already sold", dismiss=True),
    TradeButton("Busy", "@{player} I'm busy right now, I will invite you when I'm done"),
]
DEFAULT_OUTGOING = [
    TradeButton("Thanks", "@{player} Thank you, good luck & have fun!", dismiss=True),
]


class TradeCompanion:
    """Notification storage + actions. on_change is called from the log thread; the UI subscribes through a Qt
    signal."""

    MAX = 10

    def __init__(self, chat: Callable[[str, bool], bool], own_name: Callable[[], str]):
        self.chat = chat                 # chat(text, submit) -> whether it was sent
        self.own_name = own_name
        self.items: list[TradeNotification] = []
        self.listeners: list[Callable[[], None]] = []
        self._lock = threading.Lock()
        self._next_id = 1

    def _changed(self) -> None:
        for cb in self.listeners:
            cb()

    def on_log_event(self, ev: LogEvent) -> None:
        if isinstance(ev, Whisper):
            n = parse_trade(ev.text, ev.incoming, ev.player)
            if n is None:
                return
            with self._lock:
                dup = next((o for o in self.items if o.player == n.player and o.raw == n.raw
                            and n.created - o.created < 30), None)
                if dup:
                    return
                n.id = self._next_id
                self._next_id += 1
                self.items.append(n)
                if len(self.items) > self.MAX:
                    self.items.pop(0)
            self._changed()
        elif isinstance(ev, PlayerArea):
            touched = False
            with self._lock:
                for n in self.items:
                    if n.player == ev.player:
                        n.in_area = ev.joined
                        touched = True
            if touched:
                self._changed()

    def dismiss(self, n: TradeNotification) -> None:
        with self._lock:
            if n in self.items:
                self.items.remove(n)
        self._changed()

    # --- button actions ---------------------------------------------------------------
    def invite(self, n): self.chat(f"/invite {n.player}", True)
    def trade(self, n): self.chat(f"/tradewith {n.player}", True)
    def kick(self, n): self.chat(f"/kick {n.player}", True)
    def visit_hideout(self, n): self.chat(f"/hideout {n.player}", True)
    def whois(self, n): self.chat(f"/whois {n.player}", True)
    def whisper(self, n): self.chat(f"@{n.player} ", False)

    def leave_party(self, n):
        me = self.own_name()
        if me:
            self.chat(f"/kick {me}", True)

    def ask_interested(self, n):
        self.chat(n.fill("@{player} Hi, are you still interested in my {item} listed for {price}?"), True)

    def repeat_whisper(self, n):
        self.chat(f"@{n.player} {n.raw}", True)

    def button(self, n: TradeNotification, b: TradeButton) -> None:
        """One click is one action in the game. For a button with kick, the first click sends the message and the
        button turns into "Kick"; the second click kicks from the party."""
        if b.kick and b.label in n.kick_armed:
            n.kick_armed.discard(b.label)
            (self.kick if n.incoming else self.leave_party)(n)
            if b.dismiss:
                self.dismiss(n)
            else:
                self._changed()
            return
        if not self.chat(n.fill(b.message), True):
            return
        if b.kick:
            n.kick_armed.add(b.label)
            self._changed()
        elif b.dismiss:
            self.dismiss(n)


class OwnCharacter:
    """Your own character's name (for "leave party" = /kick <self>): from the settings or from the lines "X (Class)
    is now level N" in Client.txt."""

    def __init__(self, configured: str = ""):
        self.name = configured

    def on_log_event(self, ev: LogEvent) -> None:
        if isinstance(ev, LevelUp) and not self.name:
            self.name = ev.character
