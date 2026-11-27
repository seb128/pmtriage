"""The base class every record class derives from, and the shared outcome types."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

#: How a run writes: ``--dry-run`` (the default), ``--interactive`` or ``--unattended``.
RunMode = Literal["dry-run", "interactive", "unattended"]

#: The four kinds of Launchpad write, split by whose bug is touched (ticket 05).
WriteKind = Literal["file", "close", "update-own", "update-other"]

#: The outcomes of a write the policy allows (the writer can also answer
#: report-only or lookup-failed, see ``writer.DecisionOutcome``):
#: ``would-update`` and ``updated`` are ``update-other``'s.
WriteOutcome = Literal["would-file", "filed", "would-update", "updated"]

#: Case evaluation outcomes (ticket 03, GLOSSARY.md).
Outcome = Literal["not-matched", "lookup-failed", "report-only", "covered", WriteOutcome]

#: What a person answered at an interactive prompt (``case_evaluation.answered``,
#: the promotion report's y/n counts).
Answer = Literal["yes", "no"]


class Model(BaseModel):
    """Base for every record class: unknown keys, type coercion and
    non-finite numbers (which JSON cannot hold) are refused."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)
