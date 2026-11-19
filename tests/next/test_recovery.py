"""Recovery at run start (ticket 03): a filing intent left pending by a
crash is adopted when exactly one bug matches, else its key stays blocked."""

import datetime

import pytest

from pmtriage.store import OwnBugKey
from pmtriage.writer import STOP_FILE, Writer

from .fakes import Crash, FakeWriteLaunchpad, LaunchpadWriteError
from .test_writer_filing import KEY, PROPOSAL, _setup


def _crashed_filing(tmp_path, crash_after="createBug"):
    """A filing that died once Launchpad had acted, before the store heard."""
    lp = FakeWriteLaunchpad(fail_after={crash_after: Crash()})
    writer, store, filing, _ = _setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    lp._fail_after.clear()
    return lp, writer, store, filing


def _next_writer(writer, lp, mode="unattended", connects=None):
    """The writer of the next run, on the same store and Launchpad."""

    def connect():
        if connects is not None:
            connects.append(1)
        return lp

    return Writer(
        mode,
        writer.policy,
        state_dir=writer.stop_path.rsplit("/", 1)[0],
        team_mapping=None,
        store=writer.store,
        connect=connect,
        now=writer._now,
    )


def test_the_one_bug_reported_since_the_intent_is_adopted_and_finished(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    [bug] = lp.bugs_created
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover(filing.run_id)

    assert (recovery.outcome, recovery.reason, recovery.bug) == ("adopted", None, bug.id)
    assert bug.subscribers == ["~ubuntu-archive"]
    assert len(lp.bugs_created) == 1
    assert [name for name, _ in lp.calls[calls_before:]] == [
        "getSourcePackage",
        "searchTasks",
        "people",
        "subscribe",
        "bug_tasks",
    ]
    own = store.open_own_bug(KEY)
    assert (own.bug, own.filed_version, own.filed_in_run) == (bug.id, "2.0-1", filing.run_id)
    [intent] = store.intents()
    assert (intent.state, intent.bug, intent.steps) == (
        "done",
        bug.id,
        ["subscribe:ubuntu-archive"],
    )


def _pending_without_bug(tmp_path):
    """The create failed: whether the bug exists is unknown."""
    lp = FakeWriteLaunchpad(fail={"createBug": Crash()})
    writer, store, filing, _ = _setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    lp._fail.clear()
    [intent] = store.intents()
    return lp, writer, store, filing, intent


def test_no_matching_bug_keeps_the_key_blocked(tmp_path):
    lp, writer, store, filing, _ = _pending_without_bug(tmp_path)
    [recovery] = _next_writer(writer, lp).recover(filing.run_id)
    assert (recovery.outcome, recovery.reason, recovery.matches) == ("blocked", "no-match", [])
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", None)]
    assert store.open_own_bug(KEY) is None


def test_two_matching_bugs_keep_the_key_blocked_and_are_both_listed(tmp_path):
    lp, writer, store, filing, intent = _pending_without_bug(tmp_path)
    one = lp.add_bug("hello", created=lp.NOW)
    two = lp.add_bug("hello", created=lp.NOW)
    [recovery] = _next_writer(writer, lp).recover(filing.run_id)
    assert (recovery.outcome, recovery.reason) == ("blocked", "several-matches")
    assert recovery.matches == [one.id, two.id]
    assert one.subscribers == two.subscribers == []
    assert store.intent(intent.id).bug is None


def test_a_bug_created_before_the_intent_is_not_adopted(tmp_path):
    # Launchpad filters on the task's creation: a task added today to an
    # older bug by pmtriage's account passes its filter
    lp, writer, store, filing, intent = _pending_without_bug(tmp_path)
    old = lp.add_bug(
        "hello", created=intent.created_at - datetime.timedelta(days=30), task_created=lp.NOW
    )
    [recovery] = _next_writer(writer, lp).recover(filing.run_id)
    assert (recovery.outcome, recovery.reason, recovery.matches) == ("blocked", "no-match", [])
    assert old.subscribers == []


def test_a_bug_by_another_account_is_not_adopted(tmp_path):
    lp, writer, store, filing, _ = _pending_without_bug(tmp_path)
    lp.add_bug("hello", created=lp.NOW, owner="~someone-else")
    [recovery] = _next_writer(writer, lp).recover(filing.run_id)
    assert (recovery.outcome, recovery.reason) == ("blocked", "no-match")


def test_a_bug_already_on_record_is_not_a_match(tmp_path):
    # another key's bug on the same package, filed since the intent
    lp, writer, store, filing = _crashed_filing(tmp_path)
    other_lp_bug = lp.add_bug("hello", created=lp.NOW)
    other = _setup_other_own_bug(store, filing, other_lp_bug.id)
    [recovery] = _next_writer(writer, lp).recover(filing.run_id)
    assert (recovery.outcome, recovery.bug) == ("adopted", lp.bugs_created[0].id)
    assert store.open_own_bug(other).bug == other_lp_bug.id


def _setup_other_own_bug(store, filing, bug):
    other = OwnBugKey(KEY.source, "dropped-architecture", KEY.blockage_start)
    intent = store.add_filing_intent(
        filing.run_id,
        other,
        proposal=PROPOSAL,
        filed_version="2.0-1",
        condition=filing.condition,
        created_at=filing_time(store),
    )
    store.set_intent_bug(intent, bug)
    store.finish_filing(intent, task_link=f"link/{bug}", finished_at=filing_time(store))
    return other


def filing_time(store):
    return store.intents()[0].created_at


def test_a_failed_search_keeps_the_key_blocked(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    lp._fail["searchTasks"] = LaunchpadWriteError("timeout")
    next_writer = _next_writer(writer, lp)
    [recovery] = next_writer.recover(filing.run_id)
    assert (recovery.outcome, recovery.reason) == ("blocked", "search-failed")
    assert recovery.failed_lookup == "recovery-search"
    assert lp.bugs_created[0].subscribers == []
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", None)]


def test_an_intent_with_its_bug_number_has_only_the_missing_follow_ups_made(tmp_path):
    # the subscription returned, the task read did not
    lp, writer, store, filing = _crashed_filing(tmp_path, crash_after="subscribe")
    [bug] = lp.bugs_created
    store.add_intent_step(store.intents()[0].id, "subscribe:ubuntu-archive", done_at=lp.NOW)
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover(filing.run_id)

    assert (recovery.outcome, recovery.reason, recovery.bug) == ("finished", None, bug.id)
    assert [name for name, _ in lp.calls[calls_before:]] == ["bug", "bug_tasks"]
    assert bug.subscribers == ["~ubuntu-archive"]  # once, from the first run
    assert store.open_own_bug(KEY).bug == bug.id


def test_follow_ups_are_finished_exactly_once(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path, crash_after="subscribe")
    [bug] = lp.bugs_created
    bug.subscribers.clear()  # the subscription died with the process
    first = _next_writer(writer, lp).recover(filing.run_id)
    second = _next_writer(writer, lp).recover(filing.run_id)
    assert [r.outcome for r in first] == ["finished"]
    assert second == []
    assert bug.subscribers == ["~ubuntu-archive"]
    assert [i.state for i in store.intents()] == ["done"]


def test_a_failed_follow_up_keeps_the_key_blocked_with_its_bug_number(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    lp._fail["subscribe"] = LaunchpadWriteError("503")
    [recovery] = _next_writer(writer, lp).recover(filing.run_id)
    bug = lp.bugs_created[0].id
    assert (recovery.outcome, recovery.reason, recovery.bug) == (
        "blocked",
        "follow-up-failed",
        bug,
    )
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", bug)]


def test_recovery_in_dry_run_writes_nothing_and_builds_no_client(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    calls_before = len(lp.calls)
    connects = []
    [recovery] = _next_writer(writer, lp, mode="dry-run", connects=connects).recover(filing.run_id)
    assert (recovery.outcome, recovery.reason) == ("blocked", "dry-run")
    assert connects == []
    assert lp.calls[calls_before:] == []
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", None)]


def test_the_stop_file_holds_recovery_back(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    open(tmp_path / "state" / STOP_FILE, "w").close()
    calls_before = len(lp.calls)
    next_writer = _next_writer(writer, lp)
    [recovery] = next_writer.recover(filing.run_id)
    assert (recovery.outcome, recovery.reason) == ("blocked", "stopped")
    assert lp.calls[calls_before:] == []
    assert next_writer.writes_stopped
