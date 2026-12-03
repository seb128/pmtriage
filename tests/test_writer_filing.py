"""The writer's ``file`` write and its intent row (tickets 03, 05)."""

import dataclasses
import datetime

import pytest

from pmtriage import policy
from pmtriage.cases.leftover_binary import LeftoverCondition
from pmtriage.proposals import FileBugProposal
from pmtriage.store import OwnBugKey, Store
from pmtriage.writer import STOP_FILE, Filing, Writer

from .fakes import Crash, FakeWriteLaunchpad, LaunchpadWriteError, RefusedError, ScriptedPrompter

AUTOMATIC = """
schema-version = 1

[cases.leftover-binary]
scope = "all"
wait  = "0h"
file  = { mode = "automatic", cap = 10 }
"""

START = datetime.datetime(2026, 10, 1, 8, 0, tzinfo=datetime.timezone.utc)
NOW = datetime.datetime(2026, 11, 19, 9, 0, tzinfo=datetime.timezone.utc)
KEY = OwnBugKey(source="hello", case="leftover-binary", blockage_start=START)


def _condition():
    return LeftoverCondition.model_validate(
        {
            "new_version": "2.0-1",
            "leftovers": [
                {
                    "binary": "libhello1",
                    "source_version": "1.0-1",
                    "binary_version": "1.0-1",
                    "architectures": ["amd64"],
                }
            ],
        }
    )


PROPOSAL = FileBugProposal(
    target="ubuntu/+source/hello",
    title="hello 2.0-1: remove leftover binary libhello1 from -proposed",
    body="body",
    tags=["tenacious", "update-excuse", "nbs", "leftover-binary"],
    subscribers=["ubuntu-archive"],
)


def _setup(tmp_path, lp, mode="unattended", text=AUTOMATIC, **kwargs):
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    path = tmp_path / "policy.toml"
    path.write_text(text)
    store = Store.open(str(state))
    run_id = store.start_run(
        started_at=NOW,
        mode=mode,
        excuses_generated=NOW,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )
    connects = []

    def connect():
        connects.append(1)
        return lp

    writer = Writer(
        mode,
        policy.load(str(path)),
        state_dir=str(state),
        team_mapping=None,
        store=store,
        connect=connect,
        now=lambda: NOW,
        **kwargs,
    )
    filing = Filing(run_id=run_id, key=KEY, version="2.0-1", condition=_condition())
    return writer, store, filing, connects


def test_an_automatic_filing_creates_the_bug_and_records_it_as_an_own_bug(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, filing, _ = _setup(tmp_path, lp)

    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert (decision.outcome, decision.reason, decision.bug) == ("filed", None, 3000001)
    [bug] = lp.bugs_created
    assert (bug.title, bug.description, bug.tags) == (PROPOSAL.title, "body", PROPOSAL.tags)
    assert bug.subscribers == ["~ubuntu-archive"]
    own = store.open_own_bug(KEY)
    assert own is not None
    assert (own.bug, own.task_link, own.filed_version) == (
        3000001,
        "https://api.launchpad.net/devel/ubuntu/+source/hello/+bug/3000001",
        "2.0-1",
    )
    assert own.condition == _condition()
    assert own.filed_in_run == filing.run_id
    assert (own.filed_at, own.last_commented, own.closed_at, own.closed_status) == (
        NOW,
        None,
        None,
        None,
    )
    assert (own.human_reopened, own.management_ended) == (False, False)
    intent = store.intent(own.intent_id)
    assert (intent.state, intent.bug, intent.kind) == ("done", 3000001, "file")
    assert intent.proposal == PROPOSAL
    assert intent.steps == ["subscribe:ubuntu-archive"]


def _intents(state_dir):
    """Every intent as another connection sees it: only committed rows."""
    other = Store.open(state_dir)
    try:
        return other.intents()
    finally:
        other.close()


def test_the_intent_is_committed_before_the_create_and_the_bug_number_before_the_subscription(
    tmp_path,
):
    seen = {}

    def on_call(name, arg):
        seen.setdefault(
            name, [(i.state, i.bug, i.steps) for i in _intents(str(tmp_path / "state"))]
        )

    lp = FakeWriteLaunchpad(on_call=on_call)
    writer, _, filing, _ = _setup(tmp_path, lp)
    writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert seen["getSourcePackage"] == []  # a read: no intent needed yet
    assert seen["createBug"] == [("pending", None, [])]
    assert seen["subscribe"] == [("pending", 3000001, [])]
    assert seen["bug_tasks"] == [("pending", 3000001, ["subscribe:ubuntu-archive"])]


@pytest.mark.parametrize(
    "crash_at, expected",
    [
        ("getSourcePackage", []),  # nothing written: no intent
        ("createBug", [("pending", None, [])]),  # unknown whether the bug exists
        ("subscribe", [("pending", 3000001, [])]),
        ("bug_tasks", [("pending", 3000001, ["subscribe:ubuntu-archive"])]),
    ],
)
def test_a_crash_at_each_step_leaves_what_was_done_on_record(tmp_path, crash_at, expected):
    lp = FakeWriteLaunchpad(fail={crash_at: Crash()})
    writer, store, filing, _ = _setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    state = str(tmp_path / "state")
    assert [(i.state, i.bug, i.steps) for i in _intents(state)] == expected
    assert store.open_own_bug(KEY) is None


def test_a_failed_subscription_is_a_failed_step_and_leaves_the_intent_unfinished(tmp_path):
    lp = FakeWriteLaunchpad(fail={"subscribe": LaunchpadWriteError("503")})
    writer, store, filing, _ = _setup(tmp_path, lp)

    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert (decision.outcome, decision.reason, decision.bug) == (
        "filed",
        "follow-up-failed",
        3000001,
    )
    [intent] = store.intents()
    assert (intent.state, intent.bug, intent.steps) == ("pending", 3000001, [])
    assert store.open_own_bug(KEY) is None


def test_a_failed_create_files_nothing_and_leaves_the_intent_pending(tmp_path):
    lp = FakeWriteLaunchpad(fail={"createBug": LaunchpadWriteError("timeout")})
    writer, store, filing, _ = _setup(tmp_path, lp)

    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert (decision.outcome, decision.reason) == ("report-only", "write-failed")
    assert [(i.state, i.bug) for i in store.intents()] == [("pending", None)]


def test_an_open_own_bug_for_the_key_files_nothing(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, filing, _ = _setup(tmp_path, lp)
    writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    again = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert (again.outcome, again.reason, again.bug) == ("covered", "own-bug", 3000001)
    assert len(lp.bugs_created) == 1
    assert len(store.intents()) == 1


def test_dry_run_never_constructs_the_authenticated_client(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, _, filing, connects = _setup(tmp_path, lp, mode="dry-run")
    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    assert (decision.outcome, decision.reason) == ("would-file", "dry-run")
    assert connects == []
    assert lp.calls == []


def test_a_dry_run_row_in_an_unattended_run_never_constructs_the_client(tmp_path):
    lp = FakeWriteLaunchpad()
    text = AUTOMATIC.replace('"automatic"', '"dry-run"')
    writer, _, filing, connects = _setup(tmp_path, lp, text=text)
    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    assert (decision.outcome, decision.reason) == ("would-file", "dry-run")
    assert connects == []


@pytest.mark.parametrize(
    "crash_after, expected",
    [
        # the bug exists on Launchpad, its number is not on record: recovery
        # (slice 6) finds it by searching
        ("createBug", [("pending", None, [])]),
        ("subscribe", [("pending", 3000001, [])]),
    ],
)
def test_a_crash_after_launchpad_acted_leaves_the_step_unrecorded(tmp_path, crash_after, expected):
    lp = FakeWriteLaunchpad(fail_after={crash_after: Crash()})
    writer, store, filing, _ = _setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    assert len(lp.bugs_created) == 1
    assert [(i.state, i.bug, i.steps) for i in _intents(str(tmp_path / "state"))] == expected
    assert store.open_own_bug(KEY) is None


def test_the_stop_file_appearing_during_the_target_read_stops_the_create(tmp_path):
    def on_call(name, arg):
        if name == "getSourcePackage":
            open(tmp_path / "state" / STOP_FILE, "w").close()

    lp = FakeWriteLaunchpad(on_call=on_call)
    writer, store, filing, _ = _setup(tmp_path, lp)
    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    assert (decision.outcome, decision.reason) == ("would-file", "stopped")
    assert lp.bugs_created == []
    assert store.intents() == []
    assert writer.writes_stopped


def test_failed_target_reads_do_not_use_up_the_cap(tmp_path):
    failures = []

    def on_call(name, arg):
        if name == "getSourcePackage" and len(failures) < 10:
            failures.append(arg)
            raise LaunchpadWriteError("503")

    lp = FakeWriteLaunchpad(on_call=on_call)
    writer, _, filing, _ = _setup(tmp_path, lp)
    outcomes = [
        writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0).outcome
        for _ in range(10)
    ]
    assert outcomes == ["lookup-failed"] * 10
    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    assert decision.outcome == "filed"


def _filings(filing, n):
    """``n`` filings for distinct keys: one blockage start each."""
    return [
        dataclasses.replace(
            filing,
            key=OwnBugKey(KEY.source, KEY.case, START + datetime.timedelta(days=i)),
        )
        for i in range(n)
    ]


def test_an_unattended_run_files_up_to_the_cap_then_holds_back(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, _, filing, _ = _setup(tmp_path, lp)
    outcomes = [
        writer.file_bug("leftover-binary", PROPOSAL, f, current_age=5.0)
        for f in _filings(filing, 11)
    ]
    assert [(d.outcome, d.reason) for d in outcomes] == [("filed", None)] * 10 + [
        ("would-file", "cap-exceeded")
    ]
    assert len(lp.bugs_created) == 10


@pytest.mark.parametrize("mode", ["automatic", "dry-run"])
def test_an_interactive_run_asks_past_the_cap_whatever_the_row_mode(tmp_path, mode):
    lp = FakeWriteLaunchpad()
    prompter = ScriptedPrompter(["y"] * 11)
    writer, _, filing, _ = _setup(
        tmp_path,
        lp,
        mode="interactive",
        text=AUTOMATIC.replace('"automatic"', f'"{mode}"'),
        prompter=prompter,
    )
    outcomes = [
        writer.file_bug("leftover-binary", PROPOSAL, f, current_age=5.0).outcome
        for f in _filings(filing, 11)
    ]
    assert outcomes == ["filed"] * 11
    assert len(lp.bugs_created) == 11
    assert prompter.answers == []


# Slice 10: an FTBFS bug's task is assigned; without the right to assign,
# the same person is subscribed instead (ticket 01).

ASSIGNING = AUTOMATIC.replace("leftover-binary", "ftbfs")
FTBFS_KEY = OwnBugKey(source="hello", case="ftbfs", blockage_start=START)
SPONSORED = FileBugProposal(
    target="ubuntu/+source/hello",
    title="hello 2.0-1 FTBFS on amd64",
    body="body",
    tags=["tenacious", "update-excuse", "ftbfs"],
    subscribers=["nadzeya"],
    assignee="peb",
)


def _ftbfs_filing(filing):
    return dataclasses.replace(filing, key=FTBFS_KEY)


def test_the_task_pmtriage_filed_on_is_assigned_after_the_subscriptions(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, filing, _ = _setup(tmp_path, lp, text=ASSIGNING)

    decision = writer.file_bug("ftbfs", SPONSORED, _ftbfs_filing(filing), current_age=5.0)

    assert (decision.outcome, decision.reason) == ("filed", None)
    [bug] = lp.bugs_created
    assert (bug.assignee, bug.subscribers) == ("~peb", ["~nadzeya"])
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", ["subscribe:nadzeya", "assign:peb"])


def test_an_assignment_launchpad_refuses_subscribes_the_same_person(tmp_path):
    lp = FakeWriteLaunchpad(fail={"assign": RefusedError()})
    writer, store, filing, _ = _setup(tmp_path, lp, text=ASSIGNING)

    decision = writer.file_bug("ftbfs", SPONSORED, _ftbfs_filing(filing), current_age=5.0)

    assert (decision.outcome, decision.reason) == ("filed", None)
    [bug] = lp.bugs_created
    assert (bug.assignee, bug.subscribers) == (None, ["~nadzeya", "~peb"])
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", ["subscribe:nadzeya", "assign-fallback:peb"])


def test_a_refused_assignment_is_logged_on_one_line(tmp_path, caplog):
    lp = FakeWriteLaunchpad(fail={"assign": RefusedError()})
    writer, _, filing, _ = _setup(tmp_path, lp, text=ASSIGNING)

    with caplog.at_level("WARNING", logger="pmtriage.writer"):
        writer.file_bug("ftbfs", SPONSORED, _ftbfs_filing(filing), current_age=5.0)

    [record] = [r for r in caplog.records if "refused" in r.getMessage()]
    assert record.getMessage() == (
        f"bug {lp.bugs_created[0].id}: assigning peb refused "
        f"(401: {RefusedError.MESSAGE}); subscribing instead"
        )


# The assignee may also be a planned subscriber: the two steps are kept apart.
SELF_SPONSORED = SPONSORED.model_copy(update={"subscribers": ["peb"]})


def test_an_assignee_also_subscribed_is_subscribed_then_assigned(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, filing, _ = _setup(tmp_path, lp, text=ASSIGNING)

    decision = writer.file_bug("ftbfs", SELF_SPONSORED, _ftbfs_filing(filing), current_age=5.0)

    assert (decision.outcome, decision.reason) == ("filed", None)
    [bug] = lp.bugs_created
    assert (bug.assignee, bug.subscribers) == ("~peb", ["~peb"])
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", ["subscribe:peb", "assign:peb"])


def test_a_refused_assignment_of_someone_already_subscribed_finishes_the_filing(tmp_path):
    lp = FakeWriteLaunchpad(fail={"assign": RefusedError()})
    writer, store, filing, _ = _setup(tmp_path, lp, text=ASSIGNING)

    decision = writer.file_bug("ftbfs", SELF_SPONSORED, _ftbfs_filing(filing), current_age=5.0)

    assert (decision.outcome, decision.reason) == ("filed", None)
    [bug] = lp.bugs_created
    assert (bug.assignee, bug.subscribers) == (None, ["~peb"])
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", ["subscribe:peb", "assign-fallback:peb"])


def test_a_subscriber_named_twice_is_subscribed_once(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, filing, _ = _setup(tmp_path, lp, text=ASSIGNING)
    twice = SPONSORED.model_copy(update={"subscribers": ["nadzeya", "nadzeya"]})

    decision = writer.file_bug("ftbfs", twice, _ftbfs_filing(filing), current_age=5.0)

    assert (decision.outcome, decision.reason) == ("filed", None)
    [intent] = store.intents()
    assert intent.steps == ["subscribe:nadzeya", "assign:peb"]


def test_an_assignment_that_fails_otherwise_is_a_failed_step(tmp_path):
    lp = FakeWriteLaunchpad(fail={"assign": LaunchpadWriteError("503")})
    writer, store, filing, _ = _setup(tmp_path, lp, text=ASSIGNING)

    decision = writer.file_bug("ftbfs", SPONSORED, _ftbfs_filing(filing), current_age=5.0)

    assert (decision.outcome, decision.reason) == ("filed", "follow-up-failed")
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("pending", ["subscribe:nadzeya"])
    assert lp.bugs_created[0].subscribers == ["~nadzeya"]


def test_an_interactive_filing_says_who_a_yes_assigns(tmp_path):
    lp = FakeWriteLaunchpad()
    prompter = ScriptedPrompter(["y"])
    writer, _, filing, _ = _setup(
        tmp_path, lp, mode="interactive", text=ASSIGNING, prompter=prompter
    )

    writer.file_bug("ftbfs", SPONSORED, _ftbfs_filing(filing), current_age=5.0)

    assert prompter.asked == [
        "File this bug against ubuntu/+source/hello on Launchpad now, subscribing ~nadzeya, "
        "assigning ~peb (or subscribing them if Launchpad refuses)? [y/N] "
    ]
    assert "  assignee: peb\n" in prompter.shown[0]
