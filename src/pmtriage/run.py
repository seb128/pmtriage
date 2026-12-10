"""The per-run pipeline: facts, then for each package and case, rule, policy, writer, record."""

from __future__ import annotations

import datetime
import subprocess
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Callable

from . import annotations as annotation_writer
from . import builds, closing, dedupe, excuses, own_bugs, texts, update_comments
from .cases import (
    REPORT_ONLY_STATUSES,
    RuleResult,
    allowlist_needed,
    dropped_architecture,
    ftbfs,
    leftover_binary,
    mir_requirement,
    missing_from_ubuntu,
)
from .facts import PackageFacts
from .lp_read import LookupFailedError, Reader
from .model import Answer, Outcome
from .partition import DEBIAN_REMOVAL
from .points import bug_coverage, failure_extraction
from .progress import Progress
from .proposals import FileBugProposal, UpdateOwnProposal
from .store import AnswerRecord, OwnBugKey, Store
from .texts import others
from .writer import (
    JOIN_REASON,
    OWN_BUG_CLOSED,
    REOPEN_REASON,
    Filing,
    Update,
    WriteDecision,
    Writer,
)

CASES = [
    leftover_binary,
    dropped_architecture,
    ftbfs,
    missing_from_ubuntu,
    mir_requirement,
    allowlist_needed,
]

#: The reason a ``covered`` rule status is recorded with, per case: the
#: existing bug already has an open task on the package.
COVERED_REASONS: dict[str, str] = {
    c.CASE: c.COVERED_REASON for c in CASES if hasattr(c, "COVERED_REASON")
}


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
    #: The write proposed, when not the rule result's own: the join of an
    #: own bug (``update-own``), or a filing that refers to the bug of a
    #: deleted upload's blockage.
    proposal: UpdateOwnProposal | FileBugProposal | None = None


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
    blockers: list[str],
) -> Decision:
    """The outcome of one rule result, after "is it already reported";
    a bug it files names ``blockers``, the package's others."""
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
        # An existing bug already has the package's open task.
        return Decision("covered", COVERED_REASONS[result.case], bug=result.bug)
    if found is None:
        raise AssertionError(f"{result.case}: matched without the dedupe check")
    if result.update is not None:
        return _decide_update(result, found, facts, writer, run_id)
    start = found.coverage.blockage_start
    if found.key_held:
        assert start is not None  # the key needs it
        hold = writer.own_record_hold(
            OwnBugKey(facts.source, result.case, start), result.condition
        )
        if hold is None:
            raise AssertionError(f"{result.case}: the key was held, and is no longer")
        return _held(hold, result, facts, start, writer, run_id)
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
    proposal = _with_blockers(result.proposal, facts, blockers)
    proposal = _refer_to_deleted(proposal, facts.source, result.case, start, writer.store)
    filing = Filing(
        run_id=run_id,
        key=key,
        version=facts.new_version,
        condition=result.condition,
        extracted=quoted,
    )
    decision = _from_writer(
        writer.file_bug(result.row, proposal, filing, current_age=facts.current_age)
    )
    return decision if proposal is result.proposal else replace(decision, proposal=proposal)


def _with_blockers(
    proposal: FileBugProposal, facts: PackageFacts, blockers: list[str]
) -> FileBugProposal:
    """The body says its remedy is one of the blockers, naming the others."""
    if not blockers:
        return proposal
    text = others.paragraph(facts.source, facts.new_version, blockers)
    return proposal.model_copy(update={"body": f"{proposal.body.rstrip()}\n\n{text}"})


def _refer_to_deleted(
    proposal: FileBugProposal,
    source: str,
    case: str,
    start: datetime.datetime,
    store: Store,
) -> FileBugProposal:
    """A blockage after one whose bug pmtriage closed Invalid (deleted from
    -proposed) is a new bug that refers to the old one (ticket 04)."""
    old = store.closed_invalid(source, case)
    if old is None:
        return proposal
    task = next(t for t in old.tasks if t.package == source)
    if task.blockage_start == start:  # the same blockage: not a later one
        return proposal
    line = texts.render("previous_bug", bug=str(old.bug))
    return proposal.model_copy(update={"body": f"{proposal.body.rstrip()}\n\n{line}"})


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
    # pmtriage's own record first, whether or not the search found the bug
    # (it may not list a bug just filed): its own bug for the key, held or
    # joined by update-own.
    start = found.coverage.blockage_start
    hold = writer.own_record_hold(OwnBugKey(facts.source, result.case, start), result.condition)
    if hold is not None:
        return _held(hold, result, facts, start, writer, run_id)
    if update.bug in writer.store.known_bugs():
        # pmtriage's, on record under another key (a person retitled or
        # retargeted it): never update-other, and not joined on a guess.
        return Decision("report-only", "own-bug-other-key", bug=update.bug)
    return _from_writer(
        writer.update_other(
            result.row,
            update,
            Update(
                run_id=run_id,
                source=facts.source,
                version=facts.new_version,
                condition=result.condition,
                blockage_start=start,
                covered_reason=COVERED_REASONS[result.case],
            ),
            current_age=facts.current_age,
        )
    )


def _held(
    hold: WriteDecision,
    result: RuleResult,
    facts: PackageFacts,
    start: datetime.datetime,
    writer: Writer,
    run_id: int,
) -> Decision:
    """What pmtriage's own record decides: a hold, or joining its own bug
    for the same shared key by ``update-own`` (slice 13a), on the bug the
    record names (None: a would-file of this run's), or reopening the
    package's task there for a later blockage (slice 18a)."""
    if hold.reason not in (JOIN_REASON, REOPEN_REASON) or result.join is None:
        return _from_writer(hold)
    join = UpdateOwnProposal.model_validate({**result.join.model_dump(), "bug": hold.bug})
    if hold.reason == REOPEN_REASON and join.add_task is not None:
        # The package's task is on the bug, closed: set back to New, with
        # the join's comment naming the new upload (slice 18a).
        join = join.model_copy(update={"add_task": None, "reopen_task": join.add_task.target})
    update = Update(
        run_id=run_id,
        source=facts.source,
        version=facts.new_version,
        condition=result.condition,
        blockage_start=start,
    )
    decision = writer.update_own(result.row, join, update, current_age=facts.current_age)
    return replace(_from_writer(decision), proposal=join)


def _from_writer(decision: WriteDecision) -> Decision:
    outcome = decision.outcome
    # A close is decided after the packages, never for a case evaluation.
    assert outcome != "would-close" and outcome != "closed", outcome
    return Decision(
        outcome,
        decision.reason,
        bug=decision.bug,
        failed_lookup=decision.failed_lookup,
        response=decision.response,
    )


def _precheck(result: RuleResult, facts: PackageFacts, writer: Writer) -> Decision | None:
    """The policy row, its write kind and the scope come before "is it
    already reported": a match with no write due needs no bug lookups. A
    result that may join an own bug (``result.join``) is held only when
    ``update-own`` is not due either: which write it leads to is the
    record's to say, after the lookups, and the writer checks that kind."""
    if result.status != "matched":
        return None
    held = writer.precheck(result.row, result.kind, facts.source)
    if held is not None and result.join is not None:
        if writer.precheck(result.row, "update-own", facts.source) is None:
            return None
    return None if held is None else _from_writer(held)


def _commentable(result: RuleResult, facts: PackageFacts, writer: Writer) -> bool:
    """A result held by the precheck whose package may still have an own
    bug to comment on (slice 18): ``update-own`` due, or its team mapping
    failed (the comment's row says so), and the filing package's task on an
    own bug for the case that ``update_comments.check`` would look at."""
    if result.status != "matched" or result.condition is None:
        return False
    # Scope is per row: out of scope for filing, out of scope for this too,
    # with no store read.
    own = writer.precheck(result.row, "update-own", facts.source)
    if own is not None and own.outcome != "lookup-failed":
        return False
    return writer.store.has_commentable_own_bug(facts.source, result.case)


def _own_record_or(
    held: Decision,
    result: RuleResult,
    facts: PackageFacts,
    reader: Reader,
    series: str,
    writer: Writer,
    run_id: int,
) -> tuple[Decision, dedupe.DedupeResult | None]:
    """The own-bug record's decision for a result the precheck held, so the
    result names the own bug for its update comment; else ``held``, never
    "is it already reported" (no search for a write not due)."""
    found = dedupe.blockage_only(facts, reader, series=series)
    if found.coverage.failed_lookups:
        # The policy outcome stands; the case row keeps the failed read.
        return held, found
    start = found.coverage.blockage_start
    if start is None:
        return held, None
    hold = writer.own_record_hold(OwnBugKey(facts.source, result.case, start), result.condition)
    if hold is None or hold.reason in (JOIN_REASON, REOPEN_REASON, OWN_BUG_CLOSED):
        # No task the update comment looks at: a join, a reopen for a later
        # blockage, or a task pmtriage closed. Never a write from here.
        return held, None
    return _from_writer(hold), found


def _check_reported(
    result: RuleResult, facts: PackageFacts, reader: Reader, series: str, writer: Writer
) -> dedupe.DedupeResult | None:
    if result.status == "covered" and result.condition is not None:
        # On pmtriage's own bug, the blockage start ties the result to the
        # bug's task, for the update comment (journal #34); another's bug
        # needs no read.
        if result.bug in writer.store.known_bugs():
            return dedupe.blockage_only(facts, reader, series=series)
        return None
    if result.status != "matched" or result.condition is None:
        return None
    problem = bug_coverage.Problem(
        case=result.case,
        source=facts.source,
        version=facts.new_version,
        architectures=result.condition.architectures(),
        subject=result.condition.shared_key() or result.condition.declined_key(),
    )

    if result.update is not None:
        # The bug edited is the report: only the blockage start is read.
        return dedupe.blockage_only(facts, reader, series=series)

    def key_held(start: datetime.datetime) -> bool:
        # pmtriage's own record, before any search: the package's own bug,
        # or any bug for the same shared key (ticket 04).
        return (
            writer.own_record_hold(OwnBugKey(facts.source, result.case, start), result.condition)
            is not None
        )

    # A case whose bugs are keyed on a subject: its own bugs are the
    # record's to match, by key, never the coverage point's to ask about.
    shared = result.condition.stored_subject() is not None
    own = frozenset(writer.store.known_bugs()) if shared else frozenset()
    return dedupe.check(facts, problem, reader, series=series, key_held=key_held, own_bugs=own)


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


def _answered(response: annotation_writer.ProposalResponse | None) -> Answer | None:
    """What the person said at the prompt (ticket 05: y/n counts)."""
    if response is None:
        return None
    return "yes" if response.assessment == "right" else "no"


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


def _archive_index_failures(reader: Reader) -> list[str]:
    """Each architecture's indexes are read once per run: a failure is one
    failed read, whatever the number of cases it held back. Kept in memory
    by the reader, so an interrupted run records them without a new read."""
    return [missing_from_ubuntu.ARCHIVE_INDEX_LOOKUP] * len(reader.failed_archive_indexes())


#: ``--newest``'s floor: an entry is *late* past this many days of
#: ``current-age``, as the archive team's per-team reports have it
#: (``ubuntu-archive-scripts/generate-team-p-m``, ``age > 3``).
LATE_DAYS = 3.0


def newest_late(
    packages: list[PackageFacts], n: int, min_age: float = LATE_DAYS
) -> list[PackageFacts]:
    """The ``n`` youngest late entries, youngest first (``--newest``).

    Late is the excuse's ``current-age`` over ``min_age`` days, never
    britney's ``age-requirement`` (0 for every Ubuntu entry); an entry
    with no ``current-age`` is not late. They are evaluated youngest
    first, so an interrupted run has the youngest; equal ages keep the
    excuses' order.
    """
    late = [f for f in packages if f.current_age is not None and f.current_age > min_age]
    return sorted(late, key=lambda f: f.current_age or 0.0)[: max(n, 0)]


def run_pipeline(
    *,
    store: Store,
    reader: Reader,
    writer: Writer,
    excuses_path: str,
    packages: list[str] | None = None,
    newest: int | None = None,
    min_age: float = LATE_DAYS,
    now: Callable[[], datetime.datetime] = _utcnow,
    progress: Progress | None = None,
) -> int:
    """Evaluate every package in the excuses, or a partial run's selection:
    only ``packages`` (``--package``), or the ``newest`` youngest late
    entries (``--newest``, see ``newest_late``); return the run id.

    Every own bug is read back, partial run or not (journal #37: the
    summary's list of bugs a person closed is run-wide). A partial run's
    close check and update comments look only at its selection's own bugs,
    none at all when ``--newest`` finds nothing late.

    ``progress`` (``--verbose``) is told the number of packages selected
    when the package loop starts, each package once its cases are decided,
    and when the loop ends.

    The writer's run-level failed reads (the team mapping) are recorded on
    the run whether or not a case needed them.
    """
    parsed = excuses.parse(excuses_path)
    try:
        series = reader.devel_series()
    except LookupFailedError as exc:
        raise RunError(f"cannot start the run: {exc}") from exc
    selected = parsed.packages
    if packages is not None:
        wanted = set(packages)
        selected = [f for f in selected if f.source in wanted]
    if newest is not None:
        # The CLI refuses --newest with --package. Recorded on the run row
        # as --package's names are: a partial run.
        selected = newest_late(selected, newest, min_age)
        packages = [f.source for f in selected]

    # Only for sources something blocks (ticket 06), in batched reads made
    # before the run row, so that a run that stops early keeps their
    # failures: one per failed request, not per source it held back.
    debian_read = reader.debian_statuses([f.source for f in selected if not f.is_candidate])
    run_id = store.start_run(
        started_at=now(),
        mode=writer.mode,
        excuses_generated=parsed.generated_date,
        devel_series=series,
        pipeline_commit=pipeline_commit(),
        config_hash=writer.policy.config_hash,
        partial=packages is not None or newest is not None,
        failed_lookups=writer.failed_lookups + debian_read.failed_lookups,
        # The row stores an empty selection as None; ``partial`` tells it apart.
        packages=packages or None,
    )
    # Counts so far, for the run row however the run ends.
    filed = 0
    evaluated = 0
    run_failed: list[str] = []
    try:
        writer.check_stop_file()  # flag the stop file even if no write is attempted
        for r in writer.recover():
            store.add_recovery(
                run_id,
                r.intent_id,
                outcome=r.outcome,
                reason=r.reason,
                bug=r.bug,
                matches=r.matches,
            )
            filed += r.wrote
            if r.failed_lookup:
                run_failed.append(r.failed_lookup)
        # After recovery, so that an adopted bug is read back too.
        run_failed += own_bugs.observe(store, reader, run_id)
        view = closing.RunView()
        if progress is not None:
            progress.start(len(selected))
        for excuse_facts in selected:
            found_builds = builds.gather(excuse_facts, reader, save_log=store.put_file)
            facts = excuse_facts.model_copy(
                update={
                    "builds": found_builds,
                    "debian": debian_read.statuses.get(excuse_facts.source),
                }
            )
            package_id = store.add_package_evaluation(
                run_id, facts.source, facts.new_version, facts
            )
            view.facts[facts.source] = facts
            # Every case before any decision: a bug names the package's other
            # blockers (journal #31). A case reads only its own shared keys'
            # records, so none is evaluated against another case's filing.
            results = [
                r
                for case in CASES
                for r in case.evaluate(
                    facts,
                    reader,
                    series=series,
                    read_log=store.read_file,
                    team_mapping=writer.team_mapping,
                    shared_key_held=partial(writer.shared_key_held, case.CASE),
                )
            ]
            for result in results:
                found = None
                if (
                    result.status == "matched"
                    and facts.debian is not None
                    and facts.debian.removed
                ):
                    # Removing the package is the remedy, not fixing what the
                    # match is about: report-only in the alpha.
                    decision: Decision | None = Decision("report-only", DEBIAN_REMOVAL)
                else:
                    decision = _precheck(result, facts, writer)
                    if decision is not None and _commentable(result, facts, writer):
                        decision, found = _own_record_or(
                            decision, result, facts, reader, series, writer, run_id
                        )
                if decision is None:
                    found = _check_reported(result, facts, reader, series, writer)
                    decision = _decide(
                        result, found, facts, writer, run_id, others.blockers(result, results)
                    )
                filed += decision.outcome in ("filed", "updated")
                case_id = store.add_case_evaluation(
                    package_id,
                    case=result.case,
                    outcome=decision.outcome,
                    reason=decision.reason,
                    detail=result.detail,
                    condition=result.condition,
                    proposal=decision.proposal or result.proposal or result.update,
                    blockage_start=found.coverage.blockage_start if found else None,
                    coverage=found.coverage if found else None,
                    failed_lookups=result.failed_lookups
                    + (found.coverage.failed_lookups if found else [])
                    + ([decision.failed_lookup] if decision.failed_lookup else []),
                    bug=decision.bug,
                    answers=_answer_records(result, found),
                    created_at=now(),
                    subject=result.condition.stored_subject() if result.condition else None,
                    answered=_answered(decision.response),
                )
                if decision.response is not None:
                    # Once the records judged exist (ticket 10).
                    _annotate(store, case_id, decision.response, now())
                view.add(
                    facts.source,
                    result.case,
                    closing.Result(
                        outcome=decision.outcome,
                        reason=decision.reason,
                        subject=result.condition.stored_subject() if result.condition else None,
                        condition=result.condition,
                        bug=decision.bug,
                        blockage_start=found.coverage.blockage_start if found else None,
                    ),
                )
            evaluated += 1
            if progress is not None:
                progress.package_done()
        if progress is not None:
            progress.loop_done()
        # Once every package is evaluated: whether a case still matches is
        # this run's to say (slice 17).
        checked = closing.check(
            store=store,
            reader=reader,
            writer=writer,
            run_id=run_id,
            series=series,
            view=view,
            packages=packages,
            now=now,
            latest=store.latest_condition,
        )
        filed += checked.written
        run_failed += checked.failed_lookups
        # After closing: a task closed this run needs no update comment.
        commented = update_comments.check(
            store=store,
            writer=writer,
            run_id=run_id,
            series=series,
            view=view,
            packages=packages,
            now=now,
            closing=checked.closing,
        )
        filed += commented.written
        run_failed += commented.failed_lookups
    except (KeyboardInterrupt, EOFError):
        # Ctrl-C, or end of input at a prompt (journal #35): every decision
        # made is stored, a write in progress is an intent the next run
        # recovers. Only what is already known is recorded: no new read.
        store.interrupt_run(
            run_id,
            interrupted_at=now(),
            packages_evaluated=evaluated,
            launchpad_writes=filed,
            writes_stopped=writer.writes_stopped,
            failed_lookups=run_failed + _archive_index_failures(reader),
        )
        raise
    store.finish_run(
        run_id,
        finished_at=now(),
        packages_evaluated=len(selected),
        launchpad_writes=filed,
        writes_stopped=writer.writes_stopped or writer.check_stop_file(),
        failed_lookups=run_failed + _archive_index_failures(reader),
    )
    return run_id
