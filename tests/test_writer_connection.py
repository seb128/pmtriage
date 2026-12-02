"""A failed write connection (slice 18a, run 67): connecting with the write
credential is retried as a read; a connection that still fails makes that
write ``lookup-failed`` (``write-target``) and the run goes on. A refused
token still stops the run."""

import pytest

from pmtriage import policy
from pmtriage.writer import Writer, WriterError

from .fakes import FakeWriteLaunchpad, RefusedError, ScriptedPrompter
from .test_writer_filing import AUTOMATIC, NOW, PROPOSAL, _setup


def _reset():
    return ConnectionResetError(104, "Connection reset by peer")


def _flaky(lp, failures):
    """A connect that fails ``failures`` times, then returns ``lp``."""
    attempts = []

    def connect():
        attempts.append(1)
        if len(attempts) <= failures:
            raise _reset()
        return lp

    return connect, attempts


def _writer(tmp_path, connect, mode="unattended", **kwargs):
    _, store, filing, _ = _setup(tmp_path, lp=None, mode=mode)
    path = tmp_path / "policy.toml"
    path.write_text(AUTOMATIC)
    writer = Writer(
        mode,
        policy.load(str(path)),
        state_dir=str(tmp_path / "state"),
        team_mapping=None,
        store=store,
        connect=connect,
        now=lambda: NOW,
        sleep=lambda s: None,
        **kwargs,
    )
    return writer, store, filing


def test_a_reset_connection_is_retried_and_the_write_made(tmp_path):
    lp = FakeWriteLaunchpad()
    connect, attempts = _flaky(lp, failures=2)
    writer, _, filing = _writer(tmp_path, connect)

    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert (decision.outcome, decision.bug) == ("filed", 3000001)
    assert len(attempts) == 3


def test_a_connection_that_still_fails_is_a_failed_lookup_and_the_next_write_tries_again(tmp_path):
    lp = FakeWriteLaunchpad()
    connect, attempts = _flaky(lp, failures=3)
    writer, store, filing = _writer(tmp_path, connect)

    first = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert (first.outcome, first.reason, first.failed_lookup) == (
        "lookup-failed",
        None,
        "write-target",
    )
    assert store.intents() == []
    assert len(attempts) == 3

    second = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert (second.outcome, second.bug) == ("filed", 3000001)
    assert len(attempts) == 4


def test_a_refused_token_still_stops_the_run(tmp_path):
    def refused():
        raise RefusedError()

    writer, store, filing = _writer(tmp_path, refused)

    with pytest.raises(WriterError, match="401"):
        writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    assert store.intents() == []


def test_a_yes_stays_recorded_when_the_close_cannot_connect(tmp_path):
    from .test_writer_close import CLOSE, OWN, _filed

    lp = FakeWriteLaunchpad()
    filed, store, run_id = _filed(tmp_path, lp, mode="interactive", prompter=ScriptedPrompter([]))
    connect, _ = _flaky(lp, failures=3)
    writer = Writer(
        "interactive",
        filed.policy,
        state_dir=str(tmp_path / "state"),
        team_mapping=None,
        store=store,
        connect=connect,
        now=lambda: NOW,
        prompter=ScriptedPrompter(["y"]),
        sleep=lambda s: None,
    )

    decision = writer.close_bug("leftover-binary", CLOSE, run_id=run_id)

    assert (decision.outcome, decision.failed_lookup) == ("lookup-failed", "write-target")
    assert decision.response is not None and decision.response.assessment == "right"
    assert store.own_bug(OWN).tasks[0].closed_at is None
    assert [i for i in store.intents() if i.kind == "close"] == []


def _next(writer, store, connect, **kwargs):
    return Writer(
        "unattended",
        writer.policy,
        state_dir=str(writer.stop_path.rsplit("/", 1)[0]),
        team_mapping=None,
        store=store,
        connect=connect,
        now=lambda: NOW,
        sleep=lambda s: None,
        **kwargs,
    )


def test_an_update_comment_that_cannot_connect_is_a_failed_lookup(tmp_path):
    from .test_writer_update_comment import _comment, _filed, _update

    lp = FakeWriteLaunchpad()
    filed, store, run_id = _filed(tmp_path, lp)
    connect, _ = _flaky(lp, failures=3)
    writer = _next(filed, store, connect)

    decision = writer.comment_own("leftover-binary", _comment(), _update(run_id))

    assert (decision.outcome, decision.failed_lookup) == ("lookup-failed", "write-target")
    assert store.pending_updates() == []


def test_recovery_that_cannot_connect_leaves_the_intent_blocked(tmp_path):
    from .fakes import Crash
    from .test_writer_update_comment import _comment, _filed, _update

    lp = FakeWriteLaunchpad()
    filed, store, run_id = _filed(tmp_path, lp)
    lp._fail_after["comment"] = Crash()
    with pytest.raises(Crash):
        filed.comment_own("leftover-binary", _comment(), _update(run_id))
    connect, _ = _flaky(lp, failures=3)
    writer = _next(filed, store, connect)

    [recovery] = writer.recover()

    assert (recovery.outcome, recovery.reason, recovery.failed_lookup) == (
        "blocked",
        "bug-read-failed",
        "recovery-bug",
    )


class _HTTPError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP Error {status}")
        self.response = type("Response", (), {"status": status})()


def test_a_server_error_a_read_would_retry_is_a_failed_lookup_too(tmp_path):
    """Review (Kimi), kept as built: a 429, 500 or 504 while connecting is
    retried and then fails that write, as it would fail a read."""
    attempts = []

    def busy():
        attempts.append(1)
        raise _HTTPError(429)

    writer, store, filing = _writer(tmp_path, busy)

    decision = writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)

    assert (decision.outcome, decision.failed_lookup) == ("lookup-failed", "write-target")
    assert len(attempts) == 3


def test_a_forbidden_token_still_stops_the_run(tmp_path):
    def forbidden():
        raise _HTTPError(403)

    writer, _, filing = _writer(tmp_path, forbidden)

    with pytest.raises(WriterError, match="403"):
        writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
