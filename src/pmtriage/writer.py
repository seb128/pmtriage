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

from .model import Model, RunMode, WriteOutcome
from .policy import Policy, WriteKind
from .proposals import FileBugProposal
from .teams import TeamMapping

#: In the state directory; while it exists every write is held back.
STOP_FILE = "STOP-WRITES"

#: The name a failed team-mapping read is counted under.
TEAM_MAPPING_LOOKUP = "team-mapping"

DecisionOutcome = Literal[WriteOutcome, "report-only", "lookup-failed"]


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

    @property
    def failed_lookups(self) -> list[str]:
        """Run-level reads the writer was built without (the team mapping)."""
        return [TEAM_MAPPING_LOOKUP] if self.team_mapping is None else []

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

    def check_stop_file(self) -> bool:
        """Whether the stop file exists now; records in ``writes_stopped`` that
        it was seen. Checked before every write, so it takes effect mid-run."""
        stopped = os.path.exists(self.stop_path)
        self.writes_stopped |= stopped
        return stopped

    def precheck(self, row_name: str, kind: WriteKind, source: str) -> WriteDecision | None:
        """What needs no other fact than the policy and the team mapping: the
        row and its write kind, then the scope. None when a write may be due."""
        row = self.policy.row(row_name)
        if row is None or row.rule(kind) is None:
            return WriteDecision(outcome="report-only", reason="no-policy-row")
        if row.scope == "all":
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
        # The pipeline asks precheck before its bug lookups; asked again here
        # so that the writer enforces the whole policy on its own.
        held = self.precheck(row_name, kind, source)
        if held is not None:
            return held
        row = self.policy.cases[row_name]
        rule = row.rule(kind)
        assert rule is not None  # checked by precheck
        if current_age is None or current_age < row.wait_days:
            return WriteDecision(outcome="report-only", reason="waiting")
        if self.check_stop_file():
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
