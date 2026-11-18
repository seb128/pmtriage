"""The writer: the only module that may write to Launchpad (ticket 05).

It takes a validated proposal, never a dict, and decides what happens to
it: the policy row and its write kind, the scope, the wait, the stop file,
the running cap, then the run flag and the row's mode. Nothing is written
yet and no credential is loaded: a mode that would write is refused when
the writer is built.
"""

from __future__ import annotations

import os
from collections import Counter
from typing import Literal

from .model import Model, RunMode
from .policy import Policy, WriteKind
from .proposals import FileBugProposal
from .teams import TeamMapping

#: In the state directory; while it exists every write is held back.
STOP_FILE = "STOP-WRITES"

#: The name a failed team-mapping read is counted under.
TEAM_MAPPING_LOOKUP = "team-mapping"

DecisionOutcome = Literal["would-file", "filed", "report-only", "lookup-failed"]


class WriterNotBuiltError(RuntimeError):
    """The requested run mode has no writer yet."""


class WriteDecision(Model):
    outcome: DecisionOutcome
    reason: str | None
    failed_lookup: str | None = None


class Writer:
    def __init__(
        self,
        mode: RunMode,
        policy: Policy,
        *,
        state_dir: str,
        team_mapping: TeamMapping | None,
    ) -> None:
        self.check_mode(mode, policy)
        self.mode = mode
        self.policy = policy
        self.team_mapping = team_mapping
        self.stop_path = os.path.join(state_dir, STOP_FILE)
        self.counts: Counter[tuple[str, WriteKind]] = Counter()
        #: The stop file was seen at least once this run.
        self.writes_stopped = False

    @staticmethod
    def check_mode(mode: RunMode, policy: Policy) -> None:
        """Refuse a run mode that would need a write this writer cannot make;
        cheap, so the run calls it before reading anything."""
        if mode == "interactive":
            raise WriterNotBuiltError("--interactive is not built yet")
        automatic = policy.automatic_rules()
        if mode == "unattended" and automatic:
            names = ", ".join(f"{row} {kind}" for row, kind in automatic)
            raise WriterNotBuiltError(f"writer not built yet: automatic rows ({names})")

    def stop_requested(self) -> bool:
        """Checked before every write, so the file takes effect mid-run."""
        stopped = os.path.exists(self.stop_path)
        self.writes_stopped |= stopped
        return stopped

    def scope(self, row_name: str, source: str) -> WriteDecision | None:
        """Why ``source`` is outside the row's scope, if it is; None when in
        scope or when there is no row (that answer is the decision's)."""
        row = self.policy.row(row_name)
        if row is None or row.scope == "all":
            return None
        if self.team_mapping is None:
            return WriteDecision(
                outcome="lookup-failed", reason=None, failed_lookup=TEAM_MAPPING_LOOKUP
            )
        if self.team_mapping.teams_of(source) & set(row.scope.teams):
            return None
        return WriteDecision(outcome="report-only", reason="out-of-scope")

    def _decide(
        self, row_name: str, kind: WriteKind, source: str, current_age: float | None
    ) -> WriteDecision:
        row = self.policy.row(row_name)
        rule = row.rule(kind) if row is not None else None
        if row is None or rule is None:
            return WriteDecision(outcome="report-only", reason="no-policy-row")
        held = self.scope(row_name, source)
        if held is not None:
            return held
        if current_age is None or current_age < row.wait_days:
            return WriteDecision(outcome="report-only", reason="waiting")
        if self.stop_requested():
            return WriteDecision(outcome="would-file", reason="stopped")
        # Dry-run would-files count too, so a dry run shows where the cap
        # would bite once the row is automatic.
        if self.counts[(row_name, kind)] >= rule.cap:
            return WriteDecision(outcome="would-file", reason="cap-exceeded")
        self.counts[(row_name, kind)] += 1
        if self.mode == "dry-run" or rule.mode == "dry-run":
            return WriteDecision(outcome="would-file", reason="dry-run")
        raise WriterNotBuiltError("writer not built yet")

    def file_bug(
        self,
        row: str,
        proposal: FileBugProposal,
        *,
        source: str,
        current_age: float | None,
    ) -> WriteDecision:
        if not isinstance(proposal, FileBugProposal):
            raise TypeError(f"file_bug takes a FileBugProposal, not {type(proposal).__name__}")
        return self._decide(row, "file", source, current_age)
