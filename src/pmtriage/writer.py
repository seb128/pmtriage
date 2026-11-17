"""The writer: the only module that may write to Launchpad (ticket 05).

It takes a validated proposal, never a dict. This slice builds only
``--dry-run``: nothing is written and no credential is loaded.
"""

from __future__ import annotations

from .model import Model, RunMode, WriteOutcome
from .policy import WriteRule
from .proposals import FileBugProposal


class WriterNotBuiltError(RuntimeError):
    """The requested run mode has no writer yet."""


class WriteDecision(Model):
    outcome: WriteOutcome
    reason: str | None


class Writer:
    def __init__(self, mode: RunMode = "dry-run") -> None:
        if mode != "dry-run":
            raise WriterNotBuiltError(f"--{mode} is not built yet; only --dry-run runs")
        self.mode = mode

    def file_bug(self, case: str, proposal: FileBugProposal, rule: WriteRule) -> WriteDecision:
        if not isinstance(proposal, FileBugProposal):
            raise TypeError(f"file_bug takes a FileBugProposal, not {type(proposal).__name__}")
        return WriteDecision(outcome="would-file", reason="dry-run")
