"""The own-bug record (ticket 03): at most one open pmtriage bug per key."""

import datetime
import sqlite3

import pytest

from pmtriage.store import DB_NAME, OwnBugKey, Store

from .test_writer_filing import KEY, NOW, PROPOSAL, _condition


def _file(store, run_id, key, bug):
    intent = store.add_filing_intent(
        run_id,
        key,
        proposal=PROPOSAL,
        filed_version="2.0-1",
        condition=_condition(),
        created_at=NOW,
    )
    store.set_intent_bug(intent, bug)
    return store.finish_filing(intent, task_link=f"link/{bug}", finished_at=NOW)


def _store(tmp_path):
    store = Store.open(str(tmp_path))
    run_id = store.start_run(
        started_at=NOW,
        mode="unattended",
        excuses_generated=NOW,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )
    return store, run_id


def test_a_second_open_own_bug_for_the_key_is_refused(tmp_path):
    store, run_id = _store(tmp_path)
    _file(store, run_id, KEY, 1)
    with pytest.raises(sqlite3.IntegrityError):
        _file(store, run_id, KEY, 2)
    assert store.open_own_bug(KEY).bug == 1
    # the failed finish left its intent pending, not half done
    assert [(i.bug, i.state) for i in store.intents()] == [(1, "done"), (2, "pending")]


def test_another_blockage_start_is_another_key(tmp_path):
    store, run_id = _store(tmp_path)
    _file(store, run_id, KEY, 1)
    later = OwnBugKey(KEY.source, KEY.case, KEY.blockage_start + datetime.timedelta(days=9))
    _file(store, run_id, later, 2)
    assert (store.open_own_bug(KEY).bug, store.open_own_bug(later).bug) == (1, 2)


def test_a_bug_pmtriage_closed_frees_its_key(tmp_path):
    store, run_id = _store(tmp_path)
    _file(store, run_id, KEY, 1)
    # Closing is built in slice 17; set the columns it will set.
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    with conn:
        conn.execute(
            "UPDATE own_bug SET closed_at = ?, closed_status = 'Fix Released'", (NOW.isoformat(),)
        )
    conn.close()
    assert store.open_own_bug(KEY) is None
    _file(store, run_id, KEY, 2)
    assert store.open_own_bug(KEY).bug == 2


def test_a_shared_key_holds_one_open_bug_whichever_package_files(tmp_path):
    """A MIR bug is one per dependency source, not per blocked package
    (ticket 04, amended 2026-11-23)."""
    store, run_id = _store(tmp_path)
    first = OwnBugKey("python3-defaults", "mir-requirement", KEY.blockage_start, "python3.15")
    other = OwnBugKey("dotnet10", "mir-requirement", NOW, "python3.15")
    _file(store, run_id, first, 1)
    with pytest.raises(sqlite3.IntegrityError):
        _file(store, run_id, other, 2)
    assert store.open_own_bug(other).bug == 1


def test_one_package_holds_an_open_bug_per_shared_key(tmp_path):
    """Two MIRs for one blocked package: one bug each, not one key."""
    store, run_id = _store(tmp_path)
    a = OwnBugKey("harfbuzz", "mir-requirement", KEY.blockage_start, "glew")
    b = OwnBugKey("harfbuzz", "mir-requirement", KEY.blockage_start, "glfw3")
    _file(store, run_id, a, 1)
    _file(store, run_id, b, 2)
    assert (store.open_own_bug(a).bug, store.open_own_bug(b).bug) == (1, 2)
    assert store.open_own_bug(KEY) is None
