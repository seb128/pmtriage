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


def test_each_task_of_an_own_bug_is_read_back_on_its_own(tmp_path):
    """A person closing one task is told from a close of another (ticket
    04, amended 2026-11-23); a task gone from the bug reads as None."""
    from pmtriage import own_bugs
    from pmtriage.lp_read import Bug, BugTask

    from .fakes import FakeReader

    store, run_id = _store(tmp_path)
    key = OwnBugKey("paramiko", "mir-requirement", KEY.blockage_start, "python-invoke")
    intent = store.add_filing_intent(
        run_id, key, proposal=PROPOSAL, filed_version="1", condition=_condition(), created_at=NOW
    )
    store.set_intent_bug(intent, 7)
    store.finish_filing(
        intent,
        task_link="link/paramiko",
        finished_at=NOW,
        other_tasks=[("python-invoke", "link/python-invoke"), ("dotnet10", "link/dotnet10")],
    )

    def task(package, status):
        return BugTask(target=f"{package} (Ubuntu)", package=package, series=None, status=status)

    bug = Bug(
        id=7,
        title="[MIR] python-invoke",
        description="",
        tags=["mir-requirement"],
        created=NOW,
        tasks=[task("paramiko", "New"), task("python-invoke", "Won't Fix")],
    )
    assert own_bugs.observe(store, FakeReader(bugs=[bug]), run_id) == []
    [seen] = store.observations(run_id)
    assert seen.tasks == {"paramiko": "New", "python-invoke": "Won't Fix", "dotnet10": None}
    # The filing package's task, as before.
    assert seen.task_status == "New"


def test_a_declined_key_holds_one_open_bug_per_blocked_package_and_reads_back(tmp_path):
    """After a declined allowlist request: one bug per (blocked package,
    dependency source, architecture), whatever the blockage start (ticket
    13, decision 11)."""
    store, run_id = _store(tmp_path)
    key = OwnBugKey("sqlite3", "allowlist-needed", KEY.blockage_start, declined="tcl9.1/i386")
    later = OwnBugKey("sqlite3", "allowlist-needed", NOW, declined="tcl9.1/i386")
    other = OwnBugKey("expect", "allowlist-needed", NOW, declined="tcl9.1/i386")
    _file(store, run_id, key, 1)
    with pytest.raises(sqlite3.IntegrityError):
        _file(store, run_id, later, 2)
    _file(store, run_id, other, 3)
    assert store.open_own_bug(later).bug == 1
    assert store.own_bug(1).key == key
    assert store.own_bug(3).key == other
    shared = OwnBugKey("sqlite3", "allowlist-needed", KEY.blockage_start, "tcl9.1/i386")
    assert store.open_own_bug(shared) is None



def test_the_latest_condition_is_the_one_for_the_subject(tmp_path):
    """harfbuzz in one blockage, with a glew and a glfw3 allowlist result:
    each subject reads its own, whichever was stored last."""
    from .fakes import package_facts

    store, run_id = _store(tmp_path)
    package = store.add_package_evaluation(run_id, "harfbuzz", "2", package_facts("harfbuzz"))
    glew = _condition().model_copy(update={"new_version": "glew"})
    glfw = _condition().model_copy(update={"new_version": "glfw3"})
    for subject, condition in (("glew/i386", glew), ("glfw3/i386", glfw)):
        store.add_case_evaluation(
            package,
            case="allowlist-needed",
            outcome="would-file",
            reason="dry-run",
            detail=None,
            condition=condition,
            proposal=None,
            blockage_start=KEY.blockage_start,
            subject=subject,
        )
    latest = store.latest_condition
    assert latest("harfbuzz", "allowlist-needed", KEY.blockage_start, "glew/i386") == glew
    assert latest("harfbuzz", "allowlist-needed", KEY.blockage_start, "glfw3/i386") == glfw
    assert latest("harfbuzz", "allowlist-needed", KEY.blockage_start, None) is None
