"""Build facts for a source with a build reason (tickets 01, 02, 09).

The candidate version's build records come from every publication of that
version, in every series: ``getBuilds`` on a publication returns only the
builds made in its series, so a version copied forward into a new series
would otherwise look unbuilt (ticket 09). On each architecture the record
of the newest series wins.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Literal

from .model import Model

if TYPE_CHECKING:
    from .facts import PackageFacts
    from .lp_read import Reader

#: The excuse reasons that make pmtriage read a source's builds (ticket 09).
BUILD_REASONS = frozenset({"missingbuild", "no-binaries", "cruft"})
#: The reasons under which britney reports an architecture without binaries.
_MISSING_REASONS = frozenset({"missingbuild", "no-binaries"})

#: Launchpad build states, verbatim.
BUILDING_STATES = frozenset(
    {"Needs building", "Currently building", "Uploading build", "Gathering build output"}
)

SUCCESS_STATE = "Successfully built"
FAILED_STATE = "Failed to build"
CHROOT_STATE = "Chroot problem"
DEPENDENCY_WAIT_STATE = "Dependency wait"

#: The state of the candidate on one missing architecture. The first four
#: are recognised, nothing to file (ticket 01; ``builder-fault`` is
#: report-only, ticket 02). The others are left to the cases of later
#: slices: ``failed`` (FTBFS: the release version built there or has no
#: record), ``dependency-wait`` (dropped architecture, missing from
#: Ubuntu), ``no-record`` (dropped architecture), ``other`` (any other
#: state, such as ``Cancelled build`` or ``Failed to upload``).
ArchitectureState = Literal[
    "pending",
    "built",
    "failing-in-release",
    "builder-fault",
    "failed",
    "dependency-wait",
    "no-record",
    "other",
]

#: The build read a failure is recorded under.
BuildLookup = Literal["candidate-builds", "release-builds"]

Group = Literal[
    "pending or running",
    "unpublished or in NEW",
    "already failing in release",
    "builder fault",
    "not yet classified",
    "lookup failed",
]

#: The summary group of a source whose missing architectures (other than
#: ``built`` ones) are all in one recognised state.
_GROUPS: dict[ArchitectureState, Group] = {
    "pending": "pending or running",
    "failing-in-release": "already failing in release",
    "builder-fault": "builder fault",
}


class BuildRecord(Model):
    """One build of a version on one architecture, in one series."""

    architecture: str
    series: str
    state: str
    build_log_url: str | None
    #: The unmet build-dependencies of a ``Dependency wait``.
    dependencies: str | None


class ArchitectureBuild(Model):
    """The build state of the candidate on one architecture britney reports missing."""

    architecture: str
    state: ArchitectureState


class BuildFacts(Model):
    """The build records read for one source."""

    candidate: list[BuildRecord]
    #: The release version's records on the architectures where the
    #: candidate failed with a log; None when not read (no such failure,
    #: or no release version).
    release: list[BuildRecord] | None
    missing: list[ArchitectureBuild]


class BuildsReadFailed(Model):
    """A build read failed: no record is kept, so nothing partial passes for
    the whole. Only the lookup is named; the error text varies between runs
    and would make equal facts hash apart."""

    failed_lookup: BuildLookup


def _stderr(message: str) -> None:
    print(f"pmtriage: {message}", file=sys.stderr)


def _selected(records: list[BuildRecord]) -> dict[str, BuildRecord]:
    """The record that counts on each architecture: the first in the reader's
    order, which is newest series first."""
    chosen: dict[str, BuildRecord] = {}
    for r in records:
        chosen.setdefault(r.architecture, r)
    return chosen


def _missing_architectures(facts: PackageFacts, chosen: dict[str, BuildRecord]) -> list[str]:
    """The architectures britney reports missing. ``no-binaries`` (a source
    new to the release pocket) carries no list: every architecture with a
    candidate record counts."""
    if "no-binaries" in facts.reasons and not facts.missing_builds:
        return sorted(chosen)
    return list(facts.missing_builds or [])


def gather(
    facts: PackageFacts, reader: Reader, warn: Callable[[str], None] = _stderr
) -> BuildFacts | BuildsReadFailed | None:
    """The build facts of a source with a build reason; None (nothing read)
    for any other source. A failed read is told to ``warn``."""
    if not BUILD_REASONS & set(facts.reasons):
        return None
    try:
        return _gather(facts, reader)
    except _ReadFailedError as exc:
        warn(f"{facts.source} {facts.new_version}: {exc.error}")
        return BuildsReadFailed(failed_lookup=exc.lookup)


class _ReadFailedError(Exception):
    def __init__(self, lookup: BuildLookup, error: Exception):
        super().__init__(lookup)
        self.lookup: BuildLookup = lookup
        self.error = error


def _read(
    reader: Reader,
    lookup: BuildLookup,
    source: str,
    version: str,
    architectures: list[str] | None = None,
) -> list[BuildRecord]:
    from .lp_read import LookupFailedError

    try:
        return reader.source_builds(source, version, architectures)
    except LookupFailedError as exc:
        raise _ReadFailedError(lookup, exc) from exc


def _gather(facts: PackageFacts, reader: Reader) -> BuildFacts:
    candidate = _read(reader, "candidate-builds", facts.source, facts.new_version)
    chosen = _selected(candidate)
    arches = _missing_architectures(facts, chosen)
    failed = [a for a in arches if a in chosen and _failed_with_log(chosen[a])]
    release = None
    if failed and facts.old_version is not None:
        # The read stops once each has a record, bringing what else it met
        # on the way; only the records the question is about are kept.
        read = _read(reader, "release-builds", facts.source, facts.old_version, failed)
        release = [r for r in read if r.architecture in failed]
    in_release = _selected(release or [])
    missing = [
        ArchitectureBuild(architecture=a, state=_state(chosen.get(a), in_release.get(a)))
        for a in arches
    ]
    return BuildFacts(candidate=candidate, release=release, missing=missing)


def _failed_with_log(record: BuildRecord) -> bool:
    return record.state == FAILED_STATE and record.build_log_url is not None


def _state(record: BuildRecord | None, release: BuildRecord | None) -> ArchitectureState:
    """A failure without a log is a builder fault even where the release
    version failed too: it cannot be compared, and a retry is the remedy."""
    if record is None:
        return "no-record"
    if record.state in BUILDING_STATES:
        return "pending"
    if record.state == SUCCESS_STATE:
        return "built"
    if record.state == CHROOT_STATE:
        return "builder-fault"
    if record.state == FAILED_STATE:
        if record.build_log_url is None:
            return "builder-fault"
        if release is not None and release.state == FAILED_STATE:
            return "failing-in-release"
        return "failed"
    if record.state == DEPENDENCY_WAIT_STATE:
        return "dependency-wait"
    return "other"


def group(facts: PackageFacts) -> Group | None:
    """The summary group of a source: ``built`` architectures clear on their
    own, so the others decide; only an all-built source is "unpublished or
    in NEW"."""
    # A cruft-only source is its case's, even when its read failed: its
    # reasons already say nothing is missing.
    if facts.builds is None or not _MISSING_REASONS & set(facts.reasons):
        return None
    if isinstance(facts.builds, BuildsReadFailed):
        return "lookup failed"
    if not facts.builds.missing:
        # A source britney reports unbuilt with no record at all.
        return "not yet classified"
    states = {a.state for a in facts.builds.missing if a.state != "built"}
    if not states:
        return "unpublished or in NEW"
    if len(states) > 1:
        return "not yet classified"
    (state,) = states
    return _GROUPS.get(state, "not yet classified")
