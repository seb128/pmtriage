"""Table migrations (ticket 03): ``PRAGMA user_version`` and numbered
forward-only steps, each in a transaction; a newer database is refused."""

import datetime
import sqlite3

import pytest

from pmtriage import store as store_mod
from pmtriage.store import DB_NAME, OwnBugKey, Store, StoreError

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
    # The row is written as the first schema had it: today's start_run
    # writes columns a version 1 database does not have.
    Store.open(str(tmp_path), migrations=MIGRATIONS[:1]).close()
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    with conn:
        run_id = conn.execute(
            "INSERT INTO run (started_at, mode, excuses_generated, devel_series, "
            "pipeline_commit, config_hash, partial) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "2026-11-17T00:00:00+00:00",
                "dry-run",
                "2026-11-17T00:00:00",
                "tenacious",
                "abc1234",
                "0" * 64,
                0,
            ),
        ).lastrowid
    conn.close()
    run = Store.open(str(tmp_path)).run(run_id)
    assert (run.pipeline_commit, run.failed_lookups, run.writes_stopped) == ("abc1234", [], None)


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


def _journal_mode(state_dir):
    conn = sqlite3.connect(str(state_dir / DB_NAME))
    try:
        return conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()


def test_refusing_a_newer_database_does_not_change_its_journal_mode(tmp_path):
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    conn.close()
    assert _journal_mode(tmp_path) == "delete"
    with pytest.raises(StoreError, match="newer than this code"):
        Store.open(str(tmp_path))
    assert _journal_mode(tmp_path) == "delete"


def test_steps_before_a_failing_step_stay_applied(tmp_path):
    steps = MIGRATIONS + ["CREATE TABLE extra (a);", "SELECT * FROM nope;"]
    with pytest.raises(StoreError, match=f"migration {len(steps)} failed"):
        Store.open(str(tmp_path), migrations=steps)
    version, rows = _schema(tmp_path)
    assert version == len(steps) - 1
    assert ("table", "extra") in [(r[0], r[1]) for r in rows]


def test_a_failed_step_rolls_back_its_changes_to_existing_rows(tmp_path):
    seed = MIGRATIONS + ["CREATE TABLE kept (a); INSERT INTO kept VALUES (1);"]
    Store.open(str(tmp_path), migrations=seed).close()
    broken = seed + ["UPDATE kept SET a = 2; SELECT * FROM nope;"]
    with pytest.raises(StoreError):
        Store.open(str(tmp_path), migrations=broken)
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    assert conn.execute("SELECT a FROM kept").fetchall() == [(1,)]
    conn.close()


def _open_after(barrier, state_dir, results):
    barrier.wait()
    try:
        Store.open(state_dir).close()
        results.put("ok")
    except Exception as exc:  # reported to the parent
        results.put(repr(exc))


def test_concurrent_opens_of_an_old_database_migrate_it_once(tmp_path):
    import multiprocessing

    Store.open(str(tmp_path), migrations=MIGRATIONS[:1]).close()
    ctx = multiprocessing.get_context("fork")
    workers = 6
    barrier, results = ctx.Barrier(workers), ctx.Queue()
    procs = [
        ctx.Process(target=_open_after, args=(barrier, str(tmp_path), results))
        for _ in range(workers)
    ]
    for p in procs:
        p.start()
    outcomes = [results.get(timeout=30) for _ in procs]
    for p in procs:
        p.join()
    assert outcomes == ["ok"] * workers
    assert _schema(tmp_path)[0] == len(MIGRATIONS)


def test_snapshots_of_a_rolled_back_evaluation_are_not_counted(tmp_path):
    import datetime
    import sqlite3 as sq

    from pmtriage.cases.leftover_binary import LeftoverCondition

    s = Store.open(str(tmp_path))
    run_id = s.start_run(
        started_at=datetime.datetime(2026, 11, 18, tzinfo=datetime.timezone.utc),
        mode="dry-run",
        excuses_generated=datetime.datetime(2026, 11, 18),
        devel_series="tenacious",
        pipeline_commit="abc",
        config_hash="h",
        partial=False,
    )
    with pytest.raises(sq.IntegrityError):
        s.add_case_evaluation(
            999,  # no such package evaluation
            case="leftover-binary",
            outcome="not-matched",
            reason=None,
            detail=None,
            condition=LeftoverCondition(new_version="1", leftovers=[]),
            proposal=None,
        )
    s.finish_run(
        run_id,
        finished_at=datetime.datetime(2026, 11, 18, tzinfo=datetime.timezone.utc),
        packages_evaluated=0,
        launchpad_writes=0,
    )
    assert s.snapshot_count() == 0
    assert s.run(run_id).new_snapshots == 0


def _v3_store_with_answer(tmp_path, errors, annotate):
    Store.open(str(tmp_path), migrations=MIGRATIONS[:3]).close()
    conn = sqlite3.connect(str(tmp_path / DB_NAME), isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(
        f"""
        INSERT INTO run (id, started_at, mode, excuses_generated, devel_series,
            pipeline_commit, config_hash, partial)
            VALUES (1, 't', 'dry-run', 't', 'tenacious', 'abc', 'h', 0);
        INSERT INTO snapshot VALUES ('in', 'X', 1, '{{}}');
        INSERT INTO package_evaluation VALUES (1, 1, 'eclib', '1', 'in');
        INSERT INTO case_evaluation (id, package_evaluation_id, case_name, outcome)
            VALUES (1, 1, 'ftbfs', 'would-file');
        INSERT INTO answer (id, case_evaluation_id, point, input_hash, answerer_kind,
            answerer_version, unsure_source, validation_errors, created_at)
            VALUES (7, 1, 'failure-extraction', 'in', 'heuristic', '1', 'check-failed',
                    '{errors}', 't');
        """
    )
    if annotate:
        conn.execute(
            "INSERT INTO annotation (answer_id, verdict, source, who, created_at) "
            "VALUES (7, 'right', 'human-reviewed', 'seb', 't')"
        )
    conn.close()


def test_migration_keeps_an_annotated_answer_and_its_link(tmp_path):
    _v3_store_with_answer(tmp_path, '[["value_error", ["excerpt", 0]]]', annotate=True)
    Store.open(str(tmp_path)).close()
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    assert conn.execute("SELECT answer_id FROM annotation").fetchall() == [(7,)]
    assert conn.execute("SELECT id FROM answer").fetchall() == [(7,)]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


def test_migration_refuses_malformed_answer_errors_and_changes_nothing(tmp_path):
    _v3_store_with_answer(tmp_path, "[42]", annotate=False)
    before = _schema(tmp_path)
    with pytest.raises(StoreError, match="migration 4 failed"):
        Store.open(str(tmp_path))
    assert _schema(tmp_path) == before


def test_a_migration_that_breaks_a_foreign_key_is_refused(tmp_path):
    Store.open(str(tmp_path)).close()
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    with conn:
        conn.execute(
            "INSERT INTO run (id, started_at, mode, excuses_generated, devel_series, "
            "pipeline_commit, config_hash, partial) VALUES (1,'t','dry-run','t','s','a','h',0)"
        )
    conn.close()
    before = _schema(tmp_path)
    broken = MIGRATIONS + [
        "INSERT INTO package_evaluation VALUES (1, 1, 'x', '1', 'no-such-snapshot');"
    ]
    with pytest.raises(StoreError, match="foreign key"):
        Store.open(str(tmp_path), migrations=broken)
    assert _schema(tmp_path) == before


def test_foreign_keys_are_enforced_after_migrating(tmp_path):
    s = Store.open(str(tmp_path))
    assert s._conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    s.close()


def test_a_failed_migration_leaves_the_file_bytes_and_journal_mode_unchanged(tmp_path):
    Store.open(str(tmp_path), migrations=MIGRATIONS[:1]).close()
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.close()
    before = (tmp_path / DB_NAME).read_bytes()
    broken = MIGRATIONS[:1] + ["CREATE TABLE half (a); SELECT * FROM nope;"]
    with pytest.raises(StoreError, match="migration 2 failed"):
        Store.open(str(tmp_path), migrations=broken)
    assert _journal_mode(tmp_path) == "delete"
    assert (tmp_path / DB_NAME).read_bytes() == before


def test_a_successful_migration_ends_in_wal_mode(tmp_path):
    Store.open(str(tmp_path), migrations=MIGRATIONS[:1]).close()
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.close()
    Store.open(str(tmp_path)).close()
    assert _journal_mode(tmp_path) == "wal"


def test_migration_0011_carries_a_removed_case_tag_forward_through_older_reads(tmp_path):
    """Read-backs recorded before 0011 get the sticky flag from their own
    history: removed in one run, put back in the next, still ended."""
    from .test_writer_filing import KEY, NOW

    state = str(tmp_path)
    old = Store.open(state, migrations=MIGRATIONS[:10])
    runs = [_old_run(old, NOW) for _ in range(4)]
    own_id = _old_file(old, runs[0], KEY, 1)
    present = '["tenacious", "update-excuse", "nbs", "leftover-binary"]'
    removed = '["tenacious", "update-excuse", "nbs"]'
    for run_id, failed, tags in [
        (runs[0], 0, present),
        (runs[1], 0, removed),
        (runs[2], 0, present),  # put back
        (runs[3], 1, None),  # a failed read
    ]:
        old._conn.execute(
            "INSERT INTO own_bug_observation (run_id, own_bug_id, read_failed, task_status, tags) "
            "VALUES (?, ?, ?, ?, ?)",
            (run_id, own_id, failed, None if failed else "New", tags),
        )
    old.close()

    store = Store.open(state)
    ended = [store.observations(r)[0].management_ended for r in runs]
    assert ended == [False, True, True, True]


def _old_run(store, when):
    """A run row as any schema since 0001 holds it: the current
    ``start_run`` writes columns that older schemas lack."""
    cur = store._conn.execute(
        "INSERT INTO run (started_at, mode, excuses_generated, devel_series, "
        "pipeline_commit, config_hash, partial) VALUES (?, 'dry-run', ?, 'tenacious', "
        "'test', 'x', 0)",
        (when.isoformat(), when.isoformat()),
    )
    return cur.lastrowid


def test_migration_0013_reads_an_earlier_run_as_a_full_run(tmp_path):
    from .test_writer_filing import NOW

    state = str(tmp_path)
    old = Store.open(state, migrations=MIGRATIONS[:12])
    run_id = _old_run(old, NOW)
    old.close()
    store = Store.open(state)
    assert store.run(run_id).packages is None


def test_migration_0013_refuses_an_empty_package_list(tmp_path):
    store = Store.open(str(tmp_path))
    run_id = _old_run(store, datetime.datetime(2026, 11, 20, tzinfo=datetime.timezone.utc))
    with pytest.raises(sqlite3.IntegrityError):
        store._conn.execute("UPDATE run SET packages = '[]' WHERE id = ?", (run_id,))


def test_migration_0014_keeps_recoveries_and_lets_a_finished_one_say_why(tmp_path):
    from .test_writer_filing import NOW
    from .test_writer_mir import CONDITION, FILING, KEY

    state = str(tmp_path)
    old = Store.open(state, migrations=MIGRATIONS[:13])
    run_id = _old_run(old, NOW)
    intent = _old_intent(old, run_id, KEY, FILING, CONDITION, NOW)
    old.add_recovery(run_id, intent, outcome="blocked", reason="no-match", bug=None, matches=[])
    with pytest.raises(sqlite3.IntegrityError):
        old.add_recovery(
            run_id, intent, outcome="finished", reason="task-closed", bug=1, matches=None
        )
    old.close()

    store = Store.open(state)
    store.add_recovery(
        run_id, intent, outcome="finished", reason="task-closed", bug=1, matches=None
    )
    rows = [(r.outcome, r.reason) for r in store.recoveries(run_id)]
    assert rows == [("blocked", "no-match"), ("finished", "task-closed")]
    with pytest.raises(sqlite3.IntegrityError):
        store.add_recovery(run_id, intent, outcome="blocked", reason=None, bug=1, matches=None)


def _old_intent(store, run_id, key, proposal, condition, when, bug=None):
    """A pending filing intent as migrations 9 to 14 hold it."""
    added = []
    cur = store._conn.execute(
        "INSERT INTO intent (run_id, kind, state, source, case_name, blockage_start, "
        "proposal_hash, filed_version, condition_hash, created_at, bug) "
        "VALUES (?, 'file', 'pending', ?, ?, ?, ?, '1', ?, ?, ?)",
        (
            run_id,
            key.source,
            key.case,
            key.blockage_start.isoformat(),
            store._put(proposal, added),
            store._put(condition, added),
            when.isoformat(),
            bug,
        ),
    )
    return cur.lastrowid


def _old_file(store, run_id, key, bug, proposal=None, condition=None):
    """An own bug and its done intent as migrations 9 to 14 hold them."""
    from .test_writer_filing import NOW, PROPOSAL, _condition

    intent = _old_intent(
        store, run_id, key, proposal or PROPOSAL, condition or _condition(), NOW, bug
    )
    store._conn.execute(
        "UPDATE intent SET state = 'done', finished_at = ? WHERE id = ?", (NOW.isoformat(), intent)
    )
    cur = store._conn.execute(
        "INSERT INTO own_bug (source, case_name, blockage_start, bug, task_link, filed_version, "
        "condition_hash, filed_in_run, intent_id, filed_at) "
        "SELECT source, case_name, blockage_start, bug, ?, filed_version, condition_hash, "
        "run_id, id, ? FROM intent WHERE id = ?",
        (f"https://api/ubuntu/+source/{key.source}/+bug/{bug}", NOW.isoformat(), intent),
    )
    return cur.lastrowid


def test_migration_0015_keys_mir_bugs_on_their_dependency_and_others_per_package(tmp_path):
    """Own bugs and filing intents of slices 5 to 13 read back with their
    key: a MIR's is shared by its dependency source (ticket 04, amended
    2026-11-23), every other case's is per package and blockage start."""
    from .test_writer_filing import KEY as LEFTOVER
    from .test_writer_filing import NOW
    from .test_writer_mir import CONDITION, FILING, KEY

    # As slice 13 keyed it: per package.
    mir_key = OwnBugKey(KEY.source, KEY.case, KEY.blockage_start)

    state = str(tmp_path)
    old = Store.open(state, migrations=MIGRATIONS[:14])
    run_id = _old_run(old, NOW)
    _old_file(old, run_id, LEFTOVER, 1)
    mir = _old_file(old, run_id, mir_key, 2, FILING, CONDITION)
    old._conn.execute(
        "INSERT INTO intent_step (intent_id, step, done_at) "
        "SELECT intent_id, 'add-task:python-invoke', filed_at FROM own_bug WHERE id = ?",
        (mir,),
    )
    pending = _old_intent(old, run_id, mir_key, FILING, CONDITION, NOW)
    old._conn.execute(
        "INSERT INTO own_bug_observation (run_id, own_bug_id, read_failed, task_status, tags) "
        "VALUES (?, ?, 0, 'Invalid', '[]'), (?, 1, 1, NULL, NULL)",
        (run_id, mir, run_id),
    )
    old.close()

    store = Store.open(state)
    shared = OwnBugKey(
        mir_key.source, mir_key.case, mir_key.blockage_start, CONDITION.dependency_source
    )
    assert store.open_own_bug(LEFTOVER).bug == 1
    assert store.open_own_bug(shared).bug == 2
    assert store.open_own_bug(mir_key) is None
    assert store.own_bug(2).key == shared
    assert store.pending_filing(shared).id == pending
    assert store.intent(pending).key == shared
    # Each task a row: the filing package's with its blockage start, a
    # MIR's dependency task from its recorded step, blocking nothing.
    assert [(t.package, t.task_link, t.blockage_start) for t in store.own_bug(2).tasks] == [
        ("paramiko", "https://api/ubuntu/+source/paramiko/+bug/2", mir_key.blockage_start),
        ("python-invoke", "https://api/ubuntu/+source/python-invoke/+bug/2", None),
    ]
    assert [t.package for t in store.own_bug(1).tasks] == [LEFTOVER.source]
    # A read-back's single status is the filed task's; a failed one has none.
    failed, read = store.observations(run_id)
    assert (read.bug, read.tasks, read.task_status) == (2, {"paramiko": "Invalid"}, "Invalid")
    assert (failed.bug, failed.read_failed, failed.tasks) == (1, True, {})


def test_migration_0015_gives_old_mir_case_evaluations_their_subject(tmp_path):
    from .test_writer_filing import NOW
    from .test_writer_mir import CONDITION

    state = str(tmp_path)
    old = Store.open(state, migrations=MIGRATIONS[:14])
    run_id = _old_run(old, NOW)
    from .fakes import package_facts

    package = old.add_package_evaluation(run_id, "paramiko", "5.0.0-1", package_facts("paramiko"))
    for case, condition in (("mir-requirement", CONDITION), ("ftbfs", None)):
        old._conn.execute(
            "INSERT INTO case_evaluation (package_evaluation_id, case_name, outcome, "
            "condition_hash) VALUES (?, ?, 'would-file', ?)",
            (package, case, old._put(condition, [])),
        )
    old.close()

    store = Store.open(state)
    subjects = store._conn.execute(
        "SELECT case_name, subject FROM case_evaluation ORDER BY id"
    ).fetchall()
    assert subjects == [("mir-requirement", "python-invoke"), ("ftbfs", None)]


def test_migration_0017_reads_old_interactive_answers_from_their_outcomes(tmp_path):
    from .fakes import package_facts
    from .test_writer_filing import NOW

    state = str(tmp_path)
    old = Store.open(state, migrations=MIGRATIONS[:16])
    rows = [
        ("interactive", "filed", None),
        ("interactive", "updated", "follow-up-failed"),
        ("interactive", "report-only", "write-failed"),
        ("interactive", "would-file", "declined"),
        ("interactive", "would-update", "declined"),
        ("interactive", "covered", "own-bug"),
        ("unattended", "filed", None),
        ("dry-run", "would-file", "dry-run"),
    ]
    for mode, outcome, reason in rows:
        run_id = _old_run(old, NOW)
        old._conn.execute("UPDATE run SET mode = ? WHERE id = ?", (mode, run_id))
        package = old.add_package_evaluation(run_id, "eclib", "2", package_facts("eclib"))
        old._conn.execute(
            "INSERT INTO case_evaluation (package_evaluation_id, case_name, outcome, reason) "
            "VALUES (?, 'leftover-binary', ?, ?)",
            (package, outcome, reason),
        )
    old.close()

    store = Store.open(state)
    answered = [
        r[0] for r in store._conn.execute("SELECT answered FROM case_evaluation ORDER BY id")
    ]
    assert answered == ["yes", "yes", "yes", "no", "no", None, None, None]


def test_migration_0024_backfills_yes_for_every_interactive_intent(tmp_path):
    """Review (2026-12-06, Gemini): no intent is ever committed on a `no`
    (the writer returns before one is created), so every intent that
    already exists in an interactive run's history was answered `yes`,
    the same way migration 0017 read old case evaluations' answers back
    from their outcomes. A store that had never reached 0023 at all."""
    from .test_writer_filing import KEY, NOW, PROPOSAL, _condition

    state = str(tmp_path)
    old = Store.open(state, migrations=MIGRATIONS[:22])
    interactive_run = _old_run(old, NOW)
    old._conn.execute("UPDATE run SET mode = 'interactive' WHERE id = ?", (interactive_run,))
    unattended_run = _old_run(old, NOW)
    old._conn.execute("UPDATE run SET mode = 'unattended' WHERE id = ?", (unattended_run,))
    done = _old_intent(old, interactive_run, KEY, PROPOSAL, _condition(), NOW, bug=1)
    pending = _old_intent(old, interactive_run, KEY, PROPOSAL, _condition(), NOW)
    unattended = _old_intent(old, unattended_run, KEY, PROPOSAL, _condition(), NOW, bug=2)
    old.close()

    store = Store.open(state)
    answered = {r[0]: r[1] for r in store._conn.execute("SELECT id, answered FROM intent")}
    assert answered[done] == "yes"
    assert answered[pending] == "yes"
    assert answered[unattended] is None


def test_migration_0024_still_backfills_a_store_that_already_reached_0023(tmp_path):
    """Review (2026-12-06, Kimi): migrations are forward-only, chosen by
    ``PRAGMA user_version`` alone, so adding the backfill to 0023 itself
    (as first done) never ran it on a store that had already applied
    0023's plain column add. Reproduces that exact shape: a store at
    version 23, with no backfill, reopened once 0024 exists."""
    from .test_writer_filing import KEY, NOW, PROPOSAL, _condition

    state = str(tmp_path)
    old = Store.open(state, migrations=MIGRATIONS[:23])
    interactive_run = _old_run(old, NOW)
    old._conn.execute("UPDATE run SET mode = 'interactive' WHERE id = ?", (interactive_run,))
    done = _old_intent(old, interactive_run, KEY, PROPOSAL, _condition(), NOW, bug=1)
    old.close()

    version, _ = _schema(tmp_path)
    assert version == 23

    store = Store.open(state)
    answered = {r[0]: r[1] for r in store._conn.execute("SELECT id, answered FROM intent")}
    assert answered[done] == "yes"
