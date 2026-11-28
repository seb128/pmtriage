"""What a bug pmtriage closed holds (slice 17 review): its package's same
blockage only; never a shared key, nor a later blockage."""

import datetime

from pmtriage.store import OwnBugKey

from .fakes import FakeWriteLaunchpad
from .test_own_bug import _store
from .test_writer_close import CLOSE, OWN, _filed
from .test_writer_filing import KEY


def test_a_closed_bug_holds_only_its_blockage(tmp_path):
    writer, store, run_id = _filed(tmp_path, FakeWriteLaunchpad())
    assert writer.close_bug("leftover-binary", CLOSE, run_id=run_id).outcome == "closed"

    same = writer.own_record_hold(KEY, None)
    assert (same.reason, same.bug) == ("own-bug-closed", OWN)
    later = OwnBugKey(KEY.source, KEY.case, KEY.blockage_start + datetime.timedelta(days=3))
    assert writer.own_record_hold(later, None) is None


def test_a_closed_shared_bug_frees_its_key(tmp_path):
    from .test_own_bug import _file

    store, run_id = _store(tmp_path)
    key = OwnBugKey("libplacebo", "allowlist-needed", KEY.blockage_start, "rust-dolby-vision/i386")
    _file(store, run_id, key, 9)
    store._conn.execute("UPDATE own_bug SET closed_at = '2026-11-28', closed_status = 'Invalid'")
    store._conn.commit()
    assert store.open_own_bug(key) is None
    import os

    from pmtriage import policy
    from pmtriage.writer import Writer

    pol = policy.load(os.path.join(os.path.dirname(__file__), "..", "policy.toml"))
    writer = Writer("dry-run", pol, state_dir=str(tmp_path), team_mapping=None, store=store)
    other = OwnBugKey("mpv", "allowlist-needed", KEY.blockage_start, "rust-dolby-vision/i386")
    assert writer.own_record_hold(other, None) is None
