"""pmtriage's own bugs read back each run (tickets 03, 04).

Launchpad's current state is a fact, recorded per run; human actions are
derived by comparing it with the record, never from the activity log:
a closed status pmtriage did not set is a human close, a removed case
tag ends pmtriage's management of the bug, and an open task pmtriage
closed was reopened by a person (sticky: never closed again).
"""

from __future__ import annotations

from . import tags
from .lp_read import OPEN_STATUSES, LookupFailedError, Reader
from .proposals import UpdateOwnProposal
from .store import Store

#: The name a failed read of an own bug is counted under.
OWN_BUG_LOOKUP = "own-bug"


def _reopen_pending(store: Store, bug: int, package: str) -> bool:
    """Whether pmtriage's own reopen of the task, for a later blockage, is
    still pending: an open task is then its doing, not a person's (slice
    18a review)."""
    intent = store.pending_update(bug, package)
    return (
        intent is not None
        and isinstance(intent.proposal, UpdateOwnProposal)
        and intent.proposal.reopen_task is not None
    )


def observe(store: Store, reader: Reader, run_id: int) -> list[str]:
    """Read every own bug, those pmtriage closed included, and record what
    Launchpad says; return the failed reads, one name per failure."""
    failed = []
    for own in store.own_bugs():
        try:
            bug = reader.bug(own.bug)
        except LookupFailedError:
            store.add_observation(
                run_id,
                own.id,
                read_failed=True,
                statuses=None,
                tags=None,
                management_ended=own.management_ended,
            )
            failed.append(OWN_BUG_LOOKUP)
            continue
        # Sticky: once a human removed the case tag, putting it back does
        # not hand the bug back to pmtriage.
        ended = own.management_ended or tags.CASE_TAG[own.key.case] not in bug.tags
        # Each task's Ubuntu task, not a series task: every task on record
        # is read on its own (ticket 04, amended 2026-11-23).
        statuses = {t.package: t.status for t in bug.tasks if t.series is None and t.package}
        store.add_observation(
            run_id,
            own.id,
            read_failed=False,
            statuses=statuses,
            tags=bug.tags,
            management_ended=ended,
        )
        if ended and not own.management_ended:
            store.end_management(own.id)
        for task in own.tasks:
            # Again on every read while the bug is closed on record: another
            # own bug may have held the key the first time (``reopen_task``).
            if (
                task.closed_at is not None
                and statuses.get(task.package) in OPEN_STATUSES
                and (not task.human_reopened or own.closed_at is not None)
                and not _reopen_pending(store, own.bug, task.package)
            ):
                store.reopen_task(task.id)
    return failed
