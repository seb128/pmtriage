"""Typed facts about one source package in -proposed, read from its excuse."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

_TAG_RE = re.compile(r"<[^>]+>")
_OLD_BINARIES_LEFT_RE = re.compile(r"^old binaries left on (\S+): (.+) \(from (\S+)\)$")


class Model(BaseModel):
    """Base for every record class: unknown keys and type coercion are refused."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class OldBinariesLeft(Model):
    """One "old binaries left on" excuse line (britney reason ``cruft``)."""

    architecture: str
    binaries: list[str]
    from_version: str


class PackageFacts(Model):
    """What the excuse says about one source; only the fields the cases read."""

    source: str
    old_version: str | None
    new_version: str
    reasons: list[str]
    current_age: float | None
    old_binaries_left: list[OldBinariesLeft]
    old_binaries: dict[str, list[str]]


def strip_html(text: str) -> str:
    return _TAG_RE.sub("", text).strip()


def _old_binaries_left(lines: list[str]) -> list[OldBinariesLeft]:
    result = []
    for line in lines:
        m = _OLD_BINARIES_LEFT_RE.match(line)
        if m:
            result.append(
                OldBinariesLeft(
                    architecture=m.group(1),
                    binaries=[b.strip() for b in m.group(2).split(",")],
                    from_version=m.group(3),
                )
            )
    return result


def from_excuse(entry: dict[str, Any]) -> PackageFacts:
    """Build the facts for one ``sources`` entry of ``update_excuses.yaml``."""
    lines = [strip_html(str(line)) for line in entry.get("excuses") or [] if line]
    old_version = entry.get("old-version")
    age = (entry.get("policy_info") or {}).get("age") or {}
    current_age = age.get("current-age")
    return PackageFacts(
        source=str(entry["source"]),
        old_version=None if old_version in (None, "-") else str(old_version),
        new_version=str(entry["new-version"]),
        reasons=[str(r) for r in entry.get("reason") or []],
        current_age=None if current_age is None else float(current_age),
        old_binaries_left=_old_binaries_left(lines),
        old_binaries={
            str(v): [str(b) for b in bins]
            for v, bins in (entry.get("old-binaries") or {}).items()
        },
    )
