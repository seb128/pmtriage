"""The run summary, read from the store and printed as plain text."""

from __future__ import annotations

import datetime
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from .dedupe import Coverage
from .model import Outcome, RunMode
from .points import bug_coverage
from .points.bug_coverage import BugCoverageAnswer, BugCoverageInput
from .proposals import FileBugProposal
from .store import AnswerRow, Store, StoreError
from .writer import TEAM_MAPPING_LOOKUP

BUG_URL = "https://bugs.launchpad.net/bugs/{}"

#: Lookups made once per run: a failure is one failed read, not one per case.
RUN_LOOKUPS = (TEAM_MAPPING_LOOKUP,)

Pending = Literal["new", "still pending"]


@dataclass(frozen=True)
class AnswerLine:
    """One candidate bug and the bug-coverage answer about it."""

    bug: int
    title: str
    found_by: list[str]
    verdict: str


@dataclass(frozen=True)
class CaseLine:
    source: str
    new_version: str
    case: str
    outcome: Outcome
    reason: str | None
    detail: str | None
    proposal: FileBugProposal | None
    #: For a would-file only: ``new`` or ``still pending`` (ticket 05).
    pending: Pending | None
    blockage_start: datetime.datetime | None
    #: The covering bug, or the first unsure candidate.
    bug: int | None
    coverage: Coverage | None
    answers: list[AnswerLine]
    #: Every lookup that failed for this case: rule, dedupe and policy.
    failed_lookups: list[str]


@dataclass(frozen=True)
class RunSummary:
    run_id: int
    mode: RunMode
    started_at: datetime.datetime
    finished_at: datetime.datetime | None
    excuses_generated: datetime.datetime
    devel_series: str
    pipeline_commit: str
    partial: bool
    packages_evaluated: int | None
    launchpad_writes: int | None
    new_snapshots: int | None
    cases: list[CaseLine]
    #: Failed lookups by name, counted once per failed read.
    failed_lookups: dict[str, int]
    #: Bug-coverage answers that were unsure.
    unsure_answers: int
    #: The STOP-WRITES file was seen during the run; None if not recorded.
    writes_stopped: bool | None = None


def _count_lookups(names: list[str]) -> Counter[str]:
    """Failed reads by name; a run-level read counts once, however many
    cases it held back."""
    counted = Counter(names)
    for name in RUN_LOOKUPS:
        if counted[name]:
            counted[name] = 1
    return counted


def _pending(outcome: Outcome, seen_before: bool) -> Pending | None:
    if outcome != "would-file":
        return None
    return "still pending" if seen_before else "new"


def load(store: Store, run_id: int | None = None) -> RunSummary:
    if run_id is None:
        run_id = store.latest_run_id()
        if run_id is None:
            raise StoreError("no run recorded yet")
    run = store.run(run_id)
    answers = store.answers_for_run(run_id)
    rows = store.case_evaluations(run_id)
    cases = [
        CaseLine(
            source=c.source,
            new_version=c.new_version,
            case=c.case,
            outcome=c.outcome,
            reason=c.reason,
            detail=c.detail,
            proposal=c.proposal if isinstance(c.proposal, FileBugProposal) else None,
            pending=_pending(c.outcome, c.seen_before),
            blockage_start=c.blockage_start,
            bug=c.bug,
            coverage=c.coverage if isinstance(c.coverage, Coverage) else None,
            failed_lookups=c.failed_lookups,
            answers=_answer_lines(
                c.coverage, [a for a in answers if a.case_evaluation_id == c.id]
            ),
        )
        for c in rows
    ]
    # A run-level read is counted from the run row, once, whether or not a
    # case needed it; the cases only annotate what it held back.
    failed: Counter[str] = Counter(
        name for c in rows for name in c.failed_lookups if name not in RUN_LOOKUPS
    )
    failed.update(run.failed_lookups)
    return RunSummary(
        run_id=run.id,
        mode=run.mode,
        started_at=run.started_at,
        finished_at=run.finished_at,
        excuses_generated=run.excuses_generated,
        devel_series=run.devel_series,
        pipeline_commit=run.pipeline_commit,
        partial=run.partial,
        packages_evaluated=run.packages_evaluated,
        launchpad_writes=run.launchpad_writes,
        new_snapshots=run.new_snapshots,
        cases=cases,
        failed_lookups=dict(sorted(failed.items())),
        writes_stopped=run.writes_stopped,
        unsure_answers=sum(
            1 for a in answers if a.point == bug_coverage.POINT and a.unsure_source is not None
        ),
    )


def _answer_lines(coverage: object, answers: list[AnswerRow]) -> list[AnswerLine]:
    found_by = (
        {c.bug: c.found_by for c in coverage.candidates} if isinstance(coverage, Coverage) else {}
    )
    lines = []
    for a in answers:
        if not isinstance(a.input, BugCoverageInput):
            continue
        if a.unsure_source is not None:
            verdict = f"unsure ({a.unsure_source})"
        elif isinstance(a.answer, BugCoverageAnswer):
            verdict = a.answer.verdict
        else:
            continue
        bug = a.input.bug
        lines.append(
            AnswerLine(
                bug=bug.id, title=bug.title, found_by=found_by.get(bug.id, []), verdict=verdict
            )
        )
    return lines


def _proposal_lines(p: FileBugProposal) -> list[str]:
    lines = [
        f"    target: {p.target}",
        f"    title: {p.title}",
        f"    tags: {' '.join(p.tags)}",
        f"    subscribers: {' '.join(p.subscribers)}",
        "    body:",
    ]
    lines += [f"      {line}".rstrip() for line in p.body.splitlines()]
    return lines


def _count(value: int | None, what: str) -> str:
    """A run that did not finish, or predates a count, has none recorded."""
    return f"{what} not recorded" if value is None else f"{value} {what}"


def _label(c: CaseLine) -> str:
    notes = [n for n in (c.reason, c.pending) if n]
    if c.outcome == "covered" and c.bug is not None:
        notes.insert(0, f"LP: #{c.bug}")
    return f"{c.outcome} ({', '.join(notes)})" if notes else c.outcome


def _failed_lines(c: CaseLine) -> list[str]:
    if not c.failed_lookups:
        return []
    counted = _count_lookups(c.failed_lookups)
    return ["    lookups failed: " + ", ".join(f"{k} {v}" for k, v in sorted(counted.items()))]


def _coverage_lines(c: CaseLine) -> list[str]:
    if c.coverage is None:
        return []
    out = []
    if c.blockage_start is not None:
        out.append(f"    blockage start {c.blockage_start.isoformat(' ', 'seconds')}")
    failed = c.coverage.failed_lookups
    searches_failed = "case-tag-search" in failed or "update-excuse-search" in failed
    if c.coverage.candidates:
        incomplete = " (incomplete: lookup failed)" if searches_failed else ""
        out.append(f"    candidate bugs:{incomplete}")
        asked = {a.bug for a in c.answers}
        for a in c.answers:
            out.append(
                f"      LP: #{a.bug} [{', '.join(a.found_by)}]: {a.verdict}  "
                f"{BUG_URL.format(a.bug)}  {a.title}"
            )
        for cand in c.coverage.candidates:
            if cand.bug in c.coverage.linked_closed:
                out.append(
                    f"      LP: #{cand.bug} [{', '.join(cand.found_by)}]: linked, closed  "
                    f"{BUG_URL.format(cand.bug)}"
                )
            elif cand.bug not in asked:
                out.append(f"      LP: #{cand.bug} [{', '.join(cand.found_by)}]: not read")
    elif searches_failed:
        out.append("    candidate bugs: unknown (lookup failed)")
    elif c.blockage_start is not None:
        out.append("    candidate bugs: none")
    for hit in c.coverage.measure_only:
        out.append(f"    measure-only: LP: #{hit.bug} [{', '.join(hit.found_by)}] {hit.title}")
    return out


def render(s: RunSummary) -> str:
    finished = s.finished_at.isoformat(" ", "seconds") if s.finished_at else "did not finish"
    out = []
    if s.writes_stopped:
        out.append("writes stopped: the STOP-WRITES file held back every write")
    out += [
        f"Run {s.run_id} ({s.mode}{', partial' if s.partial else ''}), "
        f"commit {s.pipeline_commit}, finished {finished}",
        f"Excuses generated {s.excuses_generated.isoformat(' ', 'seconds')}, "
        f"series {s.devel_series}",
        _count(s.packages_evaluated, "packages evaluated"),
        _count(s.launchpad_writes, "Launchpad writes"),
        _count(s.new_snapshots, "new snapshots"),
    ]
    counts = Counter(c.outcome for c in s.cases)
    out.append("Outcomes: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    failed = ", ".join(f"{k} {v}" for k, v in s.failed_lookups.items())
    out.append(f"Lookups failed: {failed or 'none'}")
    out.append(f"Bug coverage: {s.unsure_answers} unsure")
    for case in sorted({c.case for c in s.cases}):
        shown = [c for c in s.cases if c.case == case and c.outcome != "not-matched"]
        header = f"{case}: {len(shown)} matched"
        pending = Counter(c.pending for c in shown if c.pending)
        if pending:
            header += (
                f"; would-file {pending['new']} new, {pending['still pending']} still pending"
            )
        capped = sum(1 for c in shown if c.reason == "cap-exceeded")
        if capped:
            header += f"; CAP EXCEEDED for {capped}"
        out += ["", header]
        for c in shown:
            out.append(f"  {_label(c)}: {c.source} {c.new_version}")
            if c.detail:
                out.append(f"    {c.detail}")
            if c.outcome == "report-only" and c.reason == "unsure-coverage" and c.bug is not None:
                out.append(f"    unsure about {BUG_URL.format(c.bug)}")
            out += _coverage_lines(c)
            out += _failed_lines(c)
            if c.proposal is not None and c.outcome == "would-file":
                out += _proposal_lines(c.proposal)
    return "\n".join(out) + "\n"
