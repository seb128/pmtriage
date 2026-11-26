"""The store opened read-only, for ``pmtriage report`` (slice 16): never
created or migrated, refuses writes, and reads while a run writes."""

import datetime

import pytest

from pmtriage.store import Store, StoreError, migrations

AT = datetime.datetime(2026, 11, 26, 10, 0, tzinfo=datetime.timezone.utc)


def test_a_missing_store_is_refused_and_not_created(tmp_path):
    state = tmp_path / "state"

    with pytest.raises(StoreError, match="no store"):
        Store.open_read_only(str(state))

    assert not state.exists()


def test_a_store_behind_the_code_is_refused_not_migrated(tmp_path):
    Store.open(str(tmp_path), migrations=migrations()[:3]).close()

    with pytest.raises(StoreError, match="older than this code"):
        Store.open_read_only(str(tmp_path))

    probe = Store.open(str(tmp_path), migrations=migrations()[:3])
    assert probe._conn.execute("PRAGMA user_version").fetchone()[0] == 3


def test_a_store_ahead_of_the_code_is_refused(tmp_path):
    Store.open(str(tmp_path), migrations=[*migrations(), "CREATE TABLE later (x);"]).close()

    with pytest.raises(StoreError, match="newer than this code"):
        Store.open_read_only(str(tmp_path))


def _start_run(store):
    return store.start_run(
        started_at=AT,
        mode="dry-run",
        excuses_generated=AT,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )


def test_writes_are_refused(tmp_path):
    Store.open(str(tmp_path)).close()
    store = Store.open_read_only(str(tmp_path))

    with pytest.raises(StoreError, match="readonly"):
        _start_run(store)


def test_it_reads_while_a_run_holds_a_write_transaction(tmp_path):
    writer = Store.open(str(tmp_path))
    first = _start_run(writer)
    writer._conn.execute("BEGIN IMMEDIATE")
    # A run's write, not yet committed.
    writer._conn.execute("UPDATE run SET packages_evaluated = 1 WHERE id = ?", (first,))

    reader = Store.open_read_only(str(tmp_path))

    assert reader.latest_run_id() == first
    assert reader.run(first).packages_evaluated is None
