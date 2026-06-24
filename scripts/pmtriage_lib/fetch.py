"""Fetch proposed-migration data files into the local ``data/`` cache."""

from __future__ import annotations

import os
import time
import urllib.request

from . import config, excuses
from .status import Status, resolve


def is_fresh(path: str, max_age_hours: float) -> bool:
    """True if ``path`` exists, is non-empty, and is younger than ``max_age_hours``."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    age_seconds = time.time() - os.path.getmtime(path)
    return age_seconds < max_age_hours * 3600


def _fetch_plain(dest: str, url: str, log) -> str:
    """Download ``url`` to ``dest`` (atomic replace). Returns ``dest``."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    log(f"downloading {url}")
    tmp = dest + ".tmp"
    total = 0
    with urllib.request.urlopen(url) as response, open(tmp, "wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
            total += len(chunk)
    os.replace(tmp, dest)
    log(f"downloaded {total / 1e6:.1f} MB -> {dest}")
    return dest


def ensure_fresh_full(
    dest: str = config.FULL_EXCUSES_PATH,
    url: str = config.FULL_EXCUSES_URL,
    max_age_hours: float = 6.0,
    force: bool = False,
    status: Status | None = None,
) -> str:
    """Download and decompress the full excuses (xz) unless a fresh copy exists."""
    log = resolve(status)
    if not force and is_fresh(dest, max_age_hours):
        age_h = (time.time() - os.path.getmtime(dest)) / 3600
        log(f"full excuses cache fresh ({age_h:.1f}h old) -> {dest}")
        return dest
    if force:
        log("--refresh: forcing full excuses re-download")
    else:
        log(f"full excuses cache missing or stale (> {max_age_hours}h); refreshing")

    os.makedirs(os.path.dirname(dest), exist_ok=True)
    xz_tmp = dest + ".xz.tmp"
    log(f"downloading full excuses (xz) from {url}")
    total = 0
    with urllib.request.urlopen(url) as response, open(xz_tmp, "wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
            total += len(chunk)
    log(f"downloaded {total / 1e6:.1f} MB (compressed); decompressing…")
    tmp = dest + ".tmp"
    excuses.decompress_xz_excuses(xz_tmp, tmp)
    os.replace(tmp, dest)
    os.unlink(xz_tmp)
    log(f"full excuses ready -> {dest}")
    return dest


def ensure_fresh_team_mapping(
    dest: str = config.TEAM_MAPPING_PATH,
    url: str = config.TEAM_MAPPING_URL,
    max_age_hours: float = 24.0,
    force: bool = False,
    status: Status | None = None,
) -> str:
    """Download the package-team-mapping JSON unless a fresh copy exists."""
    log = resolve(status)
    if not force and is_fresh(dest, max_age_hours):
        age_h = (time.time() - os.path.getmtime(dest)) / 3600
        log(f"team mapping cache fresh ({age_h:.1f}h old) -> {dest}")
        return dest
    if force:
        log("--refresh: forcing team mapping re-download")
    else:
        log(f"team mapping cache missing or stale (> {max_age_hours}h); refreshing")
    return _fetch_plain(dest, url, log)
