"""``--interactive`` runs (tickets 05, 10): every write a policy row names
is shown and waits for ``[y/N]``; each answer is recorded as annotations."""

import datetime
import os

import pytest

from pmtriage import summary
from pmtriage.points.bug_coverage import BugCoverageAnswer, CoveringBug
from pmtriage.writer import STOP_FILE

from .conftest import FIXTURES
from .fakes import (
    ECLIB_START,
    Crash,
    FakeWriteLaunchpad,
    LaunchpadWriteError,
    ScriptedPrompter,
    live_like_reader,
    make_bug,
)
from .test_pipeline import _run, _writer

#: Before the blockage start, no devel task, no version mention: the
#: coverage heuristic answers does-not-cover.
OLD = ECLIB_START - datetime.timedelta(days=300)


@pytest.fixture(autouse=True)
def _local_user(monkeypatch):
    monkeypatch.setenv("LOGNAME", "sebastien")


def _interactive(tmp_path, lp, answers):
    prompter = ScriptedPrompter(answers)
    writer = _writer(tmp_path, mode="interactive", connect=lambda: lp, prompter=prompter)
    return writer, prompter


def _case(store, run_id, source):
    return next(c for c in store.case_evaluations(run_id) if c.source == source)


def test_y_files_once_and_records_right_on_the_case_and_each_does_not_cover(tmp_path):
    lp = FakeWriteLaunchpad()
    old = make_bug(1900001, tags=["leftover-binary"], created=OLD)
    writer, prompter = _interactive(tmp_path, lp, ["y"])

    store, run_id = _run(tmp_path, live_like_reader([old]), packages=["eclib"], writer=writer)

    [bug] = lp.bugs_created
    eclib = _case(store, run_id, "eclib")
    assert (eclib.outcome, eclib.bug) == ("filed", bug.id)
    assert prompter.answers == []
    [answer] = store.answers_for_run(run_id)
    assert answer.answer.verdict == "does-not-cover"
    got = {
        (a.case_evaluation_id, a.answer_id, a.assessment, a.part, a.source, a.who)
        for a in store.annotations(run_id)
    }
    assert got == {
        (eclib.id, None, "right", None, "human-reviewed", "sebastien"),
        (None, answer.id, "right", None, "human-reviewed", "sebastien"),
    }
    assert summary.load(store, run_id).launchpad_writes == 1


def _annotations(store, run_id):
    return [
        (a.case_evaluation_id, a.answer_id, a.assessment, a.part, a.correct_answer, a.note)
        for a in store.annotations(run_id)
    ]


@pytest.mark.parametrize(("key", "part"), [("c", "case"), ("o", "other")])
def test_n_with_case_or_other_lands_wrong_on_the_case_evaluation_and_files_nothing(
    tmp_path, key, part
):
    lp = FakeWriteLaunchpad()
    old = make_bug(1900001, tags=["leftover-binary"], created=OLD)
    writer, prompter = _interactive(tmp_path, lp, ["n", key, "binary still built"])

    store, run_id = _run(tmp_path, live_like_reader([old]), packages=["eclib"], writer=writer)

    assert lp.bugs_created == []
    assert lp.calls == []
    eclib = _case(store, run_id, "eclib")
    assert (eclib.outcome, eclib.reason) == ("would-file", "declined")
    assert eclib.proposal is not None
    assert _annotations(store, run_id) == [
        (eclib.id, None, "wrong", part, None, "binary still built")
    ]
    assert eclib.answered == "no"
    assert summary.load(store, run_id).launchpad_writes == 0


def test_n_with_b_on_a_candidate_marks_its_answer_wrong_with_covers(tmp_path):
    lp = FakeWriteLaunchpad()
    old = make_bug(1900001, tags=["leftover-binary"], created=OLD)
    writer, _ = _interactive(tmp_path, lp, ["n", "b", "#1900001", ""])

    store, run_id = _run(tmp_path, live_like_reader([old]), packages=["eclib"], writer=writer)

    assert lp.bugs_created == []
    [answer] = store.answers_for_run(run_id)
    [(case_id, answer_id, assessment, part, correct, note)] = _annotations(store, run_id)
    assert (case_id, answer_id, assessment, part) == (None, answer.id, "wrong", "coverage")
    assert note is None
    assert correct == BugCoverageAnswer(verdict="covers")


def test_n_with_b_on_a_bug_no_search_found_stores_the_number_on_the_case(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, _ = _interactive(
        tmp_path, lp, ["n", "b", "nope", "\u00b2", "2200001", "filed by hand"]
    )

    store, run_id = _run(tmp_path, live_like_reader(), packages=["eclib"], writer=writer)

    eclib = _case(store, run_id, "eclib")
    assert _annotations(store, run_id) == [
        (eclib.id, None, "wrong", "coverage", CoveringBug(bug=2200001), "filed by hand")
    ]


def test_n_with_b_on_a_closed_linked_bug_stores_the_number_on_the_case(tmp_path, monkeypatch):
    """A closed linked bug is a candidate with no answer: nothing asked it."""
    from pmtriage import facts as facts_module

    real = facts_module.from_excuse

    def with_link(entry):
        f = real(entry)
        return f.model_copy(update={"linked_bugs": [2100009]}) if f.source == "eclib" else f

    monkeypatch.setattr(facts_module, "from_excuse", with_link)
    closed = make_bug(2100009, tags=["leftover-binary"], status="Fix Released")
    lp = FakeWriteLaunchpad()
    writer, _ = _interactive(tmp_path, lp, ["n", "b", "2100009", ""])

    store, run_id = _run(tmp_path, live_like_reader([closed]), packages=["eclib"], writer=writer)

    eclib = _case(store, run_id, "eclib")
    assert store.answers_for_run(run_id) == []
    assert _annotations(store, run_id) == [
        (eclib.id, None, "wrong", "coverage", CoveringBug(bug=2100009), None)
    ]


def test_a_case_with_no_policy_row_is_never_prompted(tmp_path):
    no_row = os.path.join(FIXTURES, "policy_no_cruft.toml")
    lp = FakeWriteLaunchpad()
    prompter = ScriptedPrompter([])
    writer = _writer(tmp_path, no_row, mode="interactive", connect=lambda: lp, prompter=prompter)

    store, run_id = _run(tmp_path, live_like_reader(), writer=writer)

    assert prompter.asked == prompter.shown == []
    cruft = [c for c in store.case_evaluations(run_id) if c.case == "leftover-binary"]
    assert {c.reason for c in cruft if c.outcome != "not-matched"} == {"no-policy-row"}
    assert store.annotations(run_id) == []


def test_the_stop_file_holds_back_the_prompt_and_the_write(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, prompter = _interactive(tmp_path, lp, [])
    (tmp_path / "state" / STOP_FILE).write_text("")

    store, run_id = _run(tmp_path, live_like_reader(), writer=writer)

    assert prompter.asked == prompter.shown == []
    assert lp.calls == []
    assert {(c.outcome, c.reason) for c in store.case_evaluations(run_id) if c.proposal} == {
        ("would-file", "stopped")
    }


def test_the_prompt_shows_the_whole_proposal_and_what_yes_does(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, prompter = _interactive(tmp_path, lp, ["n", "o", ""])

    store, run_id = _run(tmp_path, live_like_reader(), packages=["eclib"], writer=writer)

    proposal = _case(store, run_id, "eclib").proposal
    [shown] = prompter.shown
    for line in proposal.body.splitlines():
        assert line.strip() in shown
    assert proposal.title in shown
    assert ", ".join(proposal.tags) in shown
    assert "ubuntu-archive" in shown
    assert prompter.asked[0] == (
        "File this bug against ubuntu/+source/eclib on Launchpad now, "
        "subscribing ~ubuntu-archive? [y/N] "
    )


def _crash():
    raise Crash()


def _crashed_interactive_run(tmp_path, lp):
    """``--crash-after-create``: ``y`` on eclib, then the process dies once
    Launchpad has returned the new bug."""
    prompter = ScriptedPrompter(["y"])
    writer = _writer(
        tmp_path,
        mode="interactive",
        connect=lambda: lp,
        prompter=prompter,
        crash_after_create=True,
        crash=_crash,
    )
    with pytest.raises(Crash):
        _run(tmp_path, live_like_reader(), packages=["eclib"], writer=writer)
    return writer.store


def test_crash_after_create_leaves_one_bug_and_a_pending_intent_with_no_number(tmp_path):
    lp = FakeWriteLaunchpad()
    store = _crashed_interactive_run(tmp_path, lp)

    [bug] = lp.bugs_created
    assert bug.subscribers == []
    [intent] = store.intents()
    assert (intent.state, intent.bug, intent.steps) == ("pending", None, [])
    # The "y" was committed with the intent before createBug was even
    # called: a crash here never loses it (backlog "Filings a crash left
    # without a case evaluation").
    assert intent.answered == "yes"


def test_the_next_interactive_run_adopts_the_bug_asks_and_finishes_it_once(tmp_path):
    lp = FakeWriteLaunchpad()
    _crashed_interactive_run(tmp_path, lp)
    [bug] = lp.bugs_created
    # y: finish the adopted bug; y: file brial, offered normally
    writer, prompter = _interactive(tmp_path, lp, ["y", "y"])

    store, run_id = _run(tmp_path, live_like_reader(), writer=writer)

    assert f"LP: #{bug.id}" in prompter.shown[0]
    assert "subscribe ~ubuntu-archive" in prompter.shown[0]
    assert bug.subscribers == ["~ubuntu-archive"]
    # once for the adopted bug, once for brial's
    assert lp.calls.count(("subscribe", "~ubuntu-archive")) == 2
    outcomes = {
        c.source: (c.outcome, c.reason, c.bug)
        for c in store.case_evaluations(run_id)
        if c.outcome != "not-matched"
    }
    assert outcomes["eclib"] == ("covered", "own-bug", bug.id)
    assert outcomes["brial"][0] == "filed"
    assert len(lp.bugs_created) == 2
    [r] = store.recoveries(run_id)
    assert (r.outcome, r.bug) == ("adopted", bug.id)
    # Backlog "The run's write count leaves out recovery's writes" (design
    # journal #17): finishing the adopted bug's subscription is a real
    # Launchpad write, same as brial's filing; both count.
    assert store.run(run_id).launchpad_writes == 2
    assert prompter.answers == []


def test_recovery_answered_n_keeps_the_intent_pending_and_writes_nothing(tmp_path):
    lp = FakeWriteLaunchpad()
    _crashed_interactive_run(tmp_path, lp)
    [bug] = lp.bugs_created
    writer, _ = _interactive(tmp_path, lp, ["n"])

    store, run_id = _run(tmp_path, live_like_reader(), packages=["eclib"], writer=writer)

    assert bug.subscribers == []
    [r] = store.recoveries(run_id)
    assert (r.outcome, r.reason, r.bug) == ("blocked", "declined", bug.id)
    [intent] = store.intents()
    assert (intent.state, intent.bug) == ("pending", bug.id)
    eclib = _case(store, run_id, "eclib")
    assert (eclib.outcome, eclib.reason) == ("report-only", "intent-pending")
    assert store.annotations(run_id) == []


def _stop_while_asked(tmp_path, answers):
    """A prompter whose person takes long enough for the stop file to appear."""

    def stop(question):
        (tmp_path / "state" / STOP_FILE).write_text("")

    return ScriptedPrompter(answers, on_ask=stop)


def test_a_stop_file_created_while_the_filing_prompt_waits_holds_back_a_yes(tmp_path):
    lp = FakeWriteLaunchpad()
    prompter = _stop_while_asked(tmp_path, ["y"])
    writer = _writer(tmp_path, mode="interactive", connect=lambda: lp, prompter=prompter)

    store, run_id = _run(tmp_path, live_like_reader(), packages=["eclib"], writer=writer)

    assert lp.bugs_created == []
    eclib = _case(store, run_id, "eclib")
    assert (eclib.outcome, eclib.reason) == ("would-file", "stopped")
    # The person's answer is on record, whatever happened to the write.
    assert eclib.answered == "yes"


def _numbered_pending(tmp_path, lp):
    """An interactive filing whose subscription failed: the intent is
    pending with its bug number and the follow-up left to do."""
    lp._fail["subscribe"] = LaunchpadWriteError("timeout")
    writer, _ = _interactive(tmp_path, lp, ["y"])
    _run(tmp_path, live_like_reader(), packages=["eclib"], writer=writer)
    lp._fail.clear()
    [bug] = lp.bugs_created
    return bug


@pytest.mark.parametrize("path", ["adopted", "numbered"])
def test_a_stop_file_created_while_the_recovery_prompt_waits_holds_back_a_yes(tmp_path, path):
    lp = FakeWriteLaunchpad()
    if path == "adopted":
        _crashed_interactive_run(tmp_path, lp)
        [bug] = lp.bugs_created
    else:
        bug = _numbered_pending(tmp_path, lp)
    calls = len(lp.calls)
    prompter = _stop_while_asked(tmp_path, ["y"])
    writer = _writer(tmp_path, mode="interactive", connect=lambda: lp, prompter=prompter)

    store, run_id = _run(tmp_path, live_like_reader(), packages=["eclib"], writer=writer)

    assert bug.subscribers == []
    assert [c for c in lp.calls[calls:] if c[0] == "subscribe"] == []
    [r] = store.recoveries(run_id)
    assert (r.outcome, r.reason, r.bug) == ("blocked", "stopped", bug.id)
    [intent] = store.intents()
    assert (intent.state, intent.bug) == ("pending", bug.id)


def test_a_yes_shows_the_new_bug_at_once_and_the_summary_names_it(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, prompter = _interactive(tmp_path, lp, ["y"])

    store, run_id = _run(tmp_path, live_like_reader(), packages=["eclib"], writer=writer)

    [bug] = lp.bugs_created
    url = f"https://bugs.launchpad.net/bugs/{bug.id}"
    assert prompter.shown[-1] == f"filed LP: #{bug.id}  {url}"
    text = summary.render(summary.load(store, run_id))
    assert f"filed (LP: #{bug.id}): eclib 20260707-4" in text
    assert f"    {url}" in text
