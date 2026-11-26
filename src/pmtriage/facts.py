"""Typed facts about one source package in -proposed, read from its excuse."""

from __future__ import annotations

import re
from typing import Any

from .builds import BuildFacts, BuildsReadFailed
from .debian import DebianStatus
from .model import Model

_TAG_RE = re.compile(r"<[^>]+>")
_BINARIES_LINE_RE = re.compile(r"^(old binaries left|missing build) on (\S+): (.+)$")
#: One version's group in such a line; britney joins them with "; ".
_GROUP_RE = re.compile(r"^(.+) \(from (\S+)\)$")
_UNSATISFIABLE_RE = re.compile(r"^(\S+)/(\S+) has unsatisfiable dependency$")
_MAIN_ON_UNIVERSE_RE = re.compile(r"^(\S+)/(\S+) in main cannot depend on (\S+) in universe$")


class OldBinariesLeft(Model):
    """One "old binaries left on" excuse line (britney reason ``cruft``)."""

    architecture: str
    binaries: list[str]
    from_version: str


class MissingBuild(Model):
    """One "missing build on" excuse line (britney reason ``missingbuild``):
    the binaries of an older version that are all the architecture has."""

    architecture: str
    binaries: list[str]
    from_version: str


class Unsatisfiable(Model):
    """One "<binary>/<arch> has unsatisfiable dependency" excuse line:
    britney names the binary, never the dependency it cannot meet."""

    binary: str
    architecture: str


class ComponentMismatch(Model):
    """A binary of this source in main that depends on a binary in
    universe, from the excuse's "<binary>/<arch> in main cannot depend on
    <dependency> in universe" lines, one per (binary, dependency)."""

    binary: str
    #: The universe binary britney names, not its source.
    dependency: str
    architectures: list[str]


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
    #: The "missing build on" lines; None when not recorded (a payload from
    #: before they were read).
    missing_build_on: list[MissingBuild] | None
    #: The build facts read from Launchpad; None when not read (no build
    #: reason, or a payload from before they were read).
    builds: BuildFacts | BuildsReadFailed | None = None
    #: The unsatisfiable-dependency lines; None when not recorded (a payload
    #: from before they were read).
    unsatisfiable: list[Unsatisfiable] | None = None
    #: The excuse's ``dependencies``: the britney items this one is blocked
    #: by, and those it must migrate after; None when not recorded (a
    #: payload from before they were read).
    blocked_by: list[str] | None = None
    migrate_after: list[str] | None = None
    #: The main-on-universe lines (new MIR requirement); None when not
    #: recorded (a payload from before they were read).
    component_mismatches: list[ComponentMismatch] | None = None
    #: britney's ``is-candidate``: nothing blocks the source; None when not
    #: recorded (a payload from before it was read).
    is_candidate: bool | None = None
    #: The bugs of a release-team block hint (``policy_info.block-bugs``,
    #: reason ``block``); None when not recorded.
    block_bugs: list[int] | None = None
    #: The verdict of britney's autopkgtest policy (``REJECTED_PERMANENTLY``
    #: for a regression, ``REJECTED_TEMPORARILY`` while tests wait or run);
    #: None when absent or not recorded.
    autopkgtest_verdict: str | None = None
    #: The Debian status, read for a source that is not a candidate; None
    #: when not read.
    debian: DebianStatus | None = None


def strip_html(text: str) -> str:
    return _TAG_RE.sub("", text).strip()


def _binaries_lines(lines: list[str], kind: str) -> list[tuple[str, list[str], str]]:
    """(architecture, binaries, from version) of each version group of the
    lines of ``kind``: a line lists one group per old version left there,
    as ``foo, bar (from 1.0); baz (from 0.9)``."""
    result = []
    for line in lines:
        m = _BINARIES_LINE_RE.match(line)
        if not m or m.group(1) != kind:
            continue
        for group in m.group(3).split("; "):
            g = _GROUP_RE.match(group.strip())
            if g:
                result.append((m.group(2), [b.strip() for b in g.group(1).split(",")], g.group(2)))
    return result


def _component_mismatches(lines: list[str]) -> list[ComponentMismatch]:
    """Each (binary, dependency) once, in excuse order, with the
    architectures britney gave it on."""
    found: dict[tuple[str, str], list[str]] = {}
    for line in lines:
        m = _MAIN_ON_UNIVERSE_RE.match(line)
        if m:
            arches = found.setdefault((m.group(1), m.group(3)), [])
            if m.group(2) not in arches:
                arches.append(m.group(2))
    return [
        ComponentMismatch(binary=b, dependency=d, architectures=sorted(a))
        for (b, d), a in found.items()
    ]


def _linked_bugs(policy_info: dict[str, Any]) -> list[int]:
    """Launchpad bug numbers linked on the excuse. ``rc-bugs`` is not read:
    those are Debian bug numbers."""
    linked = policy_info.get("update-excuse")
    if not isinstance(linked, dict):
        return []
    return sorted({int(k) for k in linked if str(k).isdigit()})


def _block_bugs(policy_info: dict[str, Any]) -> list[int]:
    hint = policy_info.get("block-bugs")
    if not isinstance(hint, dict):
        return []
    return sorted({int(k) for k in hint if str(k).isdigit()})


def _verdict(policy_info: dict[str, Any], policy: str) -> str | None:
    found = policy_info.get(policy)
    verdict = found.get("verdict") if isinstance(found, dict) else None
    return None if verdict is None else str(verdict)


def from_excuse(entry: dict[str, Any]) -> PackageFacts:
    """Build the facts for one ``sources`` entry of ``update_excuses.yaml``."""
    lines = [strip_html(str(line)) for line in entry.get("excuses") or [] if line]
    old_version = entry.get("old-version")
    policy_info = entry.get("policy_info") or {}
    age = policy_info.get("age") or {}
    current_age = age.get("current-age")
    missing = entry.get("missing-builds") or {}
    waits = entry.get("dependencies") or {}
    return PackageFacts(
        source=str(entry["source"]),
        old_version=None if old_version in (None, "-") else str(old_version),
        new_version=str(entry["new-version"]),
        reasons=[str(r) for r in entry.get("reason") or []],
        current_age=None if current_age is None else float(current_age),
        old_binaries_left=[
            OldBinariesLeft(architecture=a, binaries=b, from_version=v)
            for a, b, v in _binaries_lines(lines, "old binaries left")
        ],
        missing_build_on=[
            MissingBuild(architecture=a, binaries=b, from_version=v)
            for a, b, v in _binaries_lines(lines, "missing build")
        ],
        old_binaries={
            str(v): [str(b) for b in bins] for v, bins in (entry.get("old-binaries") or {}).items()
        },
        linked_bugs=_linked_bugs(policy_info),
        missing_builds=[str(a) for a in missing.get("on-architectures") or []],
        unsatisfiable=[
            Unsatisfiable(binary=m.group(1), architecture=m.group(2))
            for line in lines
            if (m := _UNSATISFIABLE_RE.match(line))
        ],
        blocked_by=[str(i) for i in waits.get("blocked-by") or []],
        migrate_after=[str(i) for i in waits.get("migrate-after") or []],
        component_mismatches=_component_mismatches(lines),
        is_candidate=bool(entry.get("is-candidate")),
        block_bugs=_block_bugs(policy_info),
        autopkgtest_verdict=_verdict(policy_info, "autopkgtest"),
    )
