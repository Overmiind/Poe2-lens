"""Reading the screen of the Russian client: the PP-OCRv5 model for East Slavic languages (Apache 2.0).

The model (8 MB) is downloaded only when it is needed and is kept in ``.cache/models``. It reads ready-made rows, which
is enough: the overlay splits the screen into rows itself. Only onnxruntime is needed: there is no RapidOCR package for
Python 3.13+. The model knows Latin letters too: it reads the Expedition rows of the English client more accurately than
Windows OCR (27 of 28 rows without errors against 20), see ``start_row_reader``. Not a single error on 128 rows of real
Expedition windows (1080p and 1440p).
"""
from __future__ import annotations

import hashlib
import logging
import math
import threading
from pathlib import Path
from typing import Callable

import cv2
import httpx
import numpy as np

from core.geometry import Rect
from vision.ocr_engine import OcrBackend, OcrLine, create_ocr_backend

log = logging.getLogger(__name__)

URL = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/eslav_PP-OCRv5_rec_mobile.onnx"
SHA256 = "08705d6721849b1347d26187f15a5e362c431963a2a62bfff4feac578c489aab"


def model_file(cache_dir: Path) -> Path:
    """Where the model is (it may not be downloaded yet)."""
    return cache_dir / "models" / URL.rsplit("/", 1)[1]


def model_path(cache_dir: Path) -> Path:
    """The downloaded and verified model. A network error or foreign contents raise an exception."""
    path = model_file(cache_dir)
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == SHA256:
        return path
    r = httpx.get(URL, timeout=120, follow_redirects=True, headers={"User-Agent": "poe2-overlay/0.2"})
    r.raise_for_status()
    if hashlib.sha256(r.content).hexdigest() != SHA256:
        raise ValueError("the OCR model has an unexpected checksum")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(r.content)
    tmp.replace(path)
    return path


class CyrillicOcrBackend(OcrBackend):
    name = "ppocr-eslav"
    HEIGHT, MIN_WIDTH = 48, 320

    def __init__(self, model: Path, threads: int = 2):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads, opts.inter_op_num_threads = threads, 1       # the game needs the cores
        opts.log_severity_level = 3
        self._session = ort.InferenceSession(str(model), opts, providers=["CPUExecutionProvider"])
        self._input = self._session.get_inputs()[0].name
        # 0 is the CTC "blank", the last one is a space
        self._chars = ["", *self._session.get_modelmeta().custom_metadata_map["character"].splitlines(), " "]
        self._lock = threading.Lock()

    def recognize_line(self, img: np.ndarray) -> list[OcrLine]:
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        h, w = img.shape[:2]
        tw = max(1, math.ceil(self.HEIGHT * w / h))
        x = cv2.resize(img, (tw, self.HEIGHT)).astype(np.float32).transpose(2, 0, 1) / 127.5 - 1
        batch = np.zeros((1, 3, self.HEIGHT, max(self.MIN_WIDTH, tw)), np.float32)
        batch[0, :, :, :tw] = x
        with self._lock:
            probs = self._session.run(None, {self._input: batch})[0][0]
        best = probs.argmax(axis=1)
        keep = (best != 0) & np.concatenate(([True], best[1:] != best[:-1]))
        text = "".join(self._chars[i] for i in best[keep] if i < len(self._chars)).strip()
        conf = float(probs.max(axis=1)[keep].mean()) if keep.any() else 0.0
        return [OcrLine(text, Rect(0, 0, w, h), conf)] if text else []

    def recognize(self, img: np.ndarray) -> list[OcrLine]:
        return self.recognize_line(img)


def start_row_reader(kind: str, main: OcrBackend, ready: Callable[[OcrBackend], None], cache_dir: Path) -> threading.Thread | None:
    """The model for the Expedition rows, in the background (downloaded the first time). Only in place of Windows OCR
    and only with ``ocr_backend: auto``; if it fails, the main engine reads the rows."""
    if kind != "auto" or main.name not in ("winrt", "winocr"):
        return None

    def run() -> None:
        try:
            backend = CyrillicOcrBackend(model_path(cache_dir))
            backend.warmup()
        except Exception as exc:                  # no onnxruntime, network or disk space
            log.warning("row OCR model: %s; Windows OCR is used", exc)
            return
        log.info("row OCR backend: %s", backend.name)
        ready(backend)
    t = threading.Thread(target=run, name="row-ocr", daemon=True)
    t.start()
    return t


def create_russian_backend(kind: str, cache_dir: Path) -> OcrBackend:
    """The PP-OCRv5 model or, if it is missing, Windows OCR with the Russian language pack. kind is ``ocr_backend``."""
    if kind not in ("winrt", "winocr"):
        try:
            backend = CyrillicOcrBackend(model_path(cache_dir))
            log.info("OCR backend: %s", backend.name)
            return backend
        except Exception as exc:                  # no onnxruntime, network or disk space
            log.warning("Cyrillic OCR model: %s", exc)
            kind = "winrt"
    return create_ocr_backend(kind, "ru")
