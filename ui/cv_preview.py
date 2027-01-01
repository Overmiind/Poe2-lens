"""Renders DrawItems over a screenshot with OpenCV (without Qt), for offline module tests and calibration: ``python
-m tools.run_on_screenshot ...``."""
from __future__ import annotations

import cv2
import numpy as np

from ui.draw_items import Badge, DebugRect, DrawItem, FrameBox, Grid, PriceList


def _bgr(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return b, g, r


def render(image: np.ndarray, items: list[DrawItem], debug: bool = True) -> np.ndarray:
    out = image.copy()
    overlay = out.copy()
    for it in items:
        if isinstance(it, DebugRect) and debug:
            r = it.rect
            cv2.rectangle(overlay, (r.x, r.y), (r.x2, r.y2), _bgr(it.color), -1)
    out = cv2.addWeighted(overlay, 0.12, out, 0.88, 0)
    for it in items:
        if isinstance(it, DebugRect) and debug:
            r = it.rect
            cv2.rectangle(out, (r.x, r.y), (r.x2, r.y2), _bgr(it.color), 1)
            if it.label:
                cv2.putText(out, it.label, (r.x + 2, max(10, r.y - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                            (128, 128, 255), 1, cv2.LINE_AA)
    for it in items:
        if isinstance(it, Grid):
            r = it.rect
            for i in range(it.cols + 1):
                x = int(r.x + i * r.w / it.cols)
                cv2.line(out, (x, r.y), (x, r.y2), _bgr(it.color), 1)
            for j in range(it.rows + 1):
                y = int(r.y + j * r.h / it.rows)
                cv2.line(out, (r.x, y), (r.x2, y), _bgr(it.color), 1)
            cv2.rectangle(out, (r.x, r.y), (r.x2, r.y2), _bgr(it.outline), 2)
    for it in items:
        if isinstance(it, FrameBox):
            r = it.rect
            if it.glow:
                glow = out.copy()
                for i in range(5, 0, -1):
                    cv2.rectangle(glow, (r.x - i * 2, r.y - i * 2), (r.x2 + i * 2, r.y2 + i * 2),
                                  _bgr(it.color), 2)
                out = cv2.addWeighted(glow, 0.35, out, 0.65, 0)
            cv2.rectangle(out, (r.x, r.y), (r.x2, r.y2), _bgr(it.color), it.width)
    for it in items:
        if isinstance(it, PriceList):              # the OpenCV font only knows ASCII
            for i, text in enumerate([it.title, *(f"{n}   {v}" for n, v, _ in it.rows), *it.notes]):
                cv2.putText(out, text.replace("×", "x").replace("≥", ">="), (it.x, it.y + int(it.font_px * 1.6 * (i + 1))),
                            cv2.FONT_HERSHEY_SIMPLEX, it.font_px / 26, _bgr("#E8DFC9"), 1, cv2.LINE_AA)
    for it in items:
        if isinstance(it, Badge):
            scale = it.font_px / 26.0
            (tw, th), base = cv2.getTextSize(it.text, cv2.FONT_HERSHEY_DUPLEX, scale, 1)
            icon = int(it.font_px * 1.1) if it.icon != "none" else 0
            pad = max(3, it.font_px // 3)
            w, h = tw + icon + pad * 3, max(th + base, icon) + pad
            if it.align == "right-center":
                x, y = it.x - w, it.y - h // 2
            elif it.align == "left-bottom":
                x, y = it.x, it.y - h
            elif it.align == "center-top":
                x, y = it.x - w // 2, it.y
            else:
                x, y = it.x, it.y - h // 2
            cv2.rectangle(out, (x, y), (x + w, y + h), (13, 17, 22), -1)
            border = _bgr("#FFD700") if it.highlight else (54, 97, 122)
            cv2.rectangle(out, (x, y), (x + w, y + h), border, 1)
            if icon:
                c = (x + pad + icon // 2, y + h // 2)
                col = (166, 231, 246) if it.icon == "divine" else (208, 226, 233)
                cv2.circle(out, c, icon // 2, col, -1)
                cv2.circle(out, c, icon // 2, (20, 32, 42), 1)
            color = _bgr("#FFD700") if it.highlight else (201, 223, 232)
            cv2.putText(out, it.text, (x + pad * 2 + icon, y + h - pad // 2 - base), cv2.FONT_HERSHEY_DUPLEX,
                        scale, color, 1, cv2.LINE_AA)
    return out
