"""Runs a module on a screenshot without the game and without Qt; the result is a PNG.

    python -m tools.run_on_screenshot shot.png --module expedition --mock -o out.png
    python -m tools.run_on_screenshot shot.png --module hover --cursor 1210,640
    python -m tools.run_on_screenshot shot.png --module ritual --debug
    python -m tools.run_on_screenshot shot.png --module stash
"""
from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path

import cv2

import config
from modules.base import ModuleContext, Tick
from modules.expedition import ExpeditionModule
from modules.hover_checker import HoverChecker
from modules.ritual import RitualModule
from modules.stash_value import StashValueModule
from pricing.cache import PriceCache
from pricing.market_service import MarketService
from pricing.providers import create_provider
from ui.cv_preview import render
from vision.capture import ImageFileSource
from vision.ocr_engine import OcrEngine, create_ocr_backend
from vision.templates import IconMatcher, IconMemory

MODULES = {"expedition": ExpeditionModule, "ritual": RitualModule, "hover": HoverChecker,
           "stash": StashValueModule}


def build_context(mock: bool, debug: bool, league: str | None = None, icons_dir=None) -> ModuleContext:
    s = config.settings
    ocr = OcrEngine(create_ocr_backend(s.ocr_backend, s.ocr_lang), s.ocr_upscale)
    market = MarketService(create_provider("mock" if mock else s.price_provider),
                           None if mock else PriceCache(config.CACHE_DIR / "prices_v2.sqlite"),
                           league or ("Mock" if mock else s.league))
    if not market.ready:
        market.refresh()
    return ModuleContext(ocr=ocr, market=market, settings=s,
                         icon_matcher=IconMatcher(Path(icons_dir) if icons_dir else config.TEMPLATES_DIR / "icons"),
                         icon_memory=IconMemory(config.CACHE_DIR / "icon_memory.json"), debug=debug)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--module", choices=list(MODULES), default="expedition")
    ap.add_argument("--cursor", default=None, help="x,y in screenshot pixels (hover)")
    ap.add_argument("--mock", action="store_true", help="mock prices (offline)")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--icons", default=None, help="icon templates dir (default assets/templates/icons)")
    ap.add_argument("-o", "--out", default="out.png")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    cursor = tuple(int(v) for v in args.cursor.split(",")) if args.cursor else None
    src = ImageFileSource(args.image, config.settings.ui_scale, cursor)
    ctx = build_context(args.mock, args.debug, icons_dir=args.icons)
    module = MODULES[args.module](ctx)
    tick = Tick(now=time.monotonic() + 10, client=src.rect, scaler=src.scaler, grab=src.grab, cursor=cursor,
                resting=cursor is not None, rest_serial=1)
    t0 = time.perf_counter()
    out = module.process(tick)
    dt = (time.perf_counter() - t0) * 1000
    # the second run checks the cache (it must be almost instant)
    tick.now += 10
    tick.rest_serial += 1
    t1 = time.perf_counter()
    module.process(tick)
    dt2 = (time.perf_counter() - t1) * 1000
    items = out.items if out else []
    print(f"{args.module}: {len(items)} draw items, first pass {dt:.0f} ms, cached pass {dt2:.0f} ms")
    for it in items:
        print("  ", it)
    cv2.imwrite(args.out, render(src.image, items, debug=True))
    print("saved", args.out)


if __name__ == "__main__":
    main()
