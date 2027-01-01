"""Synthetic "screenshots" in the style of the PoE2 UI, for testing the modules without the game.

    python -m tools.make_test_screens out_dir/

Creates expedition_1080.png, expedition_1440.png, tooltip_1080.png, ritual_1080.png and ritual_icons/ (icon templates
for the IconMatcher test).
"""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

FONT = cv2.FONT_HERSHEY_COMPLEX
WHITE = (215, 225, 230)
GOLD = (120, 200, 230)
CURRENCY = (150, 190, 205)

EXPEDITION_ROWS = [
    ("14x Exalted Orb", WHITE),
    ("lx Divine Orb", CURRENCY),
    ("3x Chaos Orb", CURRENCY),
    ("2x Omen of Light", GOLD),
    ("Uncut Skill Gem (Level 16)", WHITE),
    ("25x Orb of Alchemy", CURRENCY),
]


def _background(w: int, h: int, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    noise = rng.integers(25, 80, (h // 8 + 1, w // 8 + 1, 3), dtype=np.uint8)
    bg = cv2.resize(noise, (w, h), interpolation=cv2.INTER_CUBIC)
    return cv2.GaussianBlur(bg, (0, 0), 3)


def _panel(img: np.ndarray, x: int, y: int, w: int, h: int, border=(60, 90, 120)) -> None:
    sub = img[y:y + h, x:x + w]
    img[y:y + h, x:x + w] = (sub * 0.15 + np.array([10, 12, 14]) * 0.85).astype(np.uint8)
    cv2.rectangle(img, (x, y), (x + w, y + h), border, 2)


def expedition(w: int, h: int) -> np.ndarray:
    """As in the game: the window on the left, light plates, runes on the left, the dark name aligned to the right."""
    s = h / 1080
    P = lambda v: int(round(v * s))  # noqa: E731
    img = _background(w, h)
    cv2.rectangle(img, (P(24), P(90)), (P(582), P(830)), (72, 92, 102), -1)               # a page of the book
    for i, (text, _color) in enumerate(EXPEDITION_ROWS):
        y = P(152 + i * 48)
        cv2.rectangle(img, (P(60), y), (P(548), y + P(40)), (150, 172, 182), -1)
        for k in range(4):                                                                  # runes
            x = P(64 + k * 38)
            cv2.rectangle(img, (x, y + P(4)), (x + P(32), y + P(36)), (150, 190, 215), -1)
            cv2.circle(img, (x + P(16), y + P(20)), P(9), (30, 30, 30), max(1, P(2)))
        tw = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, 0.62 * s, max(1, P(1.2)))[0][0]
        cv2.putText(img, text, (P(540) - tw, y + P(27)), cv2.FONT_HERSHEY_DUPLEX, 0.62 * s, (22, 22, 24), max(1, P(1.2)), cv2.LINE_AA)
    return img


def tooltip() -> tuple[np.ndarray, tuple[int, int]]:
    """As in the game: the header is a plate between two light lines, the body is semi-transparent over the
    inventory, and the tooltip is centred above the item."""
    img = _background(1920, 1080, 7)
    cell = 52.63
    x0, y0 = 1271, 588                                        # inventory: dark cells and grid lines
    cv2.rectangle(img, (x0, y0), (x0 + 632, y0 + 264), (13, 13, 13), -1)
    for i in range(13):
        cv2.line(img, (int(x0 + i * cell), y0), (int(x0 + i * cell), y0 + 264), (45, 60, 70), 1)
    for i in range(6):
        cv2.line(img, (x0, int(y0 + i * cell)), (x0 + 632, int(y0 + i * cell)), (45, 60, 70), 1)
    cursor = (int(x0 + 5.5 * cell), int(y0 + 3.5 * cell))
    cv2.circle(img, cursor, 18, (30, 140, 200), -1)
    w, y = 460, 560
    x = cursor[0] - w // 2
    img[y:y + 190, x:x + w] = (img[y:y + 190, x:x + w] * 0.15).astype(np.uint8)
    img[y:y + 30, x:x + w] = (40, 52, 60)
    for ly in (y, y + 30):
        cv2.line(img, (x, ly), (x + w, ly), (110, 150, 170), 2)
    for text, dy, size, col in (("Divine Orb", 22, 0.7, GOLD), ("Stack Size: 3/20", 54, 0.6, (205, 205, 205)),
                                ("Randomises the numeric", 90, 0.6, (200, 140, 110)),
                                ("values of modifiers", 114, 0.6, (200, 140, 110))):
        tw = cv2.getTextSize(text, FONT, size, 1)[0][0]
        cv2.putText(img, text, (cursor[0] - tw // 2, y + dy), FONT, size, col, 1, cv2.LINE_AA)
    return img, cursor


RITUAL_ICONS = {"Divine Orb": (60, 200, 240), "Omen of Light": (230, 120, 60), "Chaos Orb": (40, 90, 220)}


def ritual(icon_dir: Path, x_shift: int = 0, y_shift: int = 0) -> np.ndarray:
    """As in the game: a dark "FAVOURS" on a gold plate, a 12x10 grid, occupied cells are blue. x_shift: the window
    moves left when the inventory is open; y_shift: with a gamepad it sits lower."""
    img = _background(1920, 1080, 3)
    cell = 52.63
    gx, gy = 960 + x_shift - 6 * cell, 267 + y_shift
    _panel(img, int(gx) - 30, int(gy) - 150, 692, 760)
    cx, cy = 960 + x_shift, 152 + y_shift
    cv2.rectangle(img, (cx - 130, cy - 24), (cx + 130, cy + 24), (150, 205, 225), -1)
    tw = cv2.getTextSize("FAVOURS", cv2.FONT_HERSHEY_DUPLEX, 1.0, 2)[0][0]
    cv2.putText(img, "FAVOURS", (cx - tw // 2, cy + 12), cv2.FONT_HERSHEY_DUPLEX, 1.0, (25, 25, 30), 2, cv2.LINE_AA)
    icon_dir.mkdir(parents=True, exist_ok=True)
    at = lambda c, r: (int(round(gx + c * cell)), int(round(gy + r * cell)))  # noqa: E731
    for c in range(12):
        for r in range(10):
            cv2.rectangle(img, at(c, r), at(c + 1, r + 1), (14, 14, 14), -1)
    layout = [("Divine Orb", 0, 0, 2), ("Omen of Light", 3, 1, 1), ("Chaos Orb", 6, 4, 7)]
    for name, c, r, stack in layout:
        icon = np.zeros((52, 52, 4), np.uint8)
        col = RITUAL_ICONS[name]
        cv2.circle(icon, (26, 30), 17, (*col, 255), -1)
        cv2.circle(icon, (26 + 3 * (c % 4), 30), 9, (*(int(v * 0.4) for v in col), 255), -1)
        cv2.imwrite(str(icon_dir / f"{name}.png"), icon)
        (x0, y0), (x1, y1) = at(c, r), at(c + 1, r + 1)
        cv2.rectangle(img, (x0, y0), (x1, y1), (50, 10, 8), -1)
        a = icon[:, :, 3:4] / 255
        img[y0:y0 + 52, x0:x0 + 52] = (img[y0:y0 + 52, x0:x0 + 52] * (1 - a) + icon[:, :, :3] * a).astype(np.uint8)
        cv2.putText(img, str(stack), (x0 + 3, y0 + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, WHITE, 1, cv2.LINE_AA)
    for i in range(13):
        cv2.line(img, at(i, 0), at(i, 10), (45, 60, 70), 1)
    for i in range(11):
        cv2.line(img, at(0, i), at(12, i), (45, 60, 70), 1)
    return img


DIGITS = Path(__file__).resolve().parents[1] / "assets" / "templates" / "digits"


def _stamp(img: np.ndarray, text: str, x: int, y: int, cell: float) -> None:
    """The stack size in the game's digits, in the top left corner of the cell (x, y)."""
    k = cell / 104                                            # the samples were taken from a 104x104 cell
    pos = x + 12 * k
    for ch in text:
        d = cv2.imread(str(DIGITS / f"{ch}.png"), cv2.IMREAD_GRAYSCALE)
        d = cv2.resize(d, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        px, py = int(round(pos - 3 * k)), int(round(y + 7 * k))
        part = img[py:py + d.shape[0], px:px + d.shape[1]]
        part[:] = np.maximum(part, d[..., None])
        pos += d.shape[1] - 2 * k                             # the gap between digits in the game is ~4 px of 104


def inventory(icon_dir: Path, items: list[tuple[str, int, int, str, int]], gold: str = "",
              size: tuple[int, int] = (1920, 1080)) -> np.ndarray:
    """An open inventory: the gold plate, a 12x5 grid, the gold counter. items: (name, column, row, stack in digits
    or "", tier 1–3)."""
    img = _background(*size, 5)
    k = size[1] / 1080
    right = size[0] - 1920 * k                                # the panel sticks to the right edge
    at = lambda x, y: (int(round(right + x * k)), int(round(y * k)))  # noqa: E731
    cell = 52.63
    cv2.rectangle(img, at(1255, 0), at(1920, 1080), (16, 16, 16), -1)
    cv2.rectangle(img, at(1464, 46), at(1724, 86), (150, 205, 225), -1)
    cv2.rectangle(img, at(1271, 590), at(1271 + 12 * cell, 590 + 5 * cell), (14, 14, 14), -1)
    icon_dir.mkdir(parents=True, exist_ok=True)
    for name, c, r, stack, tier in items:
        x0, y0 = at(1271 + c * cell, 590 + r * cell)
        n = int(round(cell * k))
        seed = sum(map(ord, name.removeprefix("Greater ").removeprefix("Perfect ")))
        icon = np.zeros((52, 52, 4), np.uint8)
        col = tuple(int(v) for v in np.random.default_rng(seed).integers(60, 130, 3))
        cv2.circle(icon, (26, 30), 17, (*col, 255), -1)
        cv2.circle(icon, (20 + seed % 13, 26 + seed % 9), 8, (*(v // 3 for v in col), 255), -1)
        cv2.imwrite(str(icon_dir / f"{name}.png"), icon)
        img[y0:y0 + n, x0:x0 + n] = (50, 10, 8)
        big = cv2.resize(icon, (n, n), interpolation=cv2.INTER_AREA)
        a = big[:, :, 3:4] / 255
        img[y0:y0 + n, x0:x0 + n] = (img[y0:y0 + n, x0:x0 + n] * (1 - a) + big[:, :, :3] * a).astype(np.uint8)
        _stamp(img, stack, x0, y0, n)
        for i in range(tier if tier > 1 else 0):              # II / III in the bottom right corner
            bx = x0 + int(n * (0.87 - 0.115 * i))
            cv2.rectangle(img, (bx, y0 + int(n * 0.72)), (bx + max(1, n // 22), y0 + int(n * 0.89)), WHITE, -1)
    for i in range(13):
        cv2.line(img, at(1271 + i * cell, 590), at(1271 + i * cell, 590 + 5 * cell), (45, 60, 70), 1)
    for i in range(6):
        cv2.line(img, at(1271, 590 + i * cell), at(1271 + 12 * cell, 590 + i * cell), (45, 60, 70), 1)
    if gold:
        cv2.putText(img, gold, at(1303, 888), cv2.FONT_HERSHEY_SIMPLEX, 0.4 * k, (110, 190, 210), max(1, int(k)), cv2.LINE_AA)
    return img


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "test_screens")
    out.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out / "expedition_1080.png"), expedition(1920, 1080))
    cv2.imwrite(str(out / "expedition_1440.png"), expedition(2560, 1440))
    img, cur = tooltip()
    cv2.imwrite(str(out / "tooltip_1080.png"), img)
    (out / "tooltip_cursor.txt").write_text(f"{cur[0]},{cur[1]}")
    cv2.imwrite(str(out / "ritual_1080.png"), ritual(out / "ritual_icons"))
    print("written to", out)


if __name__ == "__main__":
    main()
