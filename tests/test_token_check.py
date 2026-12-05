"""The write token checked before the first prompt (journal #36): an
interactive run reads ``lp.me`` once, after the excuses are read; a refused
read stops the run before any prompt, a dry run never touches the token."""

import functools
import os

import pytest

from pmtriage import cli, interactive, run
from pmtriage import writer as writer_mod
from pmtriage.lp_read import LookupFailedError
from pmtriage.store import Store
from pmtriage.writer import TOKEN_REFUSED, Writer, WriterError

from .conftest import FIXTURES
from .fakes import FakeWriteLaunchpad, RefusedError, live_like_reader
from .test_writer_connection import _writer
from .test_writer_filing import PROPOSAL

EXCUSES = os.path.join(FIXTURES, "excuses_cruft.yaml")


class _Account(FakeWriteLaunchpad):
    """A client whose ``me`` raises each of ``failures`` in turn, then reads."""

    def __init__(self, *failures):
        super().__init__()
        self._me_failures = list(failures)
        self.me_reads = 0

    @property
    def me(self):
        self.me_reads += 1
        if self._me_failures:
            raise self._me_failures.pop(0)
        return self.ME

    @me.setter
    def me(self, value):
        pass  # FakeWriteLaunchpad sets it; this fake's is the property


def _expired():
    return _Account(RefusedError())


def test_the_check_names_the_account_and_the_writes_reuse_its_client(tmp_path):
    lp = _Account()
    connects = []
    writer, _, filing = _writer(tmp_path, lambda: connects.append(1) or lp)

    assert writer.check_token() == "~pmtriage-bot"
    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert decision.outcome == "filed"
    assert len(connects) == 1


def test_a_refused_read_of_the_account_is_an_expired_or_revoked_token(tmp_path):
    lp = _expired()
    writer, _, _ = _writer(tmp_path, lambda: lp)

    with pytest.raises(WriterError, match=TOKEN_REFUSED):
        writer.check_token()
    assert lp.me_reads == 1  # a 401 is never retried


def test_a_network_failure_reading_the_account_is_retried(tmp_path):
    lp = _Account(ConnectionResetError(104, "reset"), ConnectionResetError(104, "reset"))
    writer, _, _ = _writer(tmp_path, lambda: lp)

    assert writer.check_token() == "~pmtriage-bot"
    assert lp.me_reads == 3


def test_a_network_failure_that_persists_is_a_failed_lookup(tmp_path):
    lp = _Account(*[ConnectionResetError(104, "reset")] * 3)
    writer, _, _ = _writer(tmp_path, lambda: lp)

    with pytest.raises(LookupFailedError, match="the token's account"):
        writer.check_token()


# On the command line.


def _cli(tmp_path, monkeypatch, lp, mode="--interactive", connect=None):
    """Run ``pmtriage run`` with ``lp`` as the write client; return the exit
    status and what the pipeline saw of the account reads when it started."""
    monkeypatch.setattr(interactive, "is_terminal", lambda: True)
    monkeypatch.setattr(cli, "LaunchpadReader", live_like_reader)  # never the network
    monkeypatch.setattr(cli, "Writer", functools.partial(Writer, sleep=lambda s: None))
    monkeypatch.setattr(writer_mod, "authenticated_client", connect or (lambda path: lp))
    started = []

    def run_pipeline(**kwargs):
        started.append(getattr(lp, "me_reads", None))
        raise KeyboardInterrupt  # the pipeline itself is not under test

    monkeypatch.setattr(run, "run_pipeline", run_pipeline)
    mapping = tmp_path / "mapping.json"
    mapping.write_text('{"debcrafters-packages": ["eclib"]}')
    argv = ["run", "--state-dir", str(tmp_path / "state"), "--excuses", EXCUSES]
    code = cli.main([*argv, "--team-mapping", str(mapping), mode])
    return code, started


def test_an_expired_token_stops_an_interactive_run_before_the_pipeline(
    tmp_path, capsys, monkeypatch
):
    code, started = _cli(tmp_path, monkeypatch, _expired())

    assert code == 1
    assert capsys.readouterr().err == f"pmtriage: {TOKEN_REFUSED}\n"
    assert started == []
    assert Store.open(str(tmp_path / "state")).latest_run_id() is None


def test_an_interactive_run_says_who_it_writes_as_before_the_pipeline(
    tmp_path, capsys, monkeypatch
):
    _, started = _cli(tmp_path, monkeypatch, _Account())

    assert started == [1]
    assert capsys.readouterr().err.startswith("pmtriage: writing as ~pmtriage-bot\n")


def test_an_unreachable_launchpad_does_not_stop_an_interactive_run(
    tmp_path, capsys, monkeypatch
):
    _, started = _cli(tmp_path, monkeypatch, _Account(*[ConnectionResetError(104, "reset")] * 3))

    assert started == [3]
    assert "pmtriage: the Launchpad token is not checked: " in capsys.readouterr().err


def test_a_dry_run_never_touches_the_token(tmp_path, monkeypatch):
    def no_token(path):
        raise AssertionError("a dry run connected the writer")

    _, started = _cli(tmp_path, monkeypatch, None, mode="--dry-run", connect=no_token)

    assert started == [None]
