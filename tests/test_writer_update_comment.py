"""``update-own``'s condition-changed comment: one comment on an own bug,
bracketed by an intent row, the condition it describes kept as the own
bug's ``last commented`` (tickets 04, 05; slice 18)."""

import pytest

from pmtriage.proposals import UpdateOwnProposal
from pmtriage.writer import Update, Writer, WriteRefusedError

from .fakes import Crash, FakeWriteLaunchpad, LaunchpadWriteError, ScriptedPrompter
from .test_recovery import _next_writer
from .test_writer_close import OWN
from .test_writer_filing import NOW, PROPOSAL, START, _condition, _setup

POLICY = """
schema-version = 1

[cases.leftover-binary]
scope = "all"
wait  = "3d"
file       = { mode = "automatic", cap = 10 }
update-own = { mode = "{own}", cap = 10 }
"""

TEXT = "hello 2.1-1 is now in tenacious-proposed; libhello1 is still left over on amd64, arm64."

NEWER = _condition().model_copy(update={"new_version": "2.1-1"})


def _filed(tmp_path, lp, own="automatic", mode="unattended", prompter=None):
    """An own bug filed by an automatic row, then the writer of the next
    run, in ``mode``, on the same store."""
    writer, store, filing, _ = _setup(tmp_path, lp, text=POLICY.replace("{own}", own))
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


def _comment(bug=OWN):
    return UpdateOwnProposal(bug=bug, comment=TEXT)


def _update(run_id, condition=NEWER):
    return Update(
        run_id=run_id,
        source="hello",
        version=condition.new_version,
        condition=condition,
        blockage_start=START,
    )


def test_a_condition_comment_is_written_and_kept_as_last_commented(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    before = len(lp.calls)

    decision = writer.comment_own("leftover-binary", _comment(), _update(run_id))

    assert (decision.outcome, decision.reason, decision.bug) == ("updated", None, OWN)
    assert [c for c in lp.calls[before:] if c[0] == "comment"] == [("comment", TEXT)]
    assert store.own_bug(OWN).last_commented == NEWER
    intent = store.intents()[-1]
    assert (intent.kind, intent.state, intent.bug, intent.steps) == (
        "update-own",
        "done",
        OWN,
        ["comment"],
    )


def test_a_crash_after_the_comment_is_finished_once_and_kept_as_last_commented(tmp_path):
    """Launchpad took the comment, the process died before the store knew."""
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    bug = lp.all_bugs[0]
    lp._fail_after["comment"] = Crash()
    with pytest.raises(Crash):
        writer.comment_own("leftover-binary", _comment(), _update(run_id))
    lp._fail_after.clear()
    assert store.own_bug(OWN).last_commented is None

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.bug) == ("finished", OWN)
    assert bug.comments == [TEXT]  # once
    assert store.own_bug(OWN).last_commented == NEWER
    assert store.intents()[-1].state == "done"


def test_a_crash_before_the_comment_is_commented_by_recovery(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    bug = lp.all_bugs[0]
    lp._fail["comment"] = Crash()
    with pytest.raises(Crash):
        writer.comment_own("leftover-binary", _comment(), _update(run_id))
    lp._fail.clear()

    [recovery] = _next_writer(writer, lp).recover()

    assert recovery.outcome == "finished"
    assert bug.comments == [TEXT]
    assert store.own_bug(OWN).last_commented == NEWER


def test_a_crash_after_the_comment_was_recorded_still_keeps_last_commented(tmp_path):
    """Every step on record, the intent not finished: nothing to write."""
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    own = store.own_bug(OWN)
    intent = store.add_update_intent(
        run_id,
        source="hello",
        case="leftover-binary",
        bug=OWN,
        proposal=_comment(),
        version="2.1-1",
        condition=NEWER,
        created_at=NOW,
        joins=own.key,
    )
    store.add_intent_step(intent, "comment", done_at=NOW)
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert recovery.outcome == "finished"
    assert lp.calls[calls_before:] == []
    assert store.own_bug(OWN).last_commented == NEWER


def test_a_failed_comment_is_a_failed_write_and_its_intent_stays_pending(tmp_path):
    """The comment is the whole write: if Launchpad did not take it, nothing
    was said (slice 18 review)."""
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    lp._fail["comment"] = LaunchpadWriteError("timeout")

    decision = writer.comment_own("leftover-binary", _comment(), _update(run_id))

    assert (decision.outcome, decision.reason, decision.bug) == (
        "report-only",
        "write-failed",
        OWN,
    )
    assert store.own_bug(OWN).last_commented is None
    [intent] = store.pending_updates()
    assert intent.steps == []
    lp._fail.clear()
    again = writer.comment_own("leftover-binary", _comment(), _update(run_id))
    assert (again.outcome, again.reason) == ("report-only", "intent-pending")


def test_a_comment_on_a_bug_not_in_own_bug_is_refused(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, _, run_id = _filed(tmp_path, lp)
    with pytest.raises(WriteRefusedError):
        writer.comment_own("leftover-binary", _comment(bug=999), _update(run_id))


def test_a_comment_with_another_edit_is_refused(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, _, run_id = _filed(tmp_path, lp)
    proposal = _comment().model_copy(update={"add_tags": ["bitesize"]})
    with pytest.raises(WriteRefusedError):
        writer.comment_own("leftover-binary", proposal, _update(run_id))


@pytest.mark.parametrize("own, mode", [("dry-run", "unattended"), ("automatic", "dry-run")])
def test_a_dry_run_records_would_update_and_writes_nothing(tmp_path, own, mode):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp, own=own, mode=mode)
    before = len(lp.calls)

    decision = writer.comment_own("leftover-binary", _comment(), _update(run_id))

    assert (decision.outcome, decision.reason, decision.bug) == ("would-update", "dry-run", OWN)
    assert lp.calls[before:] == []
    assert store.own_bug(OWN).last_commented is None


def test_a_task_a_person_closed_gets_the_comment_and_keeps_its_status(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    bug = lp.all_bugs[0]
    bug.status = "Fix Released"

    decision = writer.comment_own("leftover-binary", _comment(), _update(run_id))

    assert decision.outcome == "updated"
    assert (bug.status, bug.comments) == ("Fix Released", [TEXT])


def test_a_removed_case_tag_stops_the_comment(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, run_id = _filed(tmp_path, lp)
    bug = lp.all_bugs[0]
    bug.tags = [t for t in bug.tags if t != "leftover-binary"]

    decision = writer.comment_own("leftover-binary", _comment(), _update(run_id))

    assert (decision.outcome, decision.reason) == ("report-only", "management-ended")
    assert bug.comments == []
    assert store.own_bug(OWN).last_commented is None


def test_an_interactive_prompt_shows_the_comment_in_full_and_a_no_writes_nothing(tmp_path):
    lp = FakeWriteLaunchpad()
    prompter = ScriptedPrompter(["n", "flaky builder", "y"])
    writer, store, run_id = _filed(
        tmp_path, lp, own="dry-run", mode="interactive", prompter=prompter
    )
    multi = _comment().model_copy(update={"comment": f"{TEXT}\n\nUpdate from pmtriage."})

    no = writer.comment_own("leftover-binary", multi, _update(run_id))
    assert (no.outcome, no.reason, no.response.note) == (
        "would-update",
        "declined",
        "flaky builder",
    )
    assert store.own_bug(OWN).last_commented is None
    yes = writer.comment_own("leftover-binary", multi, _update(run_id))
    assert yes.outcome == "updated"

    shown = "\n".join(prompter.shown)
    assert f"    {TEXT}\n\n    Update from pmtriage." in shown
    assert prompter.asked[0] == (
        f"Write this on bug #{OWN}, pmtriage's own, its condition changed, now? [y/N] "
    )
