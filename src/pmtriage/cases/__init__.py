"""One rule per case: facts in, match and proposal out.

Every case module has ``CASE`` and ``evaluate(facts, reader, *, series,
read_log, team_mapping, shared_key_held)`` returning a non-empty list of ``RuleResult``, in
a fixed order, one per subject the case decides on its own (new MIR
requirement: one per dependency source); a case with nothing to say
returns one not-matched result, so that every case gets a row (ticket
03). ``read_log`` gives a
build log kept in the store by its SHA-256 name, ``team_mapping`` the
package-team mapping (None when it could not be read), ``shared_key_held``
the record's answer for a shared key (``SharedKeyHeld``). Adding a case to
``run.CASES`` is the only change the pipeline needs: a case whose results
can be ``covered`` names the reason in ``COVERED_REASON``. A result that
blocks the package carries its ``blocker`` line (``described``, from its
condition, or set where it has none), which the package's other bugs name.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypeVar, get_args

from pydantic import model_validator

from .. import policy
from ..model import Model, WriteKind
from ..points.failure_extraction import Extraction
from ..proposals import FileBugProposal, UpdateOtherProposal, UpdateOwnProposal

#: A build log kept in the store, by its SHA-256 name.
ReadLog = Callable[[str], bytes]


@dataclass(frozen=True)
class HeldKey:
    """What pmtriage's record holds for one of the case's shared keys
    (``Condition.shared_key``). The record decides before any search
    (ticket 04): ``open``, a pending or dry-run filing or an own bug, which
    allowlist needed joins; ``declined``, an own bug whose request a person
    set Won't Fix, which asks the next package to stop using it."""

    state: Literal["open", "declined"]
    #: The own bug; None for a filing not made yet.
    bug: int | None
    #: The packages with a task on it.
    packages: frozenset[str] = frozenset()


#: The record's answer for a shared key, None if it holds nothing.
SharedKeyHeld = Callable[[str], HeldKey | None]


class Condition(Model):
    """The filing condition of a case: the exact problem a bug is proposed for."""

    #: The candidate version the problem is in.
    new_version: str

    def architectures(self) -> list[str]:
        """The architectures the problem is on, for the bug-coverage point."""
        raise NotImplementedError

    def shared_key(self) -> str | None:
        """What one bug is filed for across packages, if anything: two
        packages of the case with the same key share a bug (new MIR
        requirement: the dependency source). None: one bug per package."""
        return None

    def declined_key(self) -> str | None:
        """What a package's own bug is keyed on after a request for the
        shared key was declined, beside the package (allowlist needed: the
        dependency source and architecture; ticket 13). None: no such key."""
        return None

    def stored_subject(self) -> str | None:
        """What tells apart the case's results for one package in the
        store: the shared key, else the declined key, marked so that a
        request and the bug asking to stop using it differ. Not the
        coverage point's subject (``Problem.subject``), which is unmarked."""
        shared = self.shared_key()
        if shared is not None:
            return shared
        declined = self.declined_key()
        return None if declined is None else f"declined {declined}"


#: Rule statuses that file nothing and are listed in the summary; see
#: ``RuleResult.status``.
ReportOnly = Literal[
    "builder-failure",
    "waiting-in-proposed",
    "dependency-present",
    "dependency-not-built",
    "source-in-main",
    "several-mir-bugs",
    "task-closed",
    "dependency-build-failed",
    "dependency-architecture-excludes",
    "not-on-architecture",
    "no-candidate",
    "dependency-building",
    "dependency-built-not-published",
    "declined",
]
REPORT_ONLY_STATUSES: tuple[str, ...] = get_args(ReportOnly)


class RuleResult(Model):
    case: str
    #: The policy row the writer consults, when it differs from the case:
    #: each dropped-architecture variant has its own row (decision 1).
    policy_row: str | None = None
    #: ``builder-failure``: every failure the case would file for is the
    #: builder's, by failure extraction (report-only, ticket 02).
    #: ``waiting-in-proposed`` and ``dependency-present``: what the
    #: package needs is in -proposed, or in the release pocket (ticket 01:
    #: recognised, nothing to file). ``dependency-not-built``: what the
    #: package needs on one architecture is in an index of another (ticket
    #: 13: report-only until allowlist needed sorts it).
    #: ``source-in-main``,
    #: ``several-mir-bugs`` and ``task-closed``: new MIR requirement's
    #: report-only states; ``covered``: an existing MIR bug already has an
    #: open task on the package (``bug``), nothing to write (slice 13),
    #: with its condition for the update comment on an own bug.
    #: ``dependency-build-failed``, ``dependency-architecture-excludes``,
    #: ``not-on-architecture`` and ``no-candidate``: allowlist needed's
    #: report-only reasons; ``dependency-building`` and
    #: ``dependency-built-not-published``: its recognised states, nothing
    #: to file (ticket 13); ``declined``: the package already has a task on
    #: a declined request (``bug``), nothing new (decision 11).
    status: (
        Literal["not-matched", "matched", "not-confirmed", "lookup-failed", "covered"] | ReportOnly
    )
    detail: str | None = None
    #: One entry per failed read, named by lookup (``binary-publications``).
    failed_lookups: list[str] = []
    condition: Condition | None = None
    #: A match proposes either a new bug or an edit of another's bug.
    proposal: FileBugProposal | None = None
    update: UpdateOtherProposal | None = None
    #: For a case whose bug is shared across packages: the edit that joins
    #: pmtriage's own bug for the same shared key, if the record holds
    #: one, instead of the write above (``update-own``, with no bug number
    #: until the pipeline gives it the record's).
    join: UpdateOwnProposal | None = None
    #: The bug the result is about: the covering one, or the one closed
    #: for the package.
    bug: int | None = None
    #: The failure-extraction answers the result was built from.
    extractions: list[Extraction] = []
    #: How the result reads on another bug of the package, as one of its
    #: other blockers (journal #31), rendered by the case from its text
    #: templates; None for a result that blocks nothing.
    blocker: str | None = None
    #: What the case read and set aside, still blocking the package, one
    #: rendered line each: named on its own bugs and the package's others.
    set_aside: list[str] = []

    @model_validator(mode="after")
    def _row_is_for_the_case(self) -> RuleResult:
        if self.policy_row is not None and policy.ROW_CASES.get(self.policy_row) != self.case:
            raise ValueError(f"policy row {self.policy_row!r} is not for case {self.case!r}")
        return self

    @model_validator(mode="after")
    def _one_write(self) -> RuleResult:
        if self.proposal is not None and self.update is not None:
            raise ValueError("a rule result proposes a new bug or an update, not both")
        return self

    @property
    def kind(self) -> WriteKind:
        """The write kind a match proposes."""
        return "update-other" if self.update is not None else "file"

    @property
    def row(self) -> str:
        return self.policy_row or self.case


#: Statuses that say nothing blocks the package: the rule did not match,
#: could not tell, or the package does not build where the need is.
NOT_A_BLOCKER = frozenset({"not-matched", "lookup-failed", "not-confirmed", "not-on-architecture"})

C = TypeVar("C", bound=Condition)


def described(
    results: list[RuleResult], kind: type[C], blocker: Callable[[C], str]
) -> list[RuleResult]:
    """Each blocking result with a condition of ``kind`` and no line yet
    gets its ``blocker`` line from that condition."""
    return [
        r.model_copy(update={"blocker": blocker(r.condition)})
        if r.blocker is None and r.status not in NOT_A_BLOCKER and isinstance(r.condition, kind)
        else r
        for r in results
    ]
