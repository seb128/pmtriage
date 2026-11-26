"""Where each source of a run belongs in the summary: exactly one of four
places (slice 14).

* **case outcomes**: a case said something about the source (filed,
  would-file, covered, report-only for a case's own reason, ...);
* **recognised, nothing to file**: every reason blocking it is in a known
  state that needs no bug (ticket 01's list);
* **report-only**: a reason pmtriage recognises and only reports (Debian
  removed the package, an autopkgtest regression, a builder fault, a
  reason it does not know);
* **blocked, nothing matched**: something blocks it that no rule
  accounts for, the bucket ``review`` samples from (ticket 10).

Each britney reason gets a state of its own, then the two rules of the old
tree's ``reduce.py``, re-keyed from skills to cases, decide the place:

1. A Debian removal sets the other proposals aside: the source is
   report-only, whatever its case outcomes (the pipeline already held
   their writes back, reason ``debian-removal``).
2. A source is never shown as covered while another of its reasons is
   unaddressed: a source whose only case outcomes are ``covered`` (or
   ``lookup-failed``, which accounts for nothing) is placed by its other
   reasons when one of them is not accounted for.

Otherwise a report-only reason wins over a recognised one, so that a
"nothing to file" never hides a reason pmtriage only reports.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import field_validator

from . import builds, tags
from .facts import PackageFacts
from .model import Model

Place = Literal["case outcomes", "recognised", "report-only", "nothing matched"]
PLACES: tuple[Place, ...] = ("case outcomes", "recognised", "report-only", "nothing matched")

#: The report-only reason of a match set aside because Debian removed the
#: package.
DEBIAN_REMOVAL = "debian-removal"

#: Case report-only reasons that mean "recognised, nothing to file"
#: (ticket 01): placed here, not among the case outcomes.
DEPENDENCY_GROUPS = {
    "waiting-in-proposed": "waiting on another package in -proposed",
    "dependency-present": "dependencies in the release pocket, one not installable",
    # Allowlist needed's recognised states (ticket 13).
    "dependency-building": "dependency building",
    "dependency-built-not-published": "dependency built, not yet published",
}
#: Case report-only reasons placed as report-only, not among the case
#: outcomes: missing from Ubuntu's restriction or failed build on the
#: architecture, which no case files for.
DEPENDENCY_REPORT_ONLY = {
    "dependency-not-built": "dependency not built on the architecture",
}
#: Case report-only reasons that are not the case's own outcome.
NOT_CASE_OUTCOMES = frozenset({*DEPENDENCY_GROUPS, *DEPENDENCY_REPORT_ONLY, DEBIAN_REMOVAL})

BLOCK_HINT = "blocked by a release-team hint or freeze"
CANDIDATE = "valid candidate, nothing blocks it"
AUTOPKGTEST = "autopkgtest regression"
AUTOPKGTEST_RUNNING = "autopkgtests waiting or running"
NO_REASON = "no blocking reason recorded"

#: Recognised groups, in the order a source in several is placed by.
RECOGNISED_ORDER = (
    BLOCK_HINT,
    *DEPENDENCY_GROUPS.values(),
    "pending or running",
    "unpublished or in NEW",
    "already failing in release",
    AUTOPKGTEST_RUNNING,
    NO_REASON,
    CANDIDATE,
)
#: Where a missing architecture in each build state puts its build reason.
_ARCHITECTURE_STATES: dict[str, tuple[Literal["recognised", "report-only"], str]] = {
    "pending": ("recognised", "pending or running"),
    "failing-in-release": ("recognised", "already failing in release"),
    "builder-fault": ("report-only", "builder fault"),
    "dependencies-uninstallable": ("report-only", "build-dependencies not installable"),
}
BUILDS_UNREAD = "build records could not be read"

#: The cases that speak for each britney reason as a whole. The dependency
#: cases speak for a build reason only on the architectures in a
#: dependency wait.
REASON_CASES: dict[str, frozenset[str]] = {
    "cruft": frozenset({"leftover-binary"}),
    "missingbuild": frozenset({"dropped-architecture", "ftbfs"}),
    "no-binaries": frozenset({"dropped-architecture", "ftbfs"}),
    "depends": frozenset({"missing-from-ubuntu", "mir-requirement", "allowlist-needed"}),
}
DEPENDENCY_CASES = frozenset({"missing-from-ubuntu", "allowlist-needed"})
_BUILD_REASONS = frozenset({"missingbuild", "no-binaries"})


class CaseOutcome(Protocol):
    @property
    def case(self) -> str: ...
    @property
    def outcome(self) -> str: ...
    @property
    def reason(self) -> str | None: ...
    @property
    def bug(self) -> int | None: ...


#: The order report-only states are counted by: an unrecognised reason,
#: then what is specific, a dependency not built, the autopkgtest verdict
#: (the commonest) last.
RANK_UNRECOGNISED = 0
RANK_SPECIFIC = 1
RANK_DEPENDENCY = 2
RANK_AUTOPKGTEST = 3


@dataclass(frozen=True)
class ReasonState:
    """How one britney reason is accounted for: by a case outcome, by a
    recognised state or a report-only one (``label``), or not at all."""

    reason: str
    #: ``follows-build``: autopkgtests waiting for builds, which the build
    #: reason speaks for.
    state: Literal["case", "recognised", "report-only", "unaddressed", "follows-build"]
    label: str | None = None
    #: For a report-only state, which of a source's several it is counted
    #: by, lowest first (``RANK_*``).
    rank: int = RANK_SPECIFIC


@dataclass(frozen=True)
class Placement:
    place: Place
    #: The group a recognised or report-only source is counted in.
    group: str | None
    reasons: list[ReasonState]
    #: What else the line says: the covering bug a covered-only source has,
    #: the cases a Debian removal set aside.
    notes: list[str] = field(default_factory=list)


#: Case outcomes that file nothing and say nothing of the blockage: a
#: source with only these is placed by its reasons when one is open.
_PASSIVE = frozenset({"covered", "lookup-failed"})


def _accounts(row: CaseOutcome) -> bool:
    """A case outcome that accounts for the reason it is about: not a
    failed lookup, which says nothing either way."""
    return is_case_outcome(row) and row.outcome != "lookup-failed"


def _lookup_failed(reason: str, rows: Sequence[CaseOutcome]) -> ReasonState | None:
    failed = sorted({r.case for r in rows if r.outcome == "lookup-failed"})
    if not failed:
        return None
    return ReasonState(reason, "report-only", f"lookup failed ({', '.join(failed)})")


def is_case_outcome(row: CaseOutcome) -> bool:
    """A case outcome the source is listed under its case for."""
    if row.outcome == "not-matched":
        return False
    return not (row.outcome == "report-only" and row.reason in NOT_CASE_OUTCOMES)


def _dependency_state(reason: str, rows: Sequence[CaseOutcome]) -> ReasonState | None:
    """The state a dependency-group row gives the reason, report-only first."""
    for row in rows:
        if row.outcome == "report-only" and row.reason in DEPENDENCY_REPORT_ONLY:
            return ReasonState(
                reason, "report-only", DEPENDENCY_REPORT_ONLY[row.reason], rank=RANK_DEPENDENCY
            )
    for row in rows:
        if row.outcome == "report-only" and row.reason in DEPENDENCY_GROUPS:
            return ReasonState(reason, "recognised", DEPENDENCY_GROUPS[row.reason])
    return None


def _build_state(reason: str, facts: PackageFacts, rows: Sequence[CaseOutcome]) -> ReasonState:
    """A build reason, architecture by architecture: one architecture
    reported makes it report-only, one not accounted for unaddressed, and
    only all accounted for recognised (or a case's). A dependency wait is
    the dependency cases' to account for."""
    found = facts.builds
    if isinstance(found, builds.BuildsReadFailed):
        return ReasonState(reason, "report-only", BUILDS_UNREAD)
    if not isinstance(found, builds.BuildFacts) or not found.missing:
        return ReasonState(reason, "unaddressed")
    dependency_rows = [r for r in rows if r.case in DEPENDENCY_CASES]
    mine = [r for r in rows if r.case in REASON_CASES[reason]]
    states: list[ReasonState] = []
    for arch in found.missing:
        if arch.state == "built":
            continue
        if arch.state in _ARCHITECTURE_STATES:
            kind, label = _ARCHITECTURE_STATES[arch.state]
            states.append(ReasonState(reason, kind, label))
        elif arch.state == "dependency-wait":
            states.append(_dependency_reason(reason, dependency_rows))
        else:
            states.append(ReasonState(reason, "unaddressed"))
    if not states:
        return ReasonState(reason, "recognised", "unpublished or in NEW")
    failed = _lookup_failed(reason, mine)
    if failed is not None:
        # FTBFS or dropped architecture could not tell: nothing else is
        # sure about the architectures they read.
        states.append(failed)
    reported = [s for s in states if s.state == "report-only"]
    if reported:
        return _report_first(reported)
    for wanted in ("unaddressed", "case"):
        for found_state in states:
            if found_state.state == wanted:
                return found_state
    labels = [s.label for s in states if s.label]
    return ReasonState(reason, "recognised", _first(labels, RECOGNISED_ORDER))


def _state(reason: str, facts: PackageFacts, rows: Sequence[CaseOutcome]) -> ReasonState:
    if reason == "block":
        return ReasonState(reason, "recognised", BLOCK_HINT)
    if reason == "autopkgtest":
        # The verdict only: no result is read (autopkgtest is the next
        # round). A temporary one is tests not run yet.
        verdict = facts.autopkgtest_verdict
        if verdict == "REJECTED_PERMANENTLY":
            return ReasonState(reason, "report-only", AUTOPKGTEST, rank=RANK_AUTOPKGTEST)
        if verdict != "REJECTED_TEMPORARILY":
            # Absent (facts from before slice 14) or new: not a regression
            # for sure.
            return ReasonState(
                reason,
                "report-only",
                f"autopkgtest, verdict {verdict or 'not recorded'}",
                rank=RANK_AUTOPKGTEST,
            )
        if _BUILD_REASONS & set(facts.reasons):
            return ReasonState(reason, "follows-build")
        return ReasonState(reason, "recognised", AUTOPKGTEST_RUNNING)
    if reason not in REASON_CASES:
        return ReasonState(
            reason, "report-only", f"unrecognised reason {reason}", rank=RANK_UNRECOGNISED
        )
    mine = [r for r in rows if r.case in REASON_CASES[reason]]
    if reason in _BUILD_REASONS:
        hidden = _waiting_report_only(reason, facts, rows)
        if hidden is not None:
            return hidden
        if any(_accounts(r) for r in mine):
            return ReasonState(reason, "case")
        return _build_state(reason, facts, rows)
    return _dependency_reason(reason, mine)


def _waiting_report_only(
    reason: str, facts: PackageFacts, rows: Sequence[CaseOutcome]
) -> ReasonState | None:
    """A dependency case's report-only state on an architecture in a
    dependency wait, which an FTBFS or dropped-architecture outcome on
    another architecture must not hide."""
    found = facts.builds
    if not isinstance(found, builds.BuildFacts):
        return None
    if not any(a.state == "dependency-wait" for a in found.missing):
        return None
    state = _dependency_state(reason, [r for r in rows if r.case in DEPENDENCY_CASES])
    return state if state is not None and state.state == "report-only" else None


def _dependency_reason(reason: str, rows: Sequence[CaseOutcome]) -> ReasonState:
    """``depends``, or no reason at all, from the dependency cases: a
    report-only result is never hidden behind another case's outcome."""
    dependency = _dependency_state(reason, rows)
    if dependency is not None and dependency.state == "report-only":
        return dependency
    if any(_accounts(r) for r in rows):
        return ReasonState(reason, "case")
    # A failed lookup before a recognised group: what it would have said
    # is unknown, so "nothing to file" is not sure.
    return _lookup_failed(reason, rows) or dependency or ReasonState(reason, "unaddressed")


def _no_reason(facts: PackageFacts, rows: Sequence[CaseOutcome]) -> list[ReasonState]:
    """The state of a source britney gives no reason for."""
    if facts.is_candidate:
        return []
    if facts.is_candidate is None:
        # Facts from before slice 14: whether it is a candidate is unknown.
        return [ReasonState("none", "recognised", NO_REASON)]
    # Not a candidate, yet no reason (a component mismatch alone, dotnet10
    # on 2026-11-25): what the cases say accounts for it.
    return [_dependency_reason("no reason given", rows)]


def _first(labels: list[str], order: tuple[str, ...]) -> str:
    return min(labels, key=lambda label: order.index(label) if label in order else len(order))


def place(facts: PackageFacts, rows: Sequence[CaseOutcome]) -> Placement:
    """The one place of a source, from its facts and its case outcomes."""
    states = [_state(r, facts, rows) for r in sorted(set(facts.reasons))]
    if not facts.reasons:
        states = _no_reason(facts, rows)
    shown = [r for r in rows if is_case_outcome(r)]
    debian = facts.debian
    if debian is not None and debian.removed:
        set_aside = sorted({r.case for r in rows if r.reason == DEBIAN_REMOVAL})
        notes = [f"set aside: {', '.join(set_aside)}"] if set_aside else []
        label = f"Debian removed the package ({debian.status})"
        reasons = [ReasonState("debian", "report-only", label), *states]
        return Placement("report-only", label, reasons, notes)
    open_states = [s for s in states if s.state in ("report-only", "unaddressed")]
    passive_only = bool(shown) and all(r.outcome in _PASSIVE for r in shown)
    if shown and not (passive_only and open_states):
        return Placement("case outcomes", None, states)
    notes = [
        f"{r.outcome}: {r.case}" + (f" by LP: #{r.bug}" if r.bug is not None else "")
        for r in shown
        if r.outcome == "covered"
    ]
    reported = [s for s in states if s.state == "report-only"]
    if reported:
        return Placement("report-only", _report_first(reported).label, states, notes)
    if any(s.state == "unaddressed" for s in states):
        return Placement("nothing matched", None, states, notes)
    recognised = [s.label for s in states if s.state == "recognised" and s.label]
    return Placement("recognised", _first(recognised or [CANDIDATE], RECOGNISED_ORDER), states)


def _report_first(states: list[ReasonState]) -> ReasonState:
    """The report-only state a source is counted by (``ReasonState.rank``)."""
    return min(states, key=lambda s: s.rank)


class MissedBlockage(Model):
    """A person's correct answer for a blocked package no case matched
    (``pmtriage review``, ticket 10): the case that should have matched,
    or None when no case pmtriage has fits it."""

    case: str | None

    @field_validator("case")
    @classmethod
    def _known(cls, case: str | None) -> str | None:
        if case is not None and case not in tags.CASE_TAG:
            raise ValueError(f"unknown case {case}")
        return case
