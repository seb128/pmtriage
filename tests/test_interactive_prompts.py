"""The prompt primitives of an interactive run: only a key pressed after a
question shows answers it, ``[y/N]`` takes only its own answers, and a
slip at ``[y/N]`` can be taken back from "What was wrong?"."""

import termios

import pytest

from pmtriage import interactive
from pmtriage.annotations import ProposalResponse
from pmtriage.interactive import TerminalPrompter, ask_proposal, confirmed

from .fakes import ScriptedPrompter

Q = "File this? [y/N] "


@pytest.fixture
def terminal(monkeypatch):
    """A terminal on stdin; records each flush and each question, in order."""
    events = []
    monkeypatch.setattr(interactive.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(
        interactive.termios, "tcflush", lambda fd, how: events.append(("flush", how))
    )

    def fake_input(question):
        events.append(("ask", question))
        return "y"

    monkeypatch.setattr("builtins.input", fake_input)
    return events


def test_keys_typed_ahead_are_discarded_before_each_question(terminal):
    TerminalPrompter().ask(Q)

    assert terminal == [("flush", termios.TCIFLUSH), ("ask", Q)]


def test_nothing_is_flushed_when_stdin_is_piped(terminal, monkeypatch):
    monkeypatch.setattr(interactive.sys.stdin, "isatty", lambda: False, raising=False)

    TerminalPrompter().ask(Q)

    assert terminal == [("ask", Q)]


def test_a_run_says_once_before_its_first_prompt_that_ctrl_c_stops_it_safely(terminal, capsys):
    prompter = TerminalPrompter(stop_notice=True)
    prompter.show("proposal 1")
    prompter.ask(Q)
    prompter.show("proposal 2")
    prompter.ask(Q)

    out = capsys.readouterr().out
    assert out.startswith(f"{interactive.STOP_NOTICE}\nproposal 1\n")
    assert out.count(interactive.STOP_NOTICE) == 1
    assert "Ctrl-C" in interactive.STOP_NOTICE


def test_review_prompts_carry_no_run_notice(terminal, capsys):
    """``pmtriage review`` builds the same prompter, without the notice."""
    prompter = TerminalPrompter()
    prompter.show("item")
    prompter.ask(Q)

    assert capsys.readouterr().out == "item\n"


@pytest.mark.parametrize(
    ("given", "yes"), [("y", True), ("YES", True), ("n", False), ("no", False), ("", False)]
)
def test_y_n_takes_its_own_answers(given, yes):
    prompter = ScriptedPrompter([given])

    assert confirmed(prompter, Q) is yes
    assert prompter.asked == [Q]


def test_anything_else_at_y_n_asks_again():
    prompter = ScriptedPrompter(["yy", "ok", "y"])

    assert confirmed(prompter, Q) is True
    assert prompter.asked == [Q, Q, Q]


def test_r_at_what_was_wrong_asks_y_n_again_and_a_y_then_is_right():
    prompter = ScriptedPrompter(["", "r", "y"])

    got = ask_proposal(prompter, "the proposal", Q)

    assert got == ProposalResponse(assessment="right")
    assert prompter.asked[0] == Q
    assert "[r]e-ask" in prompter.asked[1]
    assert prompter.asked[2] == Q


def test_r_then_n_asks_what_was_wrong_again():
    prompter = ScriptedPrompter(["n", "r", "n", "o", "slip"])

    got = ask_proposal(prompter, "the proposal", Q)

    assert got == ProposalResponse(assessment="wrong", part="other", note="slip")
    assert prompter.asked[2] == Q
    assert prompter.asked[3].startswith("What was wrong?")
