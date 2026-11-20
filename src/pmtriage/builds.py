"""Build facts for a source with a build reason (tickets 01, 02, 09).

The candidate version's build records come from every publication of that
version, in every series: ``getBuilds`` on a publication returns only the
builds made in its series, so a version copied forward into a new series
would otherwise look unbuilt (ticket 09). On each architecture the record
of the newest series wins.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Literal

from . import buildlog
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

#: The state of the candidate on one missing architecture. The first five
#: are recognised, nothing to file (ticket 01; ``builder-fault`` is
#: report-only, ticket 02; ``dependencies-uninstallable`` is a failure at
#: sbuild's ``install-deps`` stage, read from the log). The others are left to the cases of later
#: slices: ``failed`` (FTBFS: the release version built there or has no
#: record), ``dependency-wait`` (dropped architecture, missing from
#: Ubuntu), ``no-record`` (dropped architecture), ``other`` (any other
#: state, such as ``Cancelled build`` or ``Failed to upload``).
ArchitectureState = Literal[
    "pending",
    "built",
    "failing-in-release",
    "builder-fault",
    "dependencies-uninstallable",
    "failed",
    "dependency-wait",
    "no-record",
    "other",
]

#: The build read a failure is recorded under.
BuildLookup = Literal["candidate-builds", "release-builds", "build-log"]

#: sbuild's last word on a failed build: the stage it failed in.
_FAIL_STAGE_RE = re.compile(rb"^Fail-Stage: (\S+)\s*$", re.MULTILINE)

Group = Literal[
    "pending or running",
    "unpublished or in NEW",
    "already failing in release",
    "builder fault",
    "build-dependencies not installable",
    "not yet classified",
    "lookup failed",
]

#: The summary group of a source whose missing architectures (other than
#: ``built`` ones) are all in one recognised state.
_GROUPS: dict[ArchitectureState, Group] = {
    "pending": "pending or running",
    "failing-in-release": "already failing in release",
    "builder-fault": "builder fault",
    "dependencies-uninstallable": "build-dependencies not installable",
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
    #: The ``Fail-Stage`` line of the candidate's log, read for a ``failed``
    #: architecture only; None when not read or absent from the log.
    fail_stage: str | None = None
    #: The SHA-256 name of that log in the store, when read.
    log: str | None = None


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
    facts: PackageFacts,
    reader: Reader,
    *,
    save_log: Callable[[bytes], str],
    warn: Callable[[str], None] = _stderr,
) -> BuildFacts | BuildsReadFailed | None:
    """The build facts of a source with a build reason; None (nothing read)
    for any other source. The log of each ``failed`` architecture is read
    and handed to ``save_log``, which keeps it and returns its name. A
    failed read is told to ``warn``."""
    if not BUILD_REASONS & set(facts.reasons):
        return None
    try:
        return _gather(facts, reader, save_log)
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


def _with_log(
    arch: ArchitectureBuild, url: str | None, reader: Reader, save_log: Callable[[bytes], str]
) -> ArchitectureBuild:
    """A ``failed`` architecture with its log kept and its Fail-Stage read."""
    from .lp_read import LookupFailedError

    if arch.state != "failed" or url is None:
        return arch
    try:
        data = reader.build_log(url)
    except LookupFailedError as exc:
        raise _ReadFailedError("build-log", exc) from exc
    stages = _FAIL_STAGE_RE.findall(buildlog.text(data))
    stage = stages[-1].decode("ascii", "replace") if stages else None
    # A fact, not an interpretation (ticket 02): the build-dependencies
    # could not be installed, so the package's own source never built.
    state: ArchitectureState = (
        "dependencies-uninstallable" if stage == "install-deps" else "failed"
    )
    return arch.model_copy(update={"state": state, "fail_stage": stage, "log": save_log(data)})


def _gather(facts: PackageFacts, reader: Reader, save_log: Callable[[bytes], str]) -> BuildFacts:
    candidate = _read(reader, "candidate-builds", facts.source, facts.new_version)
    chosen = _selected(candidate)
    arches = _missing_architectures(facts, chosen)
    release = None
    if facts.old_version is not None and any(
        a in chosen and _failed_with_log(chosen[a]) for a in arches
    ):
        # Asked on every architecture that failed, not only the missing
        # ones: where the release version failed too, britney lists no
        # missing build (journal #18), and the FTBFS bug names it as
        # context. The read stops once each has a record, bringing what
        # else it met on the way; only the records asked about are kept.
        failed = [a for a in sorted(chosen) if _failed_with_log(chosen[a])]
        read = _read(reader, "release-builds", facts.source, facts.old_version, failed)
        release = [r for r in read if r.architecture in failed]
    in_release = _selected(release or [])
    missing = [
        _with_log(
            ArchitectureBuild(architecture=a, state=_state(chosen.get(a), in_release.get(a))),
            chosen[a].build_log_url if a in chosen else None,
            reader,
            save_log,
        )
        for a in arches
    ]
    return BuildFacts(candidate=candidate, release=release, missing=missing)


def release_states(builds: BuildFacts) -> dict[str, str]:
    """The release version's build state on each architecture read, the
    newest series' record winning."""
    return {a: r.state for a, r in _selected(builds.release or []).items()}


def failing_in_release(builds: BuildFacts) -> list[str]:
    """Every architecture, missing or not, where the candidate failed with
    a log and the release version failed too."""
    candidate = _selected(builds.candidate)
    release = _selected(builds.release or [])
    return [
        a
        for a in sorted(candidate)
        if _failed_with_log(candidate[a]) and a in release and release[a].state == FAILED_STATE
    ]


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
