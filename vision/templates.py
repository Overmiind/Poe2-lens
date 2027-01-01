"""Template matching: item icons and a self-learning icon memory.

* ``IconMatcher``   – compares the icon in a cell with the database ``assets/templates/icons/<Name>.png`` (the file name
  is the item name): a correlation of colours on the cell background.
* ``IconMemory``    – dHash of an icon -> name. Filled by the Hover module when the user hovers an item: the next time
  the Ritual window is opened, this item is recognized without a tooltip. Saved in .cache/icon_memory.json.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

import cv2
import numpy as np

from vision.digits import read_tier

log = logging.getLogger(__name__)


def dhash(img: np.ndarray, size: int = 12) -> int:
    g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(g, (size + 1, size), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    return int("".join("1" if b else "0" for b in diff.ravel()), 2)


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


class IconMatcher:
    """Icon of a 1x1 item -> name. The template is laid on a cell background of the same colour (blue; red: not enough
    tribute; green: under the cursor) and compared by a mean-free correlation in every channel.

    On real Ritual screenshots correct matches score 0.83–0.95, pieces of large uniques up to 0.76.
    "Greater"/"Perfect" share one picture: the Roman numeral in the corner of the cell tells them apart. If the best
    template is almost indistinguishable from another item, it is a guess and not an answer: None is returned."""

    TIERS = ("", "Greater ", "Perfect ")

    SIZE = 40                          # both the cell and the templates are scaled to this size
    MARGIN = 0.015
    GROUNDS = {"blue": (50, 10, 8), "red": (8, 8, 60), "green": (10, 45, 10), "dark": (12, 12, 12)}     # BGR
    SCALES = (1.0, 0.94, 0.88)         # the share of the cell the icon takes

    def __init__(self, icons_dir: Path, threshold: float = 0.80):
        self.icons_dir = icons_dir
        self.threshold = threshold
        n = self.SIZE
        # the digits in the corners (stack at the top left, tier at the bottom right) and the cell frame are left out of
        # the comparison
        m = np.ones((n, n, 1), np.float32)
        m[:int(n * 0.36), :int(n * 0.34)] = 0
        m[int(n * 0.68):int(n * 0.94), int(n * 0.58):] = 0
        m[:2] = m[-2:] = m[:, :2] = m[:, -2:] = 0
        self._mask = m
        # (names, BGR·alpha icons, 1 − alpha, banks by background colour) in one tuple: the replacement is atomic
        self._state: tuple[list[str], np.ndarray, np.ndarray, dict[str, np.ndarray]] = ([], None, None, {})
        self.reload()

    def reload(self) -> None:
        """Re-read the templates from disk (after a background download). The state is replaced by a single
        reference, so ``match`` from an OCR worker needs no locks."""
        names, art, holes = [], [], []
        n = self.SIZE
        for p in sorted(self.icons_dir.glob("*.png")) if self.icons_dir.exists() else ():
            # not cv2.imread: on Windows it does not open "Mórrigan's Insight.png"
            data = np.fromfile(p, np.uint8)
            img = cv2.imdecode(data, cv2.IMREAD_UNCHANGED) if data.size else None
            if img is None or img.ndim != 3:
                continue
            alpha = img[:, :, 3].astype(np.float32) / 255 if img.shape[2] == 4 else np.ones(img.shape[:2], np.float32)
            if abs(img.shape[0] - img.shape[1]) > 0.1 * max(img.shape[:2]):
                continue                       # not 1x1
            rgb = img[:, :, :3].astype(np.float32) * alpha[..., None]
            names.append(p.stem.replace("_", " "))
            art.append(cv2.resize(rgb, (n, n), interpolation=cv2.INTER_AREA))
            holes.append(1 - cv2.resize(alpha, (n, n), interpolation=cv2.INTER_AREA)[..., None])
        self._state = (names, np.stack(art), np.stack(holes), {}) if names else ([], None, None, {})
        by_name = {n: i for i, n in enumerate(names)}
        self._tiered = {n for n in names for v in (t + self._base(n) for t in self.TIERS)
                        if v != n and v in by_name and np.abs(art[by_name[v]] - art[by_name[n]]).mean() < 1.0}
        log.info("IconMatcher: %d icon templates", len(names))

    def __len__(self) -> int:
        return len(self._state[0])

    def _norm(self, x: np.ndarray) -> np.ndarray:
        """Subtract the mean of every channel under the mask and scale to unit length."""
        m = self._mask
        x = (x - (x * m).sum(axis=(-3, -2), keepdims=True) / m.sum()) * m
        return (x / np.sqrt((x * x).sum(axis=(-3, -2, -1), keepdims=True) + 1e-6)).reshape(*x.shape[:-3], -1)

    def _bank(self, ground: str) -> np.ndarray:
        _names, art, holes, banks = self._state
        bank = banks.get(ground)
        if bank is None:
            bank = banks[ground] = self._norm(art + holes * np.float32(self.GROUNDS[ground]))
        return bank

    def _ground(self, cell: np.ndarray) -> str:
        """The background colour comes from a frame a couple of pixels wide inside the cell: the icon hardly reaches
        there."""
        e = cell[3:-3, 3:-3]
        ring = np.concatenate([e[:2].reshape(-1, 3), e[-2:].reshape(-1, 3), e[:, :2].reshape(-1, 3), e[:, -2:].reshape(-1, 3)])
        b, g, r = np.median(ring, axis=0)
        if max(b, g, r) < 16 or max(b, g, r) - min(b, g, r) < 10:
            return "dark"
        return "blue" if b >= max(g, r) else "red" if r >= g else "green"

    def _views(self, cell_img: np.ndarray) -> tuple[np.ndarray, str]:
        """(cell variants, background colour). The scale and the shift of the icon are tried on the cell and not on
        the templates: 27 variants against ~730 templates is one matrix multiplication."""
        variants, cell = self._shifted(cell_img)
        return self._norm(variants), self._ground(cell)

    def _shifted(self, cell_img: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        n = self.SIZE
        cell = cv2.resize(cell_img[:, :, :3], (n, n), interpolation=cv2.INTER_AREA)
        variants = []
        for k in self.SCALES:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    t = np.float32([[1 / k, 0, n / 2 * (1 - 1 / k) + dx], [0, 1 / k, n / 2 * (1 - 1 / k) + dy]])
                    variants.append(cv2.warpAffine(cell, t, (n, n), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE))
        return np.stack(variants).astype(np.float32), cell

    def match(self, cell_img: np.ndarray) -> tuple[str, float] | None:
        if not len(self) or cell_img.size == 0 or min(cell_img.shape[:2]) < 16:
            return None
        names = self._state[0]
        views, ground = self._views(cell_img)
        scores = (self._bank(ground) @ views.T).max(axis=1)
        order = np.argsort(-scores)
        best = float(scores[order[0]])
        if best < self.threshold:
            return None
        near = [names[i] for i in order[:8] if best - float(scores[i]) < self.MARGIN]
        name = near[0] if len(near) == 1 else self._by_tier(near, cell_img)
        return (name, best) if name else None

    def match_slot(self, cell_img: np.ndarray) -> tuple[tuple[str, ...], float] | None:
        """The item in a stash cell: (names, similarity). There are several names if the items share a picture or if the
        picture does not let us choose between similar ones.

        Unlike in Ritual, a cell there certainly holds one 1x1 item, so the rules differ: a medium score will do if
        the second candidate is far behind (the digits covered the picture), and close candidates are compared by the
        pixels where their pictures differ (the rune's sign) and by shade (essences)."""
        if not len(self) or cell_img.size == 0 or min(cell_img.shape[:2]) < 16:
            return None
        names, art = self._state[0], self._state[1]
        shifted, _ = self._shifted(cell_img)
        views, bank = self._norm(shifted), self._bank("blue")
        # roughly first, without shifts, and then the best of the selected ones precisely
        rough = (bank @ views[4::9].T).max(axis=1)
        picked = np.argsort(-rough)[:48]
        scores = bank[picked] @ views.T
        names, art, holes = [names[i] for i in picked], art[picked], self._state[2][picked]
        top = scores.max(axis=1)
        order = np.argsort(-top)
        lead = int(order[0])
        best = float(top[lead])
        if best < self.SLOT_MIN:
            return None
        same = lambda i: np.abs(art[i] - art[lead]).mean() < 1.0
        if self.KEY in names[lead]:
            return self._key(cell_img), best
        rivals = [int(i) for i in order[1:24] if not same(i)][:5]
        gap = best - float(top[rivals[0]]) if rivals else 1.0
        if gap < self.SLOT_GAP:
            if best < self.SLOT_SURE:
                return None
            pack = [lead] + [i for i in rivals if best - float(top[i]) < self.SLOT_GAP]
            at = int(scores[pack].mean(axis=0).argmax())
            looks = art[pack] + holes[pack] * np.float32(self.GROUNDS["blue"])
            forms = self._norm(looks)
            off = (forms.std(axis=0) * (forms - views[at]) ** 2).sum(axis=1)
            # essences of one shape differ in colour, and the average shade, unlike pixels, is not affected by a shift
            off *= 0.2 + np.abs(self._tone(looks) - self._tone(shifted[at:at + 1])).sum(axis=1)
            alike = [names[pack[i]] for i in np.argsort(off) if off.min() > self.SLOT_RATIO * off[i]]
            if len(alike) > 1:
                # it is one of them, but which one cannot be seen
                return tuple(alike), best
            lead = pack[int(off.argmin())]
        found = tuple(names[i] for i in np.flatnonzero(np.abs(art - art[lead]).mean(axis=(1, 2, 3)) < 1.0))
        if len(found) > 1 and len({self._base(n) for n in found}) == 1:
            tier = self._by_tier(list(found), cell_img)
            return ((tier,), best) if tier else None
        return found, best

    def _tone(self, x: np.ndarray) -> np.ndarray:
        """The average shade of the bright pixels of every picture: shares of B, G, R without the grey component."""
        x = (x * self._mask).reshape(len(x), -1, 3)
        x = x * (x.max(axis=2, keepdims=True) > 60)
        s = (x - x.min(axis=2, keepdims=True)).sum(axis=1)
        return s / (s.sum(axis=1, keepdims=True) + 1e-6)

    KEY, KEY_SIGN = "Reliquary Key", (slice(26, 38), slice(26, 40))

    def _key(self, cell_img: np.ndarray) -> tuple[str, ...]:
        """Which reliquary key it is: they all share one picture and differ only in the sign in the bottom right
        corner."""
        names, art, holes = self._state[:3]
        ids = [i for i, n in enumerate(names) if self.KEY in n]
        forms = (art[ids] + holes[ids] * np.float32(self.GROUNDS["blue"]))[:, self.KEY_SIGN[0], self.KEY_SIGN[1]]
        views = self._shifted(cell_img)[0][:, self.KEY_SIGN[0], self.KEY_SIGN[1]]
        unit = lambda a: (lambda f: f / (np.linalg.norm(f, axis=1, keepdims=True) + 1e-6))(
            (a - a.mean(axis=(1, 2), keepdims=True)).reshape(len(a), -1))
        off = 1.0 - (unit(forms) @ unit(views).T).max(axis=1)
        return tuple(names[ids[i]] for i in np.argsort(off) if off.min() > self.KEY_RATIO * off[i])

    KEY_RATIO = 0.7
    SLOT_MIN, SLOT_SURE = 0.64, 0.74       # similarity: with a lead over the second candidate and without one
    SLOT_GAP, SLOT_RATIO = 0.1, 0.8        # on real screenshots errors start at 0.82

    @classmethod
    def _base(cls, name: str) -> str:
        return next((name[len(t):] for t in cls.TIERS[1:] if name.startswith(t)), name)

    def _by_tier(self, near: list[str], cell_img: np.ndarray) -> str | None:
        """Identical pictures are tiers of one currency: the numeral II / III tells which one."""
        if len({self._base(n) for n in near}) != 1:
            return None
        tier = read_tier(cell_img, min(cell_img.shape[:2]))
        name = self.TIERS[tier - 1] + self._base(near[0]) if tier else None
        return name if name in near else None

    def tiered(self, name: str) -> bool:
        """Whether the item has a "Greater"/"Perfect" version with the same picture."""
        return name in self._tiered


class IconMemory:
    def __init__(self, path: Path, max_distance: int = 10):
        self.path = path
        self.max_distance = max_distance
        self._lock = threading.Lock()
        self._data: dict[int, str] = {}
        if path.exists():
            try:
                self._data = {int(k): v for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
            except (OSError, ValueError):
                log.warning("icon memory corrupted, starting fresh")

    @staticmethod
    def icon_crop(cell_img: np.ndarray) -> np.ndarray:
        """The central part of the cell without the stack digit in the top left corner."""
        h, w = cell_img.shape[:2]
        return cell_img[int(h * 0.3):int(h * 0.95), int(w * 0.1):int(w * 0.9)]

    def lookup(self, cell_img: np.ndarray) -> str | None:
        h = dhash(self.icon_crop(cell_img))
        with self._lock:
            best = min(self._data.items(), key=lambda kv: hamming(kv[0], h), default=None)
        if best and hamming(best[0], h) <= self.max_distance:
            return best[1]
        return None

    def remember(self, cell_img: np.ndarray, name: str) -> None:
        h = dhash(self.icon_crop(cell_img))
        with self._lock:
            if self._data.get(h) == name:
                return
            self._data[h] = name
            data = {str(k): v for k, v in self._data.items()}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            log.exception("icon memory save failed")
