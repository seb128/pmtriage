"""Is it already reported (ticket 04): blockage start, candidate bugs, the
bug-coverage answers, and the measure-only sources.

Every lookup that fails is named in ``Coverage.failed_lookups``; the
pipeline then writes nothing for the case this run. A failure is never
read as "found nothing".
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass

from debian.debian_support import version_compare

from . import tags
from .facts import PackageFacts
from .lp_read import Bug, BugHit, LookupFailedError, Reader, SourcePublication
from .model import Model
from .points.bug_coverage import BugCoverageAnswer, BugCoverageInput, Problem, heuristic

#: Fixed free-text phrases per case for the measure-only keyword search;
#: a case with no entry fails loudly rather than search nothing.
KEYWORDS: dict[str, list[str]] = {
    "leftover-binary": ["leftover", "cruft", "NBS"],
    # "architecture" and "remove" matched dozens of unrelated bugs per
    # package in the first live run (2026-11-20).
    "dropped-architecture": ["NBS"],
    # Ticket 04's list.
    "ftbfs": ["FTBFS", "fails to build", "build failure"],
    # Ticket 04 lists none for this case. Launchpad matches words, not
    # phrases: "not in Ubuntu" listed 22 unrelated sqlite3 bugs (run 39).
    "missing-from-ubuntu": ["unsatisfiable"],
    # Ticket 04 lists none (slice 13).
    "mir-requirement": ["MIR"],
    # Ticket 13 lists none (slice 13b); "i386" listed old install failures
    # of sqlite3 and harfbuzz in run 52.
    "allowlist-needed": ["allowlist"],
}

#: The measure-only "recent bugs" source lists at most this many.
RECENT_CAP = 5


class Candidate(Model):
    """A candidate bug and every source that found it: ``linked`` (on the
    excuse), ``case-tag``, ``update-excuse``."""

    bug: int
    found_by: list[str]


class MeasureHit(Model):
    """A bug a measure-only source found; listed, never asked, never blocking.
    ``found_by``: ``keyword:<phrase>`` or ``recent``."""

    bug: int
    title: str
    created: datetime.datetime
    found_by: list[str]


class Coverage(Model):
    """What "is it already reported" read for one matched case."""

    blockage_start: datetime.datetime | None
    candidates: list[Candidate]
    measure_only: list[MeasureHit]
    #: Linked bugs with no open task on this source: listed, not asked
    #: (ticket 04, 2026-11-18).
    linked_closed: list[int]
    #: One entry per failed read, named by lookup: ``source-publications``,
    #: ``case-tag-search``, ``update-excuse-search``, ``bug``,
    #: ``keyword-search``, ``recent-bugs``.
    failed_lookups: list[str]


@dataclass(frozen=True)
class Asked:
    """One bug-coverage question and the heuristic's answer."""

    input: BugCoverageInput
    answer: BugCoverageAnswer


@dataclass(frozen=True)
class DedupeResult:
    coverage: Coverage
    answers: list[Asked]
    #: pmtriage's record holds the key (an own bug, or a pending filing);
    #: nothing else was looked up then.
    key_held: bool = False


def _counts(
    p: SourcePublication, devel_series: str, released: dict[str, datetime.datetime | None]
) -> bool:
    """An upload counts if made while its series was in development: one to
    a released series' -proposed is a stable update, another blockage."""
    if p.series == devel_series:
        return True
    when = released[p.series]
    return when is None or p.created < when


def blockage_start(
    pubs: list[SourcePublication],
    release_version: str | None,
    *,
    devel_series: str,
    released: dict[str, datetime.datetime | None],
) -> datetime.datetime | None:
    """The start of the last unbroken stretch in which -proposed held a
    version newer than the release pocket (any version, for a new package),
    following the package back through series openings; None unless that
    stretch holds an active upload in the development series.

    ``released`` gives each series' release date (None while in
    development); a series missing from it raises ``KeyError``.

    Each publication counts from its creation until it ended. Supersession
    keeps the stretch going, because the newer upload is already there; a
    series opening too, because the copy overlaps the original. A deletion
    with nothing newer present leaves a gap, and so starts a new blockage.
    An inactive publication whose end Launchpad does not give, and an old
    series' upload still active, are taken to last until the next upload:
    missing dates and late cleanups never make a gap, nor keep a blockage
    open.
    """
    kept = sorted(
        (
            p
            for p in pubs
            if (release_version is None or version_compare(p.version, release_version) > 0)
            and _counts(p, devel_series, released)
        ),
        key=lambda p: p.created,
    )
    start: datetime.datetime | None = None
    reach: datetime.datetime | None = None  # latest known end in the stretch
    bridge_at: datetime.datetime | None = None  # a bridge reaches the next upload after this
    open_now = False  # an upload in the development series is still active
    for p in kept:
        joined = open_now or bridge_at is not None or (reach is not None and p.created <= reach)
        if start is None or not joined:
            start, reach, open_now = p.created, None, False
        if bridge_at is not None and p.created > bridge_at:
            bridge_at = None  # this is the upload the bridge reached
        active = p.status in ("Pending", "Published")
        if active and p.series == devel_series:
            open_now = True
        elif active or p.ended is None:
            # An end Launchpad does not give, or an old series' upload still
            # active (not yet cleaned up): it carries the stretch to the next
            # upload, but never keeps a blockage open on its own.
            bridge_at = p.created
        else:
            reach = p.ended if reach is None else max(reach, p.ended)
    return start if open_now else None


class _Lookups:
    """Every failed read, by lookup name, once per read."""

    def __init__(self) -> None:
        self.failed: list[str] = []

    def note(self, name: str) -> None:
        self.failed.append(name)


def _search(lookups: _Lookups, name: str, action: Callable[[], list[BugHit]]) -> list[BugHit]:
    try:
        return action()
    except LookupFailedError:
        lookups.note(name)
        return []


def _candidates(
    facts: PackageFacts, case: str, reader: Reader, lookups: _Lookups
) -> list[Candidate]:
    found: dict[int, list[str]] = {}
    for bug in facts.linked_bugs:
        found.setdefault(bug, []).append("linked")
    for label, tag in (("case-tag", tags.CASE_TAG[case]), ("update-excuse", tags.UPDATE_EXCUSE)):
        hits = _search(
            lookups, f"{label}-search", lambda: reader.search_bugs(facts.source, tags=[tag])
        )
        for hit in hits:
            found.setdefault(hit.id, []).append(label)
    return [Candidate(bug=bug, found_by=by) for bug, by in found.items()]


def _measure_only(
    facts: PackageFacts,
    case: str,
    start: datetime.datetime,
    reader: Reader,
    lookups: _Lookups,
    skip: set[int],
) -> list[MeasureHit]:
    hits: dict[int, tuple[BugHit, list[str]]] = {}

    def add(found: list[BugHit], label: str) -> None:
        for hit in found:
            if hit.id not in skip:
                hits.setdefault(hit.id, (hit, []))[1].append(label)

    for phrase in KEYWORDS[case]:
        found = _search(
            lookups,
            "keyword-search",
            lambda: reader.search_bugs(facts.source, search_text=phrase),
        )
        add(found, f"keyword:{phrase}")
    # Launchpad filters and orders on the task's creation, which can follow
    # the bug's by a day or more: acceptable for a measure-only source.
    recent = _search(
        lookups,
        "recent-bugs",
        lambda: reader.search_bugs(facts.source, created_since=start, limit=RECENT_CAP),
    )
    add(recent, "recent")
    return [
        MeasureHit(bug=hit.id, title=hit.title, created=hit.created, found_by=by)
        for hit, by in hits.values()
    ]


def _read_blockage_start(
    facts: PackageFacts, reader: Reader, *, series: str
) -> datetime.datetime | None:
    """Raises LookupFailedError when the publications cannot be read."""
    pubs = reader.proposed_source_publications(facts.source)
    released = reader.series_release_dates()
    try:
        return blockage_start(pubs, facts.old_version, devel_series=series, released=released)
    except KeyError as exc:  # a series Launchpad did not list
        raise LookupFailedError(f"series {exc} is not listed") from exc


def _no_candidates(start: datetime.datetime | None, failed: list[str]) -> Coverage:
    return Coverage(
        blockage_start=start,
        candidates=[],
        measure_only=[],
        linked_closed=[],
        failed_lookups=failed,
    )


def blockage_only(facts: PackageFacts, reader: Reader, *, series: str) -> DedupeResult:
    """The blockage start alone, for a write with no candidate bugs to ask
    about (an ``update-other`` on the bug it reports to)."""
    try:
        start = _read_blockage_start(facts, reader, series=series)
    except LookupFailedError:
        return DedupeResult(coverage=_no_candidates(None, ["source-publications"]), answers=[])
    return DedupeResult(coverage=_no_candidates(start, []), answers=[])


def check(
    facts: PackageFacts,
    problem: Problem,
    reader: Reader,
    *,
    series: str,
    key_held: Callable[[datetime.datetime], bool],
    own_bugs: frozenset[int] = frozenset(),
) -> DedupeResult:
    """Read everything "is it already reported" needs for one matched case,
    and answer the bug-coverage point once per candidate.

    In order: the blockage start; then ``key_held``, whether pmtriage's own
    record holds the key for that blockage start (an own bug, or a pending
    filing intent), matched exactly and outside the coverage point (ticket
    04), so a key it holds makes no candidate lookup and asks nothing; then
    the candidates. ``own_bugs``: pmtriage's own bugs, matched from the
    record by key and never asked about, for a case whose bugs are shared
    by key (one MIR bug's case tag says nothing of another dependency).
    """
    try:
        start = _read_blockage_start(facts, reader, series=series)
    except LookupFailedError:
        return DedupeResult(coverage=_no_candidates(None, ["source-publications"]), answers=[])
    if start is None:
        return DedupeResult(coverage=_no_candidates(None, []), answers=[])
    if key_held(start):
        return DedupeResult(coverage=_no_candidates(start, []), answers=[], key_held=True)
    lookups = _Lookups()

    candidates = [
        c for c in _candidates(facts, problem.case, reader, lookups) if c.bug not in own_bugs
    ]
    answers = []
    linked_closed = []
    for candidate in candidates:
        try:
            bug: Bug = reader.bug(candidate.bug)
        except LookupFailedError:
            lookups.note("bug")
            continue
        if not any(t.package == facts.source and t.is_open() for t in bug.tasks):
            # Only a linked bug can get here: the searches return open tasks.
            linked_closed.append(bug.id)
            continue
        inp = BugCoverageInput(problem=problem, bug=bug, blockage_start=start, devel_series=series)
        answers.append(Asked(input=inp, answer=heuristic(inp)))
    measure = _measure_only(
        facts, problem.case, start, reader, lookups, {c.bug for c in candidates} | own_bugs
    )
    coverage = Coverage(
        blockage_start=start,
        candidates=candidates,
        measure_only=measure,
        linked_closed=linked_closed,
        failed_lookups=lookups.failed,
    )
    return DedupeResult(coverage=coverage, answers=answers)
