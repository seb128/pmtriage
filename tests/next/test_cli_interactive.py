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
