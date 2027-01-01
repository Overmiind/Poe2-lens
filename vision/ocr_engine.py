"""OCR: OpenCV preprocessing + the Windows.Media.Ocr (winocr) and RapidOCR backends.

The PoE2 font (Fontin) is light text (white, gold, blue, yellow) on a dark semi-transparent textured background. Both
OCR engines work best with dark text on a light background, so the pipeline is:

1. a "brightness" channel = max(B, G, R): gold and coloured text becomes as bright as white (in ordinary grayscale blue
   text gets lost);
2. upscale ×2–3 (INTER_CUBIC): small stack digits are read noticeably better;
3. contrast normalization (CLAHE) + a slight blur of the background texture;
4. threshold (Otsu or fixed) -> inversion -> white margins.

The result is a list of ``OcrLine`` with coordinates in the system of the original crop.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import sys
import threading
from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import cv2
import numpy as np

from core.geometry import Rect

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OcrLine:
    text: str
    box: Rect               # in coordinates of the original (unscaled) image
    conf: float = 1.0


class Prep(Enum):
    """Preprocessing modes."""

    GRAY = "gray"            # the inverted brightness channel without binarization (winocr likes it)
    BINARY = "binary"        # Otsu threshold, black text on white
    BRIGHT = "bright"        # only very bright pixels (loot labels, white digits)
    DARK = "dark"            # dark text on light (Expedition parchment): no inversion, no margins
    NONE = "none"


def luminance_max(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return img
    return img.max(axis=2)


def preprocess(img: np.ndarray, mode: Prep = Prep.GRAY, scale: float = 2.0,
               pad: int = 12, bright_thr: int = 150) -> np.ndarray:
    """Returns a uint8 image (1 channel) with dark text on a light background."""
    if mode is Prep.NONE:
        out = img
    elif mode is Prep.DARK:
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        if scale != 1.0:
            g = cv2.resize(g, None, fx=scale, fy=scale,
                           interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA)
        out = g
    else:
        g = luminance_max(img)
        if scale != 1.0:
            g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        if mode is Prep.GRAY:
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            g = clahe.apply(g)
            out = 255 - g
        elif mode is Prep.BINARY:
            g = cv2.GaussianBlur(g, (3, 3), 0)
            _, b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            out = 255 - b
        else:  # BRIGHT
            _, b = cv2.threshold(g, bright_thr, 255, cv2.THRESH_BINARY)
            b = cv2.morphologyEx(b, cv2.MORPH_CLOSE, np.ones((2, 2), np.uint8))
            out = 255 - b
    if pad:
        out = cv2.copyMakeBorder(out, pad, pad, pad, pad, cv2.BORDER_CONSTANT,
                                 value=255 if out.ndim == 2 else (255, 255, 255))
    return out


# ---------------------------------------------------------------------------
class OcrBackend(ABC):
    name = "base"

    @abstractmethod
    def recognize(self, img: np.ndarray) -> list[OcrLine]:
        """img is uint8 gray/BGR. Box coordinates are in pixels of img."""

    def recognize_line(self, img: np.ndarray) -> list[OcrLine]:
        """One line of text (a title, stack digits, gold). Backends with a separate detector override this and skip
        detection, which is several times faster."""
        return self.recognize(img)

    def warmup(self) -> None:
        """The first call loads the models/initializes WinRT: do it at start."""
        dummy = np.full((48, 220), 255, np.uint8)
        cv2.putText(dummy, "Exalted Orb", (8, 34), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2)
        self.recognize(dummy)
        self.recognize_line(dummy)


class WinRtOcrBackend(OcrBackend):
    """Windows.Media.Ocr directly through WinRT projections (winrt-* packages, installed by winocr).

    The differences from calling winocr.recognize_pil_sync are the main gain:
    * OcrEngine is created once per thread (not on every call);
    * SoftwareBitmap is built straight from numpy (RGBA8), without PIL;
    * no picklify (winocr's reflection over all attributes of the result);
    * the asyncio loop lives in the thread permanently (asyncio.run on every call costs ~1–3 ms).
    Typically 8–25 ms per title/row crop on a modern CPU.
    """

    name = "winrt"

    def __init__(self, lang: str = "en"):
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.storage.streams import DataWriter
        except ImportError:
            from winsdk.windows.globalization import Language
            from winsdk.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
            from winsdk.windows.media.ocr import OcrEngine
            from winsdk.windows.storage.streams import DataWriter
        self._Language, self._OcrEngine = Language, OcrEngine
        self._SoftwareBitmap, self._RGBA8, self._DataWriter = SoftwareBitmap, BitmapPixelFormat.RGBA8, DataWriter
        self.lang = lang
        if not OcrEngine.is_language_supported(Language(lang)):
            raise RuntimeError(f"Windows OCR language pack '{lang}' is not installed")
        self._local = threading.local()

    def _ctx(self):
        ctx = getattr(self._local, "ctx", None)
        if ctx is None:
            engine = self._OcrEngine.try_create_from_language(self._Language(self.lang))
            ctx = self._local.ctx = (engine, asyncio.new_event_loop())
        return ctx

    def recognize(self, img: np.ndarray) -> list[OcrLine]:
        rgba = cv2.cvtColor(img, cv2.COLOR_GRAY2RGBA if img.ndim == 2 else cv2.COLOR_BGR2RGBA)
        h, w = rgba.shape[:2]
        writer = self._DataWriter()
        writer.write_bytes(rgba.tobytes())
        bitmap = self._SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), self._RGBA8, w, h)
        engine, loop = self._ctx()

        async def run():
            return await engine.recognize_async(bitmap)

        result = loop.run_until_complete(run())
        out: list[OcrLine] = []
        for line in result.lines:
            rects = [wd.bounding_rect for wd in line.words]
            if not rects:
                continue
            x1 = min(r.x for r in rects)
            y1 = min(r.y for r in rects)
            x2 = max(r.x + r.width for r in rects)
            y2 = max(r.y + r.height for r in rects)
            out.append(OcrLine(line.text.strip(), Rect.from_xyxy(x1, y1, x2, y2), 1.0))
        return out


class WinOcrBackend(OcrBackend):
    """Windows.Media.Ocr through the winocr package: ~15–40 ms per crop, without a GPU or models. Requires the OCR
    language pack (English) to be installed in Windows."""

    name = "winocr"

    def __init__(self, lang: str = "en"):
        import winocr
        from PIL import Image  # winocr depends on Pillow
        self._winocr = winocr
        self._Image = Image
        self.lang = lang
        self._local = threading.local()

    def _call(self, pil):
        fn = getattr(self._winocr, "recognize_pil_sync", None)
        if fn is not None:
            return fn(pil, self.lang)
        loop = getattr(self._local, "loop", None)
        if loop is None:
            loop = self._local.loop = asyncio.new_event_loop()
        return loop.run_until_complete(self._winocr.recognize_pil(pil, self.lang))

    def recognize(self, img: np.ndarray) -> list[OcrLine]:
        if img.ndim == 2:
            rgb = cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
        else:
            rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        res = self._call(self._Image.fromarray(rgb))
        lines = res.get("lines", []) if isinstance(res, dict) else []
        out: list[OcrLine] = []
        for ln in lines:
            words = ln.get("words", [])
            if not words:
                continue
            xs, ys, x2s, y2s = [], [], [], []
            for w in words:
                br = w.get("bounding_rect", {})
                xs.append(br.get("x", 0)); ys.append(br.get("y", 0))
                x2s.append(br.get("x", 0) + br.get("width", 0)); y2s.append(br.get("y", 0) + br.get("height", 0))
            out.append(OcrLine(ln.get("text", "").strip(), Rect.from_xyxy(min(xs), min(ys), max(x2s), max(y2s)), 1.0))
        return out


class RapidOcrBackend(OcrBackend):
    """RapidOCR (PaddleOCR -> ONNX). A bit slower (~60–150 ms), but cross-platform and more accurate on stylized
    fonts. The detector is turned off for small row crops."""

    name = "rapidocr"

    def __init__(self, threads: int = 2):
        from rapidocr_onnxruntime import RapidOCR
        try:
            # do not let onnxruntime take all cores while the game is running
            self._engine = RapidOCR(intra_op_num_threads=threads, inter_op_num_threads=1)
        except TypeError:
            self._engine = RapidOCR()
        self._lock = threading.Lock()   # onnxruntime is thread-safe, but RapidOCR keeps state

    def recognize_line(self, img: np.ndarray) -> list[OcrLine]:
        """Recognition only (without the DB detector and the rotation classifier): 5–10 times faster."""
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        with self._lock:
            result, _ = self._engine(img, use_det=False, use_cls=False, use_rec=True)
        out: list[OcrLine] = []
        h, w = img.shape[:2]
        for item in result or []:
            text, score = (item[0], item[1]) if len(item) == 2 else (item[1], item[2])
            if str(text).strip():
                out.append(OcrLine(str(text).strip(), Rect(0, 0, w, h), float(score)))
        return out

    def recognize(self, img: np.ndarray) -> list[OcrLine]:
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        with self._lock:
            result, _ = self._engine(img, use_cls=False)
        out: list[OcrLine] = []
        for box, text, score in result or []:
            pts = np.asarray(box, dtype=np.float32)
            x1, y1 = pts.min(axis=0)
            x2, y2 = pts.max(axis=0)
            out.append(OcrLine(str(text).strip(), Rect.from_xyxy(x1, y1, x2, y2), float(score)))
        out.sort(key=lambda l: (l.box.y, l.box.x))
        return out


def create_ocr_backend(kind: str = "auto", lang: str = "en") -> OcrBackend:
    order = {"auto": ["winrt", "winocr", "rapidocr"] if sys.platform == "win32" else ["rapidocr"],
             "winrt": ["winrt", "winocr"], "winocr": ["winocr"], "rapidocr": ["rapidocr"]}[kind]
    makers = {"winrt": lambda: WinRtOcrBackend(lang), "winocr": lambda: WinOcrBackend(lang),
              "rapidocr": lambda: RapidOcrBackend()}
    errors = []
    for name in order:
        try:
            backend = makers[name]()
            log.info("OCR backend: %s", name)
            return backend
        except Exception as exc:  # ImportError / the language pack is missing
            errors.append(f"{name}: {exc}")
    raise RuntimeError("No OCR backend available: " + "; ".join(errors))


# ---------------------------------------------------------------------------
class OcrEngine:
    """Facade: preprocessing + OCR + box conversion + an LRU cache by crop hash.

    The cache is critical for the CPU: an Expedition/Ritual window is static, and the same picture does not need OCR
    again. The hash is calculated from a reduced and coarsened copy, so flickering backgrounds and animations do not
    cause cache misses.
    """

    def __init__(self, backend: OcrBackend, upscale: float = 2.0, cache_size: int = 256,
                 dump_dir: Path | None = None):
        self.backend = backend
        self.upscale = upscale
        self._cache: OrderedDict[bytes, list[OcrLine]] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()
        self._dump_dir = dump_dir
        self._dump_n = 0
        if dump_dir:
            dump_dir.mkdir(parents=True, exist_ok=True)

    def set_backend(self, backend: OcrBackend) -> None:
        """Switch the engine on the fly (the client turned out to be Russian)."""
        with self._lock:
            self.backend = backend
            self._cache.clear()

    @staticmethod
    def image_key(img: np.ndarray, extra: str = "") -> bytes:
        small = cv2.resize(luminance_max(img), (64, max(8, int(64 * img.shape[0] / max(1, img.shape[1])))),
                           interpolation=cv2.INTER_AREA)
        small = (small >> 4).tobytes()     # 16 levels of brightness: robust to noise
        h = hashlib.blake2b(small, digest_size=16)
        h.update(f"{img.shape}{extra}".encode())
        return h.digest()

    def read(self, img: np.ndarray, mode: Prep = Prep.GRAY, scale: float | None = None,
             use_cache: bool = True, line: bool = False) -> list[OcrLine]:
        """line=True: the crop holds one line of text, so the backend may skip detection."""
        if img is None or img.size == 0 or min(img.shape[:2]) < 4:
            return []
        scale = self.upscale if scale is None else scale
        key = self.image_key(img, f"{mode.value}{scale}{int(line)}") if use_cache else b""
        if use_cache:
            with self._lock:
                hit = self._cache.get(key)
                if hit is not None:
                    self._cache.move_to_end(key)
                    return hit
        pad = 0 if mode is Prep.DARK else 12      # a white margin around parchment is an unneeded contrasting edge
        prepared = preprocess(img, mode, scale, pad)
        if self._dump_dir is not None:
            self._dump_n += 1
            cv2.imwrite(str(self._dump_dir / f"ocr_{self._dump_n:05d}.png"), prepared)
        try:
            raw = self.backend.recognize_line(prepared) if line else self.backend.recognize(prepared)
        except Exception:
            log.exception("OCR backend failed")
            raw = []
        s = scale if mode is not Prep.NONE else 1.0
        lines = [OcrLine(l.text,
                         Rect.from_xyxy((l.box.x - pad) / s, (l.box.y - pad) / s,
                                        (l.box.x2 - pad) / s, (l.box.y2 - pad) / s),
                         l.conf)
                 for l in raw if l.text]
        if use_cache:
            with self._lock:
                self._cache[key] = lines
                if len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
        return lines

    def read_text(self, img: np.ndarray, mode: Prep = Prep.GRAY, scale: float | None = None,
                  line: bool = False) -> str:
        return "\n".join(l.text for l in self.read(img, mode, scale, line=line))

    def warmup_async(self) -> None:
        threading.Thread(target=self._warm, name="ocr-warmup", daemon=True).start()

    def _warm(self) -> None:
        import time as _t
        t0 = _t.perf_counter()
        try:
            self.backend.warmup()
            log.info("OCR warm-up: %.0f ms", (_t.perf_counter() - t0) * 1000)
        except Exception:
            log.exception("OCR warm-up failed")


def group_rows(lines: list[OcrLine], tol: float = 0.55) -> list[list[OcrLine]]:
    """Joins OCR fragments into lines by their vertical centre (RapidOCR often returns "14x" and "Exalted Orb" as
    separate boxes)."""
    if not lines:
        return []
    items = sorted(lines, key=lambda l: l.box.y + l.box.h / 2)
    med_h = float(np.median([l.box.h for l in items])) or 1.0
    rows: list[list[OcrLine]] = [[items[0]]]
    for l in items[1:]:
        last = rows[-1]
        cy = l.box.y + l.box.h / 2
        ly = np.mean([o.box.y + o.box.h / 2 for o in last])
        if abs(cy - ly) <= med_h * tol:
            last.append(l)
        else:
            rows.append([l])
    return [sorted(r, key=lambda l: l.box.x) for r in rows]


def merge_row(row: list[OcrLine]) -> OcrLine:
    box = row[0].box
    for l in row[1:]:
        box = Rect.from_xyxy(min(box.x, l.box.x), min(box.y, l.box.y), max(box.x2, l.box.x2), max(box.y2, l.box.y2))
    return OcrLine(" ".join(l.text for l in row), box, min(l.conf for l in row))
