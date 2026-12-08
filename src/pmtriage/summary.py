"""The run summary, read from the store and printed as plain text."""

from __future__ import annotations

import datetime
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal, get_args

from . import builds, partition
from .cases.missing_from_ubuntu import ARCHIVE_INDEX_LOOKUP, is_archive_index_lookup
from .debian import MADISON_LOOKUP, TRACKER_LOOKUP
from .dedupe import Coverage
from .facts import PackageFacts
from .lp_read import OPEN_STATUSES
from .model import Outcome, RunMode
from .points import bug_coverage, failure_extraction
from .points.bug_coverage import BugCoverageAnswer, BugCoverageInput
from .proposals import FileBugProposal, TaskProposal, UpdateOtherProposal, UpdateOwnProposal
from .store import (
    AnswerRow,
    CloseOutcome,
    CloseRow,
    CommentOutcome,
    CommentRow,
    ObservationRow,
    RecoveryRow,
    Store,
    StoreError,
)
from .writer import OWN_RECORD_REASONS, TEAM_MAPPING_LOOKUP, update_steps_left

BUG_URL = "https://bugs.launchpad.net/bugs/{}"

#: Lookups made once per run: a failure is one failed read, not one per case.
RUN_LOOKUPS = (TEAM_MAPPING_LOOKUP, ARCHIVE_INDEX_LOOKUP)
DEBIAN_LOOKUPS = (MADISON_LOOKUP, TRACKER_LOOKUP)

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
    #: For a would-file or would-update only: ``new`` or ``still pending``
    #: (ticket 05).
    pending: Pending | None
    blockage_start: datetime.datetime | None
    #: The covering bug, or the first unsure candidate.
    bug: int | None
    coverage: Coverage | None
    answers: list[AnswerLine]
    #: Every lookup that failed for this case: rule, dedupe and policy.
    failed_lookups: list[str]
    #: An edit of an existing bug, instead of ``proposal``: one pmtriage
    #: did not file (``update-other``), or its own it joins (``update-own``).
    update: UpdateOtherProposal | UpdateOwnProposal | None = None


@dataclass(frozen=True)
class BuildLine:
    """A source in a build group, with the state of each missing architecture."""

    source: str
    new_version: str
    architectures: list[builds.ArchitectureBuild]
    #: Shown instead of the architectures: why there are none.
    note: str | None = None


@dataclass(frozen=True)
class SourceLine:
    """A source in the place the partition gives it (slice 14)."""

    source: str
    new_version: str
    placement: partition.Placement
    #: What the line shows after the source: the other reasons, the
    #: architectures' build states, a dependency case's detail.
    detail: str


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
    #: Failure-extraction answers: how many, and the unsure ones by source.
    extraction_answers: int = 0
    extraction_unsure: dict[str, int] = field(default_factory=dict)
    #: The STOP-WRITES file was seen during the run; None if not recorded.
    writes_stopped: bool | None = None
    #: What recovery did with each pending filing intent at run start.
    recoveries: list[RecoveryRow] = field(default_factory=list)
    #: What the run read back about each own bug.
    own_bugs: list[ObservationRow] = field(default_factory=list)
    #: The close check of each open task of an own bug (slice 17).
    closes: list[CloseRow] = field(default_factory=list)
    #: Each own-bug task whose condition changed, and its comment (slice 18).
    comments: list[CommentRow] = field(default_factory=list)
    #: Sources with missing builds by build group, in the groups' order.
    build_groups: dict[builds.Group, list[BuildLine]] = field(default_factory=dict)
    #: Every source evaluated, in the one place the partition gives it.
    sources: list[SourceLine] = field(default_factory=list)
    #: The sources a partial run selected (``--package`` or ``--newest``);
    #: None for a full run, or one whose ``--newest`` found nothing late.
    packages_requested: list[str] | None = None
    #: Of those, the ones the excuses did not list; known only once the run
    #: finished.
    not_in_proposed: list[str] = field(default_factory=list)
    #: Of those, the ones a run that did not finish never evaluated: listed
    #: or not, nothing is known of them.
    not_reached: list[str] = field(default_factory=list)
    #: Set, with ``finished_at`` None, when the run was interrupted.
    interrupted_at: datetime.datetime | None = None
    #: The package being evaluated when the run was interrupted: its cases
    #: were not all decided, so it has no place.
    interrupted_during: list[str] = field(default_factory=list)


def _pending(outcome: Outcome, seen_before: bool) -> Pending | None:
    if outcome not in ("would-file", "would-update"):
        return None
    return "still pending" if seen_before else "new"


def load(store: Store, run_id: int | None = None) -> RunSummary:
    if run_id is None:
        run_id = store.latest_run_id()
        if run_id is None:
            raise StoreError("no run recorded yet")
    run = store.run(run_id)
    answers = store.answers_for_run(run_id)
    extractions = [a for a in answers if a.point == failure_extraction.POINT]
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
            update=c.proposal
            if isinstance(c.proposal, (UpdateOtherProposal, UpdateOwnProposal))
            else None,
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
    # A run-level read is counted once, from the run row, whether or not a
    # case needed it; the cases only annotate what it held back. Runs from
    # before migration 0008 have it on their case rows only.
    in_cases = [name for c in rows for name in c.failed_lookups]
    failed: Counter[str] = Counter(
        n for n in in_cases if n not in RUN_LOOKUPS and not is_archive_index_lookup(n)
    )
    failed.update(run.failed_lookups)
    packages = store.package_evaluations(run_id)
    all_facts = [p.facts for p in packages if isinstance(p.facts, PackageFacts)]
    failed.update(
        f.builds.failed_lookup for f in all_facts if isinstance(f.builds, builds.BuildsReadFailed)
    )
    if not any(n in DEBIAN_LOOKUPS for n in run.failed_lookups):
        # Runs stored at 916958b kept Debian failures in the facts only.
        failed.update(
            f.debian.failed_lookup for f in all_facts if f.debian and f.debian.failed_lookup
        )
    evaluated = {p.source for p in packages}
    # An interrupted run evaluated its packages in row order: past the count
    # it recorded, a package's row exists but its cases were not all decided.
    interrupted = []
    if run.interrupted_at is not None and run.packages_evaluated is not None:
        interrupted = [p.source for p in packages[run.packages_evaluated :]]
    placed = [f for f in all_facts if f.source not in interrupted]
    unevaluated = [p for p in run.packages or [] if p not in evaluated]
    # A run with no count of its own (it crashed: neither finished nor
    # interrupted) has them on its case rows only: the team mapping is one
    # read, the archive indexes one per architecture the rows name (rows
    # from before the architecture was named count as one).
    if TEAM_MAPPING_LOOKUP in in_cases and not failed[TEAM_MAPPING_LOOKUP]:
        failed[TEAM_MAPPING_LOOKUP] = 1
    if not failed[ARCHIVE_INDEX_LOOKUP]:
        archives = {n for n in in_cases if is_archive_index_lookup(n)}
        if archives:
            failed[ARCHIVE_INDEX_LOOKUP] = len(archives)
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
        recoveries=store.recoveries(run_id),
        own_bugs=store.observations(run_id),
        closes=store.close_evaluations(run_id),
        comments=store.comment_evaluations(run_id),
        build_groups=_build_groups(placed),
        sources=_source_lines(placed, cases),
        packages_requested=run.packages,
        not_in_proposed=unevaluated if run.finished_at else [],
        not_reached=[] if run.finished_at else unevaluated,
        interrupted_at=run.interrupted_at,
        interrupted_during=interrupted,
        unsure_answers=sum(
            1 for a in answers if a.point == bug_coverage.POINT and a.unsure_source is not None
        ),
        extraction_answers=len(extractions),
        extraction_unsure=dict(Counter(a.unsure_source for a in extractions if a.unsure_source)),
    )


def _build_groups(all_facts: list[PackageFacts]) -> dict[builds.Group, list[BuildLine]]:
    grouped: dict[builds.Group, list[BuildLine]] = {}
    for facts in all_facts:
        group = builds.group(facts)
        if group is None:
            continue
        found = facts.builds
        if isinstance(found, builds.BuildFacts):
            line = BuildLine(
                facts.source,
                facts.new_version,
                found.missing,
                note=None if found.missing else "no build record",
            )
        else:
            assert isinstance(found, builds.BuildsReadFailed)
            line = BuildLine(
                facts.source, facts.new_version, [], note=f"read failed ({found.failed_lookup})"
            )
        grouped.setdefault(group, []).append(line)
    order = list(get_args(builds.Group))
    return dict(sorted(grouped.items(), key=lambda item: order.index(item[0])))


def _source_lines(all_facts: list[PackageFacts], cases: list[CaseLine]) -> list[SourceLine]:
    by_source: dict[str, list[CaseLine]] = {}
    for c in cases:
        by_source.setdefault(c.source, []).append(c)
    lines = []
    for facts in all_facts:
        rows = by_source.get(facts.source, [])
        placement = partition.place(facts, rows)
        lines.append(
            SourceLine(facts.source, facts.new_version, placement, _detail(facts, placement, rows))
        )
    return lines


def _missing_text(found: builds.BuildFacts) -> str:
    """Each missing architecture's state; one pmtriage does not classify
    (``other``) shows Launchpad's own, such as ``Failed to upload``."""
    chosen = builds.selected(found.candidate)
    parts = []
    for a in found.missing:
        record = chosen.get(a.architecture)
        state = record.state if a.state == "other" and record is not None else a.state
        parts.append(f"{a.architecture} {state}")
    return ", ".join(parts)


def _detail(facts: PackageFacts, placement: partition.Placement, rows: list[CaseLine]) -> str:
    parts = []
    for state in placement.reasons:
        if state.state in ("case", "follows-build") or (
            state.label is not None and state.label == placement.group
        ):
            continue
        parts.append(f"{state.reason} {state.label or state.state}")
    found = facts.builds
    if (
        isinstance(found, builds.BuildFacts)
        and found.missing
        and placement.place != "case outcomes"
    ):
        parts.append(_missing_text(found))
    for c in rows:
        if c.detail and c.reason in partition.NOT_CASE_OUTCOMES - {partition.DEBIAN_REMOVAL}:
            parts.append(c.detail)
    if facts.block_bugs and "block" in facts.reasons:
        parts.append("block " + ", ".join(f"LP: #{b}" for b in facts.block_bugs))
    debian = facts.debian
    if debian is not None and debian.removed:
        removal = debian.unstable_removal or debian.testing_removal
        if removal is not None:
            parts.append(f"Debian: {removal.url}")
    return "; ".join([*parts, *placement.notes])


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
        *([f"    assignee: {p.assignee}"] if p.assignee else []),
        *[f"    also affects: {_task(t)}" for t in p.other_tasks],
        "    body:",
    ]
    lines += [f"      {line}".rstrip() for line in p.body.splitlines()]
    return lines


def _task(task: TaskProposal) -> str:
    status = f", set {task.status}" if task.status else ""
    who = f", assigned {task.assignee}" if task.assignee else ", unassigned"
    return f"{task.target}{status}{who}"


def _update_lines(u: UpdateOtherProposal | UpdateOwnProposal) -> list[str]:
    if u.bug is None:
        # An update-own of a bug a would-file of this run proposes.
        lines = [f"    would join the bug this run's would-file for {u.shared_key} proposes"]
    else:
        lines = [f"    would update LP: #{u.bug}  {BUG_URL.format(u.bug)}"]
    return lines + [f"      {w}" for w in update_steps_left(u, [])]


def _count(value: int | None, what: str) -> str:
    """A run that did not finish, or predates a count, has none recorded."""
    return f"{what} not recorded" if value is None else f"{value} {what}"


def _label(c: CaseLine) -> str:
    notes = [n for n in (c.reason, c.pending) if n]
    if c.outcome in ("covered", "filed", "updated", "would-update") and c.bug is not None:
        notes.insert(0, f"LP: #{c.bug}")
    return f"{c.outcome} ({', '.join(notes)})" if notes else c.outcome


def _failed_lines(c: CaseLine) -> list[str]:
    if not c.failed_lookups:
        return []
    counted = Counter(c.failed_lookups)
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
    elif (
        c.blockage_start is not None
        and c.update is None
        and c.reason not in OWN_RECORD_REASONS
        and c.outcome != "covered"
    ):
        # An update, a package held by pmtriage's own record, or one a case
        # found covered (its blockage start read for the update comment)
        # makes no candidate search (ticket 04): nothing to say.
        out.append("    candidate bugs: none")
    for hit in c.coverage.measure_only:
        out.append(f"    measure-only: LP: #{hit.bug} [{', '.join(hit.found_by)}] {hit.title}")
    return out


def _recovery_lines(s: RunSummary) -> list[str]:
    if not s.recoveries:
        return []
    out = ["", "Recovery of pending writes:"]
    for r in s.recoveries:
        label = r.outcome if r.reason is None else f"{r.outcome} ({r.reason})"
        bug = f", LP: #{r.bug}" if r.bug is not None else ""
        if r.kind == "close":
            out.append(f"  {label}: close of {r.source} {r.case}, intent {r.intent_id}{bug}")
            continue
        if r.kind in ("update-other", "update-own"):
            # An edit made for this package: of someone else's bug, or of
            # pmtriage's own it joins.
            out.append(f"  {label}: {r.kind} for {r.source} {r.case}, intent {r.intent_id}{bug}")
            continue
        assert r.key is not None
        out.append(
            f"  {label}: {r.key.source} {r.key.case}, blockage start "
            f"{r.key.blockage_start.isoformat(' ', 'seconds')}, intent {r.intent_id}{bug}"
        )
        if r.matches and r.reason == "several-matches":
            out.append("    found: " + ", ".join(BUG_URL.format(b) for b in r.matches))
    return out


def _own_bug_notes(o: ObservationRow) -> list[str]:
    """Why an own bug is listed; none for one that needs no attention. A
    failed read says only that: what it would have shown is unknown."""
    if o.read_failed:
        return ["read failed"]
    notes = []
    if o.management_ended:
        notes.append("case tag removed, management ended")
    # Each task on record: the filed one first, then a joined package's or
    # a MIR's, named by its package.
    for package in sorted(o.tasks, key=lambda p: p != o.key.source):
        status = o.tasks[package]
        on = "" if package == o.key.source else f" on {package}"
        if status is None:
            notes.append(f"no task on {package} any more")
        elif status not in OPEN_STATUSES and package not in o.closed_by_pmtriage:
            notes.append(f"closed by a human ({status}){on}")
        elif status not in OPEN_STATUSES and status != o.closed_by_pmtriage[package]:
            notes.append(
                f"changed by a human ({status}) after pmtriage closed it "
                f"({o.closed_by_pmtriage[package]}){on}"
            )
        elif status in OPEN_STATUSES and package in o.reopened:
            notes.append(f"reopened by a human after pmtriage closed it{on}")
    return notes


def _own_bug_lines(s: RunSummary) -> list[str]:
    noted = [(o, notes) for o in s.own_bugs if (notes := _own_bug_notes(o))]
    if not noted:
        return []
    out = ["", f"Own bugs: {len(s.own_bugs)} read back, {len(noted)} to look at:"]
    for o, notes in noted:
        for note in notes:
            out.append(
                f"  {note}: {o.key.source} {o.key.case}, LP: #{o.bug}  {BUG_URL.format(o.bug)}"
            )
    return out


#: How each close check is listed (slice 17's done-when).
_CLOSE_LABELS: dict[CloseOutcome, str] = {
    "closed": "closed",
    "would-close": "would close",
    "report-only": "not closed",
    "still-holds": "still holds",
    "condition-gone": "condition gone, no evidence",
    "lookup-failed": "lookup failed",
}


def _close_label(c: CloseRow) -> str:
    if c.reason == "human-reopened":
        return f"reopened by a human, not closed again; fix evidence for {c.status}"
    label = _CLOSE_LABELS[c.outcome]
    if c.reason is not None:
        label += f" ({c.reason})"
    return label + (f" {c.status}" if c.status else "")


def _close_lines(s: RunSummary) -> list[str]:
    if not s.closes:
        return []
    counts = Counter(c.outcome for c in s.closes)
    out = [
        "",
        f"Closing own bugs: {len(s.closes)} open tasks checked: "
        + ", ".join(f"{_CLOSE_LABELS[k]} {counts[k]}" for k in _CLOSE_LABELS if counts[k]),
    ]
    for c in s.closes:
        on = "" if c.package == c.key.source else f" (task on {c.package})"
        out.append(
            f"  {_close_label(c)}: {c.key.source} {c.key.case}{on}, LP: #{c.bug}  "
            f"{BUG_URL.format(c.bug)}"
        )
        if c.failed_lookups:
            out.append(f"    failed: {', '.join(c.failed_lookups)}")
        if c.note:
            out.append(f"    reason given: {c.note}")
        if c.comment:
            out += [f"    {line}" if line else "" for line in c.comment.splitlines()]
    return out


#: How each update comment is listed (slice 18's done-when).
_COMMENT_LABELS: dict[CommentOutcome, str] = {
    "commented": "commented",
    "would-comment": "would comment",
    "report-only": "not commented",
    "lookup-failed": "lookup failed",
}


def _comment_lines(s: RunSummary) -> list[str]:
    if not s.comments:
        return []
    counts = Counter(c.outcome for c in s.comments)
    out = [
        "",
        f"Update comments on own bugs: {len(s.comments)} changed: "
        + ", ".join(f"{_COMMENT_LABELS[k]} {counts[k]}" for k in _COMMENT_LABELS if counts[k]),
    ]
    for c in s.comments:
        label = _COMMENT_LABELS[c.outcome]
        if c.reason is not None:
            label += f" ({c.reason})"
        if c.human_closed:
            label += ", human said fixed, still failing"
        out.append(
            f"  {label}: {c.key.source} {c.key.case}, LP: #{c.bug}  {BUG_URL.format(c.bug)}"
        )
        if c.failed_lookups:
            out.append(f"    failed: {', '.join(c.failed_lookups)}")
        if c.note:
            out.append(f"    reason given: {c.note}")
        out += [f"    {line}" if line else "" for line in c.comment.splitlines()]
    return out


#: The headings of the places other than the case outcomes, in order.
_PLACE_HEADINGS: dict[partition.Place, str] = {
    "recognised": "Recognised, nothing to file",
    "report-only": "Report-only",
    "nothing matched": "Blocked, nothing matched",
}


def _totals_line(s: RunSummary) -> str:
    counted = Counter(line.placement.place for line in s.sources)
    return f"Sources: {len(s.sources)}: " + ", ".join(
        f"{name} {counted[name]}" for name in partition.PLACES
    )


def _place_lines(s: RunSummary) -> list[str]:
    out: list[str] = []
    for name, heading in _PLACE_HEADINGS.items():
        lines = [line for line in s.sources if line.placement.place == name]
        if not lines:
            continue
        out += ["", f"{heading}: {len(lines)}"]
        if name == "nothing matched":
            out += [f"  {line.source} {line.new_version}: {line.detail}" for line in lines]
            continue
        grouped: dict[str, list[SourceLine]] = {}
        for line in lines:
            grouped.setdefault(line.placement.group or "", []).append(line)
        for group, members in sorted(grouped.items(), key=lambda g: (-len(g[1]), g[0])):
            out.append(f"  {group}: {len(members)}")
            for line in members:
                detail = f": {line.detail}" if line.detail else ""
                out.append(f"    {line.source} {line.new_version}{detail}")
    return out


def render(s: RunSummary) -> str:
    if s.finished_at:
        finished = f"finished {s.finished_at.isoformat(' ', 'seconds')}"
    elif s.interrupted_at:
        finished = f"interrupted at {s.interrupted_at.isoformat(' ', 'seconds')}"
    else:
        finished = "did not finish"
    unfinished = "run interrupted" if s.interrupted_at else "run did not finish"
    out = []
    if s.writes_stopped:
        out.append("writes stopped: the STOP-WRITES file held back every write")
    out += [
        f"Run {s.run_id} ({s.mode}{', partial' if s.partial else ''}), "
        f"commit {s.pipeline_commit}, {finished}",
        f"Excuses generated {s.excuses_generated.isoformat(' ', 'seconds')}, "
        f"series {s.devel_series}",
        _count(s.packages_evaluated, "packages evaluated"),
        *(
            [f"Packages requested: {' '.join(s.packages_requested)}"]
            if s.packages_requested
            else []
        ),
        *([f"not in proposed: {' '.join(s.not_in_proposed)}"] if s.not_in_proposed else []),
        *([f"not reached ({unfinished}): {' '.join(s.not_reached)}"] if s.not_reached else []),
        *(
            [f"interrupted during: {' '.join(s.interrupted_during)}"]
            if s.interrupted_during
            else []
        ),
        _count(s.launchpad_writes, "Launchpad writes"),
        _count(s.new_snapshots, "new snapshots"),
    ]
    counts = Counter(c.outcome for c in s.cases)
    out.append("Outcomes: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    failed = ", ".join(f"{k} {v}" for k, v in s.failed_lookups.items())
    out.append(f"Lookups failed: {failed or 'none'}")
    out.append(f"Bug coverage: {s.unsure_answers} unsure")
    unsure = s.extraction_unsure
    out.append(
        f"failure extraction: {s.extraction_answers} answers, {sum(unsure.values())} unsure "
        f"(declined {unsure.get('declined', 0)}, check failed {unsure.get('check-failed', 0)})"
    )
    out.append(_totals_line(s))
    out += _recovery_lines(s)
    out += _own_bug_lines(s)
    out += _close_lines(s)
    out += _comment_lines(s)
    for case in sorted({c.case for c in s.cases}):
        shown = [c for c in s.cases if c.case == case and partition.is_case_outcome(c)]
        header = f"{case}: {len(shown)} matched"
        for outcome in ("would-file", "would-update"):
            pending = Counter(c.pending for c in shown if c.pending and c.outcome == outcome)
            if pending:
                header += (
                    f"; {outcome} {pending['new']} new, {pending['still pending']} still pending"
                )
        capped = sum(1 for c in shown if c.reason == "cap-exceeded")
        if capped:
            header += f"; CAP EXCEEDED for {capped}"
        out += ["", header]
        for c in shown:
            out.append(f"  {_label(c)}: {c.source} {c.new_version}")
            if c.detail:
                out.append(f"    {c.detail}")
            if c.outcome in ("filed", "updated") and c.bug is not None:
                out.append(f"    {BUG_URL.format(c.bug)}")
            if c.outcome == "report-only" and c.reason == "unsure-coverage" and c.bug is not None:
                out.append(f"    unsure about {BUG_URL.format(c.bug)}")
            out += _coverage_lines(c)
            out += _failed_lines(c)
            if c.proposal is not None and c.outcome == "would-file":
                out += _proposal_lines(c.proposal)
            if c.update is not None and c.outcome == "would-update":
                out += _update_lines(c.update)
    out += _place_lines(s)
    return "\n".join(out) + "\n"
