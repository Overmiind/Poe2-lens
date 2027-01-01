"""Well of Souls: how good each of the three offered desecrated modifiers is.

1. The window is found by the gold "The Well of Souls" plate; the modifier panel is at a constant distance below it and
   is measured in fractions of the plate width. A modifier is one or two adjacent rows.
2. The row text (OCR) is matched with poe2db modifiers, the same ones the craft calculator uses.
3. To the right of the row there is a label: "Amanamu · 8–16" (the modifier comes only from desecration) or "T7 of 8 ·
   9–12" (a regular modifier and its tier). The better the value, the brighter the label.

The window does not say which item is being desecrated. But not every modifier occurs on every item: only the classes
that can have all the rows read remain. If the tier differs between them, it says "T6–7".
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Callable

from rapidfuzz import fuzz, process

from core.geometry import Rect
from modules.base import ModuleContext, Tick, VisionModule
from pricing import ru_client
from pricing.craft_data import CraftClass, template, text_ranges
from ui.draw_items import Badge, DrawItem, ModuleOutput
from vision.detectors import find_gold_plates, text_lines, trim_plate
from vision.ocr_engine import OcrEngine, Prep

log = logging.getLogger(__name__)

_NUM = re.compile(r"\d+(?:\.\d+)?")
_FAKE_ZERO = re.compile(r"(?<![\d.])0(?=[a-z])|(?<=[a-z])0(?![\d.])", re.I)      # "0F" is "OF", not a number


@dataclass(frozen=True, slots=True)
class Offer:
    """A modifier on one item class."""

    cls: str
    lord: str                                     # "Amanamu" … or "" for a regular modifier
    tiers: tuple[tuple[tuple[float, float], ...], ...]      # value ranges of each tier, from weak to strong


@dataclass(frozen=True, slots=True)
class Verdict:
    text: str
    good: bool = False                            # a lord or the top tiers
    weak: bool = False


def squash(text: str) -> str:
    """Letters of the template without numbers and spaces: OCR loses spaces and mixes up the case."""
    return re.sub(r"[^a-z]", "", text.lower())


def index(classes: dict[str, CraftClass]) -> dict[str, list[Offer]]:
    """Modifier letters -> where it occurs."""
    out: dict[str, list[Offer]] = {}
    for name, c in classes.items():
        for line in c.lines:
            if not line.guaranteed_only:
                tiers = tuple(tuple(t.ranges) for t in line.tiers if t.weight > 0)
                out.setdefault(squash(line.template), []).append(Offer(name, "", tiers))
        for _side, lord, text in c.desecrated:
            out.setdefault(squash(template(text)), []).append(Offer(name, lord, (tuple(text_ranges(text)),)))
    return out


def _fits(values: list[float], ranges: tuple[tuple[float, float], ...]) -> bool:
    return len(values) == len(ranges) and all(lo - 1e-6 <= v <= hi + 1e-6 for v, (lo, hi) in zip(values, ranges))


def _span(ranges) -> str:
    return " / ".join(f"{lo:g}–{hi:g}" if lo != hi else f"{lo:g}" for lo, hi in ranges)


def judge(texts: list[str], idx: dict[str, list[Offer]], cutoff: float = 88) -> list[Verdict | None]:
    """A rating for every row; None: the row is empty or the modifier was not recognized."""
    found: list[tuple[list[float], list[Offer]] | None] = []
    for t in texts:
        key = squash(t)
        m = process.extractOne(key, list(idx), scorer=fuzz.ratio, score_cutoff=cutoff) if len(key) >= 6 else None
        found.append(([float(v) for v in _NUM.findall(_FAKE_ZERO.sub("O", t))], idx[m[0]]) if m else None)
    classes = [{o.cls for o in offers} for _, offers in filter(None, found)]
    common = set.intersection(*classes) if classes else set()
    out: list[Verdict | None] = []
    for f in found:
        if f is None:
            out.append(None)
            continue
        values, offers = f
        fit = [o for o in offers if o.cls in common] or offers
        lords = [(o, r) for o in fit if o.lord for r in o.tiers if _fits(values, r)]
        # a regular modifier can have the same text: desecration takes precedence
        if lords:
            o, r = lords[0]
            out.append(Verdict(f"{o.lord} · {_span(r)}" if r else o.lord, good=True))
            continue
        hits = {(len(o.tiers) - i, len(o.tiers), r) for o in fit if not o.lord
                for i, r in enumerate(o.tiers) if _fits(values, r)}
        # the modifier was recognized but the number was misread: do not make up a tier
        if not hits:
            out.append(Verdict("?", weak=True))
            continue
        tiers, totals = sorted({h[0] for h in hits}), sorted({h[1] for h in hits})
        ranges = {h[2] for h in hits}
        label = f"T{tiers[0]}" + (f"–{tiers[-1]}" if len(tiers) > 1 else "") + (f" of {totals[0]}" if len(totals) == 1 else "")
        span = f" · {_span(next(iter(ranges)))}" if len(ranges) == 1 and next(iter(ranges)) else ""
        out.append(Verdict(label + span, good=tiers[-1] <= 2, weak=tiers[0] >= 4))
    return out


class WellOfSoulsModule(VisionModule):
    name = "well_of_souls"
    setting = "enable_well"
    on_demand = True
    hint_text = "Press {key} to see the modifier tiers"
    TITLES = ("wellofsouls", "колодецдуш")
    # top and bottom of the panel below the centre of the plate, in plate widths
    PANEL = (1.50, 2.82)
    HALF_W, RIGHT = 1.36, 1.46                    # half the panel width; the label goes to the right of it
    MAX_MODS = 3

    def __init__(self, ctx: ModuleContext, classes: Callable[[], dict[str, CraftClass]]):
        super().__init__(ctx)
        s = ctx.settings
        self.idle_interval = 1.0 / max(0.5, s.idle_fps)
        self.active_interval = 1.0 / max(1.0, s.active_fps)
        self.classes = classes
        self._index: tuple[dict | None, dict[str, list[Offer]]] = (None, {})
        self._title: tuple[bytes, Rect | None] = (b"", None)
        self._rows: tuple[bytes, list[DrawItem]] = (b"", [])
        self._had_output = False

    def _mods(self) -> dict[str, list[Offer]]:
        classes = self.classes()
        if classes is not self._index[0]:
            self._index = (classes, index(classes))
        return self._index[1]

    def locate(self, tick: Tick) -> Rect | None:
        band = tick.grab(self.roi(tick, "well_title"))
        if band is None:
            return None
        key = OcrEngine.image_key(band.image, "well-title")
        if key == self._title[0]:
            return self._title[1]
        found = None
        for r in find_gold_plates(band.image, tick.scaler.scale * tick.scaler.ui_scale):
            r = trim_plate(band.image, r)
            text = self.ctx.ocr.read_text(r.crop(band.image), Prep.DARK, scale=48 / max(1, r.h), line=True)
            title = re.sub(r"\W", "", text.lower())
            if len(title) >= 8 and any(fuzz.partial_ratio(t, title) >= 80 for t in self.TITLES):
                found = r.translate(band.origin.x, band.origin.y)
                break
        self._title = (key, found)
        return found

    def hint_place(self, tick: Tick) -> tuple[int, int, str] | None:
        plate = self.locate(tick)
        return (plate.x + plate.w // 2, plate.y2 + tick.scaler.px(10), "center-top") if plate else None

    def process(self, tick: Tick) -> ModuleOutput | None:
        plate = self.locate(tick)
        self.active = plate is not None
        items: list[DrawItem] = []
        self.debug_rect(items, self.roi(tick, "well_title"), f"well title: {'OPEN' if plate else '-'}")
        if plate is None:
            if self._had_output or self.ctx.debug:
                self._had_output = False
                return self.output(items)
            return None
        w, (cx, cy) = plate.w, plate.center
        panel = Rect.from_xyxy(cx - self.HALF_W * w, cy + self.PANEL[0] * w, cx + self.HALF_W * w, cy + self.PANEL[1] * w)
        frame, pf = tick.grab(panel), tick.grab(plate)
        if frame is None:
            return None
        self.debug_rect(items, panel, "well mods")
        mods = self._mods()
        key = OcrEngine.image_key(frame.image, f"well{id(mods)}")
        if key != self._rows[0]:
            offers = self._read(frame.image)
            verdicts = judge([t for _, t in offers], mods) if mods else [None] * len(offers)
            log.info("Well of Souls: %s", " | ".join(f"{t!r} -> {v.text if v else '-'}" for (_, t), v in zip(offers, verdicts)))
            px = max(11, int(w * 0.082))
            self._rows = (key, [Badge(int(cx + self.RIGHT * w), frame.origin.y + y, v.text, "none", "left-center", px,
                                      highlight=v.good, dim=v.weak) for (y, _), v in zip(offers, verdicts) if v])
        items.extend(self._rows[1])
        self._had_output = True
        return self.output(items, marks=self.marks(pf, [plate]))

    def _read(self, img) -> list[tuple[int, str]]:
        """(vertical centre, text) of every modifier. We split the rows ourselves: the OCR detector is many times
        slower than reading."""
        groups: list[list[tuple[Rect, str]]] = []
        for rect, line in text_lines(img):
            text = self.ctx.ocr.read_text(line, Prep.GRAY, scale=max(1.0, 48 / line.shape[0]), line=True).replace("\n", " ")
            if sum(ch.isalpha() for ch in text) < 3:
                continue                          # cracks and glare on the panel
            if groups and rect.y - groups[-1][-1][0].y2 < rect.h:
                groups[-1].append((rect, text))
            else:
                groups.append([(rect, text)])
        return [((g[0][0].y + g[-1][0].y2) // 2, ru_client.mod_line(" ".join(t for _, t in g))) for g in groups[:self.MAX_MODS]]
