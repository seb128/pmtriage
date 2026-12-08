"""Closing pmtriage's own bugs (ticket 04; slice 17).

Each run, after the packages, every open task of every own bug is checked
for fix evidence, read from publication records and never from the
package leaving the excuses:

- for every case, the package's version (the one the task was filed or
  added for, or a later one) migrated: Fix Released; the filed version
  deleted from -proposed with nothing as new there: Invalid, citing the
  deletion record;
- then each case's own fact: ``fix_evidence`` in its module of
  ``cases/``, for the task of the package it is about; allowlist needed's
  dependency task by ``dependency_fix_evidence`` (ticket 13).

Closing has no wait. A task pmtriage closed and a person reopened is never
closed again (the summary shows the evidence); a task a person closed, a
bug whose case tag was removed, and a MIR's own task are left alone; so is
a task whose reopen by pmtriage is still pending, in any run. With
no evidence, the task stays open: ``still-holds`` while the case matches,
``condition-gone`` once it does not.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Set
from dataclasses import dataclass
from types import ModuleType

from pydantic import BaseModel

from .archive import ArchiveLookupFailedError
from .cases import (
    allowlist_needed,
    dropped_architecture,
    ftbfs,
    leftover_binary,
    mir_requirement,
    missing_from_ubuntu,
)
from .fix_evidence import (
    Evidence,
    FixContext,
    LatestCondition,
    Result,
    RunView,
    closed,
    deleted,
    migrated,
    no_latest,
)
from .lp_read import LookupFailedError, Reader
from .model import Answer
from .own_bugs import reopen_pending
from .proposals import CloseBugProposal
from .store import CloseOutcome, OwnBugRow, OwnTaskRow, Store
from .writer import NEW_TASK_STATUS, Writer

__all__ = ["Checked", "Evidence", "Result", "RunView", "check", "evidence", "policy_row"]

#: The case modules whose bugs closing checks; each has ``fix_evidence``.
CASE_MODULES: list[ModuleType] = [
    leftover_binary,
    dropped_architecture,
    ftbfs,
    missing_from_ubuntu,
    mir_requirement,
    allowlist_needed,
]

#: Each case's own fix evidence, for the task of the package it is about.
CASE_EVIDENCE: dict[str, Callable[[FixContext], Evidence | None]] = {
    m.CASE: m.fix_evidence for m in CASE_MODULES
}

#: Cases whose own evidence holds for a joined package's task too (each
#: package's own records are read); the others' is about the filing package.
_PER_PACKAGE = {mir_requirement.CASE, allowlist_needed.CASE}

#: The name a failed read for fix evidence is counted under.
CLOSE_EVIDENCE_LOOKUP = "close-evidence"

#: The name an own bug whose read-back failed this run is counted under:
#: ``own_bugs.OWN_BUG_LOOKUP`` counts it already, so a close check records
#: it but the run does not count it twice.
OWN_BUG_UNREAD = "own-bug"


@dataclass(frozen=True)
class Checked:
    """What a run's close check did: the closes written, and the failed
    reads to count on the run (``OWN_BUG_UNREAD`` is counted by the read-back)."""

    written: int
    failed_lookups: list[str]
    #: The tasks closed, or a dry run would close: no update comment on them.
    closing: frozenset[int] = frozenset()


def evidence(
    own: OwnBugRow,
    task: OwnTaskRow,
    *,
    reader: Reader,
    series: str,
    view: RunView,
    statuses: dict[str, str | None],
    closing: Set[str] = frozenset(),
    latest: LatestCondition = no_latest,
) -> Evidence | None:
    """The fix evidence for one open task, or None. ``statuses``: the bug's
    tasks as read this run; ``closing``: the packages whose task this run
    closes (or would). Raises ``LookupFailedError``."""
    c = FixContext(reader, series, view, own, task, latest)
    if task.blockage_start is None:
        if own.key.case == "allowlist-needed":
            return allowlist_needed.dependency_fix_evidence(c, statuses, closing)
        return None  # a MIR's own task: the MIR team's to close
    if task.version is None:
        return None
    found = migrated(reader, series, task.package, task.version) or deleted(
        reader, series, task.package, task.version
    )
    if found is not None:
        return found
    if task.package != own.key.source and own.key.case not in _PER_PACKAGE:
        return None
    check = CASE_EVIDENCE.get(own.key.case)
    return None if check is None else check(c)


def _holds(own: OwnBugRow, task: OwnTaskRow, view: RunView, open_blocked: bool) -> bool:
    """Whether the case still matches what the task is for, this run."""
    if task.blockage_start is None:
        return open_blocked
    subject = own.key.stored_subject
    for r in view.results.get((task.package, own.key.case), []):
        if r.outcome == "not-matched":
            continue
        if subject is None or r.subject is None or r.subject == subject:
            return True
    return False


def policy_row(own: OwnBugRow, condition: BaseModel | None = None) -> str:
    """The policy row a write on ``own`` is decided by: the case's, or for
    dropped architecture its variant's (build plan, decision 1), in
    ``condition`` if given (an update comment's, this run's), else the
    filed one."""
    condition = condition if condition is not None else own.condition
    if isinstance(condition, dropped_architecture.DroppedArchitectureCondition):
        if condition.dropped:
            return dropped_architecture.ROWS[condition.variant()]
    return own.key.case


def check(
    *,
    store: Store,
    reader: Reader,
    writer: Writer,
    run_id: int,
    series: str,
    view: RunView,
    packages: list[str] | None,
    now: Callable[[], datetime.datetime],
    latest: LatestCondition = no_latest,
) -> Checked:
    """Check every open task of every own bug, close what has evidence as
    the policy allows, record each check; return the closes written and
    the failed reads to count on the run. ``packages``: a partial run (even one that
    selected nothing) checks only the bugs with a task on them."""
    written = 0
    failed: list[str] = []
    found_closing: set[int] = set()
    reopened_now = store.reopened_in_run(run_id)
    for own in store.own_bugs():
        if own.management_ended:
            continue  # listed with the read-back; pmtriage writes nothing more
        if own.filed_in_run == run_id:
            continue  # filed by this run: nothing to close yet
        if packages is not None and not any(t.package in packages for t in own.tasks):
            continue
        seen = store.last_read(own.id)
        if seen is None or seen.run_id != run_id:
            # The read-back failed this run: nothing is known of the bug.
            for task in own.tasks:
                if task.closed_at is None:
                    _record(
                        store, run_id, task, "lookup-failed", None, None, [OWN_BUG_UNREAD], now
                    )
            continue
        # A task this run reopened is open, whatever the read-back found
        # before the reopen; so is one whose reopen is pending, from this
        # run or an earlier one, its status step recorded or not: Launchpad
        # may have taken it (slice 18a review).
        pending = {t.package for t in own.tasks if reopen_pending(store, own.bug, t.package)}
        reopened = pending | {t.package for t in own.tasks if t.id in reopened_now}
        statuses = {p: NEW_TASK_STATUS if p in reopened else s for p, s in seen.tasks.items()}
        closing: set[str] = set()
        # Blocked tasks first: the dependency's task depends on them.
        for task in sorted(own.tasks, key=lambda t: t.blockage_start is None):
            status = statuses.get(task.package)
            if status is None or closed(status):
                continue  # gone, or closed (by a person, or by pmtriage)
            if task.closed_at is not None and not task.human_reopened:
                continue  # read back before observe set the flag: not expected
            if task.package in pending:
                # Its record still the earlier blockage's: no evidence for
                # this one until the reopen is finished (slice 18a review).
                continue
            try:
                found = evidence(
                    own,
                    task,
                    reader=reader,
                    series=series,
                    view=view,
                    statuses=statuses,
                    closing=closing,
                    latest=latest,
                )
            except LookupFailedError as exc:
                if not isinstance(exc, ArchiveLookupFailedError):
                    # An archive index is counted once per run, by the run.
                    failed.append(CLOSE_EVIDENCE_LOOKUP)
                _record(
                    store, run_id, task, "lookup-failed", None, None, [CLOSE_EVIDENCE_LOOKUP], now
                )
                continue
            if found is None:
                if task.blockage_start is None and own.key.case != "allowlist-needed":
                    continue  # a MIR's own task: never pmtriage's to close
                open_blocked = any(
                    t.blockage_start is not None
                    and t.package not in closing
                    and not closed(statuses.get(t.package))
                    for t in own.tasks
                )
                holds = _holds(own, task, view, open_blocked)
                _record(
                    store,
                    run_id,
                    task,
                    "still-holds" if holds else "condition-gone",
                    None,
                    None,
                    [],
                    now,
                )
                continue
            if task.human_reopened:
                # Never closed again; the evidence is listed (ticket 04).
                _record(store, run_id, task, "report-only", "human-reopened", found, [], now)
                continue
            proposal = CloseBugProposal(
                bug=own.bug,
                target=f"ubuntu/+source/{task.package}",
                status=found.status,
                comment=found.comment,
            )
            decision = writer.close_bug(policy_row(own), proposal, run_id=run_id)
            outcome: CloseOutcome = "report-only"
            if decision.outcome == "closed" or decision.outcome == "would-close":
                outcome = decision.outcome
            elif decision.outcome == "lookup-failed":
                outcome = "lookup-failed"
            if decision.outcome == "closed" or decision.reason == "dry-run":
                # A close held back (stopped, capped, declined) leaves the
                # task open: its update comment is still due (slice 18 review).
                found_closing.add(task.id)
            if decision.outcome == "closed":
                # Only a status Launchpad took counts as closed: a
                # would-close, declined or held back, leaves the task open.
                closing.add(task.package)
                written += 1
            if decision.failed_lookup:
                failed.append(decision.failed_lookup)
            answered: Answer | None = None
            note = None
            if decision.response is not None:
                answered = "yes" if decision.response.assessment == "right" else "no"
                note = decision.response.note
            _record(
                store,
                run_id,
                task,
                outcome,
                decision.reason,
                found,
                [decision.failed_lookup] if decision.failed_lookup else [],
                now,
                answered=answered,
                note=note,
            )
    return Checked(written, failed, frozenset(found_closing))


def _record(
    store: Store,
    run_id: int,
    task: OwnTaskRow,
    outcome: CloseOutcome,
    reason: str | None,
    found: Evidence | None,
    failed: list[str],
    now: Callable[[], datetime.datetime],
    *,
    answered: Answer | None = None,
    note: str | None = None,
) -> None:
    store.add_close_evaluation(
        run_id,
        task.id,
        outcome=outcome,
        reason=reason,
        status=found.status if found else None,
        comment=found.comment if found else None,
        failed_lookups=failed,
        created_at=now(),
        answered=answered,
        note=note,
    )
