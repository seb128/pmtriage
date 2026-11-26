"""The answer and annotation tables (ticket 03), empty until later slices:
their columns and the rules the schema itself enforces."""

import sqlite3

import pytest

from pmtriage.store import DB_NAME, Store


@pytest.fixture
def db(tmp_path):
    Store.open(str(tmp_path)).close()
    conn = sqlite3.connect(str(tmp_path / DB_NAME), isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(
        """
        INSERT INTO run (id, started_at, mode, excuses_generated, devel_series,
            pipeline_commit, config_hash, partial)
            VALUES (1, 't', 'dry-run', 't', 'tenacious', 'abc', 'h', 0);
        INSERT INTO snapshot VALUES ('in', 'X', 1, '{}');
        INSERT INTO snapshot VALUES ('ans', 'Y', 1, '{}');
        INSERT INTO package_evaluation VALUES (1, 1, 'eclib', '1', 'in');
        INSERT INTO case_evaluation (id, package_evaluation_id, case_name, outcome)
            VALUES (1, 1, 'leftover-binary', 'would-file');
        """
    )
    yield conn
    conn.close()


def _columns(conn, table):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def test_answer_columns(db):
    assert _columns(db, "answer") == [
        "id",
        "case_evaluation_id",
        "point",
        "input_hash",
        "answerer_kind",
        "answerer_version",
        "answer_hash",
        "unsure_source",
        "validation_errors",
        "created_at",
    ]


def test_annotation_columns(db):
    assert _columns(db, "annotation") == [
        "id",
        "answer_id",
        "case_evaluation_id",
        "package_evaluation_id",
        "verdict",
        "correct_answer_hash",
        "source",
        "who",
        "created_at",
        "note",
        "part",
    ]


def _answer(db, kind="heuristic", answer="ans", unsure=None, errors=None):
    return db.execute(
        "INSERT INTO answer (case_evaluation_id, point, input_hash, answerer_kind, "
        "answerer_version, answer_hash, unsure_source, validation_errors, created_at) "
        "VALUES (1, 'bug-coverage', 'in', ?, '1', ?, ?, ?, 't')",
        (kind, answer, unsure, errors),
    ).lastrowid


def test_answers_found_declined_and_check_failed_are_accepted(db):
    _answer(db)
    _answer(db, answer=None, unsure="declined")
    _answer(db, unsure="check-failed", errors='[["value_error", ["excerpt", 0]]]')
    assert db.execute("SELECT count(*) FROM answer").fetchone()[0] == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"kind": "oracle"},
        {"answer": None},
        {"unsure": "maybe"},
        {"errors": '[["value_error", ["excerpt"]]]'},
        {"unsure": "declined", "errors": '[["value_error", ["excerpt"]]]'},
        {"unsure": "check-failed"},
        {"unsure": "check-failed", "errors": "not-json"},
        {"unsure": "check-failed", "errors": "[]"},
        {"unsure": "check-failed", "errors": '{"type": "value_error"}'},
        {"unsure": "check-failed", "errors": '[["value_error"]]'},
        {"unsure": "check-failed", "errors": '[[1, ["excerpt"]]]'},
        {"unsure": "check-failed", "errors": '[["value_error", "excerpt"]]'},
        {"unsure": "check-failed", "errors": '[["value_error", [1.5]]]'},
        {"unsure": "check-failed", "errors": '[["value_error", ["a"], "extra"]]'},
    ],
)
def test_answer_schema_refuses_inconsistent_rows(db, kwargs):
    with pytest.raises(sqlite3.IntegrityError):
        _answer(db, **kwargs)


def test_answer_input_must_be_a_stored_snapshot(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO answer (case_evaluation_id, point, input_hash, answerer_kind, "
            "answerer_version, answer_hash, created_at) "
            "VALUES (1, 'p', 'missing', 'heuristic', '1', 'ans', 't')"
        )


def _annotate(db, answer_id=None, case_id=None, verdict="right"):
    return db.execute(
        "INSERT INTO annotation (answer_id, case_evaluation_id, verdict, source, who, "
        "created_at) VALUES (?, ?, ?, 'human-reviewed', 'seb', 't')",
        (answer_id, case_id, verdict),
    ).lastrowid


def test_an_annotation_judges_exactly_one_answer_or_case_evaluation(db):
    answer = _answer(db)
    _annotate(db, answer_id=answer)
    _annotate(db, case_id=1, verdict="wrong")
    with pytest.raises(sqlite3.IntegrityError):
        _annotate(db)
    with pytest.raises(sqlite3.IntegrityError):
        _annotate(db, answer_id=answer, case_id=1)
    with pytest.raises(sqlite3.IntegrityError):
        _annotate(db, case_id=1, verdict="unsure")


def test_annotations_are_append_only(db):
    row = _annotate(db, case_id=1)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE annotation SET verdict = 'wrong' WHERE id = ?", (row,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("DELETE FROM annotation")


def test_a_replacing_insert_cannot_change_an_annotation(db):
    row = _annotate(db, case_id=1)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(
            "INSERT OR REPLACE INTO annotation (id, case_evaluation_id, verdict, source, who, "
            "created_at) VALUES (?, 1, 'wrong', 'human-reviewed', 'seb', 't')",
            (row,),
        )
    assert db.execute("SELECT verdict FROM annotation").fetchall() == [("right",)]


def test_validation_errors_cannot_be_changed_into_an_invalid_shape(db):
    row = _answer(db, unsure="check-failed", errors='[["value_error", ["excerpt", 0]]]')
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE answer SET validation_errors = '[[\"x\"]]' WHERE id = ?", (row,))


def test_the_pending_lookup_uses_indexes_not_a_scan_of_history(tmp_path):
    from pmtriage import store as store_mod

    s = store_mod.Store.open(str(tmp_path))
    plan = s._conn.execute("EXPLAIN QUERY PLAN " + store_mod.CASE_EVALUATIONS_SQL, (1,)).fetchall()
    details = [r[-1] for r in plan]
    assert not [d for d in details if d.startswith("SCAN") and ("c2" in d or "p2" in d)], details
