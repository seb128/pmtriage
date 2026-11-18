"""Expected failures end with a message and an exit code, never a traceback."""

import os
import sqlite3

from pmtriage import cli
from pmtriage.store import DB_NAME, Store, run_lock

from .conftest import FIXTURES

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
    )
    text = summary.render(s)
    assert "new snapshots not recorded" in text
    assert "None" not in text
