"""One rule per case: facts in, match and proposal out.

Every case module has ``CASE`` and ``evaluate(facts, reader, *, series,
read_log, archive)`` returning a ``RuleResult``; ``read_log`` gives a build
log kept in the store by its SHA-256 name, ``archive`` the archive indexes
("is it in Ubuntu"). Adding a case to ``run.CASES`` is the
only change the pipeline needs.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import model_validator

from .. import policy
from ..model import Model
from ..points.failure_extraction import Extraction
from ..proposals import FileBugProposal

if TYPE_CHECKING:
    from ..archive import ArchiveIndex

#: A build log kept in the store, by its SHA-256 name.
ReadLog = Callable[[str], bytes]


class Archive(Protocol):
    """The archive indexes of the devel series, by architecture."""

    def index(self, architecture: str) -> ArchiveIndex: ...


class Condition(Model):
    """The filing condition of a case: the exact problem a bug is proposed for."""

    def architectures(self) -> list[str]:
        """The architectures the problem is on, for the bug-coverage point."""
        raise NotImplementedError


class RuleResult(Model):
    case: str
    #: The policy row the writer consults, when it differs from the case:
    #: each dropped-architecture variant has its own row (decision 1).
    policy_row: str | None = None
    #: ``builder-failure``: every failure the case would file for is the
    #: builder's, by failure extraction (report-only, ticket 02).
    #: ``waiting-in-proposed`` and ``dependency-present``: what the
    #: package needs is in -proposed, or in the release pocket (ticket 01:
    #: recognised, nothing to file).
    status: Literal[
        "not-matched",
        "matched",
        "not-confirmed",
        "lookup-failed",
        "builder-failure",
        "waiting-in-proposed",
        "dependency-present",
    ]
    detail: str | None = None
    #: One entry per failed read, named by lookup (``binary-publications``).
    failed_lookups: list[str] = []
    condition: Condition | None = None
    proposal: FileBugProposal | None = None
    #: The failure-extraction answers the result was built from.
    extractions: list[Extraction] = []

    @model_validator(mode="after")
    def _row_is_for_the_case(self) -> RuleResult:
        if self.policy_row is not None and policy.ROW_CASES.get(self.policy_row) != self.case:
            raise ValueError(f"policy row {self.policy_row!r} is not for case {self.case!r}")
        return self

    @property
    def row(self) -> str:
        return self.policy_row or self.case
