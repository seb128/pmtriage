"""The per-run pipeline: facts, then for each package and case, rule, policy, writer, record."""

from __future__ import annotations

import datetime
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import annotations as annotation_writer
from . import builds, dedupe, excuses, own_bugs
from .cases import (
    RuleResult,
    dropped_architecture,
    ftbfs,
    leftover_binary,
    mir_requirement,
    missing_from_ubuntu,
)
from .facts import PackageFacts
from .lp_read import OPEN_STATUSES, LookupFailedError, Reader
from .model import Outcome
from .points import bug_coverage, failure_extraction
from .store import AnswerRecord, OwnBugKey, Store
from .writer import Filing, Update, WriteDecision, Writer

CASES = [leftover_binary, dropped_architecture, ftbfs, missing_from_ubuntu, mir_requirement]

#: Rule statuses that file nothing and are listed in the summary (tickets
#: 01, 02, 13; slice 13's new MIR requirement states).
REPORT_ONLY_STATUSES = (
    "builder-failure",
    "waiting-in-proposed",
    "dependency-present",
    "dependency-not-built",
    "source-in-main",
    "several-dependency-sources",
    "several-mir-bugs",
    "task-closed",
)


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
    #: In an interactive run, the person's answer to the proposal.
    response: annotation_writer.ProposalResponse | None = None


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
    run_id: int,
) -> Decision:
    """The outcome of one rule result, after "is it already reported"."""
    if result.status == "not-matched":
        return Decision("not-matched")
    if result.status == "lookup-failed":
        return Decision("lookup-failed")
    if result.status == "not-confirmed":
        return Decision("report-only", "not-confirmed")
    if result.status in REPORT_ONLY_STATUSES:
        # Nothing is filed; the summary lists it.
        return Decision("report-only", result.status, bug=result.bug)
    if result.status == "covered":
        # An existing MIR bug already has the package's open task.
        return Decision("covered", "mir-bug", bug=result.bug)
    if found is None:
        raise AssertionError(f"{result.case}: matched without the dedupe check")
    if result.update is not None:
        return _decide_update(result, found, facts, writer, run_id)
    start = found.coverage.blockage_start
    if found.key_held:
        assert start is not None  # the key needs it
        hold = writer.key_hold(OwnBugKey(facts.source, result.case, start))
        if hold is None:
            raise AssertionError(f"{result.case}: the key was held, and is no longer")
        return _from_writer(hold)
    own = _own_on_dependency(result, facts, writer)
    if own is not None:
        return own
    held = _coverage(found)
    if held is not None:
        return held
    if result.proposal is None or result.condition is None or start is None:
        raise AssertionError(f"{result.case}: matched without a proposal")
    key = OwnBugKey(source=facts.source, case=result.case, blockage_start=start)
    quoted = tuple(
        sorted(
            e.input.architecture
            for e in result.extractions
            if failure_extraction.in_proposal(e.answer, e.unsure_source)
        )
    )
    filing = Filing(
        run_id=run_id,
        key=key,
        version=facts.new_version,
        condition=result.condition,
        extracted=quoted,
    )
    return _from_writer(
        writer.file_bug(result.row, result.proposal, filing, current_age=facts.current_age)
    )


def _decide_update(
    result: RuleResult,
    found: dedupe.DedupeResult,
    facts: PackageFacts,
    writer: Writer,
    run_id: int,
) -> Decision:
    """An edit of an existing MIR bug (slice 13). "Is it already reported"
    is not asked: the bug edited is the report. A bug pmtriage filed is
    joined by ``update-own`` (slice 13a), never by ``update-other``."""
    update = result.update
    assert update is not None
    if found.coverage.failed_lookups:
        return Decision("lookup-failed")
    if found.coverage.blockage_start is None:
        return Decision("report-only", "no-blockage-start")
    if update.bug in writer.store.known_bugs():
        return Decision("report-only", "own-mir-bug", bug=update.bug)
    return _from_writer(
        writer.update_other(
            result.row,
            update,
            Update(
                run_id=run_id,
                source=facts.source,
                version=facts.new_version,
                condition=result.condition,
            ),
            current_age=facts.current_age,
        )
    )


def _own_on_dependency(result: RuleResult, facts: PackageFacts, writer: Writer) -> Decision | None:
    """A new MIR requirement on a dependency source pmtriage already filed a
    bug for, for another package, in this run or an earlier one: one bug
    per dependency, joined by ``update-own`` in slice 13a. From the store,
    since Launchpad's search may not list a bug just filed, or one whose
    filing is still pending; and from the dry run's would-files, so a dry
    run shows what a live run would do."""
    store = writer.store
    condition = result.condition
    if not isinstance(condition, mir_requirement.MirRequirementCondition):
        return None

    def same(key: OwnBugKey | None, other: object) -> bool:
        return (
            key is not None
            and key.case == result.case
            and key.source != facts.source
            and isinstance(other, mir_requirement.MirRequirementCondition)
            and other.dependency_source == condition.dependency_source
        )

    for own in store.own_bugs_not_closed():
        # Not closed by pmtriage, but maybe by a human: a closed MIR bug
        # does not count (ticket 01). From the latest read that succeeded,
        # of the blocked package's task; the dependency's task alone
        # waits for slice 13a's per-task observations.
        seen = store.last_read(own.id)
        if seen is not None and seen.task_status not in (None, *OPEN_STATUSES):
            continue
        if same(own.key, own.condition):
            return Decision("report-only", "own-mir-bug", bug=own.bug)
    for intent in store.pending_filings():
        if same(intent.key, intent.condition):
            return Decision("report-only", "own-mir-bug", bug=intent.bug)
    for filing in writer.dry_run_filings:
        if same(filing.key, filing.condition):
            return Decision("report-only", "own-mir-bug")
    return None


def _from_writer(decision: WriteDecision) -> Decision:
    return Decision(
        decision.outcome,
        decision.reason,
        bug=decision.bug,
        failed_lookup=decision.failed_lookup,
        response=decision.response,
    )


def _precheck(result: RuleResult, facts: PackageFacts, writer: Writer) -> Decision | None:
    """The policy row, its write kind and the scope come before "is it
    already reported": a match with no write due needs no bug lookups."""
    if result.status != "matched":
        return None
    held = writer.precheck(result.row, result.kind, facts.source)
    return None if held is None else _from_writer(held)


def _check_reported(
    result: RuleResult, facts: PackageFacts, reader: Reader, series: str, writer: Writer
) -> dedupe.DedupeResult | None:
    if result.status != "matched" or result.condition is None:
        return None
    problem = bug_coverage.Problem(
        case=result.case,
        source=facts.source,
        version=facts.new_version,
        architectures=result.condition.architectures(),
    )

    if result.update is not None:
        # The bug edited is the report: only the blockage start is read.
        return dedupe.blockage_only(facts, reader, series=series)

    def key_held(start: datetime.datetime) -> bool:
        return writer.key_hold(OwnBugKey(facts.source, result.case, start)) is not None

    return dedupe.check(facts, problem, reader, series=series, key_held=key_held)


def _answer_records(result: RuleResult, found: dedupe.DedupeResult | None) -> list[AnswerRecord]:
    extractions = [
        AnswerRecord(
            point=failure_extraction.POINT,
            input=e.input,
            answerer_kind="heuristic",
            answerer_version=failure_extraction.HEURISTIC_VERSION,
            answer=e.answer,
            unsure_source=e.unsure_source,
            validation_errors=e.errors,
        )
        for e in result.extractions
    ]
    return extractions + [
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


def _annotate(
    store: Store,
    case_id: int,
    response: annotation_writer.ProposalResponse,
    at: datetime.datetime,
) -> None:
    who = annotation_writer.local_user()
    answers = store.answers(case_id)
    for a in annotation_writer.from_response(response, case_id, answers, who=who, at=at):
        annotation_writer.record(store, a)


def run_pipeline(
    *,
    store: Store,
    reader: Reader,
    writer: Writer,
    excuses_path: str,
    packages: list[str] | None = None,
    now: Callable[[], datetime.datetime] = _utcnow,
) -> int:
    """Evaluate every package in the excuses (or only ``packages``); return the run id.

    The writer's run-level failed reads (the team mapping) are recorded on
    the run whether or not a case needed them.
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
        config_hash=writer.policy.config_hash,
        partial=bool(packages),
        failed_lookups=writer.failed_lookups,
        packages=packages or None,
    )
    writer.check_stop_file()  # flag the stop file even if no write is attempted
    run_failed: list[str] = []
    for r in writer.recover():
        store.add_recovery(
            run_id, r.intent_id, outcome=r.outcome, reason=r.reason, bug=r.bug, matches=r.matches
        )
        if r.failed_lookup:
            run_failed.append(r.failed_lookup)
    # After recovery, so that an adopted bug is read back too.
    run_failed += own_bugs.observe(store, reader, run_id)
    filed = 0
    for excuse_facts in selected:
        found_builds = builds.gather(excuse_facts, reader, save_log=store.put_file)
        facts = excuse_facts.model_copy(update={"builds": found_builds})
        package_id = store.add_package_evaluation(run_id, facts.source, facts.new_version, facts)
        for case in CASES:
            result = case.evaluate(
                facts,
                reader,
                series=series,
                read_log=store.read_file,
                team_mapping=writer.team_mapping,
            )
            decision = _precheck(result, facts, writer)
            found = None
            if decision is None:
                found = _check_reported(result, facts, reader, series, writer)
                decision = _decide(result, found, facts, writer, run_id)
            filed += decision.outcome in ("filed", "updated")
            case_id = store.add_case_evaluation(
                package_id,
                case=result.case,
                outcome=decision.outcome,
                reason=decision.reason,
                detail=result.detail,
                condition=result.condition,
                proposal=result.proposal or result.update,
                blockage_start=found.coverage.blockage_start if found else None,
                coverage=found.coverage if found else None,
                failed_lookups=result.failed_lookups
                + (found.coverage.failed_lookups if found else [])
                + ([decision.failed_lookup] if decision.failed_lookup else []),
                bug=decision.bug,
                answers=_answer_records(result, found),
                created_at=now(),
            )
            if decision.response is not None:
                # Once the records judged exist (ticket 10).
                _annotate(store, case_id, decision.response, now())
    # Each architecture's indexes are read once per run: a failure is one
    # failed read, whatever the number of cases it held back.
    run_failed += [missing_from_ubuntu.ARCHIVE_INDEX_LOOKUP] * len(reader.failed_archive_indexes())
    store.finish_run(
        run_id,
        finished_at=now(),
        packages_evaluated=len(selected),
        launchpad_writes=filed,
        writes_stopped=writer.writes_stopped or writer.check_stop_file(),
        failed_lookups=run_failed,
    )
    return run_id
