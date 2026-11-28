"""What the writer refuses whatever the policy says (ticket 05)."""

import pytest

from pmtriage.proposals import (
    CloseBugProposal,
    TaskProposal,
    UpdateOtherProposal,
    UpdateOwnProposal,
)
from pmtriage.writer import Update, WriteRefusedError

from .fakes import FakeWriteLaunchpad
from .test_writer_filing import PROPOSAL, START, _setup

OWN = 3000001


def _with_own_bug(tmp_path):
    writer, store, filing, _ = _setup(tmp_path, FakeWriteLaunchpad(first_bug=OWN))
    writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    assert store.own_bug(OWN) is not None
    return writer


def test_close_is_refused_on_a_bug_pmtriage_did_not_file(tmp_path):
    writer = _with_own_bug(tmp_path)
    proposal = CloseBugProposal(
        bug=42, target="ubuntu/+source/hello", status="Fix Released", comment="gone"
    )
    with pytest.raises(WriteRefusedError, match="not an own bug"):
        writer.close_bug("leftover-binary", proposal, run_id=1)


def test_close_is_refused_on_a_task_not_on_record(tmp_path):
    """Only the task pmtriage filed or added is ever changed (ticket 04)."""
    writer = _with_own_bug(tmp_path)
    proposal = CloseBugProposal(
        bug=OWN, target="ubuntu/+source/glibc", status="Fix Released", comment="gone"
    )
    with pytest.raises(WriteRefusedError, match="no task on glibc on record"):
        writer.close_bug("leftover-binary", proposal, run_id=1)


def test_close_is_refused_under_another_case_row(tmp_path):
    writer = _with_own_bug(tmp_path)
    proposal = CloseBugProposal(
        bug=OWN, target="ubuntu/+source/hello", status="Fix Released", comment="gone"
    )
    with pytest.raises(WriteRefusedError, match="filed for leftover-binary"):
        writer.close_bug("ftbfs", proposal, run_id=1)


def test_update_own_is_refused_on_a_bug_pmtriage_did_not_file(tmp_path):
    writer = _with_own_bug(tmp_path)
    update = Update(
        run_id=1, source="hello", version="2.0-1", condition=None, blockage_start=START
    )
    proposal = UpdateOwnProposal(bug=42, shared_key="hello", comment="new version")
    with pytest.raises(WriteRefusedError, match="not an own bug"):
        writer.update_own("leftover-binary", proposal, update, current_age=5.0)


def test_update_own_is_refused_on_an_own_bug_filed_for_another_key(tmp_path):
    """The shared key is checked against the record before any write: a
    wrong bug number never edits another subject's bug."""
    writer = _with_own_bug(tmp_path)
    update = Update(
        run_id=1, source="hello", version="2.0-1", condition=None, blockage_start=START
    )
    proposal = UpdateOwnProposal(bug=OWN, shared_key="python-invoke", comment="joins")
    with pytest.raises(WriteRefusedError, match="not leftover-binary python-invoke"):
        writer.update_own("leftover-binary", proposal, update, current_age=5.0)


@pytest.mark.parametrize("status", ["Fix Released", "Invalid", "Won't Fix", "Expired"])
def test_update_other_never_closes(tmp_path, status):
    writer = _with_own_bug(tmp_path)
    task = TaskProposal.model_construct(
        target="ubuntu/+source/hello", status=status, assignee=None
    )
    update = Update(
        run_id=1, source="hello", version="2.0-1", condition=None, blockage_start=START
    )
    with pytest.raises(WriteRefusedError, match="never closes"):
        writer.update_other(
            "leftover-binary", UpdateOtherProposal(bug=42, add_task=task), update, current_age=5.0
        )


@pytest.mark.parametrize("method", ["file_bug", "close_bug", "update_own", "update_other"])
def test_a_proposal_that_is_a_dict_is_refused(tmp_path, method):
    writer = _with_own_bug(tmp_path)
    args = ({"bug": OWN, "target": "ubuntu/+source/hello"},)
    takes_age = method in ("file_bug", "update_own", "update_other")
    if takes_age:
        args += (None,)
    kwargs = {"current_age": 5.0} if takes_age else {"run_id": 1}
    with pytest.raises(TypeError, match="not dict"):
        getattr(writer, method)("leftover-binary", *args, **kwargs)
