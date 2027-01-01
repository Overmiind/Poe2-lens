"""Guide data files: campaign route, zone levels, regex groups, build guide, passive tree.

The built-in files are in ``assets/companion``. An edited copy in the ``companion_data`` folder next to ``main.py`` (or
the .exe) takes precedence, so the data can be updated after a patch without a rebuild.
"""
from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path

import config

log = logging.getLogger(__name__)

BUNDLED_DIR = config.ASSETS_DIR / "companion"
OVERRIDE_DIR = config.BASE_DIR / "companion_data"
WIKI_DIR = BUNDLED_DIR / "wiki"


def data_path(name: str) -> Path:
    """Path to the file ``name`` (``route.json``, for example): the user's copy or the built-in one."""
    own = OVERRIDE_DIR / name
    return own if own.exists() else BUNDLED_DIR / name


def load_json(name: str, default=None):
    p = data_path(name)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("companion data %s not loaded: %s", p, exc)
        return default


@lru_cache(maxsize=1)
def passive_tree() -> dict | None:
    """Passive tree (~1 MB): loaded once, on demand."""
    t = load_json("passivetree.json")
    if not t or not t.get("nodes"):
        return None
    t["byId"] = {n["id"]: n for n in t["nodes"]}
    return t


def wiki_picture(file: str) -> Path | None:
    for d in (OVERRIDE_DIR / "wiki", WIKI_DIR):
        p = d / file
        if p.exists():
            return p
    return None
