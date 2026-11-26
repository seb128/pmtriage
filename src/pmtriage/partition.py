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
   unaddressed: a source whose only case outcomes are ``covered`` is
   placed by its other reasons when one of them is not accounted for.

Otherwise a report-only reason wins over a recognised one, so that a
"nothing to file" never hides a reason pmtriage only reports.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from . import builds
from .facts import PackageFacts

Bucket = Literal["case outcomes", "recognised", "report-only", "nothing matched"]
BUCKETS: tuple[Bucket, ...] = ("case outcomes", "recognised", "report-only", "nothing matched")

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

#: Recognised groups, in the order a source in several is placed by.
RECOGNISED_ORDER = (
    BLOCK_HINT,
    *DEPENDENCY_GROUPS.values(),
    "pending or running",
    "unpublished or in NEW",
    "already failing in release",
    AUTOPKGTEST_RUNNING,
    CANDIDATE,
)
_RECOGNISED_BUILD: frozenset[builds.Group] = frozenset(
    {"pending or running", "unpublished or in NEW", "already failing in release"}
)
_REPORTED_BUILD: dict[builds.Group, str] = {
    "builder fault": "builder fault",
    "build-dependencies not installable": "build-dependencies not installable",
    "lookup failed": "build records could not be read",
}

#: The cases that speak for each britney reason.
REASON_CASES: dict[str, frozenset[str]] = {
    "cruft": frozenset({"leftover-binary"}),
    "missingbuild": frozenset(
        {"dropped-architecture", "ftbfs", "missing-from-ubuntu", "allowlist-needed"}
    ),
    "no-binaries": frozenset(
        {"dropped-architecture", "ftbfs", "missing-from-ubuntu", "allowlist-needed"}
    ),
    "depends": frozenset({"missing-from-ubuntu", "mir-requirement", "allowlist-needed"}),
}
_BUILD_REASONS = frozenset({"missingbuild", "no-binaries"})
#: Reasons with a state of their own; any other is unrecognised.
KNOWN_REASONS = frozenset({*REASON_CASES, "autopkgtest", "block"})


class CaseOutcome(Protocol):
    @property
    def case(self) -> str: ...
    @property
    def outcome(self) -> str: ...
    @property
    def reason(self) -> str | None: ...
    @property
    def bug(self) -> int | None: ...


@dataclass(frozen=True)
class ReasonState:
    """How one britney reason is accounted for: by a case outcome, by a
    recognised state or a report-only one (``label``), or not at all."""

    reason: str
    #: ``follows-build``: autopkgtests waiting for builds, which the build
    #: reason speaks for.
    state: Literal["case", "recognised", "report-only", "unaddressed", "follows-build"]
    label: str | None = None


@dataclass(frozen=True)
class Placement:
    bucket: Bucket
    #: The group a recognised or report-only source is counted in.
    group: str | None
    reasons: list[ReasonState]
    #: What else the line says: the covering bug a covered-only source has,
    #: the cases a Debian removal set aside.
    notes: list[str] = field(default_factory=list)


def counts(row: CaseOutcome) -> bool:
    """A case outcome the source is listed under its case for."""
    if row.outcome == "not-matched":
        return False
    return not (row.outcome == "report-only" and row.reason in NOT_CASE_OUTCOMES)


def _dependency_state(reason: str, rows: Sequence[CaseOutcome]) -> ReasonState | None:
    """The state a dependency-group row gives the reason, report-only first."""
    for row in rows:
        if row.outcome == "report-only" and row.reason in DEPENDENCY_REPORT_ONLY:
            return ReasonState(reason, "report-only", DEPENDENCY_REPORT_ONLY[row.reason])
    for row in rows:
        if row.outcome == "report-only" and row.reason in DEPENDENCY_GROUPS:
            return ReasonState(reason, "recognised", DEPENDENCY_GROUPS[row.reason])
    return None


def _waits_only(facts: PackageFacts) -> bool:
    """Every missing architecture not built is in a dependency wait: what
    the dependency cases say then speaks for the build reason too."""
    found = facts.builds
    if not isinstance(found, builds.BuildFacts):
        return False
    states = {a.state for a in found.missing if a.state != "built"}
    return states == {"dependency-wait"}


def _state(reason: str, facts: PackageFacts, rows: Sequence[CaseOutcome]) -> ReasonState:
    if reason == "block":
        return ReasonState(reason, "recognised", BLOCK_HINT)
    if reason == "autopkgtest":
        # The verdict only: no result is read (autopkgtest is the next
        # round). A temporary one is tests not run yet.
        if facts.autopkgtest_verdict != "REJECTED_TEMPORARILY":
            return ReasonState(reason, "report-only", AUTOPKGTEST)
        if _BUILD_REASONS & set(facts.reasons):
            return ReasonState(reason, "follows-build")
        return ReasonState(reason, "recognised", AUTOPKGTEST_RUNNING)
    if reason not in REASON_CASES:
        return ReasonState(reason, "report-only", f"unrecognised reason {reason}")
    mine = [r for r in rows if r.case in REASON_CASES[reason]]
    if any(counts(r) for r in mine):
        return ReasonState(reason, "case")
    dependency = _dependency_state(reason, mine)
    if reason == "depends" and dependency is not None:
        return dependency
    if reason in _BUILD_REASONS:
        if dependency is not None and _waits_only(facts):
            return dependency
        group = builds.group(facts)
        if group in _RECOGNISED_BUILD:
            return ReasonState(reason, "recognised", group)
        if group in _REPORTED_BUILD:
            return ReasonState(reason, "report-only", _REPORTED_BUILD[group])
    return ReasonState(reason, "unaddressed")


def _first(labels: list[str], order: tuple[str, ...]) -> str:
    return min(labels, key=lambda label: order.index(label) if label in order else len(order))


def place(facts: PackageFacts, rows: Sequence[CaseOutcome]) -> Placement:
    """The one place of a source, from its facts and its case outcomes."""
    states = [_state(r, facts, rows) for r in sorted(set(facts.reasons))]
    if not states and not facts.is_candidate:
        # Not a candidate, yet britney gives no reason (a component
        # mismatch alone, dotnet10 on 2026-11-25).
        states = [ReasonState("none given", "unaddressed")]
    shown = [r for r in rows if counts(r)]
    debian = facts.debian
    if debian is not None and debian.removed:
        set_aside = sorted({r.case for r in rows if r.reason == DEBIAN_REMOVAL})
        notes = [f"set aside: {', '.join(set_aside)}"] if set_aside else []
        label = f"Debian removed the package ({debian.status})"
        reasons = [ReasonState("debian", "report-only", label), *states]
        return Placement("report-only", label, reasons, notes)
    open_states = [s for s in states if s.state in ("report-only", "unaddressed")]
    covered_only = bool(shown) and all(r.outcome == "covered" for r in shown)
    if shown and not (covered_only and open_states):
        return Placement("case outcomes", None, states)
    notes = [
        f"covered: {r.case}" + (f" by LP: #{r.bug}" if r.bug is not None else "") for r in shown
    ]
    reported = [s.label for s in states if s.state == "report-only" and s.label]
    if reported:
        return Placement("report-only", _report_group(reported), states, notes)
    if any(s.state == "unaddressed" for s in states):
        return Placement("nothing matched", None, states, notes)
    recognised = [s.label for s in states if s.state == "recognised" and s.label]
    return Placement("recognised", _first(recognised or [CANDIDATE], RECOGNISED_ORDER), states)


#: Report-only groups, in the order a source with several is counted by:
#: what is most specific first, the autopkgtest regression (the commonest)
#: last.
def _report_group(labels: list[str]) -> str:
    def rank(label: str) -> int:
        if label.startswith("unrecognised"):
            return 0
        if label == AUTOPKGTEST:
            return 3
        if label in DEPENDENCY_REPORT_ONLY.values():
            return 2
        return 1

    return min(labels, key=rank)
