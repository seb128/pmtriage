"""The writer on new MIR requirement's bugs (slice 13): a filing with a
task on another package, and ``update-other`` on a bug pmtriage did not
file (tickets 01, 03, 05)."""

import datetime
from dataclasses import replace

import pytest
from pydantic import ValidationError

from pmtriage.cases.mir_requirement import MirRequirementCondition
from pmtriage.facts import ComponentMismatch
from pmtriage.proposals import FileBugProposal, TaskProposal, UpdateOtherProposal
from pmtriage.store import OwnBugKey, Store
from pmtriage.writer import STOP_FILE, Filing, Update, Writer, WriteRefusedError

from .fakes import (
    Crash,
    FakeWriteLaunchpad,
    LaunchpadWriteError,
    RefusedError,
    ScriptedPrompter,
    _Person,
    task_link,
)
from .test_recovery import _next_writer
from .test_writer_filing import START, _setup

POLICY = """
schema-version = 1

[cases.mir-requirement]
scope = "all"
wait  = "0h"
file         = { mode = "{file}", cap = 10 }
update-other = { mode = "{update}", cap = 10 }
"""


def _policy(file="automatic", update="automatic"):
    return POLICY.replace("{file}", file).replace("{update}", update)


#: One MIR bug per dependency source: the key is shared (slice 13a).
KEY = OwnBugKey(
    source="paramiko", case="mir-requirement", blockage_start=START, shared="python-invoke"
)
CONDITION = MirRequirementCondition(
    new_version="5.0.0-1",
    dependency_source="python-invoke",
    needs=[
        ComponentMismatch(
            binary="python3-paramiko", dependency="python3-invoke", architectures=["amd64"]
        )
    ],
)
FILING = FileBugProposal(
    target="ubuntu/+source/paramiko",
    title="[MIR] python-invoke",
    body="body",
    tags=["tenacious", "update-excuse", "mir-requirement"],
    subscribers=["ubuntu-mir"],
    assignee="debcrafters-packages",
    other_tasks=[TaskProposal(target="ubuntu/+source/python-invoke", status="Incomplete")],
)
STEPS = [
    "subscribe:ubuntu-mir",
    "assign:debcrafters-packages",
    "add-task:python-invoke",
    "status:python-invoke:Incomplete",
]


def _file_setup(tmp_path, lp, text=None, **kwargs):
    writer, store, filing, connects = _setup(tmp_path, lp, text=text or _policy(), **kwargs)
    filing = Filing(run_id=filing.run_id, key=KEY, version="5.0.0-1", condition=CONDITION)
    return writer, store, filing


def _file(tmp_path, lp, **kwargs):
    writer, store, filing = _file_setup(tmp_path, lp, **kwargs)
    return writer.file_bug("mir-requirement", FILING, filing, current_age=5.0), writer, store


def test_the_bug_is_filed_on_the_blocked_package_with_the_dependency_task_added(tmp_path):
    lp = FakeWriteLaunchpad()
    decision, _, store = _file(tmp_path, lp)

    assert (decision.outcome, decision.reason, decision.bug) == ("filed", None, 3000001)
    [bug] = lp.bugs_created
    assert str(bug._target) == "ubuntu/+source/paramiko"
    assert bug.added == ["ubuntu/+source/python-invoke"]
    own = bug.task("ubuntu/+source/paramiko")
    dependency = bug.task("ubuntu/+source/python-invoke")
    assert (own.status, own.assignee) == ("New", "~debcrafters-packages")
    assert (dependency.status, dependency.assignee) == ("Incomplete", None)
    assert bug.subscribers == ["~ubuntu-mir"]
    own_bug = store.open_own_bug(KEY)
    # The task pmtriage filed on is the blocked package's (ticket 04).
    assert own_bug.task_link == task_link(3000001, "ubuntu/+source/paramiko")
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", STEPS)


def test_the_own_bug_records_each_task_and_which_blocked_package_it_is_for(tmp_path):
    """Per-task records (ticket 04, amended 2026-11-23): the blocked
    package's task with its blockage start, the dependency's blocking
    nothing."""
    decision, _, store = _file(tmp_path, FakeWriteLaunchpad())
    tasks = [(t.package, t.task_link, t.blockage_start) for t in store.open_own_bug(KEY).tasks]
    assert tasks == [
        ("paramiko", task_link(3000001, "ubuntu/+source/paramiko"), START),
        ("python-invoke", task_link(3000001, "ubuntu/+source/python-invoke"), None),
    ]


def _intents(state_dir):
    other = Store.open(state_dir)
    try:
        return other.intents()
    finally:
        other.close()


def test_each_step_is_recorded_once_launchpad_returned_and_not_before(tmp_path):
    seen = []

    def on_call(name, arg):
        if name in ("addTask", "status"):
            seen.append((name, _intents(str(tmp_path / "state"))[0].steps))

    _file(tmp_path, FakeWriteLaunchpad(on_call=on_call))
    assert seen == [("addTask", STEPS[:2]), ("status", STEPS[:3])]


def test_a_refused_assignment_subscribes_the_team_instead(tmp_path):
    lp = FakeWriteLaunchpad(fail={"assign": RefusedError()})
    decision, _, store = _file(tmp_path, lp)
    [bug] = lp.bugs_created
    assert decision.outcome == "filed"
    assert bug.subscribers == ["~ubuntu-mir", "~debcrafters-packages"]
    assert bug.task("ubuntu/+source/paramiko").assignee is None
    assert "assign-fallback:debcrafters-packages" in store.intents()[0].steps


@pytest.mark.parametrize("step", ["addTask", "status"])
def test_a_crash_once_a_step_took_effect_is_finished_by_recovery_without_repeating_it(
    tmp_path, step
):
    lp = FakeWriteLaunchpad(fail_after={step: Crash()})
    writer, store, filing = _file_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("mir-requirement", FILING, filing, current_age=5.0)
    lp._fail_after.clear()
    [bug] = lp.bugs_created
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.bug) == ("finished", 3000001)
    # "addTask" crashed before the status step was even tried: that step
    # still needs a real write. "status" crashed after Launchpad had
    # already taken both steps: recovery recognises each from the bug's own
    # state and sends neither again.
    assert recovery.wrote == (step == "addTask")
    assert bug.added == ["ubuntu/+source/python-invoke"]  # one task, not two
    assert "addTask" not in [name for name, _ in lp.calls[calls_before:]]
    assert bug.task("ubuntu/+source/python-invoke").status == "Incomplete"
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", STEPS)


def test_a_second_package_needing_the_same_dependency_files_nothing_and_joins(tmp_path):
    lp = FakeWriteLaunchpad()
    decision, writer, store = _file(tmp_path, lp)
    assert decision.outcome == "filed"
    other = Filing(
        run_id=store.latest_run_id(),
        key=OwnBugKey(source="python-fabric", case="mir-requirement", blockage_start=START),
        version="3.2-1",
        condition=CONDITION,
    )
    proposal = FILING.model_copy(update={"target": "ubuntu/+source/python-fabric"})
    second = writer.file_bug("mir-requirement", proposal, other, current_age=5.0)
    # The pipeline joins it by update-own instead (slice 13a).
    assert (second.outcome, second.reason, second.bug) == (
        "report-only",
        "joins-own-bug",
        decision.bug,
    )
    assert len(lp.bugs_created) == 1


def test_the_packages_own_mir_bug_from_an_earlier_blockage_covers_a_new_filing(tmp_path):
    # Not closed yet (pmtriage closes nothing before slice 17), and maybe
    # missed by the search: still the one MIR bug for python-invoke, with
    # the package's task on it.
    lp = FakeWriteLaunchpad()
    decision, writer, store = _file(tmp_path, lp)
    later = Filing(
        run_id=store.latest_run_id(),
        key=OwnBugKey(KEY.source, KEY.case, START + datetime.timedelta(days=30)),
        version="5.1.0-1",
        condition=CONDITION,
    )
    second = writer.file_bug("mir-requirement", FILING, later, current_age=5.0)
    assert (second.outcome, second.reason, second.bug) == ("covered", "own-bug", decision.bug)
    assert len(lp.bugs_created) == 1


def test_the_writer_holds_an_update_for_a_package_with_its_own_bug(tmp_path):
    # paramiko has pmtriage's own MIR bug: no task on a human's MIR bug too.
    lp = FakeWriteLaunchpad()
    filed, _, _ = _file(tmp_path, lp)
    bug = _human_mir_bug(lp)
    decision, _, store, _ = _update(tmp_path, lp)
    assert (decision.outcome, decision.reason, decision.bug) == (
        "covered",
        "own-bug",
        filed.bug,
    )
    assert (bug.added, bug.comments) == ([], [])


def test_an_update_held_by_another_packages_filing_names_no_bug_of_its_own(tmp_path):
    # python-fabric would file the MIR bug in this dry run: paramiko's edit
    # of a human's MIR bug is held by it, and that bug is not pmtriage's.
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp, mode="dry-run")
    other = Filing(
        run_id=update.run_id,
        key=OwnBugKey(source="python-fabric", case="mir-requirement", blockage_start=START),
        version="3.2-1",
        condition=CONDITION,
    )
    proposal = FILING.model_copy(update={"target": "ubuntu/+source/python-fabric"})
    filed = writer.file_bug("mir-requirement", proposal, other, current_age=5.0)
    assert (filed.outcome, filed.reason) == ("would-file", "dry-run")

    decision = writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)

    assert (decision.outcome, decision.reason, decision.bug) == (
        "report-only",
        "joins-own-bug",
        None,
    )


def test_recovery_leaves_a_dependency_task_a_human_closed_since_the_crash(tmp_path):
    lp = FakeWriteLaunchpad(fail_after={"addTask": Crash()})
    writer, store, filing = _file_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("mir-requirement", FILING, filing, current_age=5.0)
    lp._fail_after.clear()
    [bug] = lp.bugs_created
    task = bug.task("ubuntu/+source/python-invoke")
    task.status = "Won't Fix"  # the MIR team, meanwhile
    task.lp_save()
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert recovery.outcome == "finished"
    assert task.status == "Won't Fix"
    assert "status" not in [name for name, _ in lp.calls[calls_before:]]
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", STEPS)


@pytest.mark.parametrize("when", ["before-recovery", "while-the-prompt-waits"])
def test_filing_recovery_makes_no_follow_up_once_a_human_closed_the_packages_task(tmp_path, when):
    # A crash after createBug: the MIR team's subscription, the assignment
    # and the dependency's open task are left. A person closed the bug since.
    lp = FakeWriteLaunchpad(fail_after={"createBug": Crash()})
    writer, store, filing = _file_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("mir-requirement", FILING, filing, current_age=5.0)
    lp._fail_after.clear()
    [bug] = lp.bugs_created
    store.set_intent_bug(store.intents()[0].id, bug.id)

    def a_person_closes_it(question=None):
        bug.status = "Won't Fix"  # the task on paramiko

    if when == "before-recovery":
        a_person_closes_it()
    calls_before = len(lp.calls)
    nxt = Writer(
        "interactive",
        writer.policy,
        state_dir=str(tmp_path / "state"),
        team_mapping=None,
        store=store,
        connect=lambda: lp,
        prompter=ScriptedPrompter(["y"], on_ask=a_person_closes_it),
    )

    [recovery] = nxt.recover()

    assert (recovery.outcome, recovery.reason, recovery.bug) == ("finished", "task-closed", bug.id)
    writes = {"subscribe", "assign", "addTask", "status"}
    assert not writes & {name for name, _ in lp.calls[calls_before:]}
    assert (bug.subscribers, bug.added) == ([], [])
    [intent] = store.intents()
    assert intent.state == "done"
    assert store.open_own_bug(KEY).bug == bug.id  # no refiling for the key


def _crashed_after_create(tmp_path):
    lp = FakeWriteLaunchpad(fail_after={"createBug": Crash()})
    writer, store, filing = _file_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("mir-requirement", FILING, filing, current_age=5.0)
    lp._fail_after.clear()
    [bug] = lp.bugs_created
    store.set_intent_bug(store.intents()[0].id, bug.id)
    return lp, writer, store, bug


def test_filing_recovery_with_no_task_on_the_package_writes_nothing(tmp_path):
    # A person moved the task to another package since the crash.
    lp, writer, store, bug = _crashed_after_create(tmp_path)
    bug._target = "ubuntu/+source/python-paramiko"
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason, recovery.bug) == ("blocked", "no-own-task", bug.id)
    writes = {"subscribe", "assign", "addTask", "status"}
    assert not writes & {name for name, _ in lp.calls[calls_before:]}
    assert store.intents()[0].state == "pending"


def test_filing_recovery_declined_does_not_connect(tmp_path):
    lp, writer, store, bug = _crashed_after_create(tmp_path)
    connects = []

    def connect():
        connects.append(1)
        return lp

    nxt = Writer(
        "interactive",
        writer.policy,
        state_dir=str(tmp_path / "state"),
        team_mapping=None,
        store=store,
        connect=connect,
        prompter=ScriptedPrompter(["n"]),
    )

    [recovery] = nxt.recover()

    assert (recovery.outcome, recovery.reason) == ("blocked", "declined")
    assert connects == []


def test_a_crash_before_the_dependency_task_is_adopted_from_the_blocked_package(tmp_path):
    lp = FakeWriteLaunchpad(fail_after={"createBug": Crash()})
    writer, store, filing = _file_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.file_bug("mir-requirement", FILING, filing, current_age=5.0)
    lp._fail_after.clear()

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.bug) == ("adopted", 3000001)
    [bug] = lp.bugs_created
    assert bug.added == ["ubuntu/+source/python-invoke"]
    assert store.open_own_bug(KEY).bug == 3000001


def test_recovery_adopts_a_bug_filed_on_a_target_other_than_the_keys_source(tmp_path):
    """The bug is searched where it was created: the proposal's target,
    which a shared bug need not have on the key's source (slice 13a)."""
    lp = FakeWriteLaunchpad(fail_after={"createBug": Crash()})
    writer, store, filing = _file_setup(tmp_path, lp)
    on_dependency = FILING.model_copy(
        update={"target": "ubuntu/+source/python-invoke", "other_tasks": [], "assignee": None}
    )
    with pytest.raises(Crash):
        writer.file_bug("mir-requirement", on_dependency, filing, current_age=5.0)
    lp._fail_after.clear()

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.bug) == ("adopted", 3000001)
    assert store.open_own_bug(KEY).task_link == task_link(3000001, "ubuntu/+source/python-invoke")


# --- update-other: an existing MIR bug pmtriage did not file --------------

HUMAN = _Person("~mir-reviewer")
MIR_BUG = 2138736
UPDATE = UpdateOtherProposal(
    bug=MIR_BUG,
    add_task=TaskProposal(target="ubuntu/+source/paramiko", assignee="debcrafters-packages"),
    add_tags=["tenacious", "update-excuse"],
    comment="paramiko 5.0.0-1 in tenacious-proposed now needs python-invoke in main.",
    open_task="ubuntu/+source/python-invoke",
)
UPDATE_STEPS = [
    "add-task:paramiko",
    "assign:paramiko:debcrafters-packages",
    "tags",
    "comment",
]


def _human_mir_bug(lp, tags=("tenacious",)):
    lp._next_bug = MIR_BUG
    bug = lp.add_bug(
        "python-invoke",
        created=START,
        owner=HUMAN,
        title="[MIR] python-invoke (paramiko dependency)",
        tags=tags,
    )
    bug.status = "In Progress"
    return bug


def _update_setup(tmp_path, lp, text=None, **kwargs):
    writer, store, filing, connects = _setup(tmp_path, lp, text=text or _policy(), **kwargs)
    update = Update(
        run_id=filing.run_id,
        source="paramiko",
        version="5.0.0-1",
        condition=CONDITION,
        blockage_start=START,
    )
    return writer, store, update, connects


def _update(tmp_path, lp, proposal=UPDATE, **kwargs):
    writer, store, update, connects = _update_setup(tmp_path, lp, **kwargs)
    decision = writer.update_other("mir-requirement", proposal, update, current_age=5.0)
    return decision, writer, store, connects


def test_an_automatic_update_adds_the_task_the_missing_tags_and_the_comment(tmp_path):
    lp = FakeWriteLaunchpad()
    bug = _human_mir_bug(lp)
    decision, _, store, _ = _update(tmp_path, lp, text=_policy(file="dry-run"))

    assert (decision.outcome, decision.reason, decision.bug) == ("updated", None, MIR_BUG)
    assert bug.added == ["ubuntu/+source/paramiko"]
    assert bug.task("ubuntu/+source/paramiko").assignee == "~debcrafters-packages"
    assert bug.saved_tags == ["tenacious", "update-excuse"]  # tenacious not twice
    assert bug.comments == [UPDATE.comment]
    assert bug.status == "In Progress"  # the MIR task is not touched
    [intent] = store.intents()
    assert (intent.kind, intent.state, intent.bug, intent.steps) == (
        "update-other",
        "done",
        MIR_BUG,
        UPDATE_STEPS,
    )
    assert store.own_bug(MIR_BUG) is None  # still not pmtriage's bug


def test_update_other_in_dry_run_while_file_is_automatic_writes_nothing(tmp_path):
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    decision, _, store, connects = _update(tmp_path, lp, text=_policy(update="dry-run"))
    assert (decision.outcome, decision.reason, decision.bug) == (
        "would-update",
        "dry-run",
        MIR_BUG,
    )
    assert (connects, store.intents()) == ([], [])


def test_an_update_other_row_missing_is_report_only(tmp_path):
    text = _policy().replace('update-other = { mode = "automatic", cap = 10 }\n', "")
    decision, *_ = _update(tmp_path, FakeWriteLaunchpad(), text=text)
    assert (decision.outcome, decision.reason) == ("report-only", "no-policy-row")


def test_the_stop_file_holds_the_update_back(tmp_path):
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    writer, store, update, connects = _update_setup(tmp_path, lp)
    (tmp_path / "state" / STOP_FILE).write_text("")
    decision = writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    assert (decision.outcome, decision.reason) == ("would-update", "stopped")
    assert (connects, store.intents()) == ([], [])


def test_the_cap_counts_updates_apart_from_filings(tmp_path):
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    writer, _, update, _ = _update_setup(tmp_path, lp, text=_policy(update="dry-run"))
    writer.counts[("mir-requirement", "file")] = 10
    decision = writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    assert decision.reason == "dry-run"
    writer.counts[("mir-requirement", "update-other")] = 10
    decision = writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    assert decision.reason == "cap-exceeded"


def test_each_update_step_is_recorded_once_launchpad_returned_and_not_before(tmp_path):
    seen = []

    def on_call(name, arg):
        if name in ("addTask", "assign", "tags", "comment"):
            [intent] = _intents(str(tmp_path / "state"))
            seen.append((name, intent.state, intent.steps))

    lp = FakeWriteLaunchpad(on_call=on_call)
    _human_mir_bug(lp)
    _update(tmp_path, lp)
    assert seen == [
        ("addTask", "pending", []),
        ("assign", "pending", UPDATE_STEPS[:1]),
        ("tags", "pending", UPDATE_STEPS[:2]),
        ("comment", "pending", UPDATE_STEPS[:3]),
    ]


def test_a_bug_that_gained_the_package_task_since_the_evaluation_is_left_alone(tmp_path):
    lp = FakeWriteLaunchpad()
    bug = _human_mir_bug(lp)
    bug.tasks_after = ["ubuntu/+source/paramiko"]  # a human, meanwhile
    writer, store, update, _ = _update_setup(tmp_path, lp)
    update = replace(update, covered_reason="the-case-reason")
    decision = writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    assert (decision.outcome, decision.reason, decision.bug) == (
        "covered",
        "the-case-reason",
        MIR_BUG,
    )
    assert (bug.comments, store.intents()) == ([], [])


def test_a_bug_whose_package_task_was_closed_since_is_report_only(tmp_path):
    lp = FakeWriteLaunchpad()
    bug = _human_mir_bug(lp)
    bug.tasks_after = ["ubuntu/+source/paramiko"]
    bug.task("ubuntu/+source/paramiko").status = "Won't Fix"
    decision, _, store, _ = _update(tmp_path, lp)
    assert (decision.outcome, decision.reason) == ("report-only", "task-closed")
    assert (bug.comments, store.intents()) == ([], [])


@pytest.mark.parametrize("package_task", [False, True])
def test_a_mir_task_closed_since_the_evaluation_is_left_alone(tmp_path, package_task):
    # An interactive prompt may wait for hours between the two. A closed
    # MIR bug covers nothing, even with an open task on the package.
    lp = FakeWriteLaunchpad()
    bug = _human_mir_bug(lp)
    bug.status = "Won't Fix"  # the MIR task, on python-invoke
    if package_task:
        bug.tasks_after = ["ubuntu/+source/paramiko"]
    decision, _, store, _ = _update(tmp_path, lp)
    assert (decision.outcome, decision.reason, decision.bug) == (
        "report-only",
        "bug-closed",
        MIR_BUG,
    )
    assert (bug.comments, store.intents()) == ([], [])


def test_a_failed_read_of_the_bugs_tasks_is_a_failed_lookup_before_any_write(tmp_path):
    lp = FakeWriteLaunchpad(fail={"bug_tasks": LaunchpadWriteError("404")})
    bug = _human_mir_bug(lp)
    decision, _, store, _ = _update(tmp_path, lp)
    assert (decision.outcome, decision.failed_lookup) == ("lookup-failed", "write-target")
    assert (bug.added, bug.comments, store.intents()) == ([], [], [])


def test_recovery_with_a_failed_read_of_the_bugs_tasks_is_blocked(tmp_path):
    lp = FakeWriteLaunchpad(fail_after={"addTask": Crash()})
    _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    lp._fail_after.clear()
    lp._fail["bug_tasks"] = LaunchpadWriteError("404")

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("blocked", "bug-read-failed")
    assert store.intents()[0].state == "pending"


def test_tags_added_since_the_evaluation_are_not_saved_again(tmp_path):
    lp = FakeWriteLaunchpad()
    bug = _human_mir_bug(lp, tags=("tenacious", "update-excuse"))
    _, _, store, _ = _update(tmp_path, lp)
    assert "tags" not in [name for name, _ in lp.calls]
    assert store.intents()[0].steps == UPDATE_STEPS
    assert bug.saved_tags == ["tenacious", "update-excuse"]


def test_a_pending_update_of_the_bug_for_the_package_holds_a_second_one(tmp_path):
    lp = FakeWriteLaunchpad(fail={"comment": LaunchpadWriteError("503")})
    _human_mir_bug(lp)
    decision, writer, store, _ = _update(tmp_path, lp)
    assert (decision.outcome, decision.reason) == ("updated", "follow-up-failed")
    lp._fail.clear()
    _, _, update, _ = _update_setup(tmp_path, lp)
    again = writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    assert (again.outcome, again.reason, again.bug) == ("report-only", "intent-pending", MIR_BUG)
    assert len(store.intents()) == 1


def test_update_other_is_refused_on_a_bug_pmtriage_filed(tmp_path):
    lp = FakeWriteLaunchpad()
    _, writer, store = _file(tmp_path, lp)
    own = UPDATE.model_copy(update={"bug": 3000001})
    _, _, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(WriteRefusedError, match="pmtriage's own"):
        writer.update_other("mir-requirement", own, update, current_age=5.0)


def test_update_other_is_refused_on_a_bug_known_only_from_a_pending_filing(tmp_path):
    lp = FakeWriteLaunchpad(fail={"subscribe": LaunchpadWriteError("503")})
    _, writer, store = _file(tmp_path, lp)
    assert store.own_bug(3000001) is None and store.intents()[0].bug == 3000001
    _, _, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(WriteRefusedError, match="pmtriage's own"):
        writer.update_other(
            "mir-requirement", UPDATE.model_copy(update={"bug": 3000001}), update, current_age=5.0
        )


@pytest.mark.parametrize("step", ["addTask", "assign", "tags", "comment"])
def test_a_crash_once_an_update_step_took_effect_is_never_repeated_by_recovery(tmp_path, step):
    lp = FakeWriteLaunchpad(fail_after={step: Crash()})
    bug = _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    lp._fail_after.clear()
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.bug, recovery.key) == ("finished", MIR_BUG, None)
    # Every step before the one that crashed went through normally; "comment"
    # is the last of the four, so when it crashes there, every step Launchpad
    # needed was already taken, and recovery recognises each with no new
    # write. Any earlier crash still leaves later steps genuinely unwritten.
    assert recovery.wrote == (step != "comment")
    assert bug.added == ["ubuntu/+source/paramiko"]
    assert bug.comments == [UPDATE.comment]  # once
    assert bug.saved_tags == ["tenacious", "update-excuse"]
    assert bug.task("ubuntu/+source/paramiko").assignee == "~debcrafters-packages"
    redone = [name for name, _ in lp.calls[calls_before:]]
    assert step not in redone
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", UPDATE_STEPS)


@pytest.mark.parametrize(
    "closed, reason",
    [("ubuntu/+source/paramiko", "task-closed"), ("ubuntu/+source/python-invoke", "bug-closed")],
)
def test_recovery_makes_no_edit_once_a_human_closed_a_task_since_the_crash(
    tmp_path, closed, reason
):
    lp = FakeWriteLaunchpad(fail_after={"addTask": Crash()})
    bug = _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    lp._fail_after.clear()
    task = bug.task(closed)
    task.status = "Won't Fix"
    task.lp_save()
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert (recovery.outcome, recovery.reason) == ("finished", reason)
    redone = [name for name, _ in lp.calls[calls_before:]]
    assert not {"assign", "tags", "comment"} & set(redone)
    assert bug.comments == []
    # The task was added, the crash came before its step was recorded.
    [intent] = store.intents()
    assert (intent.state, intent.steps) == ("done", [])


def test_recovery_keeps_an_assignee_a_human_set_since_the_crash(tmp_path):
    lp = FakeWriteLaunchpad(fail_after={"addTask": Crash()})
    bug = _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    lp._fail_after.clear()
    task = bug.task("ubuntu/+source/paramiko")
    task.assignee = "~someone-else"
    task.lp_save()
    calls_before = len(lp.calls)

    [recovery] = _next_writer(writer, lp).recover()

    assert recovery.outcome == "finished"
    assert task.assignee == "~someone-else"
    assert "assign" not in [name for name, _ in lp.calls[calls_before:]]
    # The team still hears of it, as when Launchpad refuses the assignment.
    assert "~debcrafters-packages" in bug.subscribers
    [intent] = store.intents()
    assert "assign-fallback:paramiko:debcrafters-packages" in intent.steps


def test_a_comment_by_someone_else_does_not_count_as_ours(tmp_path):
    lp = FakeWriteLaunchpad(fail={"comment": Crash()})
    bug = _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    lp._fail.clear()
    bug.messages.append(type(bug.messages[0])(HUMAN, lp.now, UPDATE.comment))

    list(_next_writer(writer, lp).recover())

    assert bug.comments == [UPDATE.comment, UPDATE.comment]


def test_recovery_of_an_update_in_dry_run_writes_nothing(tmp_path):
    lp = FakeWriteLaunchpad(fail={"comment": Crash()})
    _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    lp._fail.clear()
    calls_before = len(lp.calls)
    [recovery] = _next_writer(writer, lp, mode="dry-run").recover()
    assert (recovery.outcome, recovery.reason) == ("blocked", "dry-run")
    assert lp.calls[calls_before:] == []


def test_a_task_status_that_closes_cannot_be_proposed_or_written(tmp_path):
    with pytest.raises(ValidationError):
        TaskProposal(target="ubuntu/+source/paramiko", status="Won't Fix")
    sneaky = UPDATE.model_copy(
        update={
            "add_task": TaskProposal.model_construct(
                target="ubuntu/+source/paramiko", status="Won't Fix", assignee=None
            )
        }
    )
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    writer, _, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(WriteRefusedError, match="never closes"):
        writer.update_other("mir-requirement", sneaky, update, current_age=5.0)


# --- interactive -----------------------------------------------------------


def _interactive_update(tmp_path, answers, on_ask=None, lp=None):
    lp = lp or FakeWriteLaunchpad()
    bug = _human_mir_bug(lp)
    prompter = ScriptedPrompter(answers, on_ask=on_ask)
    writer, store, update, _ = _update_setup(tmp_path, lp, mode="interactive", prompter=prompter)
    decision = writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    return decision, bug, prompter, store


def test_an_interactive_update_shows_every_edit_and_y_writes_it_once(tmp_path):
    decision, bug, prompter, _ = _interactive_update(tmp_path, ["y"])
    assert (decision.outcome, decision.response.assessment) == ("updated", "right")
    shown = prompter.shown[0]
    assert f"update LP: #{MIR_BUG}" in shown
    assert "add a task on paramiko" in shown
    assert "assign ~debcrafters-packages on paramiko" in shown
    assert "add tags tenacious update-excuse" in shown
    assert UPDATE.comment in shown
    assert prompter.asked == [
        f"Write this on bug #{MIR_BUG}, which pmtriage did not file, now? [y/N] "
    ]
    assert bug.comments == [UPDATE.comment]


def test_an_interactive_no_writes_nothing_and_says_what_was_wrong(tmp_path):
    decision, bug, _, store = _interactive_update(tmp_path, ["n", "o", "wrong bug"])
    assert (decision.outcome, decision.reason, decision.bug) == (
        "would-update",
        "declined",
        MIR_BUG,
    )
    assert (decision.response.assessment, decision.response.part) == ("wrong", "other")
    assert (bug.added, bug.comments, store.intents()) == ([], [], [])


def test_the_stop_file_appearing_while_the_prompt_waits_holds_the_update(tmp_path):
    def on_ask(question):
        (tmp_path / "state" / STOP_FILE).write_text("")

    decision, bug, _, store = _interactive_update(tmp_path, ["y"], on_ask=on_ask)
    assert (decision.outcome, decision.reason) == ("would-update", "stopped")
    assert (bug.comments, store.intents()) == ([], [])


def test_an_interactive_filing_shows_the_dependency_task(tmp_path):
    prompter = ScriptedPrompter(["y"])
    lp = FakeWriteLaunchpad()
    writer, _, filing = _file_setup(tmp_path, lp, mode="interactive", prompter=prompter)
    writer.file_bug("mir-requirement", FILING, filing, current_age=5.0)
    assert (
        "also affects: ubuntu/+source/python-invoke, set Incomplete, unassigned"
        in prompter.shown[0]
    )
    assert "adding a task on ubuntu/+source/python-invoke set Incomplete" in prompter.asked[0]


@pytest.mark.parametrize(
    "closed, reason",
    [("ubuntu/+source/python-invoke", "bug-closed"), ("ubuntu/+source/paramiko", "task-closed")],
)
def test_a_task_closed_while_the_recovery_prompt_waits_stops_the_update(tmp_path, closed, reason):
    lp = FakeWriteLaunchpad(fail={"comment": Crash()})
    bug = _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    lp._fail.clear()

    def a_reviewer_closes_it(question):
        task = bug.task(closed)
        task.status = "Won't Fix"
        task.lp_save()

    nxt = Writer(
        "interactive",
        writer.policy,
        state_dir=str(tmp_path / "state"),
        team_mapping=None,
        store=store,
        connect=lambda: lp,
        prompter=ScriptedPrompter(["y"], on_ask=a_reviewer_closes_it),
    )

    [recovery] = nxt.recover()

    # The "y" answered what was shown before the close: the bug is read after it.
    assert (recovery.outcome, recovery.reason) == ("finished", reason)
    assert bug.comments == []
    assert store.intents()[0].state == "done"


def test_an_interactive_recovery_of_an_update_asks_first(tmp_path):
    lp = FakeWriteLaunchpad(fail={"comment": Crash()})
    bug = _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    lp._fail.clear()
    prompter = ScriptedPrompter(["n"])
    nxt = Writer(
        "interactive",
        writer.policy,
        state_dir=str(tmp_path / "state"),
        team_mapping=None,
        store=store,
        connect=lambda: lp,
        prompter=prompter,
    )

    [recovery] = nxt.recover()

    assert (recovery.outcome, recovery.reason) == ("blocked", "declined")
    assert "left to do: comment" in prompter.shown[0]
    assert bug.comments == []


@pytest.mark.parametrize("mode", ["automatic", "interactive"])
def test_the_stop_file_appearing_during_the_recovery_read_stops_the_update(tmp_path, mode):
    lp = FakeWriteLaunchpad(fail={"comment": Crash()})
    bug = _human_mir_bug(lp)
    writer, store, update, _ = _update_setup(tmp_path, lp)
    with pytest.raises(Crash):
        writer.update_other("mir-requirement", UPDATE, update, current_age=5.0)
    lp._fail.clear()

    def on_call(name, arg):
        if name == "bug":
            open(tmp_path / "state" / STOP_FILE, "w").close()

    lp._on_call = on_call
    nxt = Writer(
        mode,
        writer.policy,
        state_dir=str(tmp_path / "state"),
        team_mapping=None,
        store=store,
        connect=lambda: lp,
        prompter=ScriptedPrompter(["y"]) if mode == "interactive" else None,
    )

    [recovery] = nxt.recover()

    assert (recovery.outcome, recovery.reason) == ("blocked", "stopped")
    assert bug.comments == []
    assert store.intents()[0].state == "pending"
    assert nxt.writes_stopped
