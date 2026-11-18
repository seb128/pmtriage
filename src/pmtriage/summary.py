"""The run summary, read from the store and printed as plain text."""

from __future__ import annotations

import datetime
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from .model import Outcome, RunMode
from .proposals import FileBugProposal
from .store import Store, StoreError

Pending = Literal["new", "still pending"]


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
        )
        for c in store.case_evaluations(run_id)
    ]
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
    )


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


def render(s: RunSummary) -> str:
    finished = s.finished_at.isoformat(" ", "seconds") if s.finished_at else "did not finish"
    out = [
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
    for case in sorted({c.case for c in s.cases}):
        shown = [c for c in s.cases if c.case == case and c.outcome != "not-matched"]
        header = f"{case}: {len(shown)} matched"
        pending = Counter(c.pending for c in shown if c.pending)
        if pending:
            header += (
                f"; would-file {pending['new']} new, {pending['still pending']} still pending"
            )
        out += ["", header]
        for c in shown:
            notes = [n for n in (c.reason, c.pending) if n]
            label = f"{c.outcome} ({', '.join(notes)})" if notes else c.outcome
            out.append(f"  {label}: {c.source} {c.new_version}")
            if c.detail:
                out.append(f"    {c.detail}")
            if c.proposal is not None and c.outcome == "would-file":
                out += _proposal_lines(c.proposal)
    return "\n".join(out) + "\n"
