"""``update-own``: a later blocked package joins a bug pmtriage filed for
the same shared key, with its own task and a one-line comment (tickets
04, 05; slice 13a)."""

import datetime

import pytest

from pmtriage.proposals import TaskProposal, UpdateOwnProposal
from pmtriage.writer import Update

from .fakes import Crash, FakeWriteLaunchpad, LaunchpadWriteError, close_on_record, task_link
from .test_recovery import _next_writer
from .test_writer_filing import START
from .test_writer_mir import CONDITION, _file

POLICY = """
schema-version = 1

[cases.mir-requirement]
scope = "all"
wait  = "0h"
file         = { mode = "{file}", cap = 10 }
update-own   = { mode = "{own}", cap = 10 }
"""

LATER = START + datetime.timedelta(days=3)
FABRIC = CONDITION.model_copy(update={"new_version": "3.2-1"})


def _policy(file="automatic", own="automatic"):
    return POLICY.replace("{file}", file).replace("{own}", own)


def _join(bug):
    return UpdateOwnProposal(
        bug=bug,
        shared_key="python-invoke",
        add_task=TaskProposal(target="ubuntu/+source/python-fabric", assignee="debcrafters"),
        comment="python-fabric 3.2-1 in tenacious-proposed needs python-invoke in main too.",
        open_task="ubuntu/+source/python-invoke",
    )


def _update(run_id):
    return Update(
        run_id=run_id,
        source="python-fabric",
        version="3.2-1",
        condition=FABRIC,
        blockage_start=LATER,
    )


def test_a_second_blocked_package_joins_the_own_bug_with_its_task_and_a_comment(tmp_path):
    lp = FakeWriteLaunchpad()
    filed, writer, store = _file(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created

    decision = writer.update_own(
        "mir-requirement", _join(filed.bug), _update(store.latest_run_id()), current_age=5.0
    )

    assert (decision.outcome, decision.reason, decision.bug) == ("updated", None, filed.bug)
    assert bug.added == ["ubuntu/+source/python-invoke", "ubuntu/+source/python-fabric"]
    assert bug.task("ubuntu/+source/python-fabric").assignee == "~debcrafters"
    assert bug.comments == [_join(filed.bug).comment]
    tasks = [(t.package, t.task_link, t.blockage_start) for t in store.own_bug(filed.bug).tasks]
    assert tasks[-1] == (
        "python-fabric",
        task_link(filed.bug, "ubuntu/+source/python-fabric"),
        LATER,
    )
    joined = store.intents()[-1]
    assert (joined.kind, joined.state, joined.bug, joined.source, joined.steps) == (
        "update-own",
        "done",
        filed.bug,
        "python-fabric",
        ["add-task:python-fabric", "assign:python-fabric:debcrafters", "comment"],
    )


def _filed(tmp_path, lp, **kwargs):
    filed, writer, store = _file(tmp_path, lp, **kwargs)
    return filed.bug, writer, store


def test_update_own_in_dry_run_while_file_is_automatic_writes_nothing(tmp_path):
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy(own="dry-run"))
    [bug] = lp.bugs_created
    decision = writer.update_own(
        "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
    )
    assert (decision.outcome, decision.reason, decision.bug) == ("would-update", "dry-run", bug_id)
    assert (bug.added, bug.comments) == (["ubuntu/+source/python-invoke"], [])
    assert [i.kind for i in store.intents()] == ["file"]


def test_joining_a_would_file_is_never_written_even_when_update_own_is_automatic(tmp_path):
    """The would-file has no bug number: there is nothing to edit."""
    lp = FakeWriteLaunchpad()
    _, writer, store = _filed(tmp_path, lp, text=_policy(file="dry-run"))
    decision = writer.update_own(
        "mir-requirement", _join(None), _update(store.latest_run_id()), current_age=5.0
    )
    assert (decision.outcome, decision.reason, decision.bug) == (
        "would-update",
        "joins-would-file",
        None,
    )
    assert lp.calls == []


@pytest.mark.parametrize(
    "closed, reason",
    [
        ("ubuntu/+source/python-fabric", "task-closed"),
        ("ubuntu/+source/python-invoke", "bug-closed"),
    ],
)
def test_a_task_closed_since_the_evaluation_stops_the_join(tmp_path, closed, reason):
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created
    if closed.endswith("python-fabric"):
        bug.addTask(target=lp.distributions["ubuntu"].getSourcePackage(name="python-fabric"))
    bug.task(closed).hold("Won't Fix")
    decision = writer.update_own(
        "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
    )
    assert (decision.outcome, decision.reason, decision.bug) == ("report-only", reason, bug_id)
    assert bug.comments == []


def test_a_bug_that_gained_the_packages_task_since_is_covered(tmp_path):
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created
    bug.addTask(target=lp.distributions["ubuntu"].getSourcePackage(name="python-fabric"))
    decision = writer.update_own(
        "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
    )
    assert (decision.outcome, decision.reason, decision.bug) == ("covered", "own-bug", bug_id)
    assert bug.comments == []


def test_a_pending_join_of_the_bug_for_the_package_holds_a_second_one(tmp_path):
    lp = FakeWriteLaunchpad(fail_after={"comment": LaunchpadWriteError()})
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    first = writer.update_own(
        "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
    )
    assert (first.outcome, first.reason) == ("updated", "follow-up-failed")
    second = writer.update_own(
        "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
    )
    assert (second.outcome, second.reason, second.bug) == ("report-only", "intent-pending", bug_id)


@pytest.mark.parametrize("step", ["addTask", "assign", "comment"])
def test_a_crash_once_a_join_step_took_effect_is_never_repeated_by_recovery(tmp_path, step):
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created
    lp._fail_after[step] = Crash()
    with pytest.raises(Crash):
        writer.update_own(
            "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
        )
    lp._fail_after.clear()
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.bug) == ("finished", bug_id)
    assert bug.added == ["ubuntu/+source/python-invoke", "ubuntu/+source/python-fabric"]
    assert bug.comments == [_join(bug_id).comment]  # once
    assert step not in [name for name, _ in lp.calls[calls_before:]]
    assert [t.package for t in store.own_bug(bug_id).tasks][-1] == "python-fabric"
    joined = store.intents()[-1]
    assert (joined.kind, joined.state) == ("update-own", "done")


def test_a_pending_filing_for_a_dependency_holds_only_packages_needing_it(tmp_path):
    """A filing whose create may or may not have reached Launchpad has no
    bug to join: another package needing the same dependency is held; one
    needing another dependency is not (slice 13a)."""
    from pmtriage.store import OwnBugKey
    from pmtriage.writer import Filing

    lp = FakeWriteLaunchpad(fail={"createBug": LaunchpadWriteError()})
    filed, writer, store = _file(tmp_path, lp, text=_policy())
    assert (filed.outcome, filed.reason) == ("report-only", "write-failed")
    run_id = store.latest_run_id()

    def filing(source, dependency):
        condition = CONDITION.model_copy(update={"dependency_source": dependency})
        key = OwnBugKey(source, "mir-requirement", LATER)
        return Filing(run_id=run_id, key=key, version="1", condition=condition)

    same = writer.own_record_hold(filing("python-fabric", "python-invoke").key, FABRIC)
    assert (same.outcome, same.reason, same.bug) == ("report-only", "intent-pending", None)
    other = filing("python-fabric", "python-decorator")
    assert writer.own_record_hold(other.key, other.condition) is None


def _end_management(store, bug_id):
    store.end_management(store.own_bug(bug_id).id)


def test_a_bug_whose_management_ended_holds_the_key_but_takes_no_join(tmp_path):
    """A removed case tag ends pmtriage's management (ticket 04): the bug
    still holds its key against a refiling, but takes no more writes."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created
    _end_management(store, bug_id)
    calls_before = len(lp.calls)

    held = writer.own_record_hold(_key(), FABRIC)
    decision = writer.update_own(
        "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
    )

    assert (held.outcome, held.reason, held.bug) == ("report-only", "management-ended", bug_id)
    assert (decision.outcome, decision.reason, decision.bug) == (
        "report-only",
        "management-ended",
        bug_id,
    )
    assert (bug.added, bug.comments) == (["ubuntu/+source/python-invoke"], [])
    assert lp.calls[calls_before:] == []


def _key():
    from pmtriage.store import OwnBugKey

    return OwnBugKey("python-fabric", "mir-requirement", LATER)


def test_a_case_tag_removed_since_the_read_back_stops_the_join(tmp_path):
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created
    bug.tags = [t for t in bug.tags if t != "mir-requirement"]
    decision = writer.update_own(
        "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
    )
    assert (decision.outcome, decision.reason, decision.bug) == (
        "report-only",
        "management-ended",
        bug_id,
    )
    assert (bug.added, bug.comments) == (["ubuntu/+source/python-invoke"], [])


def test_recovery_of_a_join_makes_no_step_once_the_case_tag_is_removed(tmp_path):
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created
    lp._fail_after["addTask"] = Crash()
    with pytest.raises(Crash):
        writer.update_own(
            "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
        )
    lp._fail_after.clear()
    bug.tags = [t for t in bug.tags if t != "mir-requirement"]

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason, recovery.bug) == (
        "finished",
        "management-ended",
        bug_id,
    )
    assert bug.comments == []
    assert bug.task("ubuntu/+source/python-fabric").assignee is None
    # The task the crash left is on record.
    assert [t.package for t in store.own_bug(bug_id).tasks][-1] == "python-fabric"


def test_recovery_of_a_join_with_every_step_recorded_still_records_its_task(tmp_path, monkeypatch):
    """A crash after the last step's record, before the intent is done: no
    step is left to make, but the task the join added goes on record."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created

    def crash(*args, **kwargs):
        raise Crash()

    with monkeypatch.context() as m:
        m.setattr(store, "finish_update", crash)
        with pytest.raises(Crash):
            writer.update_own(
                "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
            )
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", None)
    # Every step Launchpad needed was already recorded: this recovery made
    # no new Launchpad write of its own, only the store's own record.
    assert recovery.wrote is False
    assert bug.comments == [_join(bug_id).comment]
    assert bug.added == ["ubuntu/+source/python-invoke", "ubuntu/+source/python-fabric"]
    writes = {"addTask", "assign", "status", "subscribe", "tags", "comment"}
    assert [c for c in lp.calls[calls_before:] if c[0] in writes] == []
    tasks = [(t.package, t.task_link) for t in store.own_bug(bug_id).tasks]
    assert tasks[-1] == ("python-fabric", task_link(bug_id, "ubuntu/+source/python-fabric"))
    assert store.intents()[-1].state == "done"


# Slice 18a: a later blockage on an open shared bug reopens its task.

REBLOCKED = LATER + datetime.timedelta(days=20)


def _joined_then_closed(tmp_path, lp):
    """python-fabric joined the MIR bug, then pmtriage closed its task;
    the bug stays open for paramiko."""
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    writer.update_own(
        "mir-requirement", _join(bug_id), _update(store.latest_run_id()), current_age=5.0
    )
    lp.all_bugs[0].task("ubuntu/+source/python-fabric").hold("Fix Released")
    close_on_record(store, bug_id, "python-fabric")
    return bug_id, writer, store


def _reopen(bug):
    return UpdateOwnProposal(
        bug=bug,
        shared_key="python-invoke",
        reopen_task="ubuntu/+source/python-fabric",
        comment="python-fabric 3.3-1 in tenacious-proposed needs python-invoke in main too.",
        open_task="ubuntu/+source/python-invoke",
    )


def _reblocked(run_id):
    return Update(
        run_id=run_id,
        source="python-fabric",
        version="3.3-1",
        condition=FABRIC.model_copy(update={"new_version": "3.3-1"}),
        blockage_start=REBLOCKED,
    )


def test_a_later_blockage_reopens_the_package_task_with_a_comment(tmp_path):
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _joined_then_closed(tmp_path, lp)
    [bug] = lp.bugs_created

    decision = writer.update_own(
        "mir-requirement", _reopen(bug_id), _reblocked(store.latest_run_id()), current_age=5.0
    )

    assert (decision.outcome, decision.reason, decision.bug) == ("updated", None, bug_id)
    assert bug.task("ubuntu/+source/python-fabric").status == "New"
    assert bug.comments[-1] == _reopen(bug_id).comment
    [task] = [t for t in store.own_bug(bug_id).tasks if t.package == "python-fabric"]
    assert (task.blockage_start, task.version, task.closed_at, task.closed_status) == (
        REBLOCKED,
        "3.3-1",
        None,
        None,
    )
    assert store.intents()[-1].steps == ["reopen:python-fabric", "comment"]


def test_a_reopen_keeps_a_persons_sticky_reopen(tmp_path):
    """Review (Kimi): a task a person once reopened is never closed by
    pmtriage again, whichever blockage it is for (ticket 04)."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _joined_then_closed(tmp_path, lp)
    [fabric] = [t for t in store.own_bug(bug_id).tasks if t.package == "python-fabric"]
    store.reopen_task(fabric.id)

    writer.update_own(
        "mir-requirement", _reopen(bug_id), _reblocked(store.latest_run_id()), current_age=5.0
    )

    [task] = [t for t in store.own_bug(bug_id).tasks if t.package == "python-fabric"]
    assert (task.closed_at, task.human_reopened) == (None, True)


def _crash_before_the_record(store):
    """The process dies once every step is committed, before the intent
    is finished: the store's ``finish_update`` never runs."""

    def crash(*args, **kwargs):
        raise Crash()

    store.finish_update = crash


def test_a_reopen_whose_steps_were_all_made_is_finished_on_record_by_recovery(tmp_path):
    """Review (Gemini, Kimi)."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _joined_then_closed(tmp_path, lp)
    finish = store.finish_update
    _crash_before_the_record(store)
    with pytest.raises(Crash):
        writer.update_own(
            "mir-requirement", _reopen(bug_id), _reblocked(store.latest_run_id()), current_age=5.0
        )
    store.finish_update = finish
    assert store.intents()[-1].steps == ["reopen:python-fabric", "comment"]

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", None)
    [task] = [t for t in store.own_bug(bug_id).tasks if t.package == "python-fabric"]
    assert (task.blockage_start, task.closed_at) == (REBLOCKED, None)


def test_recovery_of_a_reopen_stops_when_a_person_closed_the_task_again(tmp_path):
    """Review (Gemini, Kimi): reopened, the comment failed, then a person
    closed the task: their close stands, nothing more is written."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _joined_then_closed(tmp_path, lp)
    [bug] = lp.bugs_created
    lp._fail["comment"] = LaunchpadWriteError("timeout")
    writer.update_own(
        "mir-requirement", _reopen(bug_id), _reblocked(store.latest_run_id()), current_age=5.0
    )
    lp._fail.clear()
    bug.task("ubuntu/+source/python-fabric").hold("Invalid")
    comments = list(bug.comments)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", "task-closed")
    assert bug.comments == comments
    assert bug.task("ubuntu/+source/python-fabric").status == "Invalid"


def test_a_reopen_whose_comment_was_never_posted_describes_nothing(tmp_path):
    """Review (Kimi): the filing package's task reopened, its comment
    failed, then recovery stopped (the MIR closed): the bug's last
    commented condition is not the reopen's."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created
    bug.task("ubuntu/+source/paramiko").hold("Fix Released")
    close_on_record(store, bug_id, "paramiko")
    reopen = _reopen(bug_id).model_copy(update={"reopen_task": "ubuntu/+source/paramiko"})
    update = _reblocked(store.latest_run_id())
    update = Update(
        run_id=update.run_id,
        source="paramiko",
        version="5.1-1",
        condition=CONDITION.model_copy(update={"new_version": "5.1-1"}),
        blockage_start=REBLOCKED,
    )
    lp._fail["comment"] = LaunchpadWriteError("timeout")
    writer.update_own("mir-requirement", reopen, update, current_age=5.0)
    lp._fail.clear()
    bug.task("ubuntu/+source/python-invoke").hold("Won't Fix")

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", "bug-closed")
    assert store.own_bug(bug_id).last_commented is None


def test_a_reopen_launchpad_took_before_a_crash_is_on_record_when_recovery_stops(tmp_path):
    """Review (Kimi): the task set New, the process died before the step
    was recorded; a person then closed the MIR. The task is open on
    Launchpad by pmtriage's doing: on record as reopened, not left for a
    read-back to take for a person's reopen."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _joined_then_closed(tmp_path, lp)
    [bug] = lp.bugs_created
    lp._fail_after["status"] = Crash()
    with pytest.raises(Crash):
        writer.update_own(
            "mir-requirement", _reopen(bug_id), _reblocked(store.latest_run_id()), current_age=5.0
        )
    lp._fail_after.clear()
    assert bug.task("ubuntu/+source/python-fabric").status == "New"
    assert store.pending_updates()[-1].steps == []
    bug.task("ubuntu/+source/python-invoke").hold("Won't Fix")

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", "bug-closed")
    [task] = [t for t in store.own_bug(bug_id).tasks if t.package == "python-fabric"]
    assert (task.blockage_start, task.closed_at) == (REBLOCKED, None)


def test_a_reopen_comment_launchpad_took_before_a_crash_describes_the_condition(tmp_path):
    """Review (Kimi): the filing package's task reopened, its comment
    posted, the process died before the step was recorded; a person then
    closed the MIR. The comment is on the bug: its condition is the bug's
    last commented, so no condition comment repeats it."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _filed(tmp_path, lp, text=_policy())
    [bug] = lp.bugs_created
    bug.task("ubuntu/+source/paramiko").hold("Fix Released")
    close_on_record(store, bug_id, "paramiko")
    reopen = _reopen(bug_id).model_copy(update={"reopen_task": "ubuntu/+source/paramiko"})
    newer = CONDITION.model_copy(update={"new_version": "5.1-1"})
    update = Update(
        run_id=store.latest_run_id(),
        source="paramiko",
        version="5.1-1",
        condition=newer,
        blockage_start=REBLOCKED,
    )
    lp._fail_after["comment"] = Crash()
    with pytest.raises(Crash):
        writer.update_own("mir-requirement", reopen, update, current_age=5.0)
    lp._fail_after.clear()
    assert store.pending_updates()[-1].steps == ["reopen:paramiko"]
    bug.task("ubuntu/+source/python-invoke").hold("Won't Fix")

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", "bug-closed")
    assert store.own_bug(bug_id).last_commented == newer


def test_a_person_closing_an_unrecorded_reopen_is_not_reopened_by_recovery(tmp_path):
    """Review (Kimi): the task set New, the process died before the step
    was recorded, then a person closed the task again: Launchpad dates
    that close after the intent, so it is the person's. Nothing more is
    written; pmtriage's reopen is on record, so the read-back sees the
    person's close."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _joined_then_closed(tmp_path, lp)
    [bug] = lp.bugs_created
    lp._fail_after["status"] = Crash()
    with pytest.raises(Crash):
        writer.update_own(
            "mir-requirement", _reopen(bug_id), _reblocked(store.latest_run_id()), current_age=5.0
        )
    lp._fail_after.clear()
    task = bug.task("ubuntu/+source/python-fabric")
    task.hold("Invalid", closed_at=lp.now)
    calls = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", "task-closed")
    assert task.status == "Invalid"
    assert [c for c in lp.calls[calls:] if c[0] in ("status", "comment")] == []
    [row] = [t for t in store.own_bug(bug_id).tasks if t.package == "python-fabric"]
    assert (row.blockage_start, row.closed_at) == (REBLOCKED, None)


class _Unreadable(list):
    """A collection whose read fails, as a dropped connection."""

    def __len__(self):
        raise ConnectionResetError("reset")


def test_recovery_stays_blocked_when_it_cannot_read_what_launchpad_took(tmp_path):
    """Review (Kimi): the reopen taken before a crash, a person closed the
    MIR, and the bug's comments cannot be read: the reopen found goes on
    record, the intent stays pending for the next run."""
    lp = FakeWriteLaunchpad()
    bug_id, writer, store = _joined_then_closed(tmp_path, lp)
    [bug] = lp.bugs_created
    lp._fail_after["status"] = Crash()
    with pytest.raises(Crash):
        writer.update_own(
            "mir-requirement", _reopen(bug_id), _reblocked(store.latest_run_id()), current_age=5.0
        )
    lp._fail_after.clear()
    bug.task("ubuntu/+source/python-invoke").hold("Won't Fix")
    messages, bug.messages = bug.messages, _Unreadable()
    nxt = _next_writer(writer, lp)
    nxt._sleep = lambda s: None

    [recovery] = nxt.recover()

    assert (recovery.outcome, recovery.reason) == ("blocked", "bug-read-failed")
    [pending] = store.pending_updates()
    assert pending.steps == ["reopen:python-fabric"]
    bug.messages = messages
    [again] = _next_writer(writer, lp).recover()
    assert (again.outcome, again.reason) == ("finished", "bug-closed")
    [row] = [t for t in store.own_bug(bug_id).tasks if t.package == "python-fabric"]
    assert (row.blockage_start, row.closed_at) == (REBLOCKED, None)
