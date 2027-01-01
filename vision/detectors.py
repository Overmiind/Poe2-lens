"""CV detectors without OCR: list rows, the tooltip frame, items in a grid, the experience bar.

All functions take a BGR crop and return rectangles in its coordinates. The thresholds were chosen for the dark theme of
the PoE2 UI; parameters that depend on the resolution are passed in already scaled (through ``UIScaler.px``).
"""
from __future__ import annotations

import cv2
import numpy as np

from core.geometry import Rect
from vision.ocr_engine import luminance_max


def same_picture(a: np.ndarray, b: np.ndarray, cutoff: float = 0.8) -> bool:
    """The same picture in the same place. Overall brightness does not matter: the row under the cursor is
    highlighted."""
    if a.shape != b.shape or a.size == 0:
        return False
    a, b = (cv2.cvtColor(i, cv2.COLOR_BGR2GRAY).astype(np.float32) for i in (a, b))
    a, b = a - a.mean(), b - b.mean()
    norm = float(np.linalg.norm(a) * np.linalg.norm(b))
    return norm > 0 and float((a * b).sum()) / norm >= cutoff


# --- rows of light text (tooltips) -------------------------------------------
def segment_rows(img: np.ndarray, min_h: int, max_h: int, text_thr: int = 120,
                 min_fill: float = 0.004, merge_gap: int = 4) -> list[Rect]:
    """Horizontal projection of bright (text) pixels -> row bands.

    min_fill is the minimum share of bright pixels in a scan line for it to count as text. Bands separated by a gap <
    merge_gap are joined (subscript/superscript parts of the font).
    """
    g = luminance_max(img)
    mask = (g >= text_thr).astype(np.uint8)
    # remove single pixels of the background texture
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    # vertical lines (window/tooltip frames) are in every scan line and would join all the bands into one: drop the
    # columns that are lit almost over the whole height
    if mask.shape[0] > 8:
        mask[:, mask.mean(axis=0) > 0.8] = 0
    profile = mask.mean(axis=1)
    on = profile > min_fill
    bands: list[list[int]] = []
    y = 0
    n = len(on)
    while y < n:
        if on[y]:
            start = y
            while y < n and on[y]:
                y += 1
            if bands and start - bands[-1][1] < merge_gap:
                bands[-1][1] = y
            else:
                bands.append([start, y])
        y += 1
    rows: list[Rect] = []
    for y1, y2 in bands:
        h = y2 - y1
        if h < min_h or h > max_h:
            continue
        cols = np.where(mask[y1:y2].any(axis=0))[0]
        if cols.size == 0:
            continue
        rows.append(Rect(int(cols[0]), y1, int(cols[-1] - cols[0] + 1), h))
    return rows


def text_lines(img: np.ndarray) -> list[tuple[Rect, np.ndarray]]:
    """Rows of light text on a dark panel, from top to bottom: (place, crop around the text). Underlines of keywords
    are painted over with the background: OCR takes them for letters."""
    g = luminance_max(img)
    h, w = g.shape
    if h < 12 or w < 12:
        return []
    mask = (g > 110).astype(np.uint8)
    rules = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((1, max(12, w // 28)), np.uint8))
    rules = cv2.dilate(rules, np.ones((3, 3), np.uint8))
    clean = img.copy()
    clean[rules > 0] = np.median(img.reshape(-1, img.shape[-1]), axis=0)
    mask[rules > 0] = 0
    out = []
    for r in segment_rows(clean, max(5, w // 100), w // 16, text_thr=110, min_fill=0.004, merge_gap=max(1, w // 300)):
        cols = np.flatnonzero(mask[r.y:r.y2].any(axis=0))
        if cols.size and cols[-1] - cols[0] > r.h:
            pad = max(2, r.h // 3)
            box = Rect(int(cols[0]) - pad, r.y - pad, int(cols[-1] - cols[0]) + 2 * pad, r.h + 2 * pad)
            out.append((r, box.crop(clean)))
    return out


# --- list rows (Expedition) -------------------------------------------------
def segment_dark_rows(img: np.ndarray, scale: float) -> list[Rect]:
    """Rows of "Runeshape Combinations": dark names on light parchment plates, aligned to the right edge; on the left
    there are runes (also dark). scale is pixels per 1080p pixel.

    Bands are searched for in the right third of the list, where there are no runes; the start of the name is the
    first wide gap when moving from right to left. The thresholds were checked on 49 real screenshots of the window
    (720p–2160p)."""
    px = lambda v: max(1, int(round(v * scale)))  # noqa: E731
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    h, w = g.shape
    if h < px(12) or w < px(120):
        return []
    # the background around the letters: closing erases thin dark strokes; the ink is noticeably darker than it
    k = px(11) | 1
    paper = cv2.morphologyEx(g, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    ink = ((paper.astype(np.int16) - g > 55) & (paper > 115)).astype(np.uint8)
    # long horizontal strokes are plate edges, not letters
    edges = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, px(20)), np.uint8))
    ink[cv2.dilate(edges, np.ones((3, 3), np.uint8)) > 0] = 0
    ink[:, int(w * 0.985):] = 0
    on = ink[:, int(w * 0.66):].sum(axis=1) >= px(3)
    bands: list[list[int]] = []
    for y in np.flatnonzero(on):
        if bands and y - bands[-1][1] <= px(2):
            bands[-1][1] = int(y) + 1
        else:
            bands.append([int(y), int(y) + 1])
    rows: list[Rect] = []
    for y1, y2 in bands:
        if not px(9) <= y2 - y1 <= px(30):
            continue
        cols = np.flatnonzero(ink[y1:y2].any(axis=0))
        # ~6 px between words, from 14 to the runes
        breaks = np.flatnonzero(np.diff(cols) > px(13))
        x1 = int(cols[breaks[-1] + 1]) if breaks.size else int(cols[0])
        x2 = int(cols[-1]) + 1
        # with light text on dark (tooltips) most of the band is dark: this is not a plate
        if x2 - x1 >= px(40) and np.median(g[max(0, y1 - px(5)):y2 + px(5), x1:x2]) > 115:
            rows.append(Rect(x1, y1, x2 - x1, y2 - y1))
    return rows


# --- tooltip (Hover) ---------------------------------------------------------
def _long_lines(g: np.ndarray, scale: float) -> list[Rect]:
    """Thin light horizontal lines at least ~190 px long (1080p), with gaps for the ornament."""
    px = lambda v: max(1, int(round(v * scale)))  # noqa: E731
    g = g.astype(np.int16)
    d = px(3)
    m = ((g - np.roll(g, d, 0) > 8) & (g - np.roll(g, -d, 0) > 8)).astype(np.uint8)
    m[:d] = m[-d:] = 0
    m = cv2.dilate(m, np.ones((3, 1), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((1, px(9)), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((1, px(60)), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((1, px(40)), np.uint8))
    _, _, st, _ = cv2.connectedComponentsWithStats(m)
    return [Rect(int(x), int(y), int(w), int(h)) for x, y, w, h, _ in st[1:] if w >= px(190) and h <= px(9)]


def find_tooltip_headers(img: np.ndarray, cursor: tuple[int, int], scale: float) -> list[Rect]:
    """Tooltip headers: bands with the name between two long lines; the closest to the cursor first.

    The tooltip body is semi-transparent and blends with the dark inventory, so its outline cannot be relied on. The
    signs: the header height (one row ~30 px, name + base on uniques and rares ~50 px), it is dark below, and
    horizontally the tooltip is centred on the item unless it hits the screen edge."""
    px = lambda v: max(1, int(round(v * scale)))  # noqa: E731
    g = luminance_max(img)
    lines = sorted(_long_lines(g, scale), key=lambda r: r.y)
    cx, cy = cursor
    found: list[tuple[float, Rect]] = []
    for i, top in enumerate(lines):
        for low in lines[i + 1:]:
            y1, y2 = top.y + top.h // 2, low.y + low.h // 2
            gap = y2 - y1
            if gap > px(60):
                break
            if not (px(24) <= gap <= px(36) or px(43) <= gap <= px(60)):
                continue
            x1, x2 = max(top.x, low.x), min(top.x2, low.x2)
            if x2 - x1 < px(260) or x2 - x1 < 0.85 * min(top.w, low.w):
                continue
            if y1 - px(4) <= cy <= y2 + px(4) and x1 <= cx <= x2:
                continue                       # the game does not draw the tooltip under the cursor
            below = g[y2 + px(5):y2 + px(45), x1:x2]
            plate = g[y1 + px(5):y2 - px(4), x1:x2]
            # the header is a plate lighter than the body; inventory lines and neighbouring text rows have the same
            # background
            if below.size == 0 or np.median(below) > 60 or np.median(plate) < np.median(below) + 8:
                continue
            dy = cy - y2 if cy > y2 else y1 - cy
            dx = max(x1 - cx, 0, cx - x2)
            if dx > px(80):
                continue
            off = abs((x1 + x2) / 2 - cx)
            found.append((dy + 2 * dx + 0.5 * min(off, px(300)), Rect(x1, y1, x2 - x1, gap)))
    found.sort(key=lambda f: f[0])
    out: list[Rect] = []
    for _, r in found:
        if not any(r.iou(o) > 0.5 for o in out):
            out.append(r)
    return out


# --- gold window plates --------------------------------------------------------
def _gold(img: np.ndarray) -> np.ndarray:
    h, s, v = cv2.split(cv2.cvtColor(img, cv2.COLOR_BGR2HSV))
    return ((v > 135) & (h > 10) & (h < 35) & (s > 30) & (s < 190)).astype(np.uint8)


def trim_plate(img: np.ndarray, plate: Rect) -> Rect:
    """The plate without the close button, if that one is right next to it and ended up in the same rectangle."""
    cols = np.flatnonzero(_gold(plate.crop(img)).mean(axis=0) > 0.45)
    if cols.size == 0:
        return plate
    runs = np.split(cols, np.flatnonzero(np.diff(cols) > max(2, plate.h // 10)) + 1)
    run = max(runs, key=len)
    return Rect(plate.x + int(run[0]), plate.y, int(run[-1] - run[0]) + 1, plate.h)


def find_gold_plates(img: np.ndarray, scale: float) -> list[Rect]:
    """Gold title plates ("Favours", "Inventory"): large light yellow spots with dark text."""
    m = _gold(img)
    k = max(3, int(9 * scale))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((k, 2 * k), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((k, k), np.uint8))
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    rects = [Rect(*cv2.boundingRect(c)) for c in contours]
    return [r for r in rects if 110 * scale < r.w < 450 * scale and 18 * scale < r.h < 80 * scale]


def _grid_profiles(img: np.ndarray, x: float, y: float, cell: float, cols: int, rows: int,
                   pad: int) -> tuple[np.ndarray, np.ndarray]:
    """How much every column and every row looks like a line between cells."""
    x0, y0 = int(round(x)) - pad, int(round(y)) - pad
    g = cv2.cvtColor(img[y0:y0 + int(rows * cell) + 2 * pad, x0:x0 + int(cols * cell) + 2 * pad], cv2.COLOR_BGR2GRAY)
    g = g.astype(np.float32)

    def peaks(profile: np.ndarray) -> np.ndarray:
        # a line is a narrow peak: brighter than its neighbours on both sides
        p = np.zeros_like(profile)
        p[2:-2] = np.minimum(profile[2:-2] - profile[:-4], profile[2:-2] - profile[4:])
        return np.maximum(p, np.maximum(np.roll(p, 1), np.roll(p, -1)) * 0.7)
    return peaks(np.median(g, axis=0)), peaks(np.median(g, axis=1))


def _lines_at(p: np.ndarray, start: int, cell: float, count: int) -> list[float]:
    at = [int(round(start + k * cell)) for k in range(1, count)]
    return [float(p[i]) if 0 <= i < len(p) else 0.0 for i in at]


def snap_grid(img: np.ndarray, x: float, y: float, cell: float, cols: int, rows: int, slack: int) -> tuple[int, int]:
    """Refines the top left corner of the grid (± slack px) by the lines between cells."""
    pad = slack + 2
    if round(x) < pad or round(y) < pad:
        return int(round(x)), int(round(y))
    px, py = _grid_profiles(img, x, y, cell, cols, rows, pad)
    dx = max(range(-slack, slack + 1), key=lambda d: sum(_lines_at(px, pad + d, cell, cols)))
    dy = max(range(-slack, slack + 1), key=lambda d: sum(_lines_at(py, pad + d, cell, rows)))
    return int(round(x)) + dx, int(round(y)) + dy


def has_grid(img: np.ndarray, x: float, y: float, cell: float, cols: int, rows: int, slack: int) -> bool:
    """Whether there is a grid in this place: most of the lines between cells are visible in both directions. On real
    screenshots an open inventory gives from 0.73 and 1.0, everything else up to 0.45 and 0.25."""
    pad = slack + 2
    if round(x) < pad or round(y) < pad:
        return False
    px, py = _grid_profiles(img, x, y, cell, cols, rows, pad)

    def seen(p: np.ndarray, count: int) -> float:
        return max(sum(v > 1.4 for v in _lines_at(p, pad + d, cell, count)) for d in range(-slack, slack + 1)) / (count - 1)
    return seen(px, cols) >= 0.6 and seen(py, rows) >= 0.7


def find_stash_grid(img: np.ndarray, scale: float) -> tuple[Rect, int] | None:
    """The grid of the open stash tab: (area, cells per side, 12 or 24). None: not visible.

    Vertically the grid can be at different heights: a row of tabs inside a folder moves it down, a guild stash has
    it higher, so the top is found by the lines and not taken from the settings. img is the whole frame."""
    size, left, top, bottom = 633, 16, 95, 830                      # px 1080p
    g = img[int(top * scale):int(bottom * scale), :int((left + size + 12) * scale)]
    if g.size == 0:
        return None
    g = cv2.cvtColor(cv2.resize(g, (left + size + 12, bottom - top), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    g = g.astype(np.float32)

    def peaks(p: np.ndarray) -> np.ndarray:
        out = np.zeros_like(p)
        out[2:-2] = np.minimum(p[2:-2] - p[:-4], p[2:-2] - p[4:])
        return np.maximum(out, np.maximum(np.roll(out, 1), np.roll(out, -1)) * 0.7)
    cols = peaks(np.median(g[90:620], axis=0))
    rows = peaks(np.median(g[:, left:left + size], axis=1))

    def best(p: np.ndarray, n: int, starts: range) -> tuple[float, float, int]:
        def score(at: int) -> tuple[float, float, int]:
            inner = _lines_at(p, at, size / n, n)
            # the edges of the grid are the tab frame, a couple of pixels away. Without them a grid shifted by a cell
            # would look the same: the frame takes the place of the lost line
            edges = [float(p[max(0, e - 4):e + 5].max(initial=0)) for e in (at, at + size)]
            v = inner + edges
            return sum(x > 1.2 for x in v) / len(v), sum(min(x, 12.0) for x in inner), at
        return max(map(score, starts))
    for n, need in ((24, 0.8), (12, 0.7)):
        cx = best(cols, n, range(left - 5, left + 6))
        cy = best(rows, n, range(5, bottom - top - size))
        if cx[0] >= need and cy[0] >= need:
            return Rect.from_xyxy(cx[2] * scale, (top + cy[2]) * scale, (cx[2] + size) * scale, (top + cy[2] + size) * scale), n
    return None


# --- experience bar ------------------------------------------------------------
def bar_fill_ratio(img: np.ndarray) -> float | None:
    """Fill share of the experience bar: the sand-coloured part from the left edge. Scale marks interrupt it, but
    only briefly. None: the bar is not visible (loading, hidden interface) or the level has just started."""
    if img.size == 0:
        return None
    a = img.astype(np.int16)
    warm = ((a[:, :, 2] - a[:, :, 0] > 8) & (a.max(axis=2) > 98)).mean(axis=0) >= 0.4
    filled, w = np.flatnonzero(warm), len(warm)
    gap = max(3, int(w * 0.012))
    if filled.size == 0 or filled[0] > gap:
        return None
    breaks = np.flatnonzero(np.diff(filled) > gap)
    return float((filled[breaks[0]] if breaks.size else filled[-1]) + 1) / w


# --- loot labels on the ground ---------------------------------------------------
def find_loot_labels(img: np.ndarray, min_w: int, min_h: int, max_h: int) -> list[Rect]:
    """Item labels on the ground: opaque plates with a frame of any colour, which the loot filter sets. The sign is a
    top and a bottom edge of the same width right below each other. Plus dark semi-transparent plates without a frame
    (labels without a filter look like this)."""
    out: list[Rect] = []
    for r in _framed_plates(img, min_w, min_h, max_h) + _dark_plates(img, min_w, min_h, max_h):
        if not any(r.iou(o) > 0.4 for o in out):
            out.append(r)
    return out


def _framed_plates(img: np.ndarray, min_w: int, min_h: int, max_h: int) -> list[Rect]:
    def step(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        d = cv2.absdiff(a, b)
        return cv2.threshold(cv2.max(cv2.max(d[:, :, 0], d[:, :, 1]), d[:, :, 2]), 24, 1, cv2.THRESH_BINARY)[1]
    step_y = cv2.copyMakeBorder(step(img[1:], img[:-1]), 1, 0, 0, 0, cv2.BORDER_CONSTANT, value=0)
    # a frame edge is perfectly horizontal and solid: compression and light rays cause gaps of a couple of pixels
    step_y = cv2.morphologyEx(step_y, cv2.MORPH_CLOSE, np.ones((1, 5), np.uint8))
    step_y = cv2.morphologyEx(step_y, cv2.MORPH_OPEN, np.ones((1, min_w), np.uint8))
    _, _, st, _ = cv2.connectedComponentsWithStats(step_y)
    lines = sorted((Rect(int(x), int(y), int(w), int(h)) for x, y, w, h, _ in st[1:] if h <= 7), key=lambda r: r.y)
    out: list[Rect] = []
    for i, top in enumerate(lines):
        for low in lines[i + 1:]:
            h = low.y2 - top.y
            if h > max_h + 4:
                break
            x1, x2 = max(top.x, low.x) - 4, min(top.x2, low.x2) + 4
            if h < min_h or x2 - x1 < min_w:
                continue
            # neighbouring labels touch and their edges merge; the sides of the frames give the boundaries: they run
            # over the whole height of the plate, while letter strokes do not
            x1 = max(0, x1)
            band = img[top.y2:low.y, x1:x2]
            if band.shape[0] < 4:
                continue
            side = cv2.dilate(step(band[:, 1:], band[:, :-1]), np.ones((1, 3), np.uint8))
            tall = np.flatnonzero(side.mean(axis=0) > 0.8) + 1
            sides = np.split(tall, np.flatnonzero(np.diff(tall) > 3) + 1) if len(tall) else []
            for left, right in zip(sides, sides[1:]):
                r = Rect(x1 + int(left[0]), top.y, int(right[-1] - left[0]) + 1, h)
                if r.w >= max(min_w, 1.5 * h) and _flat(r.inflate(-max(4, h // 10)).crop(img)) \
                        and not any(r.iou(o) > 0.4 for o in out):
                    out.append(r)
    return out


def _flat(inner: np.ndarray) -> bool:
    """Inside is the even background of a plate (and the text on it), not the ground."""
    p = inner.reshape(-1, 3).astype(np.int16)
    return p.size > 0 and bool((np.abs(p - np.median(p, axis=0)).max(axis=1) < 22).mean() > 0.4)


def _dark_plates(img: np.ndarray, min_w: int, min_h: int, max_h: int) -> list[Rect]:
    v = luminance_max(img)
    dark = (v < 35).astype(np.uint8) * 255
    dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 3)))
    contours, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out: list[Rect] = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w < min_w or h < min_h or h > max_h or w > h * 25:
            continue
        if cv2.contourArea(c) / float(w * h) < 0.75:
            continue
        bright = (v[y:y + h, x:x + w] > 160).mean()
        if 0.03 < bright < 0.6:
            out.append(Rect(x, y, w, h))
    return out


def plate_text(plate: np.ndarray) -> np.ndarray:
    """The plate's text as light on black whatever the colours: brightness is a pixel's difference from the plate
    background."""
    h = plate.shape[0]
    inset = max(2, h // 14)                        # the frame
    p = plate[inset:-inset, inset:-inset].astype(np.int16)
    if p.size == 0:
        return np.zeros((1, 1), np.uint8)
    d = np.abs(p - np.median(p.reshape(-1, 3), axis=0)).max(axis=2).astype(np.float32)
    # the rest of the frame: columns at the edges filled almost over the whole height, which OCR reads as "[" and then
    # loses the digit next to them
    edge = max(2, h // 5)
    full = (d > 40).mean(axis=0) > 0.85
    for cols in (range(edge), range(d.shape[1] - 1, d.shape[1] - 1 - edge, -1)):
        last = max((k for k, c in enumerate(cols) if 0 <= c < len(full) and full[c]), default=-1)
        d[:, [c for c in list(cols)[:last + 1] if 0 <= c < len(full)]] = 0
    return np.clip(d / max(30.0, float(np.percentile(d, 99))) * 255, 0, 255).astype(np.uint8)
