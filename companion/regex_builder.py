"""Builder of the search string for vendors, the stash and relics (the game's limit is 250 characters).

vendor.json: button groups (``single`` means one per group) and presets by act ("Group|Button"); relics.json: relic
modifiers with sizes. A preset replaces the picked buttons; your own terms and exclusions stay.
"""
from __future__ import annotations

import re

from companion.store import Store

LIMIT = 250
_KEY = re.compile(r"^\d+:\d+$")


class RegexBuilder:
    def __init__(self, vendor: dict | None, relics: list | None, store: Store):
        self.vendor = vendor or {"groups": [], "presets": {}}
        self.relics = relics or []
        self.store = store
        sel = store.get("regex", None) or {}
        self.mode: str = sel.get("mode", "vendor")
        self.sv: dict = dict(sel.get("vendor", {}))     # "gi:oi" -> True, custom, excl
        self.sr: dict = dict(sel.get("relic", {}))      # "i" -> True, _join: any|all

    def save(self) -> None:
        self.store.set("regex", {"mode": self.mode, "vendor": self.sv, "relic": self.sr})

    @property
    def groups(self) -> list[dict]:
        return self.vendor.get("groups") or []

    @property
    def presets(self) -> list[str]:
        return list((self.vendor.get("presets") or {}).keys())

    # --- vendor buttons ------------------------------------------------------------------------
    def preset_keys(self, name: str) -> list[str]:
        out = []
        for ref in (self.vendor.get("presets") or {}).get(name, []):
            gn, _, label = ref.partition("|")
            gi = next((i for i, g in enumerate(self.groups) if g["name"] == gn), -1)
            if gi < 0:
                continue
            oi = next((i for i, o in enumerate(self.groups[gi]["options"]) if o["label"] == label), -1)
            if oi >= 0:
                out.append(f"{gi}:{oi}")
        return out

    def _picked(self) -> list[str]:
        return sorted(k for k, v in self.sv.items() if _KEY.match(k) and v)

    def active_preset(self) -> str | None:
        cur = self._picked()
        if not cur:
            return None
        return next((n for n in self.presets if sorted(self.preset_keys(n)) == cur), None)

    def apply_preset(self, name: str) -> None:
        was = self.active_preset()
        for k in [k for k in self.sv if _KEY.match(k)]:
            del self.sv[k]
        if was != name:
            for k in self.preset_keys(name):
                self.sv[k] = True
        self.save()

    def toggle_option(self, gi: int, oi: int) -> None:
        k = f"{gi}:{oi}"
        if self.groups[gi].get("type") == "single":
            for x in [x for x in self.sv if x.startswith(f"{gi}:") and x != k]:
                del self.sv[x]
        if self.sv.get(k):
            del self.sv[k]
        else:
            self.sv[k] = True
        self.save()

    def is_on(self, gi: int, oi: int) -> bool:
        return bool(self.sv.get(f"{gi}:{oi}"))

    def set_text(self, key: str, value: str) -> None:      # custom | excl
        self.sv[key] = value
        self.save()

    # --- relics -------------------------------------------------------------------------------
    def toggle_relic(self, i: int) -> None:
        k = str(i)
        if self.sr.get(k):
            del self.sr[k]
        else:
            self.sr[k] = True
        self.save()

    def relic_on(self, i: int) -> bool:
        return bool(self.sr.get(str(i)))

    def set_join(self, join: str) -> None:
        self.sr["_join"] = join
        self.save()

    # --- string -------------------------------------------------------------------------------
    def clear(self) -> None:
        if self.mode == "vendor":
            self.sv = {}
        else:
            self.sr = {}
        self.save()

    def build(self) -> str:
        if self.mode == "vendor":
            parts = []
            for k in sorted(self._picked(), key=lambda x: tuple(map(int, x.split(":")))):
                gi, oi = map(int, k.split(":"))
                try:
                    parts.append(self.groups[gi]["options"][oi]["re"])
                except (IndexError, KeyError):
                    continue
            parts += [p.strip() for p in str(self.sv.get("custom", "")).split("|") if p.strip()]
            uniq = list(dict.fromkeys(parts))
            s = f'"{"|".join(uniq)}"' if uniq else ""
            ex = [x.strip() for x in str(self.sv.get("excl", "")).split("|") if x.strip()]
            if ex:
                s = f'"!{"|".join(ex)}"' + (" " + s if s else "")
            return s
        picks = [m["re"] for i, m in enumerate(self.relics) if self.relic_on(i)]
        if not picks:
            return ""
        if self.sr.get("_join") == "all":
            return " ".join(f'"{p}"' for p in picks)
        return f'"{"|".join(picks)}"'
