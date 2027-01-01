"""Downloads the currency icons for the badges and (optionally) the icons of all items on the poe.ninja exchange as
templates for IconMatcher (Ritual / inventory).

    python -m tools.fetch_assets            # exalted/divine/chaos -> assets/icons
    python -m tools.fetch_assets --icons    # + all items -> assets/templates/icons

The overlay calls ``start_icon_templates`` itself at start if there are no templates yet.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import re
import threading
import time
from typing import Callable

import cv2
import httpx
import numpy as np

import config
from pricing.providers import PoeNinjaProvider

log = logging.getLogger(__name__)

BADGE_ICONS = {"exalted": "Exalted Orb", "divine": "Divine Orb", "chaos": "Chaos Orb"}


def _save_png(data: bytes, path) -> bool:
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED) if data else None
    if img is None:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    # not cv2.imwrite: on Windows it garbles accented letters in file names
    return path.write_bytes(cv2.imencode(".png", img)[1].tobytes()) > 0


TRADE_STATIC = "https://www.pathofexile.com/api/trade2/data/static"
CDN = "https://web.poecdn.com"
RECHECK_S = 7 * 86400          # icons of new items are downloaded once a week


def template_path(name: str):
    return config.TEMPLATES_DIR / "icons" / (re.sub(r"[^\w' -]", "", name).strip() + ".png")


async def _trade_items(client: httpx.AsyncClient, say: Callable[[str], None]) -> dict[str, str]:
    """All exchange items from the trade reference data. poe.ninja only has the ones with a price, and without a
    picture a rare item would be taken for a similar one (runes, omens)."""
    try:
        r = await client.get(TRADE_STATIC)
        r.raise_for_status()
        groups = r.json()["result"]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        say(f"FAIL trade static: {exc}")
        return {}
    return {e["text"]: CDN + e["image"] for g in groups if g.get("id") != "Waystones"
            for e in g.get("entries", []) if e.get("image") and e.get("text")}


async def run(all_icons: bool, league: str, say: Callable[[str], None] = print, only_missing: bool = False) -> int:
    """Returns the number of saved icons. only_missing: do not download the ones already there."""
    prov = PoeNinjaProvider()
    league = await prov.resolve_league(league)
    cats = PoeNinjaProvider.CATEGORIES if all_icons else ("Currency",)
    sem = asyncio.Semaphore(4)
    async with httpx.AsyncClient(timeout=20, headers=prov.headers) as client:
        items: dict[str, str] = {}
        for cat in cats:
            try:
                r = await client.get(f"{prov.BASE}/economy/exchange/current/overview",
                                     params={"league": league, "type": cat})
                r.raise_for_status()
            except httpx.HTTPError as exc:          # one category must not ruin the rest
                say(f"FAIL {cat}: {exc}")
                continue
            for it in r.json().get("items", []):
                if it.get("image"):
                    items[it["name"]] = it["image"]

        if all_icons:
            items = {**await _trade_items(client, say), **items}

        async def dl(name: str, url: str, path) -> bool:
            async with sem:
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    ok = _save_png(resp.content, path)
                    say(("ok   " if ok else "FAIL ") + name)
                    return ok
                except httpx.HTTPError as exc:
                    say(f"FAIL {name} {exc}")
                    return False

        jobs = [dl(n, items[full], config.ICONS_DIR / f"{n}.png") for n, full in
                ((k, v) for k, v in BADGE_ICONS.items()) if full in items]
        if all_icons:
            jobs += [dl(name, url, template_path(name)) for name, url in items.items()
                     if not (only_missing and template_path(name).exists())]
        return sum(await asyncio.gather(*jobs))


def start_icon_templates(matcher, league: str) -> threading.Thread | None:
    """Download the missing icon templates in the background and reload them into ``matcher``: all of them on the
    first start, then the new ones once a week. Without them Ritual and the stash do not recognize items."""
    mark = config.CACHE_DIR / "icons_checked"
    if len(matcher) and mark.exists() and time.time() - mark.stat().st_mtime < RECHECK_S:
        return None

    def work() -> None:
        try:
            n = asyncio.run(run(True, league, say=log.debug, only_missing=True))
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.touch()
        except Exception as exc:
            log.warning("icon templates download failed: %s", exc)
            return
        log.info("icon templates downloaded: %d", n)
        if n:
            matcher.reload()

    t = threading.Thread(target=work, name="icon-templates", daemon=True)
    t.start()
    return t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--icons", action="store_true", help="download all exchange item icons as templates")
    ap.add_argument("--league", default="auto")
    args = ap.parse_args()
    asyncio.run(run(args.icons, args.league))


if __name__ == "__main__":
    main()
