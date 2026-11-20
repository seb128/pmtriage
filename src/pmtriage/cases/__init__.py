"""One rule per case: facts in, match and proposal out.

Every case module has ``CASE`` and ``evaluate(facts, reader, *, series)``
returning a ``RuleResult``; adding a case to ``run.CASES`` is the only
change the pipeline needs.
"""

from __future__ import annotations

from typing import Literal

from pydantic import model_validator

from .. import policy
from ..model import Model
from ..proposals import FileBugProposal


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
    status: Literal["not-matched", "matched", "not-confirmed", "lookup-failed"]
    detail: str | None = None
    #: One entry per failed read, named by lookup (``binary-publications``).
    failed_lookups: list[str] = []
    condition: Condition | None = None
    proposal: FileBugProposal | None = None

    @model_validator(mode="after")
    def _row_is_for_the_case(self) -> RuleResult:
        if self.policy_row is not None and policy.ROW_CASES.get(self.policy_row) != self.case:
            raise ValueError(f"policy row {self.policy_row!r} is not for case {self.case!r}")
        return self

    @property
    def row(self) -> str:
        return self.policy_row or self.case
