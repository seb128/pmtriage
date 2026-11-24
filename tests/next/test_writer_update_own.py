"""``update-own``: a later blocked package joins a bug pmtriage filed for
the same shared key, with its own task and a one-line comment (tickets
04, 05; slice 13a)."""

import datetime

from pmtriage.proposals import TaskProposal, UpdateOwnProposal
from pmtriage.writer import Update

from .fakes import FakeWriteLaunchpad, task_link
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
