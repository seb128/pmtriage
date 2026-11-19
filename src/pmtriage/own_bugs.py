"""pmtriage's own bugs read back each run (tickets 03, 04).

Launchpad's current state is a fact, recorded per run; human actions are
derived by comparing it with the record, never from the activity log:
a closed status pmtriage did not set is a human close, a removed case
tag ends pmtriage's management of the bug.
"""

from __future__ import annotations

from . import tags
from .lp_read import LookupFailedError, Reader
from .store import Store

#: The name a failed read of an own bug is counted under.
OWN_BUG_LOOKUP = "own-bug"


def observe(store: Store, reader: Reader, run_id: int) -> list[str]:
    """Read every own bug pmtriage has not closed and record what Launchpad
    says; return the failed reads, one name per failure."""
    failed = []
    for own in store.own_bugs_not_closed():
        try:
            bug = reader.bug(own.bug)
        except LookupFailedError:
            store.add_observation(run_id, own.id, read_failed=True, task_status=None, tags=None)
            failed.append(OWN_BUG_LOOKUP)
            continue
        # The task pmtriage filed on: the source's Ubuntu task, not a
        # series task.
        task = next(
            (t for t in bug.tasks if t.package == own.key.source and t.series is None), None
        )
        store.add_observation(
            run_id,
            own.id,
            read_failed=False,
            task_status=None if task is None else task.status,
            tags=bug.tags,
        )
        if tags.CASE_TAG[own.key.case] not in bug.tags and not own.management_ended:
            store.end_management(own.id)
    return failed
