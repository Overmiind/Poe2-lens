"""Interface numbers: gold, stack size.

OCR swallows repeated digits ("4,621,117" -> "462117"), and being off by a digit is hard to notice. So the number is
first cut into separate digits: spread apart, they are read more reliably, and the answer is accepted only if it has as
many digits as were cut out. Otherwise None: unknown is better than wrong.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from core.geometry import Rect
from vision.ocr_engine import OcrEngine, Prep, luminance_max

UPSCALE = 4                 # digits ~11 px high are cut after enlarging: neighbours stop touching
GLYPH_H = 44                # digit height on the picture for OCR
_LETTERS = str.maketrans("lIi|!OoQDSBZzgq", "111110000582299")


def split_digits(gray: np.ndarray, thr: float | None = None) -> list[Rect]:
    """Rectangles of the digits of a light number from left to right. Commas and dots are smaller and are dropped."""
    if thr is None:
        thr, mask = cv2.threshold(gray, 0, 1, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    else:
        mask = (gray > thr).astype(np.uint8)
    _, _, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    boxes = [Rect(int(x), int(y), int(w), int(h)) for x, y, w, h, _ in st[1:]]
    # the frame around the number and anything cut by the edge of the crop are not digits
    h, w = gray.shape
    boxes = [b for b in boxes if b.x > 0 and b.x2 < w and b.y > 0 and b.y2 < h and b.w < 1.6 * b.h]
    if not boxes:
        return []
    tall = max(b.h for b in boxes)
    return sorted((b for b in boxes if b.h >= 0.6 * tall), key=lambda b: b.x)


def spread(gray: np.ndarray, boxes: list[Rect]) -> np.ndarray:
    """The same digits, but with wide gaps and on an even background (dark on white)."""
    y1, y2 = min(b.y for b in boxes), max(b.y2 for b in boxes)
    k = GLYPH_H / (y2 - y1)
    gap = int(GLYPH_H * 0.45)
    lo, hi = float(np.percentile(gray, 20)), float(gray[y1:y2].max())
    parts = [np.full((GLYPH_H, gap), 255, np.uint8)]
    for b in boxes:
        g = gray[y1:y2, max(0, b.x - 1):b.x2 + 1].astype(np.float32)
        g = 255 - np.clip((g - lo) / max(1.0, hi - lo), 0, 1) * 255
        parts += [cv2.resize(g.astype(np.uint8), (max(3, int(round(g.shape[1] * k))), GLYPH_H),
                             interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC), parts[0]]
    return cv2.copyMakeBorder(np.hstack(parts), 14, 14, 0, 0, cv2.BORDER_CONSTANT, value=255)


def read_glyphs(ocr: OcrEngine, gray: np.ndarray, boxes: list[Rect]) -> int | None:
    """The number from the digits cut out; None: OCR returned a different number of digits than there are on the
    screen."""
    line = spread(gray, boxes)
    for scale in (1.0, 1.4, 0.75):
        text = "".join(ocr.read_text(line, Prep.DARK, scale=scale, line=True).split())
        digits = text.translate(_LETTERS).replace(",", "").replace(".", "")
        if len(digits) == len(boxes) and digits.isdigit():
            return int(digits)
    return None


def read_number(ocr: OcrEngine, img: np.ndarray, max_digits: int = 10) -> int | None:
    """A light number on a dark background; None: it could not be read with confidence."""
    if img.size == 0:
        return None
    gray = cv2.resize(luminance_max(img), None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_CUBIC)
    boxes = split_digits(gray)
    return read_glyphs(ocr, gray, boxes) if 0 < len(boxes) <= max_digits else None


# --- digits on an item cell ---------------------------------------------------
WHITE = 135                 # the darkest channel of white digits (from ~150 when something else dims the screen)
CANON = 104                 # a cell is scaled to this size to be compared with the digit samples
PAD = 3                     # dark outline around the digit on a sample


class StackReader:
    """Stack size: white digits with a dark outline in the top left corner of the cell.

    The font and the place of the digits in the game are constant, so they are compared with the samples
    ``assets/templates/digits/<digit>.png`` (taken from real screens) instead of being read by OCR: on a colourful
    icon it mistakes glare for digits and loses single digits."""

    MIN_FIRST = 0.80
    MIN_SCORE = 0.72
    SURE = 0.90
    DOUBT = 0.66               # looks like one more digit, but not for sure: the number was not read
    SCALES = (1.0, 1.08, 1.16)      # at 1440p the digits are larger relative to the cell than at 1080p

    def __init__(self, digits_dir: Path):
        self._glyphs: list[list[tuple[str, np.ndarray, np.ndarray]]] = [[] for _ in self.SCALES]
        for p in sorted(digits_dir.glob("[0-9].png")):
            sample = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
            for bank, k in zip(self._glyphs, self.SCALES):
                t = cv2.resize(sample, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC).astype(np.float32)
                # the digit and its outline are compared; further on it is already the icon
                mask = cv2.dilate((t > 110).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(np.float32)
                bank.append((p.stem, t, mask))

    @staticmethod
    def _best(bank: list, g: np.ndarray, x1: int, x2: int) -> tuple[float, str, int]:
        """The best digit that starts between x1 and x2: (similarity, digit, where it ends)."""
        best = (0.0, "", 0)
        for ch, t, mask in bank:
            h, w = t.shape
            area = g[2:h + 14, max(0, x1 - PAD):x2 - PAD + w]
            if area.shape[0] < h or area.shape[1] < w:
                continue
            r = cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED, mask=mask)
            r[~np.isfinite(r)] = 0
            _, score, _, (x, _y) = cv2.minMaxLoc(r)
            if score > best[0]:
                best = (float(score), ch, max(0, x1 - PAD) + x + w - PAD)
        return best

    def read(self, cell_img: np.ndarray) -> tuple[int, bool]:
        """(stack size, whether it was read). No digits means 1 piece; if there are digits but they were not read,
        the count is unknown and no total may be shown."""
        if cell_img.size == 0:
            return 1, True
        g = cv2.resize(cell_img[:, :, :3], (CANON, CANON), interpolation=cv2.INTER_CUBIC).min(axis=2).astype(np.float32)
        x1, x2 = int(CANON * 0.07), int(CANON * 0.2)
        if (g[:int(CANON * 0.38), x1:x2 + 8] > WHITE).sum() < 20:
            return 1, True                         # the corner is empty: there is nothing to compare
        # the wrong scale loses the last digits, so trust the longest number first and then the most similar one
        text, weakest, end = max((self._scan(bank, g, x1, x2) for bank in self._glyphs),
                                 key=lambda r: (len(r[0]), r[1]))
        if not text:
            return 1, not self._looks_like_digit(g, x1, x2, 0.4)
        cut = weakest < self.SURE and self._looks_like_digit(g, end, end + int(CANON * 0.05), 0.17)
        if weakest < self.MIN_SCORE or text[0] == "0" or cut:
            return 1, False
        return int(text), True

    def _scan(self, bank: list, g: np.ndarray, x1: int, x2: int) -> tuple[str, float, int]:
        """The number from left to right at one scale, the similarity of its worst digit and where it ends."""
        text, weakest = "", 1.0
        while len(text) < 4:
            score, ch, end = self._best(bank, g, x1, x2)
            if score < (self.DOUBT if text else self.MIN_FIRST):
                break
            text, weakest, x1, x2 = text + ch, min(weakest, score), end - 1, end + int(CANON * 0.07)
        return text, weakest, x1

    @staticmethod
    def _looks_like_digit(g: np.ndarray, x1: int, x2: int, max_w: float) -> bool:
        """Between x1 and x2 there starts a white spot as tall as a digit, a different font for example."""
        mask = (g[:int(CANON * 0.38), :int(CANON * 0.5)] > WHITE).astype(np.uint8)
        _, _, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        return any(0.15 * CANON <= h <= 0.24 * CANON and x1 <= x <= x2 and 0.05 * CANON <= y <= 0.15 * CANON
                   for x, y, w, h, _ in st[1:] if w <= max_w * CANON)


def _white(img: np.ndarray) -> np.ndarray:
    return cv2.resize(img.min(axis=2), None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_CUBIC)


def read_tier(cell_img: np.ndarray, cell: float) -> int | None:
    """The Roman numeral in the bottom right corner: II is "Greater", III is "Perfect", none is 1. None: there is
    something white in the corner, but it is neither II nor III."""
    h, w = cell_img.shape[:2]
    corner = cell_img[int(h * 0.66):int(h * 0.95), int(w * 0.5):int(w * 0.98)]
    if corner.size == 0:
        return None
    k = cell * UPSCALE
    mask = (_white(corner) > WHITE).astype(np.uint8)
    # the serifs of neighbouring strokes touch, so the strokes are counted at mid-height
    _, _, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    bars = 0
    for x, y, bw, bh, _ in st[1:]:
        if not 0.13 * k <= bh <= 0.27 * k:
            continue
        mid = mask[y + int(bh * 0.35):y + int(bh * 0.65), x:x + bw].mean(axis=0) > 0.5
        runs = np.flatnonzero(np.diff(np.concatenate(([0], mid.astype(np.int8), [0]))))
        widths = runs[1::2] - runs[::2]
        if len(widths) == 0 or widths.max() > 0.08 * k:
            return None
        bars += len(widths)
    return {0: 1, 2: 2, 3: 3}.get(bars)
