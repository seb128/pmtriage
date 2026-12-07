"""The writer's ``close`` write: one task of an own bug, its status then
the evidence comment, bracketed by an intent row (tickets 03, 04, 05;
slice 17)."""

import pytest

from pmtriage.proposals import CloseBugProposal
from pmtriage.writer import STOP_FILE, Writer

from .fakes import Crash, FakeWriteLaunchpad, LaunchpadWriteError, ScriptedPrompter
from .test_recovery import _next_writer
from .test_writer_filing import PROPOSAL, _setup

POLICY = """
schema-version = 1

[cases.leftover-binary]
scope = "all"
wait  = "3d"
file  = { mode = "automatic", cap = 10 }
close = { mode = "{close}", cap = 10 }
"""

OWN = 3000001
CLOSE = CloseBugProposal(
    bug=OWN,
    target="ubuntu/+source/hello",
    status="Fix Released",
    comment="hello 2.0-1 migrated to tenacious.",
)


def _filed(tmp_path, lp, close="automatic", mode="unattended", prompter=None):
    """An own bug filed by an automatic row, then the writer of the next
    run, in ``mode``, on the same store."""
    writer, store, filing, _ = _setup(tmp_path, lp, text=POLICY.replace("{close}", close))
    assert writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0).bug == OWN
    nxt = Writer(
        mode,
        writer.policy,
        state_dir=writer.stop_path.rsplit("/", 1)[0],
        team_mapping=None,
        store=store,
        connect=lambda: lp,
        now=writer._now,
        prompter=prompter,
    )
    return nxt, store, filing.run_id


def _bug(lp):
    return lp.all_bugs[0]


def test_a_close_sets_the_status_then_comments_and_records_it(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    before = len(lp.calls)

    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)

    assert (decision.outcome, decision.reason, decision.bug) == ("closed", None, OWN)
    writes = [c for c in lp.calls[before:] if c[0] in ("status", "comment")]
    assert writes == [
        ("status", ("ubuntu/+source/hello", "Fix Released")),
        ("comment", CLOSE.comment),
    ]
    own = store.own_bug(OWN)
    [task] = own.tasks
    assert (task.closed_status, task.closed_at is not None) == ("Fix Released", True)
    # its only task closed: the bug is closed too
    assert own.closed_status == "Fix Released"
    [intent] = [i for i in store.intents() if i.kind == "close"]
    assert (intent.state, intent.steps, intent.bug) == ("done", ["status", "comment"], OWN)


def test_a_close_has_no_wait(tmp_path):
    """Closing happens on the first run that sees the evidence (ticket 04):
    the row's 3-day wait is for filing only."""
    writer, _, run_id = _filed(tmp_path, FakeWriteLaunchpad())
    assert writer.close_bug("leftover-binary", CLOSE, run_id=run_id).outcome == "closed"


@pytest.mark.parametrize("close, mode", [("dry-run", "unattended"), ("automatic", "dry-run")])
def test_a_dry_run_records_would_close_and_writes_nothing(tmp_path, close, mode):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp, close=close, mode=mode)
    before = len(lp.calls)

    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)

    assert (decision.outcome, decision.reason, decision.bug) == ("would-close", "dry-run", OWN)
    assert lp.calls[before:] == []
    assert store.own_bug(OWN).tasks[0].closed_at is None


def test_a_row_with_no_close_is_report_only(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, _, run_id = _filed(tmp_path, lp)
    writer.policy = writer.policy.model_copy(
        update={
            "cases": {
                "leftover-binary": writer.policy.cases["leftover-binary"].model_copy(
                    update={"close": None}
                )
            }
        }
    )
    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    assert (decision.outcome, decision.reason) == ("report-only", "no-policy-row")


def test_the_stop_file_holds_a_close(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, _, run_id = _filed(tmp_path, lp)
    open(writer.stop_path, "w").close()
    before = len(lp.calls)
    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    assert (decision.outcome, decision.reason) == ("would-close", "stopped")
    assert lp.calls[before:] == []
    assert STOP_FILE in writer.stop_path


def test_a_task_a_person_closed_meanwhile_stands(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    _bug(lp).status = "Won't Fix"

    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)

    assert (decision.outcome, decision.reason) == ("report-only", "task-closed")
    assert _bug(lp).status == "Won't Fix" and _bug(lp).comments == []
    assert [i for i in store.intents() if i.kind == "close"] == []


def test_a_task_a_person_reopened_is_never_closed_again(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    store.reopen_task(store.own_bug(OWN).tasks[0].id)
    _bug(lp).status = "New"
    before = len(lp.calls)

    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)

    assert (decision.outcome, decision.reason) == ("report-only", "human-reopened")
    assert lp.calls[before:] == []


def test_a_failed_status_write_leaves_the_intent_pending(tmp_path):
    lp = FakeWriteLaunchpad(fail={"status": LaunchpadWriteError("timeout")})
    writer, store, run_id = _filed(tmp_path, lp)
    lp._fail.clear()
    lp._fail["status"] = LaunchpadWriteError("timeout")

    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)

    # the task is not closed: reported as a failed write, never as a close
    assert (decision.outcome, decision.reason) == ("report-only", "write-failed")
    assert store.own_bug(OWN).tasks[0].closed_at is None
    [intent] = store.pending_closes()
    assert intent.steps == []
    # a pending close holds the task
    lp._fail.clear()
    again = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    assert (again.outcome, again.reason) == ("report-only", "intent-pending")


def test_a_crash_between_the_status_and_the_comment_is_finished_once(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    lp._fail_after["status"] = Crash()
    with pytest.raises(Crash):
        writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    lp._fail_after.clear()
    # Launchpad took the status; the store does not know it
    assert _bug(lp).status == "Fix Released"
    [pending] = store.pending_closes()
    assert pending.steps == []
    before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason, recovery.bug) == ("finished", None, OWN)
    assert recovery.wrote is True
    writes = [c for c in lp.calls[before:] if c[0] in ("status", "comment")]
    assert writes == [("comment", CLOSE.comment)]
    assert _bug(lp).comments == [CLOSE.comment]
    assert store.pending_closes() == []
    assert store.own_bug(OWN).tasks[0].closed_status == "Fix Released"
    # nothing left: the next recovery does nothing
    assert list(_next_writer(writer, lp).recover()) == []


def test_a_comment_launchpad_took_before_a_crash_is_not_posted_twice(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    lp._fail_after["comment"] = Crash()
    with pytest.raises(Crash):
        writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    lp._fail_after.clear()

    [recovery] = _next_writer(writer, lp).recover()

    assert recovery.outcome == "finished"
    # Review (2026-12-06, Kimi): the status and the comment, close's only
    # two steps, both took effect before the crash; recovery recognises
    # each from the bug's own state and sends neither again.
    assert recovery.wrote is False
    assert _bug(lp).comments == [CLOSE.comment]


def test_recovery_leaves_a_task_a_person_closed_otherwise_since_the_crash(tmp_path):
    lp = FakeWriteLaunchpad(fail={"status": Crash()})
    writer, store, run_id = _filed(tmp_path, lp)
    with pytest.raises(Crash):
        writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    lp._fail.clear()
    _bug(lp).status = "Won't Fix"

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", "task-closed")
    # A person already closed the task: nothing left for pmtriage to write.
    assert recovery.wrote is False
    assert _bug(lp).comments == []
    task = store.own_bug(OWN).tasks[0]
    assert task.closed_at is None


def test_recovery_in_a_dry_run_leaves_the_close_pending(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    lp._fail_after["status"] = Crash()
    with pytest.raises(Crash):
        writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    lp._fail_after.clear()
    [recovery] = _next_writer(writer, lp, mode="dry-run").recover()
    assert (recovery.outcome, recovery.reason) == ("blocked", "dry-run")
    assert recovery.wrote is False
    assert len(store.pending_closes()) == 1


def test_an_interactive_yes_closes_and_a_no_does_not(tmp_path):
    lp = FakeWriteLaunchpad()
    prompter = ScriptedPrompter(["n", "already fixed by hand", "y"])
    writer, store, run_id = _filed(
        tmp_path, lp, close="dry-run", mode="interactive", prompter=prompter
    )

    no = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    assert (no.outcome, no.reason, no.response.assessment) == ("would-close", "declined", "wrong")
    assert no.response.note == "already fixed by hand"
    yes = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    assert (yes.outcome, yes.response.assessment) == ("closed", "right")
    shown = "\n".join(prompter.shown)
    assert "task:   ubuntu/+source/hello, set Fix Released" in shown
    assert CLOSE.comment in shown
    assert prompter.asked[0].startswith("Set ubuntu/+source/hello Fix Released on bug #3000001")
    assert f"closed (Fix Released) LP: #{OWN}" in shown


def test_on_a_multi_task_bug_only_the_task_filed_for_is_closed(tmp_path):
    """The bug stays open while another task on record is open (ticket 04)."""
    from pmtriage.proposals import TaskProposal

    lp = FakeWriteLaunchpad()
    writer, store, filing, _ = _setup(tmp_path, lp, text=POLICY.replace("{close}", "automatic"))
    two = PROPOSAL.model_copy(
        update={"other_tasks": [TaskProposal(target="ubuntu/+source/glibc")]}
    )
    writer.file_bug("leftover-binary", two, filing, current_age=5.0)
    assert [t.package for t in store.own_bug(OWN).tasks] == ["hello", "glibc"]

    decision = writer.close_bug("leftover-binary", CLOSE, run_id=filing.run_id)

    assert decision.outcome == "closed"
    bug = _bug(lp)
    assert bug.task("ubuntu/+source/hello").status == "Fix Released"
    assert bug.task("ubuntu/+source/glibc").status == "New"
    own = store.own_bug(OWN)
    assert own.closed_at is None
    assert [(t.package, t.closed_status) for t in own.tasks] == [
        ("hello", "Fix Released"),
        ("glibc", None),
    ]


def test_a_failed_comment_after_the_status_is_a_close_with_a_follow_up_failed(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    lp._fail["comment"] = LaunchpadWriteError("timeout")
    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    assert (decision.outcome, decision.reason) == ("closed", "follow-up-failed")
    assert store.pending_closes()[0].steps == ["status"]


def test_a_removed_case_tag_seen_at_the_write_stops_the_close(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, _, run_id = _filed(tmp_path, lp)
    _bug(lp).tags = ["tenacious", "update-excuse", "nbs"]
    before = len(lp.calls)
    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    assert (decision.outcome, decision.reason) == ("report-only", "management-ended")
    assert [c for c in lp.calls[before:] if c[0] in ("status", "comment")] == []


def test_recovery_never_closes_again_a_task_a_person_reopened_after_the_crash(tmp_path):
    """Launchpad took the status, the process died before recording it,
    and a person reopened the task: recovery writes nothing more."""
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    lp._fail_after["status"] = Crash()
    with pytest.raises(Crash):
        writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    lp._fail_after.clear()
    _bug(lp).status = "Confirmed"
    before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", "task-changed")
    assert [c for c in lp.calls[before:] if c[0] in ("status", "comment")] == []
    assert _bug(lp).status == "Confirmed" and _bug(lp).comments == []
    # pmtriage did close it: the next read-back sees the person's reopen
    assert store.own_bug(OWN).tasks[0].closed_status == "Fix Released"


def test_recovery_posts_no_comment_once_a_person_changed_the_recorded_status(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    lp._fail_after["comment"] = Crash()
    lp._fail["comment"] = Crash()
    with pytest.raises(Crash):
        writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    lp._fail.clear()
    lp._fail_after.clear()
    _bug(lp).status = "New"

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", "task-changed")
    assert _bug(lp).comments == []


def test_recovery_stops_on_a_removed_case_tag(tmp_path):
    lp = FakeWriteLaunchpad(fail={"status": Crash()})
    writer, store, run_id = _filed(tmp_path, lp)
    with pytest.raises(Crash):
        writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    lp._fail.clear()
    _bug(lp).tags = ["tenacious"]
    [recovery] = _next_writer(writer, lp).recover()
    assert (recovery.outcome, recovery.reason) == ("finished", "management-ended")
    assert _bug(lp).comments == []


def test_a_person_setting_the_proposed_status_while_asked_is_their_close(tmp_path):
    """Nothing written yet: a closed task, whatever its status, is a person's."""
    lp = FakeWriteLaunchpad()
    prompter = ScriptedPrompter(
        ["y"], on_ask=lambda q: setattr(_bug(lp), "status", "Fix Released")
    )
    writer, store, run_id = _filed(tmp_path, lp, mode="interactive", prompter=prompter)

    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)

    assert (decision.outcome, decision.reason) == ("report-only", "task-closed")
    assert _bug(lp).comments == []
    assert store.own_bug(OWN).tasks[0].closed_at is None
    assert store.pending_closes() == []


def test_recovery_keeps_pmtriages_close_when_the_tag_went_after_its_status(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    lp._fail["comment"] = Crash()
    with pytest.raises(Crash):
        writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    lp._fail.clear()
    _bug(lp).tags = ["tenacious"]

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", "management-ended")
    assert _bug(lp).comments == []
    assert store.own_bug(OWN).tasks[0].closed_status == "Fix Released"


def test_a_failed_read_after_the_writes_leaves_the_close_for_recovery(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    calls = {"n": 0}

    def flaky(name, arg):
        if name == "bug_tasks":
            calls["n"] += 1
            if calls["n"] == 3:  # the read after the comment
                raise LaunchpadWriteError("timeout")

    lp._on_call = flaky
    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)
    assert (decision.outcome, decision.reason) == ("closed", "follow-up-failed")
    lp._on_call = None
    [recovery] = _next_writer(writer, lp).recover()
    assert recovery.outcome == "finished"
    assert _bug(lp).comments == [CLOSE.comment]
