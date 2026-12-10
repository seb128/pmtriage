"""One run at a time (ticket 03): a run holds an exclusive lock on a file in
the state directory; a second run exits non-zero and logs the skip."""

import os

import pytest

from pmtriage import cli
from pmtriage.store import LockHeldError, Store, run_lock

from .conftest import FIXTURES


def test_a_second_lock_on_the_same_state_dir_is_refused(tmp_path):
    with run_lock(str(tmp_path)):
        with pytest.raises(LockHeldError, match="another run holds the lock"):
            with run_lock(str(tmp_path)):
                pass


def test_the_lock_is_released_when_the_run_ends(tmp_path):
    with run_lock(str(tmp_path)):
        pass
    with run_lock(str(tmp_path)):
        pass


def test_the_lock_is_released_when_the_run_fails(tmp_path):
    with pytest.raises(RuntimeError):
        with run_lock(str(tmp_path)):
            raise RuntimeError("boom")
    with run_lock(str(tmp_path)):
        pass


def test_different_state_dirs_do_not_contend(tmp_path):
    with run_lock(str(tmp_path / "a")):
        with run_lock(str(tmp_path / "b")):
            pass


def test_run_command_skips_when_another_run_holds_the_lock(tmp_path, capsys, monkeypatch):
    def no_launchpad(**kwargs):
        raise AssertionError("a skipped run must not build a Launchpad reader")

    monkeypatch.setattr(cli, "LaunchpadReader", no_launchpad)
    state = str(tmp_path / "state")
    with run_lock(state):
        excuses = os.path.join(FIXTURES, "excuses_cruft.yaml")
        code = cli.main(["run", "--state-dir", state, "--excuses", excuses])
    assert code == 3
    assert "another run holds the lock" in capsys.readouterr().err
    assert Store.open(state).latest_run_id() is None


def test_summary_reads_while_a_run_holds_the_lock(tmp_path, capsys):
    state = str(tmp_path / "state")
    Store.open(state).close()
    with run_lock(state):
        code = cli.main(["summary", "--state-dir", state])
    assert code == 1
    assert "no run recorded yet" in capsys.readouterr().err


def test_tests_never_see_the_real_state_dir(tmp_path):
    from pmtriage.store import default_state_dir

    assert default_state_dir() == str(tmp_path / "isolated-state")


def test_a_blocking_io_error_inside_the_run_is_not_reported_as_a_held_lock(tmp_path):
    with pytest.raises(BlockingIOError):
        with run_lock(str(tmp_path)):
            raise BlockingIOError("from the run body")
