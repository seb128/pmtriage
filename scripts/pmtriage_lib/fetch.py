"""Fetch the proposed-migration excuses YAML into the local ``data/`` cache."""

from __future__ import annotations

import os
import time
import urllib.request

from . import config
from .status import Status, resolve


def is_fresh(path: str, max_age_hours: float) -> bool:
    """True if ``path`` exists, is non-empty, and is younger than ``max_age_hours``."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    age_seconds = time.time() - os.path.getmtime(path)
    return age_seconds < max_age_hours * 3600


def fetch(
    dest: str = config.EXCUSES_PATH,
    url: str = config.EXCUSES_URL,
    status: Status | None = None,
) -> str:
    """Download the excuses YAML to ``dest`` (atomic replace). Returns ``dest``."""
    log = resolve(status)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    log(f"downloading excuses YAML from {url}")
    tmp = dest + ".tmp"
    total = 0
    with urllib.request.urlopen(url) as response, open(tmp, "wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
            total += len(chunk)
    os.replace(tmp, dest)
    log(f"downloaded {total / 1e6:.1f} MB -> {dest}")
    return dest


def ensure_fresh(
    dest: str = config.EXCUSES_PATH,
    url: str = config.EXCUSES_URL,
    max_age_hours: float = 6.0,
    force: bool = False,
    status: Status | None = None,
) -> str:
    """Download the excuses YAML unless a fresh cached copy already exists."""
    log = resolve(status)
    if not force and is_fresh(dest, max_age_hours):
        age_h = (time.time() - os.path.getmtime(dest)) / 3600
        log(f"excuses cache fresh ({age_h:.1f}h old, < {max_age_hours}h) -> {dest}")
        return dest
    if force:
        log("--refresh: forcing excuses re-download")
    else:
        log(f"excuses cache missing or stale (> {max_age_hours}h); refreshing")
    return fetch(dest, url, status=status)
