"""``--interactive`` and ``--crash-after-create`` on the command line: what
is refused before any work (tickets 05, 10; build plan, slice 7)."""

import os

import pytest

from pmtriage import cli, interactive

from .conftest import FIXTURES

EXCUSES = os.path.join(FIXTURES, "excuses_cruft.yaml")


def _argv(tmp_path, *flags):
    return ["run", "--state-dir", str(tmp_path / "state"), "--excuses", EXCUSES, *flags]


def test_interactive_without_a_terminal_is_refused_before_the_lock(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(interactive, "is_terminal", lambda: False)
    assert cli.main(_argv(tmp_path, "--interactive")) == 2
    assert "--interactive needs a terminal" in capsys.readouterr().err
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize("mode", [[], ["--dry-run"], ["--unattended"]])
def test_crash_after_create_without_interactive_is_refused_before_the_lock(
    tmp_path, capsys, monkeypatch, mode
):
    monkeypatch.setattr(interactive, "is_terminal", lambda: True)
    assert cli.main(_argv(tmp_path, *mode, "--crash-after-create")) == 2
    assert "--crash-after-create needs --interactive" in capsys.readouterr().err
    assert not (tmp_path / "state").exists()


class _Stream:
    def __init__(self, tty):
        self._tty = tty

    def isatty(self):
        return self._tty


@pytest.mark.parametrize(
    ("stdin", "stdout", "expected"),
    [(True, True, True), (True, False, True), (False, True, False)],
)
def test_a_terminal_is_one_on_stdin_whatever_stdout_is(monkeypatch, stdin, stdout, expected):
    """``pmtriage run --interactive | tee log`` is a person at a terminal."""
    monkeypatch.setattr("sys.stdin", _Stream(stdin))
    monkeypatch.setattr("sys.stdout", _Stream(stdout))
    assert interactive.is_terminal() is expected
