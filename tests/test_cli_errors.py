"""Expected failures end with a message and an exit code, never a traceback."""

import os
import sqlite3

import pytest

from pmtriage import cli
from pmtriage.store import DB_NAME, Store, run_lock

from .conftest import FIXTURES
from .fakes import live_like_reader

EXCUSES = os.path.join(FIXTURES, "excuses_cruft.yaml")


def test_a_run_with_the_lock_held_is_skipped_before_reading_the_policy(tmp_path, capsys):
    state = str(tmp_path / "state")
    missing = str(tmp_path / "no-policy.toml")
    with run_lock(state):
        code = cli.main(["run", "--state-dir", state, "--policy", missing, "--excuses", EXCUSES])
    assert code == 3
    err = capsys.readouterr().err
    assert "another run holds the lock" in err
    assert "invalid policy" not in err


def test_a_state_dir_that_cannot_be_created_is_reported(tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("")
    for argv in (
        ["run", "--state-dir", str(blocker / "state"), "--excuses", EXCUSES],
        ["summary", "--state-dir", str(blocker / "state")],
    ):
        assert cli.main(argv) == 1
        assert "pmtriage:" in capsys.readouterr().err


def test_summary_of_a_run_with_an_unreadable_snapshot_is_reported(tmp_path, capsys):
    import datetime

    state = tmp_path / "state"
    store = Store.open(str(state))
    run_id = store.start_run(
        started_at=datetime.datetime(2026, 11, 18, tzinfo=datetime.timezone.utc),
        mode="dry-run",
        excuses_generated=datetime.datetime(2026, 11, 18),
        devel_series="tenacious",
        pipeline_commit="abc",
        config_hash="h",
        partial=False,
    )
    store.close()
    conn = sqlite3.connect(str(state / DB_NAME))
    with conn:
        conn.execute("INSERT INTO snapshot VALUES ('bad', 'LeftoverCondition', 1, '{x')")
        conn.execute("INSERT INTO snapshot VALUES ('f', 'PackageFacts', 1, '{}')")
        conn.execute("INSERT INTO package_evaluation VALUES (1, ?, 'eclib', '1', 'f')", (run_id,))
        conn.execute(
            "INSERT INTO case_evaluation (package_evaluation_id, case_name, outcome, "
            "condition_hash) VALUES (1, 'leftover-binary', 'not-matched', 'bad')"
        )
    conn.close()
    assert cli.main(["summary", "--state-dir", str(state)]) == 1
    assert "snapshot bad (LeftoverCondition v1)" in capsys.readouterr().err


def test_a_run_without_a_snapshot_count_says_not_recorded():
    import datetime

    from pmtriage import summary

    s = summary.RunSummary(
        run_id=1,
        mode="dry-run",
        started_at=datetime.datetime(2026, 11, 18),
        finished_at=None,
        excuses_generated=datetime.datetime(2026, 11, 18),
        devel_series="tenacious",
        pipeline_commit="abc",
        partial=False,
        packages_evaluated=None,
        launchpad_writes=None,
        new_snapshots=None,
        cases=[],
        failed_lookups={},
        unsure_answers=0,
    )
    text = summary.render(s)
    assert "new snapshots not recorded" in text
    assert "None" not in text


def test_a_busy_database_during_a_run_is_reported_not_a_traceback(tmp_path, capsys, monkeypatch):
    import pmtriage.store as store_mod

    state = tmp_path / "state"
    Store.open(str(state)).close()
    monkeypatch.setattr(store_mod, "BUSY_TIMEOUT", 0.05)
    monkeypatch.setattr(cli, "LaunchpadReader", live_like_reader)  # never the network
    other = sqlite3.connect(str(state / DB_NAME), isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        code = cli.main(["run", "--state-dir", str(state), "--excuses", EXCUSES])
    finally:
        other.rollback()
        other.close()
    assert code == 1
    assert "database is locked" in capsys.readouterr().err


def test_store_operational_errors_are_store_errors(tmp_path, monkeypatch):
    import datetime

    import pytest

    import pmtriage.store as store_mod
    from pmtriage.store import StoreError

    monkeypatch.setattr(store_mod, "BUSY_TIMEOUT", 0.05)
    s = Store.open(str(tmp_path))
    other = sqlite3.connect(str(tmp_path / DB_NAME), isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StoreError, match="database is locked"):
            s.start_run(
                started_at=datetime.datetime(2026, 11, 18, tzinfo=datetime.timezone.utc),
                mode="dry-run",
                excuses_generated=datetime.datetime(2026, 11, 18),
                devel_series="tenacious",
                pipeline_commit="abc",
                config_hash="h",
                partial=False,
            )
    finally:
        other.rollback()
        other.close()


def test_summary_of_a_current_store_does_not_need_the_migration_lock(tmp_path, capsys):
    state = tmp_path / "state"
    Store.open(str(state)).close()
    lock = state / "migrate.lock"
    lock.unlink()
    lock.mkdir()  # cannot be opened for writing, even by root
    assert cli.main(["summary", "--state-dir", str(state)]) == 1
    err = capsys.readouterr().err
    assert "no run recorded yet" in err


def test_a_missing_excuses_file_is_reported_not_a_traceback(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "LaunchpadReader", live_like_reader)
    state = str(tmp_path / "state")
    missing = str(tmp_path / "no-excuses.yaml")
    code = cli.main(["run", "--state-dir", state, "--excuses", missing])
    assert code == 1
    assert f"pmtriage: {missing}:" in capsys.readouterr().err
    assert Store.open(state).latest_run_id() is None


@pytest.mark.parametrize(
    "flags, message",
    [
        (["--newest", "0"], "--newest must be at least 1"),
        (["--newest", "5", "--package", "brial"], "--newest and --package select differently"),
        (["--min-age", "1"], "--min-age needs --newest"),
        (["--newest", "5", "--min-age", "-1"], "--min-age must be a number of days"),
        (["--newest", "5", "--min-age", "nan"], "--min-age must be a number of days"),
        (["--newest", "5", "--min-age", "inf"], "--min-age must be a number of days"),
    ],
)
def test_newest_flag_misuse_is_refused_before_any_work(tmp_path, capsys, flags, message):
    state = str(tmp_path / "state")
    code = cli.main(["run", "--state-dir", state, "--excuses", EXCUSES, *flags])
    assert code == 2
    assert message in capsys.readouterr().err
    assert not os.path.exists(state)
