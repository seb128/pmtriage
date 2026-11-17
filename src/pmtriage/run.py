"""The per-run pipeline: facts, then for each package and case, rule, policy, writer, record."""

from __future__ import annotations

import datetime
import subprocess
from pathlib import Path
from typing import Callable

from . import excuses
from .cases import leftover_binary
from .cases.leftover_binary import RuleResult
from .facts import PackageFacts
from .lp_read import LookupFailedError, Reader
from .model import Outcome
from .policy import Policy
from .store import Store
from .writer import Writer

CASES = [leftover_binary]


class RunError(RuntimeError):
    """The run could not start; nothing was evaluated."""


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def pipeline_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return out.stdout.strip() if out.returncode == 0 else "unknown"


def _decide(
    result: RuleResult, facts: PackageFacts, policy: Policy, writer: Writer
) -> tuple[Outcome, str | None]:
    """Return ``(outcome, reason)`` for one rule result."""
    if result.status == "not-matched":
        return "not-matched", None
    if result.status == "lookup-failed":
        return "lookup-failed", None
    if result.status == "not-confirmed":
        return "report-only", "not-confirmed"
    row = policy.row(result.case)
    if row is None or row.file is None:
        return "report-only", "no-policy-row"
    if row.scope != "all":
        # Team scopes need the team mapping (slice 4); until then, never in scope.
        return "report-only", "out-of-scope"
    if (facts.current_age or 0.0) < row.wait_days:
        return "report-only", "waiting"
    if result.proposal is None:
        raise AssertionError(f"{result.case}: matched without a proposal")
    decision = writer.file_bug(result.case, result.proposal, row.file)
    return decision.outcome, decision.reason


def run_pipeline(
    *,
    store: Store,
    policy: Policy,
    reader: Reader,
    writer: Writer,
    excuses_path: str,
    packages: list[str] | None = None,
    now: Callable[[], datetime.datetime] = _utcnow,
) -> int:
    """Evaluate every package in the excuses (or only ``packages``); return the run id."""
    parsed = excuses.parse(excuses_path)
    try:
        series = reader.devel_series()
    except LookupFailedError as exc:
        raise RunError(f"cannot start the run: {exc}") from exc
    selected = parsed.packages
    if packages:
        wanted = set(packages)
        selected = [f for f in selected if f.source in wanted]

    run_id = store.start_run(
        started_at=now(),
        mode=writer.mode,
        excuses_generated=parsed.generated_date,
        devel_series=series,
        pipeline_commit=pipeline_commit(),
        config_hash=policy.config_hash,
        partial=bool(packages),
    )
    filed = 0
    for facts in selected:
        package_id = store.add_package_evaluation(run_id, facts.source, facts.new_version, facts)
        for case in CASES:
            result = case.evaluate(facts, reader, series=series)
            outcome, reason = _decide(result, facts, policy, writer)
            filed += outcome == "filed"
            store.add_case_evaluation(
                package_id,
                case=result.case,
                outcome=outcome,
                reason=reason,
                detail=result.detail,
                condition=result.condition,
                proposal=result.proposal,
            )
    store.finish_run(
        run_id,
        finished_at=now(),
        packages_evaluated=len(selected),
        launchpad_writes=filed,
    )
    return run_id
