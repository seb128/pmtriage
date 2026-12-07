"""Recovery at run start (ticket 03): a filing intent left pending by a
crash is adopted when exactly one bug matches, else its key stays blocked."""

import datetime

import pytest

from pmtriage.store import OwnBugKey
from pmtriage.writer import STOP_FILE, Filing, Writer

from .fakes import Crash, FakeWriteLaunchpad, LaunchpadWriteError, ScriptedPrompter, task_link
from .test_writer_filing import KEY, PROPOSAL, START, _condition, _setup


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

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason, recovery.bug) == ("adopted", None, bug.id)
    # Backlog "The run's write count leaves out recovery's writes" (design
    # journal #17): finishing the adopted bug's subscription is a real
    # Launchpad write.
    assert recovery.wrote is True
    assert bug.subscribers == ["~ubuntu-archive"]
    assert len(lp.bugs_created) == 1
    assert [name for name, _ in lp.calls[calls_before:]] == [
        "getSourcePackage",
        "searchTasks",
        "search-bug",
        "bug",  # read again after any prompt, then checked
        "bug_tasks",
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
    [recovery] = _next_writer(writer, lp).recover()
    assert (recovery.outcome, recovery.reason, recovery.matches) == ("blocked", "no-match", [])
    assert recovery.wrote is False
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", None)]
    assert store.open_own_bug(KEY) is None


def test_two_matching_bugs_keep_the_key_blocked_and_are_both_listed(tmp_path):
    lp, writer, store, filing, intent = _pending_without_bug(tmp_path)
    one = lp.add_bug("hello", created=lp.NOW)
    two = lp.add_bug("hello", created=lp.NOW)
    [recovery] = _next_writer(writer, lp).recover()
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
    [recovery] = _next_writer(writer, lp).recover()
    assert (recovery.outcome, recovery.reason, recovery.matches) == ("blocked", "no-match", [])
    assert old.subscribers == []


def test_a_bug_by_another_account_is_not_adopted(tmp_path):
    lp, writer, store, filing, _ = _pending_without_bug(tmp_path)
    lp.add_bug("hello", created=lp.NOW, owner="~someone-else")
    [recovery] = _next_writer(writer, lp).recover()
    assert (recovery.outcome, recovery.reason) == ("blocked", "no-match")


def test_a_bug_already_on_record_is_not_a_match(tmp_path):
    # another key's bug on the same package, filed since the intent
    lp, writer, store, filing = _crashed_filing(tmp_path)
    other_lp_bug = lp.add_bug("hello", created=lp.NOW)
    other = _setup_other_own_bug(store, filing, other_lp_bug.id)
    [recovery] = _next_writer(writer, lp).recover()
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
    [recovery] = next_writer.recover()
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

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason, recovery.bug) == ("finished", None, bug.id)
    # Nothing was left to write (the subscription was already recorded):
    # this recovery made no new Launchpad write of its own.
    assert recovery.wrote is False
    # The read and check, then the follow-ups: only the task is left.
    assert [name for name, _ in lp.calls[calls_before:]] == ["bug", "bug_tasks", "bug_tasks"]
    assert bug.subscribers == ["~ubuntu-archive"]  # once, from the first run
    assert store.open_own_bug(KEY).bug == bug.id


def test_an_unrecorded_subscription_is_made_again_and_launchpad_keeps_one(tmp_path):
    # Launchpad subscribed, the process died before the step was committed:
    # recovery cannot tell, so it subscribes again, which Launchpad's
    # subscribe makes harmless (it returns the existing subscription)
    lp, writer, store, filing = _crashed_filing(tmp_path, crash_after="subscribe")
    [bug] = lp.bugs_created
    assert bug.subscribers == ["~ubuntu-archive"]
    calls_before = len(lp.calls)

    # recover() is an iterator: consumed here, right away, so the calls it
    # makes land before recovery_calls is read.
    first = list(_next_writer(writer, lp).recover())
    recovery_calls = [name for name, _ in lp.calls[calls_before:]]
    second = list(_next_writer(writer, lp).recover())

    assert [r.outcome for r in first] == ["finished"]
    # The subscription step was not recorded before the crash, so this
    # recovery had something left to write, even though Launchpad already
    # held it.
    assert first[0].wrote is True
    assert recovery_calls.count("subscribe") == 1
    assert second == []  # once recorded, never again
    assert bug.subscribers == ["~ubuntu-archive"]
    assert [i.state for i in store.intents()] == ["done"]


def test_the_stop_file_appearing_during_the_search_stops_the_follow_ups(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    [bug] = lp.bugs_created

    def on_call(name, arg):
        if name == "searchTasks":
            open(tmp_path / "state" / STOP_FILE, "w").close()

    lp._on_call = on_call
    next_writer = _next_writer(writer, lp)
    [recovery] = next_writer.recover()

    assert (recovery.outcome, recovery.reason, recovery.bug) == ("blocked", "stopped", bug.id)
    assert bug.subscribers == []
    assert "subscribe" not in [name for name, _ in lp.calls]
    # the match is on record (the store only), the key still blocked
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", bug.id)]
    assert next_writer.writes_stopped


def test_the_stop_file_appearing_during_the_bug_read_stops_the_follow_ups(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path, crash_after="subscribe")
    [bug] = lp.bugs_created
    bug.subscribers.clear()
    calls_before = len(lp.calls)

    def on_call(name, arg):
        if name == "bug":
            open(tmp_path / "state" / STOP_FILE, "w").close()

    lp._on_call = on_call
    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("blocked", "stopped")
    assert "subscribe" not in [name for name, _ in lp.calls[calls_before:]]


@pytest.mark.parametrize("other", ["ubuntu/+source/hello-legacy", "upstream-hello"])
@pytest.mark.parametrize("where", ["tasks_before", "tasks_after"])
def test_the_own_bug_records_the_task_pmtriage_filed_on(tmp_path, other, where):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    [bug] = lp.bugs_created
    setattr(bug, where, [other])  # a human added a task before recovery ran

    # recover() is an iterator (backlog "recover()'s own interrupt
    # window"): it does nothing until consumed.
    list(_next_writer(writer, lp).recover())

    assert store.open_own_bug(KEY).task_link == task_link(bug.id, "ubuntu/+source/hello")


def test_a_failed_read_of_a_found_bug_is_a_failed_search(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    lp._fail["search-bug"] = LaunchpadWriteError("timeout")
    [recovery] = _next_writer(writer, lp).recover()
    assert (recovery.outcome, recovery.reason) == ("blocked", "search-failed")
    assert recovery.failed_lookup == "recovery-search"


def test_a_failed_follow_up_keeps_the_key_blocked_with_its_bug_number(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    lp._fail["subscribe"] = LaunchpadWriteError("503")
    [recovery] = _next_writer(writer, lp).recover()
    bug = lp.bugs_created[0].id
    assert (recovery.outcome, recovery.reason, recovery.bug) == (
        "blocked",
        "follow-up-failed",
        bug,
    )
    # The attempt was made (and partly landed, Launchpad's own refusal
    # aside): counted the same way a failed follow-up on a first attempt
    # still counts as a write.
    assert recovery.wrote is True
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", bug)]


def test_a_failed_person_lookup_before_a_subscription_is_not_a_write(tmp_path):
    """Review (2026-12-06, Kimi): the person is read before ``_wrote()``
    counts anything, so a lookup that fails before the subscribe call is
    even reached is never counted as an attempted write."""
    lp, writer, store, filing = _crashed_filing(tmp_path)
    lp._fail["people"] = LaunchpadWriteError("500")
    [recovery] = _next_writer(writer, lp).recover()
    bug = lp.bugs_created[0].id
    assert (recovery.outcome, recovery.reason, recovery.bug) == (
        "blocked",
        "follow-up-failed",
        bug,
    )
    assert "subscribe" not in [name for name, _ in lp.calls]
    assert recovery.wrote is False
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", bug)]


def test_recovery_in_dry_run_writes_nothing_and_builds_no_client(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    calls_before = len(lp.calls)
    connects = []
    [recovery] = _next_writer(writer, lp, mode="dry-run", connects=connects).recover()
    assert (recovery.outcome, recovery.reason) == ("blocked", "dry-run")
    assert recovery.wrote is False
    assert connects == []
    assert lp.calls[calls_before:] == []
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", None)]


def test_the_stop_file_holds_recovery_back(tmp_path):
    lp, writer, store, filing = _crashed_filing(tmp_path)
    open(tmp_path / "state" / STOP_FILE, "w").close()
    calls_before = len(lp.calls)
    next_writer = _next_writer(writer, lp)
    [recovery] = next_writer.recover()
    assert (recovery.outcome, recovery.reason) == ("blocked", "stopped")
    assert recovery.wrote is False
    assert lp.calls[calls_before:] == []
    assert next_writer.writes_stopped


def _failed_assignment(tmp_path, proposal=None):
    """An FTBFS filing whose assignment failed: pending with its bug number."""
    from .test_writer_filing import ASSIGNING, SPONSORED, _ftbfs_filing

    lp = FakeWriteLaunchpad(fail={"assign": LaunchpadWriteError("503")})
    writer, store, filing, _ = _setup(tmp_path, lp, text=ASSIGNING)
    writer.file_bug("ftbfs", proposal or SPONSORED, _ftbfs_filing(filing), current_age=5.0)
    lp._fail.clear()
    return lp, writer, store


def test_recovery_finishes_an_assignment_left_undone(tmp_path):
    lp, writer, store = _failed_assignment(tmp_path)
    [bug] = lp.bugs_created

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.bug) == ("finished", bug.id)
    assert (bug.assignee, bug.subscribers) == ("~peb", ["~nadzeya"])
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", ["subscribe:nadzeya", "assign:peb"])


def test_recovery_assigns_someone_whose_planned_subscription_was_made(tmp_path):
    # The subscription step of the assignee is not the assignment's fallback.
    from .test_writer_filing import SELF_SPONSORED

    lp, writer, store = _failed_assignment(tmp_path, SELF_SPONSORED)
    [bug] = lp.bugs_created

    [recovery] = _next_writer(writer, lp).recover()

    assert recovery.outcome == "finished"
    assert (bug.assignee, bug.subscribers) == ("~peb", ["~peb"])
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", ["subscribe:peb", "assign:peb"])


def test_an_interactive_recovery_asks_about_the_assignment_left(tmp_path):
    from .fakes import ScriptedPrompter

    lp, writer, store = _failed_assignment(tmp_path)
    prompter = ScriptedPrompter(["y"])
    next_writer = Writer(
        "interactive",
        writer.policy,
        state_dir=writer.stop_path.rsplit("/", 1)[0],
        team_mapping=None,
        store=store,
        connect=lambda: lp,
        now=writer._now,
        prompter=prompter,
    )

    [recovery] = next_writer.recover()

    assert recovery.outcome == "finished"
    [bug] = lp.bugs_created
    assert prompter.asked == [
        f"Finish bug #{bug.id} on Launchpad now: assign ~peb "
        "(or subscribe them if Launchpad refuses)? [y/N] "
    ]
    assert (
        "left to do: assign ~peb (or subscribe them if Launchpad refuses)" in (prompter.shown[-1])
    )


def test_recovery_finishes_a_crashed_filing_whose_run_got_no_case_evaluation(tmp_path):
    """Backlog "Filings a crash left without a case evaluation": the run
    that crashed never reaches ``run.py``'s ``add_case_evaluation``, so the
    filing is otherwise invisible to the promotion report. The intent
    records it instead (the own-bug record already does, from recovery
    on)."""
    from pmtriage import report

    lp, writer, store, filing = _crashed_filing(tmp_path)
    [bug] = lp.bugs_created

    [recovery] = _next_writer(writer, lp).recover()

    assert recovery.outcome == "adopted"
    [missing] = store.missing_filing_evaluations()
    assert (missing.run_id, missing.source, missing.case, missing.bug) == (
        filing.run_id,
        KEY.source,
        KEY.case,
        bug.id,
    )
    # Never asked (an unattended run): no answer to reconstruct.
    assert missing.answered is None

    [group] = report.promotion(store)
    assert (group.case, group.kind) == ("leftover-binary", "file")
    [line] = group.lines
    assert (line.run_id, line.mode, line.written) == (filing.run_id, "unattended", 1)


def test_an_interrupt_during_a_later_recovery_keeps_the_earlier_ones_recorded(tmp_path):
    """Review (2026-12-06, Kimi and Gemini, of e78bc2e; second review,
    2026-12-07, Gemini, of the first version of this test): ``recover()``
    is an iterator (backlog "recover()'s own interrupt window"), so a
    Ctrl-C or end of input at a later intent's recovery prompt never
    takes back an earlier one's: it was already yielded, its own
    Launchpad write already landed, and the caller (here, the same tally
    ``run_pipeline`` keeps) already counted it, before the later one's
    prompt is even shown. ``fail`` (not ``fail_after``): the subscribe
    itself must never take effect at either bug's first attempt, so a
    later subscribe succeeding is recovery's doing, not already true from
    the setup crash."""
    lp = FakeWriteLaunchpad(fail={"subscribe": Crash()})
    writer, store, filing, _ = _setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    lp._fail.clear()

    other_key = OwnBugKey(source="other", case="leftover-binary", blockage_start=START)
    other_proposal = PROPOSAL.model_copy(update={"target": "ubuntu/+source/other"})
    other_filing = Filing(
        run_id=filing.run_id, key=other_key, version="2.0-1", condition=_condition()
    )
    lp._fail["subscribe"] = Crash()
    with pytest.raises(Crash):
        writer.file_bug("leftover-binary", other_proposal, other_filing, current_age=5.0)
    lp._fail.clear()

    [hello_bug, other_bug] = lp.bugs_created
    assert (hello_bug.subscribers, other_bug.subscribers) == ([], [])
    assert len(store.intents()) == 2

    prompter = ScriptedPrompter(["y", KeyboardInterrupt()])
    next_writer = Writer(
        "interactive",
        writer.policy,
        state_dir=writer.stop_path.rsplit("/", 1)[0],
        team_mapping=None,
        store=store,
        connect=lambda: lp,
        now=writer._now,
        prompter=prompter,
    )

    recovered = []
    filed = 0  # the same tally run_pipeline keeps as launchpad_writes
    with pytest.raises(KeyboardInterrupt):
        for r in next_writer.recover():
            # What run_pipeline itself does with each one, as it comes.
            recovered.append(r)
            filed += r.wrote
            store.add_recovery(
                filing.run_id,
                r.intent_id,
                outcome=r.outcome,
                reason=r.reason,
                bug=r.bug,
                matches=r.matches,
            )

    # hello's recovery ran to completion and really subscribed the bug;
    # other's prompt was interrupted before recovery ever tried a
    # Launchpad call for it, so it stays unsubscribed and unrecorded.
    assert [r.outcome for r in recovered] == ["finished"]
    assert recovered[0].wrote is True
    assert filed == 1
    assert (hello_bug.subscribers, other_bug.subscribers) == (["~ubuntu-archive"], [])
    [row] = store.recoveries(filing.run_id)
    assert row.intent_id == recovered[0].intent_id
    assert [(i.state, i.bug) for i in store.intents()] == [

        ("done", hello_bug.id),
        ("pending", other_bug.id),
    ]
