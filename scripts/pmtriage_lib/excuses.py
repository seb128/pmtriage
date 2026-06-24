"""Parsing of proposed-migration excuses data.

Two data sources are used:

* ``update_excuses.yaml`` (full, xz-compressed) — top-level
  ``{generated-date, sources: [...]}``;  entries are direct dicts;
  ``excuses`` strings may contain HTML (stripped by ``facts.py``).
  This is the authoritative source for all package data.

* ``package-team-mapping.json`` — ``{team: [source_package, ...]}``.
  Used only by ``pmtriage team`` to enumerate which packages belong to a team.
  Much lighter than loading the full excuses.
"""

from __future__ import annotations

import json
import lzma
from typing import Any

import yaml


def load_full_excuses(path: str) -> dict[str, Any]:
    """Load the full excuses YAML (plain, already decompressed) at ``path``."""
    with open(path, "r") as handle:
        data = yaml.load(handle, Loader=yaml.CSafeLoader)
    if not isinstance(data, dict):
        raise ValueError(f"full excuses file {path!r} did not parse to a mapping")
    return data


def decompress_xz_excuses(src_path: str, dest_path: str) -> None:
    """Decompress an xz-compressed excuses file to ``dest_path``."""
    with lzma.open(src_path, "rb") as src, open(dest_path, "wb") as dst:
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            dst.write(chunk)


def find_package_in_full(
    data: dict[str, Any], package: str
) -> dict[str, Any] | None:
    """Locate ``package`` in a full excuses file (``sources`` list).

    Returns the raw source entry dict, or ``None`` when not found.
    """
    for entry in data.get("sources") or []:
        if isinstance(entry, dict) and entry.get("source") == package:
            return entry
    return None


def entry_dictitems(entry: dict[str, Any]) -> dict[str, Any]:
    """Return the normalised payload of a full-excuses entry.

    Full-excuses entries are already the payload (no ``data.dictitems`` wrapper).
    """
    return entry


def load_team_mapping(path: str) -> dict[str, list[str]]:
    """Load the package-team-mapping JSON at ``path``.

    Returns ``{team: [source_package, ...]}``.
    """
    with open(path, "r") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"team mapping {path!r} did not parse to a mapping")
    return data


def packages_for_team(
    mapping: dict[str, list[str]], team: str
) -> list[str]:
    """Return the source packages owned by ``team``.

    Raises ``KeyError`` (with available teams) when the team is absent.
    """
    packages = mapping.get(team)
    if packages is None:
        available = ", ".join(sorted(mapping.keys()))
        raise KeyError(f"team {team!r} not found. Available teams: {available}")
    return list(packages)
