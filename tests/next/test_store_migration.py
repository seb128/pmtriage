"""Table migrations (ticket 03): ``PRAGMA user_version`` and numbered
forward-only steps, each in a transaction; a newer database is refused."""

import sqlite3

import pytest

from pmtriage import store as store_mod
from pmtriage.store import DB_NAME, Store, StoreError

MIGRATIONS = store_mod.migrations()


def _schema(state_dir):
    conn = sqlite3.connect(str(state_dir / DB_NAME))
    try:
        rows = conn.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
            "ORDER BY type, name"
        ).fetchall()
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    return version, rows


def test_there_is_at_least_one_migration_and_a_fresh_database_is_current(tmp_path):
    Store.open(str(tmp_path)).close()
    version, _ = _schema(tmp_path)
    assert version == len(MIGRATIONS) >= 2


@pytest.mark.parametrize("old", range(len(MIGRATIONS)))
def test_migration_from_each_old_version_reaches_the_fresh_schema(tmp_path, old):
    fresh, aged = tmp_path / "fresh", tmp_path / "aged"
    Store.open(str(fresh)).close()
    Store.open(str(aged), migrations=MIGRATIONS[:old]).close()
    assert _schema(aged)[0] == old

    Store.open(str(aged)).close()
    assert _schema(aged) == _schema(fresh)


def test_migration_keeps_the_rows_of_an_old_database(tmp_path):
    import datetime

    old = Store.open(str(tmp_path), migrations=MIGRATIONS[:1])
    run_id = old.start_run(
        started_at=datetime.datetime(2026, 11, 17, tzinfo=datetime.timezone.utc),
        mode="dry-run",
        excuses_generated=datetime.datetime(2026, 11, 17),
        devel_series="tenacious",
        pipeline_commit="abc1234",
        config_hash="0" * 64,
        partial=False,
    )
    old.close()
    assert Store.open(str(tmp_path)).run(run_id).pipeline_commit == "abc1234"


def test_a_database_newer_than_the_code_is_refused_and_left_alone(tmp_path):
    Store.open(str(tmp_path)).close()
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    conn.close()
    before = _schema(tmp_path)

    with pytest.raises(StoreError, match="newer than this code"):
        Store.open(str(tmp_path))
    assert _schema(tmp_path) == before


def test_a_failed_migration_leaves_the_database_unchanged(tmp_path):
    Store.open(str(tmp_path)).close()
    before = _schema(tmp_path)
    broken = MIGRATIONS + [
        "CREATE TABLE half_done (a INTEGER);\nINSERT INTO no_such_table VALUES (1);"
    ]
    with pytest.raises(StoreError, match=f"migration {len(broken)} failed"):
        Store.open(str(tmp_path), migrations=broken)
    assert _schema(tmp_path) == before


def test_a_failed_first_migration_leaves_an_empty_database(tmp_path):
    with pytest.raises(StoreError, match="migration 1 failed"):
        Store.open(str(tmp_path), migrations=["CREATE TABLE a (x);\nSELECT * FROM nope;"])
    assert _schema(tmp_path) == (0, [])


def test_migration_files_are_numbered_without_gaps():
    names = store_mod.migration_names()
    assert [int(n[:4]) for n in names] == list(range(1, len(names) + 1))


def test_the_store_runs_in_wal_mode(tmp_path):
    s = Store.open(str(tmp_path))
    try:
        assert s.journal_mode() == "wal"
    finally:
        s.close()
