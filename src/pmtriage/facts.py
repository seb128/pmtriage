"""Typed facts about one source package in -proposed, read from its excuse."""

from __future__ import annotations

import re
from typing import Any

from .builds import BuildFacts, BuildsReadFailed
from .model import Model

_TAG_RE = re.compile(r"<[^>]+>")
_OLD_BINARIES_LEFT_RE = re.compile(r"^old binaries left on (\S+): (.+) \(from (\S+)\)$")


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
    #: Bugs linked on the excuse (``policy_info.update-excuse``), the first
    #: source of candidate bugs (ticket 04).
    linked_bugs: list[int]
    #: The architectures in the excuse's ``missing-builds`` key; None when
    #: not recorded (a payload from before it was read).
    missing_builds: list[str] | None
    #: The build facts read from Launchpad; None when not read (no build
    #: reason, or a payload from before they were read).
    builds: BuildFacts | BuildsReadFailed | None = None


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


def _linked_bugs(policy_info: dict[str, Any]) -> list[int]:
    """Launchpad bug numbers linked on the excuse. ``rc-bugs`` is not read:
    those are Debian bug numbers."""
    linked = policy_info.get("update-excuse")
    if not isinstance(linked, dict):
        return []
    return sorted({int(k) for k in linked if str(k).isdigit()})


def from_excuse(entry: dict[str, Any]) -> PackageFacts:
    """Build the facts for one ``sources`` entry of ``update_excuses.yaml``."""
    lines = [strip_html(str(line)) for line in entry.get("excuses") or [] if line]
    old_version = entry.get("old-version")
    policy_info = entry.get("policy_info") or {}
    age = policy_info.get("age") or {}
    current_age = age.get("current-age")
    missing = entry.get("missing-builds") or {}
    return PackageFacts(
        source=str(entry["source"]),
        old_version=None if old_version in (None, "-") else str(old_version),
        new_version=str(entry["new-version"]),
        reasons=[str(r) for r in entry.get("reason") or []],
        current_age=None if current_age is None else float(current_age),
        old_binaries_left=_old_binaries_left(lines),
        old_binaries={
            str(v): [str(b) for b in bins] for v, bins in (entry.get("old-binaries") or {}).items()
        },
        linked_bugs=_linked_bugs(policy_info),
        missing_builds=[str(a) for a in missing.get("on-architectures") or []],
    )
