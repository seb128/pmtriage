"""Update comments on pmtriage's own bugs (ticket 04, amended 2026-11-13;
slice 18).

Each run, after closing, the task pmtriage filed each own bug for is
compared with this run's condition of its package, when the record held
the package's case for that bug (so the same blockage): a new version, or
a changed architecture set, since the condition the bug last described
(its latest comment's, else the filed one) is a material change. It is
commented on the first run that sees it, with no wait, by ``update-own``,
and kept as the bug's ``last commented``, so it is said once. Only
finished builds count: while a build of the package is pending, queued or
retrying, nothing is said. A task a person closed gets the comment too,
its status left alone ("human said fixed, still failing"); a bug whose
case tag was removed, or a task pmtriage closed, gets nothing.

The result must be the task's blockage's: a shared or declined key
holds its bug across blockages, and a later one is no change in the one
the bug was filed for.

Only the filing package's task is compared, with the bug's condition: a
joined package's task (a shared key) has its own condition, never
described on the bug as the bug's.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Set
from dataclasses import dataclass

from . import builds, texts
from .cases import Condition
from .closing import policy_row
from .facts import PackageFacts
from .fix_evidence import RunView, closed
from .model import Answer
from .proposals import UpdateOwnProposal
from .store import CommentOutcome, OwnBugRow, OwnTaskRow, Store
from .writer import TEAM_MAPPING_LOOKUP, Update, Writer

#: The reason no comment is made while a build of the package is not finished.
BUILDS_PENDING = "builds-pending"


@dataclass(frozen=True)
class Checked:
    """What a run's update comments did: the comments written, and the
    failed reads to count on the run."""

    written: int
    failed_lookups: list[str]


def changes(described: Condition, current: Condition) -> list[str]:
    """What changed materially from the condition described to this run's:
    the version, the architecture set; one line each, empty if nothing."""
    lines = []
    if described.new_version != current.new_version:
        lines.append(f"- version: now {current.new_version} (was {described.new_version})")
    old_archs = sorted(described.architectures())
    new_archs = sorted(current.architectures())
    if old_archs != new_archs:
        lines.append(f"- architectures: now {_listed(new_archs)} (was {_listed(old_archs)})")
    return lines


def _listed(architectures: list[str]) -> str:
    return ", ".join(architectures) or "none"


def building(facts: PackageFacts | None) -> bool:
    """A build of the package's candidate not finished: pending, queued,
    or a retry in progress, in the record that counts on each architecture
    (the newest series'). Builds not read are no answer: see ``check``."""
    found = facts.builds if facts is not None else None
    if not isinstance(found, builds.BuildFacts):
        return False
    return any(
        r.state in builds.BUILDING_STATES for r in builds.selected(found.candidate).values()
    )


def comment(
    own: OwnBugRow,
    task: OwnTaskRow,
    condition: Condition,
    lines: list[str],
    series: str,
    *,
    human_closed: bool,
) -> str:
    closed_line = (
        "\nThis task was closed, but the problem is still there; "
        "pmtriage leaves its status as it is.\n"
        if human_closed
        else ""
    )
    return texts.render(
        "update_comment",
        source=task.package,
        version=condition.new_version,
        series=series,
        case=own.key.case,
        changes="\n".join(lines),
        closed=closed_line,
    )


def check(
    *,
    store: Store,
    writer: Writer,
    run_id: int,
    series: str,
    view: RunView,
    packages: list[str] | None,
    now: Callable[[], datetime.datetime],
    closing: Set[int] = frozenset(),
) -> Checked:
    """Comment on every own bug whose condition changed materially, as the
    policy allows; record each. ``closing``: the tasks this run closed or
    would close, which get no comment. ``packages``: a partial run (even one
    that selected nothing) looks
    only at the bugs filed for them."""
    written = 0
    failed: list[str] = []
    for own in store.own_bugs():
        if own.management_ended or own.filed_in_run == run_id:
            continue
        if packages is not None and own.key.source not in packages:
            continue
        task = next((t for t in own.tasks if t.package == own.key.source), None)
        if task is None or task.id in closing:
            continue
        if task.closed_at is not None and not task.human_reopened:
            continue  # pmtriage closed it: a later blockage is a new key
        seen = store.last_read(own.id)
        if seen is None or seen.run_id != run_id:
            continue  # the read-back failed: closing lists it
        status = seen.tasks.get(task.package)
        if status is None:
            continue  # the task is gone
        current = next(
            (
                r.condition
                for r in view.results.get((task.package, own.key.case), [])
                if r.bug == own.bug
                and r.blockage_start == task.blockage_start
                and r.condition is not None
            ),
            None,
        )
        described = own.last_commented or own.condition
        if not isinstance(current, Condition) or not isinstance(described, Condition):
            continue
        lines = changes(described, current)
        if not lines:
            continue
        human_closed = closed(status)
        text = comment(own, task, current, lines, series, human_closed=human_closed)

        def record(
            outcome: CommentOutcome,
            reason: str | None,
            lookups: list[str] | None = None,
            answered: Answer | None = None,
            note: str | None = None,
        ) -> None:
            store.add_comment_evaluation(
                run_id,
                task.id,
                outcome=outcome,
                reason=reason,
                comment=text,
                human_closed=human_closed,
                failed_lookups=lookups or [],
                created_at=now(),
                answered=answered,
                note=note,
            )

        facts = view.facts.get(task.package)
        if facts is not None and isinstance(facts.builds, builds.BuildsReadFailed):
            # Builds not read are not finished builds: nothing is said. The
            # package's facts count the failed read on the run already.
            record("lookup-failed", None, [facts.builds.failed_lookup])
            continue
        if building(facts):
            record("report-only", BUILDS_PENDING)
            continue
        assert task.blockage_start is not None  # the filing package's task
        proposal = UpdateOwnProposal(bug=own.bug, shared_key=own.key.shared, comment=text)
        update = Update(
            run_id=run_id,
            source=task.package,
            version=current.new_version,
            condition=current,
            blockage_start=task.blockage_start,
        )
        decision = writer.comment_own(policy_row(own, current), proposal, update)
        outcome: CommentOutcome = "report-only"
        if decision.outcome == "updated":
            outcome = "commented"
            written += 1
        elif decision.outcome == "would-update":
            outcome = "would-comment"
        elif decision.outcome == "lookup-failed":
            outcome = "lookup-failed"
        if decision.failed_lookup and decision.failed_lookup != TEAM_MAPPING_LOOKUP:
            # The team mapping is read once, counted on the run at its start.
            failed.append(decision.failed_lookup)
        answered: Answer | None = None
        note = None
        if decision.response is not None:
            answered = "yes" if decision.response.assessment == "right" else "no"
            note = decision.response.note
        record(
            outcome,
            decision.reason,
            [decision.failed_lookup] if decision.failed_lookup else [],
            answered,
            note,
        )
    return Checked(written, failed)
