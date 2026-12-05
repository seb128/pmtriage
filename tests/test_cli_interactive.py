"""``--interactive`` and ``--crash-after-create`` on the command line: what
is refused before any work (tickets 05, 10; build plan, slice 7), and how
an interrupted run ends (journal #35)."""

import os

import pytest

from pmtriage import cli, interactive, run, writer
from pmtriage.store import run_lock

from .conftest import FIXTURES
from .fakes import FakeWriteLaunchpad, live_like_reader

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


STOPPED = (
    "\npmtriage: stopped; answers given are recorded, "
    "a write in progress is finished at the next run\n"
)


def _interrupted(tmp_path, monkeypatch, stop):
    """Flags for a run whose pipeline is interrupted at once."""

    def run_pipeline(**kwargs):
        raise stop()

    monkeypatch.setattr(cli, "LaunchpadReader", live_like_reader)  # never the network
    monkeypatch.setattr(run, "run_pipeline", run_pipeline)
    mapping = tmp_path / "mapping.json"
    mapping.write_text('{"debcrafters-packages": ["eclib"]}')
    return ["--team-mapping", str(mapping)]


@pytest.mark.parametrize("stop", [KeyboardInterrupt, EOFError])
def test_an_interrupted_run_says_it_stopped_safely_and_releases_the_lock(
    tmp_path, capsys, monkeypatch, stop
):
    flags = _interrupted(tmp_path, monkeypatch, stop)

    assert cli.main(_argv(tmp_path, *flags)) == 1

    assert capsys.readouterr().err == STOPPED  # one line, no traceback
    with run_lock(str(tmp_path / "state")):
        pass


def test_an_interactive_run_turns_on_the_ctrl_c_notice(tmp_path, monkeypatch):
    flags = _interrupted(tmp_path, monkeypatch, KeyboardInterrupt)
    monkeypatch.setattr(interactive, "is_terminal", lambda: True)
    made = []

    class Recording(interactive.TerminalPrompter):
        def __init__(self, **kwargs):
            made.append(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(interactive, "TerminalPrompter", Recording)
    # The token check before the first prompt (journal #36): never a real token.
    monkeypatch.setattr(writer, "authenticated_client", lambda path: FakeWriteLaunchpad())

    cli.main(_argv(tmp_path, "--interactive", *flags))

    assert made == [{"stop_notice": True}]
