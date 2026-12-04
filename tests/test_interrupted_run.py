"""A run interrupted by Ctrl-C, or by end of input at a prompt (journal
#35): what was decided stays recorded and the run row says it was
interrupted, with the counts reached so far."""

import random

import pytest

from pmtriage import review, summary
from pmtriage.cases import missing_from_ubuntu
from pmtriage.store import Store

from .fakes import FakeWriteLaunchpad, ScriptedPrompter, live_like_reader, make_bug
from .test_interactive import OLD
from .test_pipeline import NOW, _run, _writer


@pytest.fixture(autouse=True)
def _local_user(monkeypatch):
    monkeypatch.setenv("LOGNAME", "sebastien")


@pytest.mark.parametrize("stop", [KeyboardInterrupt, EOFError])
def test_an_interrupt_at_the_second_prompt_keeps_the_first_answer_and_marks_the_run(
    tmp_path, stop
):
    lp = FakeWriteLaunchpad()
    old = make_bug(1900001, tags=["leftover-binary"], created=OLD)
    # eclib comes first in the excuses: answered yes; brial's prompt is interrupted.
    prompter = ScriptedPrompter(["y", stop()])
    writer = _writer(tmp_path, mode="interactive", connect=lambda: lp, prompter=prompter)

    with pytest.raises(stop):
        _run(tmp_path, live_like_reader([old]), packages=["eclib", "brial"], writer=writer)

    store = Store.open(str(tmp_path / "state"))
    run_id = store.latest_run_id()
    row = store.run(run_id)
    assert (row.finished_at, row.interrupted_at) == (None, NOW)
    # brial has a package row, but its case was never decided.
    assert (row.packages_evaluated, row.launchpad_writes) == (1, 1)
    [eclib] = [
        c
        for c in store.case_evaluations(run_id)
        if (c.source, c.case) == ("eclib", "leftover-binary")
    ]
    [bug] = lp.bugs_created
    assert (eclib.outcome, eclib.bug, eclib.answered) == ("filed", bug.id, "yes")
    [answer] = [a for a in store.answers_for_run(run_id) if a.case_evaluation_id == eclib.id]
    got = {(a.case_evaluation_id, a.answer_id, a.assessment) for a in store.annotations(run_id)}
    assert got == {(eclib.id, None, "right"), (None, answer.id, "right")}


def test_an_interrupt_between_packages_marks_the_run_and_the_summary_says_so(tmp_path):
    reader = live_like_reader()
    read_builds = reader.source_builds

    def ctrl_c_on_brial(source, version, architectures=None):
        if source == "brial":
            raise KeyboardInterrupt
        return read_builds(source, version, architectures)

    reader.source_builds = ctrl_c_on_brial

    with pytest.raises(KeyboardInterrupt):
        _run(tmp_path, reader, packages=["eclib", "brial", "no-such-source"])

    store = Store.open(str(tmp_path / "state"))
    row = store.run(store.latest_run_id())
    assert (row.finished_at, row.interrupted_at) == (None, NOW)
    assert (row.packages_evaluated, row.launchpad_writes) == (1, 0)
    result = summary.load(store)
    assert result.not_in_proposed == []
    assert result.not_reached == ["brial", "no-such-source"]
    text = summary.render(result)
    assert f"interrupted at {NOW.isoformat(' ', 'seconds')}" in text
    assert "did not finish" not in text
    assert "not reached (run interrupted): brial no-such-source" in text


def test_a_package_interrupted_before_its_cases_are_decided_is_never_placed(tmp_path):
    """Its package row exists, its cases were not all decided: it is neither
    'nothing matched' in the summary nor offered by review."""
    lp = FakeWriteLaunchpad()
    prompter = ScriptedPrompter(["y", KeyboardInterrupt()])
    writer = _writer(tmp_path, mode="interactive", connect=lambda: lp, prompter=prompter)
    with pytest.raises(KeyboardInterrupt):
        _run(tmp_path, live_like_reader(), packages=["eclib", "brial"], writer=writer)

    store = Store.open(str(tmp_path / "state"))
    result = summary.load(store)
    assert result.interrupted_during == ["brial"]
    assert [s.source for s in result.sources] == ["eclib"]
    assert "interrupted during: brial" in summary.render(result)
    offered = review.sample(store, result.run_id, ["nothing-matched"], 10, random.Random(0))
    assert "brial" not in {i.source for i in offered}


def test_failed_archive_index_reads_are_recorded_on_an_interrupted_run(tmp_path):
    reader = live_like_reader()
    reader.failed_archive_indexes = lambda: ["amd64", "arm64"]
    read_builds = reader.source_builds

    def ctrl_c_on_brial(source, version, architectures=None):
        if source == "brial":
            raise KeyboardInterrupt
        return read_builds(source, version, architectures)

    reader.source_builds = ctrl_c_on_brial
    with pytest.raises(KeyboardInterrupt):
        _run(tmp_path, reader, packages=["eclib", "brial"])

    store = Store.open(str(tmp_path / "state"))
    failed = store.run(store.latest_run_id()).failed_lookups
    assert failed.count(missing_from_ubuntu.ARCHIVE_INDEX_LOOKUP) == 2
