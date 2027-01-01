"""Items in the open stash tab of any kind: regular, 24x24 and special (currency, essences, runes…).

The game puts the same even dark blue background under every item in the stash; empty cells, grey placeholders of the
special tabs and the panel artwork do not have it. So there is no need to map the layout of every tab: an item is where
this background is visible in the corners and along the edges of a cell. The idea comes from Stash Ninja for Scalpel
(portlek, MIT); the code is our own.
"""
from __future__ import annotations

import cv2
import numpy as np

from core.geometry import Rect
from vision.digits import CANON, PAD, StackReader

CELL = 69 / 1440 * 1080        # cell side without the grid line, px 1080p


def item_ground(img: np.ndarray, tint: int = 0) -> np.ndarray:
    """Where the item background, (3, 4, 28) in RGB, is visible: 0/1. tint is the tolerance for the shade of a gold
    frame."""
    b = img[:, :, 0].astype(np.int16)
    rg = img[:, :, 1:3].max(axis=2).astype(np.int16)
    return ((b >= 18) & (b <= 60) & (rg <= 14 + tint) & (b - rg >= 14 - tint * 0.75)).astype(np.uint8)


def _window(ii: np.ndarray, w: int, h: int) -> np.ndarray:
    """The sum over a w x h window with its top left corner at every point."""
    return ii[h:, w:] - ii[:-h, w:] - ii[h:, :-w] + ii[:-h, :-w]


TINT = 8                   # a gold cell frame tints the background red
MIN_CORNERS, MIN_RING = 0.45, 0.33


def _large(strict: np.ndarray, s: int) -> list[Rect]:
    """Items larger than one cell: their background is one spot without grid lines inside."""
    _, _, st, _ = cv2.connectedComponentsWithStats(strict, connectivity=4)
    out = []
    for x, y, w, h, n in st[1:]:
        if max(w, h) > 1.4 * s and min(w, h) > 0.85 * s and n >= 0.15 * w * h:
            spot = strict[y:y + h, x:x + w]
            if not (_seam(spot.mean(axis=0), s) or _seam(spot.mean(axis=1), s)):
                out.append(Rect(int(x), int(y), int(w), int(h)))
    return out


def _seam(ground: np.ndarray, s: int) -> bool:
    """Whether a grid line runs across the spot: in a scaled-down interface it is pale, and neighbouring cells grow
    together over a couple of pixels. ground is the share of background in every column (row)."""
    near = max(3, s // 12)
    for at in range(s, len(ground) - s // 2, s):
        part = ground[max(0, at - near):at + near + 1]
        i = max(0, at - near) + int(part.argmin())
        sides = min(ground[max(0, i - 6):max(1, i - 1)].max(), ground[i + 2:i + 7].max())
        if sides >= 0.2 and ground[i] < 0.4 * sides:
            return True
    return False


SIZES = (1.0, 0.95, 0.9, 0.88)    # in essences and gold frames the backdrop is smaller than a regular cell


def _score(ii: np.ndarray, H: int, W: int, s: int) -> np.ndarray:
    """How much an s x s cell with its corner at every point looks like an item backdrop; 0: it is not one. ii is the
    integral of the mask with a 1-pixel margin, which is needed to see the border outside the cell."""
    k, t = max(2, round(s * 0.15)), max(1, round(s * 0.05))
    corner, far = _window(ii, k, k)[1:, 1:] / (k * k), s - k
    four = np.stack([corner[y:y + H, x:x + W] for y in (0, far) for x in (0, far)])
    # an icon can cover one corner completely: judge by the other three
    three = (four.sum(axis=0) - four.min(axis=0)) / 3
    full, inner = _window(ii, s, s)[1:1 + H, 1:1 + W], _window(ii, s - 2 * t, s - 2 * t)[1 + t:1 + t + H, 1 + t:1 + t + W]
    ring = (full - inner) / (s * s - (s - 2 * t) ** 2)
    around = (_window(ii, s + 2, s + 2)[:H, :W] - full) / (4 * s + 4)
    # the background ends at the edge of a cell; for a window lying between neighbouring cells it continues outside
    return np.where((three >= MIN_CORNERS) & (ring >= MIN_RING), three + ring + 2 * np.maximum(ring - around, 0), 0)


def find_items(img: np.ndarray, cell: float) -> tuple[list[Rect], list[Rect]]:
    """(cells of 1x1 items, larger items) in img coordinates; cell is the side of a cell in pixels."""
    sizes = sorted({int(round(cell * k)) for k in SIZES}, reverse=True)
    s = sizes[0]
    if min(img.shape[:2]) <= s + 2:
        return [], []
    big = _large(item_ground(img), s)
    mask = item_ground(img, TINT)
    for r in big:
        mask[r.y:r.y2, r.x:r.x2] = 0
    ii = cv2.integral(cv2.copyMakeBorder(mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT)).astype(np.float32)
    score = np.stack([_score(ii, mask.shape[0] - s + 1, mask.shape[1] - s + 1, v) for v in sizes])
    cells: list[Rect] = []
    while len(cells) < 700:                                    # 24x24 is 576 cells
        n, y, x = np.unravel_index(int(score.argmax()), score.shape)
        top = float(score[n, y, x])
        if top <= 0:
            break
        y0, x0 = max(0, y - 4), max(0, x - 4)
        ys, xs = np.nonzero(score[n, y0:y + 5, x0:x + 5] >= top - 0.02)       # the middle of a flat peak
        r = Rect(int(round(x0 + xs.mean())), int(round(y0 + ys.mean())), sizes[n], sizes[n])
        # the medium size is a regular cell where the glow of the icon or the frame has eaten the edge of the background
        cells.append(r.inflate((s - r.w) // 2) if n == 1 else r)
        for i, v in enumerate(sizes):                          # cells do not overlap
            gap = max(3, v // 12)
            score[i, max(0, r.y - v + gap):r.y2 - gap + 1, max(0, r.x - v + gap):r.x2 - gap + 1] = 0
    return _by_rows(cells, s), big


def _by_rows(cells: list[Rect], s: int) -> list[Rect]:
    """Reading order: row by row, from left to right. Within a row the cells jitter by a couple of pixels."""
    rows: list[list[Rect]] = []
    for r in sorted(cells, key=lambda r: r.y):
        if rows and r.y - rows[-1][0].y < s // 3:
            rows[-1].append(r)
        else:
            rows.append([r])
    return [r for row in rows for r in sorted(row, key=lambda r: r.x)]


class SlotDigits(StackReader):
    """Stack size in the stash. The digits there are always the same size while the cells differ, so the scale comes
    from the interface and not from the cell. The icon is right under the digits, so the similarity is the average
    over two pictures: as is, and with everything darker than the digits themselves blacked out."""

    SCALES = (0.96, 1.0, 1.04, 1.08, 1.12, 1.16)
    MIN_FIRST = 0.70
    # on 99 stacks from real screenshots the digits score from 0.70, and the icon artwork right after the number up to
    # 0.58
    MIN_SCORE = DOUBT = 0.65
    UNSURE = 0.60              # looks like one more digit, but not for sure: the number was not read
    CLEAR = 0.84               # there is no need to try other scales
    NOTHING = 0.5              # no digit looks even this similar: there is no number on the cell

    def __init__(self, digits_dir):
        super().__init__(digits_dir)
        self._glyphs = [[(ch, np.stack([t, self._soft(t)]), mask) for ch, t, mask in bank] for bank in self._glyphs]
        self._last = 2                                   # which of the SCALES fitted

    @staticmethod
    def _soft(g: np.ndarray) -> np.ndarray:
        return np.clip((g - 110) * (255 / 110), 0, 255).astype(np.float32)

    @staticmethod
    def _best(bank: list, g: np.ndarray, x1: int, x2: int) -> tuple[float, str, int]:
        found = {}
        left = max(0, x1 - PAD)
        for ch, t, mask in bank:
            _, h, w = t.shape
            area = g[:, 2:h + 14, left:x2 - PAD + w]
            if area.shape[1] < h or area.shape[2] < w:
                continue
            r = sum(np.nan_to_num(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED, mask=mask), nan=0, posinf=0, neginf=0)
                    for a, b in zip(area, t)) / 2
            _, score, _, (x, _y) = cv2.minMaxLoc(r)
            found[ch] = (float(score), ch, left + x + w - PAD)
        if not found:
            return 0.0, "", 0
        best = max(found.values())
        # the stroke of a four is a ready-made one: if "4" fits almost as well, it is a four
        four = found.get("4", best)
        return four if best[1] == "1" and best[0] - four[0] < 0.08 and abs(four[2] - best[2]) < 0.07 * CANON else best

    def read_at(self, img: np.ndarray, slot: Rect, cell: float, sure: float = 0.0) -> tuple[int, bool]:
        """(stack size, whether it was read); cell is the side of a regular cell, slot is this cell. sure is the
        similarity below which the number does not count as read."""
        side = int(round(cell))
        crop = img[slot.y:slot.y + side, slot.x:slot.x + side, :3]
        if crop.shape[0] < side * 0.6 or crop.shape[1] < side * 0.6:
            return 1, False
        crop = cv2.copyMakeBorder(crop, 0, side - crop.shape[0], 0, side - crop.shape[1], cv2.BORDER_REPLICATE)
        g = cv2.resize(crop, (CANON, CANON), interpolation=cv2.INTER_CUBIC).min(axis=2).astype(np.float32)
        g = np.stack([g, self._soft(g)])
        x1, x2 = int(CANON * 0.05), int(CANON * 0.17)
        # the whole tab has one digit scale: start with the one that fitted last time and its neighbours; a slightly
        # wrong scale reads the first digit and loses the rest
        near = sorted(range(len(self._glyphs)), key=lambda i: abs(i - self._last))
        text, weakest, after = "", 0.0, 0.0
        for tried, i in enumerate(near, 1):
            bank = self._glyphs[i]
            got, score, end = self._scan(bank, g, x1, x2)
            if got and (len(got), score) > (len(text), weakest):
                text, weakest, self._last = got, score, i
                # whether there is one more digit further on
                after = self._best(bank, g, end, end + 1 + int(CANON * 0.07))[0]
            if weakest >= self.CLEAR and (tried >= 3 or after < self.NOTHING):
                break
        if not text:
            return 1, max(self._best(bank, g, x1, x2)[0] for bank in self._glyphs) < (0.35 if sure else self.NOTHING)
        more = len(text) < 4 and after >= self.UNSURE
        return (1, False) if more or weakest < sure or text[0] == "0" else (int(text), True)
