"""What a bug pmtriage closed holds (slice 17): the same blockage of a
package with a task on it; never another package, nor a later blockage."""

import datetime
import os

from pmtriage import policy
from pmtriage.store import OwnBugKey
from pmtriage.writer import Writer

from .fakes import FakeWriteLaunchpad
from .test_own_bug import _file, _store
from .test_writer_close import CLOSE, OWN, _filed
from .test_writer_filing import KEY

POLICY = os.path.join(os.path.dirname(__file__), "..", "policy.toml")
SHARED = "rust-dolby-vision/i386"


def test_a_closed_bug_holds_only_its_blockage(tmp_path):
    writer, store, run_id = _filed(tmp_path, FakeWriteLaunchpad())
    assert writer.close_bug("leftover-binary", CLOSE, run_id=run_id).outcome == "closed"

    same = writer.own_record_hold(KEY, None)
    assert (same.reason, same.bug) == ("own-bug-closed", OWN)
    later = OwnBugKey(KEY.source, KEY.case, KEY.blockage_start + datetime.timedelta(days=3))
    assert writer.own_record_hold(later, None) is None


def _closed_shared(tmp_path, *, pmtriage_closed_the_task):
    store, run_id = _store(tmp_path)
    key = OwnBugKey("libplacebo", "allowlist-needed", KEY.blockage_start, SHARED)
    _file(store, run_id, key, 9)
    closed = "'2026-11-28'" if pmtriage_closed_the_task else "NULL"
    store._conn.execute(f"UPDATE own_bug_task SET closed_at = {closed}, closed_in_run = 1")
    store._conn.execute("UPDATE own_bug SET closed_at = '2026-11-28', closed_status = 'Invalid'")
    store._conn.commit()
    writer = Writer(
        "dry-run", policy.load(POLICY), state_dir=str(tmp_path), team_mapping=None, store=store
    )
    return writer, key


def test_a_closed_shared_bug_frees_its_key_for_another_package(tmp_path):
    writer, _ = _closed_shared(tmp_path, pmtriage_closed_the_task=True)
    other = OwnBugKey("mpv", "allowlist-needed", KEY.blockage_start, SHARED)
    assert writer.own_record_hold(other, None) is None


def test_a_closed_shared_bug_holds_the_same_blockage_of_its_package(tmp_path):
    writer, key = _closed_shared(tmp_path, pmtriage_closed_the_task=True)
    assert writer.own_record_hold(key, None).reason == "own-bug-closed"
    later = OwnBugKey(
        "libplacebo", "allowlist-needed", datetime.datetime.now(datetime.UTC), SHARED
    )
    assert writer.own_record_hold(later, None) is None


def test_a_shared_bug_a_person_closed_the_package_task_of_holds_it_as_human_closed(tmp_path):
    writer, key = _closed_shared(tmp_path, pmtriage_closed_the_task=False)
    assert writer.own_record_hold(key, None).reason == "human-closed"


def _second_bug(store, run_id, package, bug):
    key = OwnBugKey(package, "allowlist-needed", KEY.blockage_start, SHARED)
    _file(store, run_id, key, bug)
    return key


def test_an_open_bug_for_the_key_does_not_hide_a_closed_one_holding_the_package(tmp_path):
    """P's task closed on bug 9; bug 10 for the same key is open: P's same
    blockage is held, not joined to bug 10."""
    writer, key = _closed_shared(tmp_path, pmtriage_closed_the_task=True)
    _second_bug(writer.store, 1, "mpv", 10)
    hold = writer.own_record_hold(key, None)
    assert (hold.reason, hold.bug) == ("own-bug-closed", 9)


def test_a_newer_closed_bug_does_not_hide_an_older_one_holding_the_package(tmp_path):
    writer, key = _closed_shared(tmp_path, pmtriage_closed_the_task=True)
    _second_bug(writer.store, 1, "mpv", 10)
    writer.store._conn.execute(
        "UPDATE own_bug SET closed_at = '2026-11-29', closed_status = 'Fix Released' "
        "WHERE bug = 10"
    )
    writer.store._conn.commit()
    hold = writer.own_record_hold(key, None)
    assert (hold.reason, hold.bug) == ("own-bug-closed", 9)
