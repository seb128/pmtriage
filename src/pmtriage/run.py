"""The per-run pipeline: facts, then for each package and case, rule, policy, writer, record."""

from __future__ import annotations

import datetime
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import dedupe, excuses
from .cases import leftover_binary
from .cases.leftover_binary import RuleResult
from .facts import PackageFacts
from .lp_read import LookupFailedError, Reader
from .model import Outcome
from .points import bug_coverage
from .policy import Policy
from .store import AnswerRecord, Store
from .writer import WriteDecision, Writer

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


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    reason: str | None = None
    #: The covering bug, or the first unsure candidate.
    bug: int | None = None
    #: A lookup the writer's decision needed and could not make (the team mapping).
    failed_lookup: str | None = None


def _coverage(found: dedupe.DedupeResult) -> Decision | None:
    """The outcome "is it already reported" imposes, if any (ticket 04)."""
    if found.coverage.failed_lookups:
        return Decision("lookup-failed")
    if found.coverage.blockage_start is None:
        return Decision("report-only", "no-blockage-start")
    verdicts = [(a.input.bug.id, a.answer.verdict) for a in found.answers]
    covering = [bug for bug, v in verdicts if v == "covers"]
    if covering:
        return Decision("covered", bug=covering[0])
    unsure = [bug for bug, v in verdicts if v == "unsure"]
    if unsure:
        return Decision("report-only", "unsure-coverage", bug=unsure[0])
    return None


def _decide(
    result: RuleResult,
    found: dedupe.DedupeResult | None,
    facts: PackageFacts,
    writer: Writer,
) -> Decision:
    """The outcome of one rule result, after "is it already reported"."""
    if result.status == "not-matched":
        return Decision("not-matched")
    if result.status == "lookup-failed":
        return Decision("lookup-failed")
    if result.status == "not-confirmed":
        return Decision("report-only", "not-confirmed")
    if found is None:
        raise AssertionError(f"{result.case}: matched without the dedupe check")
    held = _coverage(found)
    if held is not None:
        return held
    if result.proposal is None:
        raise AssertionError(f"{result.case}: matched without a proposal")
    return _from_writer(
        writer.file_bug(
            result.row, result.proposal, source=facts.source, current_age=facts.current_age
        )
    )


def _from_writer(decision: WriteDecision) -> Decision:
    return Decision(decision.outcome, decision.reason, failed_lookup=decision.failed_lookup)


def _precheck(result: RuleResult, facts: PackageFacts, writer: Writer) -> Decision | None:
    """The policy row, its write kind and the scope come before "is it
    already reported": a match with no write due needs no bug lookups."""
    if result.status != "matched":
        return None
    held = writer.precheck(result.row, "file", facts.source)
    return None if held is None else _from_writer(held)


def _check_reported(
    result: RuleResult, facts: PackageFacts, reader: Reader, series: str
) -> dedupe.DedupeResult | None:
    if result.status != "matched" or result.condition is None:
        return None
    problem = bug_coverage.Problem(
        case=result.case,
        source=facts.source,
        version=facts.new_version,
        architectures=result.condition.architectures(),
    )
    return dedupe.check(facts, problem, reader, series=series)


def _answer_records(found: dedupe.DedupeResult | None) -> list[AnswerRecord]:
    return [
        AnswerRecord(
            point=bug_coverage.POINT,
            input=a.input,
            answerer_kind="heuristic",
            answerer_version=bug_coverage.HEURISTIC_VERSION,
            answer=a.answer,
            unsure_source="declined" if a.answer.verdict == "unsure" else None,
        )
        for a in (found.answers if found else [])
    ]


def run_pipeline(
    *,
    store: Store,
    policy: Policy,
    reader: Reader,
    writer: Writer,
    excuses_path: str,
    packages: list[str] | None = None,
    failed_lookups: list[str] | None = None,
    now: Callable[[], datetime.datetime] = _utcnow,
) -> int:
    """Evaluate every package in the excuses (or only ``packages``); return the run id.

    ``failed_lookups`` names run-level reads that failed before the run (the
    team mapping); they are recorded on the run whether or not a case needed them.
    """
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
        failed_lookups=failed_lookups,
    )
    writer.stop_requested()  # flag the stop file even if no write is attempted
    filed = 0
    for facts in selected:
        package_id = store.add_package_evaluation(run_id, facts.source, facts.new_version, facts)
        for case in CASES:
            result = case.evaluate(facts, reader, series=series)
            decision = _precheck(result, facts, writer)
            found = None
            if decision is None:
                found = _check_reported(result, facts, reader, series)
                decision = _decide(result, found, facts, writer)
            filed += decision.outcome == "filed"
            store.add_case_evaluation(
                package_id,
                case=result.case,
                outcome=decision.outcome,
                reason=decision.reason,
                detail=result.detail,
                condition=result.condition,
                proposal=result.proposal,
                blockage_start=found.coverage.blockage_start if found else None,
                coverage=found.coverage if found else None,
                failed_lookups=result.failed_lookups
                + (found.coverage.failed_lookups if found else [])
                + ([decision.failed_lookup] if decision.failed_lookup else []),
                bug=decision.bug,
                answers=_answer_records(found),
                created_at=now(),
            )
    store.finish_run(
        run_id,
        finished_at=now(),
        packages_evaluated=len(selected),
        launchpad_writes=filed,
        writes_stopped=writer.writes_stopped or writer.stop_requested(),
    )
    return run_id
