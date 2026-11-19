"""The annotation writer (tickets 03, 10): one judgement on exactly one
record, from the local user, append-only."""

import datetime
import sqlite3

import pytest
from pydantic import ValidationError

from pmtriage import annotations
from pmtriage.annotations import Annotation
from pmtriage.points.bug_coverage import CoveringBug
from pmtriage.store import DB_NAME, Store

AT = datetime.datetime(2026, 11, 19, 10, 0, tzinfo=datetime.timezone.utc)


@pytest.fixture
def case_id(tmp_path):
    from pmtriage.facts import PackageFacts

    store = Store.open(str(tmp_path / "state"))
    run_id = store.start_run(
        started_at=AT,
        mode="interactive",
        excuses_generated=AT,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )
    facts = PackageFacts(
        source="eclib",
        old_version="1",
        new_version="2",
        reasons=["cruft"],
        current_age=3.0,
        old_binaries_left=[],
        old_binaries={},
        linked_bugs=[],
    )
    package = store.add_package_evaluation(run_id, "eclib", "2", facts)
    case = store.add_case_evaluation(
        package,
        case="leftover-binary",
        outcome="would-file",
        reason="declined",
        detail=None,
        condition=None,
        proposal=None,
    )
    return store, run_id, case


def _wrong(**kw):
    return {
        "verdict": "wrong",
        "part": "coverage",
        "correct_answer": CoveringBug(bug=2200001),
        "source": "human-reviewed",
        "who": "sebastien",
        "created_at": AT,
        **kw,
    }


def test_an_annotation_is_on_exactly_one_record():
    with pytest.raises(ValidationError, match="exactly one record"):
        Annotation.model_validate(_wrong())
    with pytest.raises(ValidationError, match="exactly one record"):
        Annotation.model_validate(_wrong(answer_id=1, case_evaluation_id=1))


def test_a_wrong_annotation_names_its_part_and_a_right_one_none():
    with pytest.raises(ValidationError, match="part"):
        Annotation.model_validate(_wrong(case_evaluation_id=1, part=None))
    with pytest.raises(ValidationError, match="part"):
        Annotation.model_validate(_wrong(case_evaluation_id=1, verdict="right"))


def test_a_recorded_annotation_reads_back_with_its_typed_correct_answer(case_id):
    store, run_id, case = case_id
    annotations.record(store, Annotation.model_validate(_wrong(case_evaluation_id=case)))
    [row] = store.annotations(run_id)
    assert (row.case_evaluation_id, row.verdict, row.part, row.who, row.created_at) == (
        case,
        "wrong",
        "coverage",
        "sebastien",
        AT,
    )
    assert row.correct_answer == CoveringBug(bug=2200001)


def test_a_correction_is_a_new_row_and_rows_are_never_changed(case_id, tmp_path):
    store, run_id, case = case_id
    first = annotations.record(store, Annotation.model_validate(_wrong(case_evaluation_id=case)))
    annotations.record(
        store,
        Annotation.model_validate(
            _wrong(case_evaluation_id=case, verdict="right", part=None, correct_answer=None)
        ),
    )
    assert [a.verdict for a in store.annotations(run_id)] == ["wrong", "right"]
    conn = sqlite3.connect(str(tmp_path / "state" / DB_NAME))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        with conn:
            conn.execute("UPDATE annotation SET verdict = 'right' WHERE id = ?", (first,))


def test_who_is_the_local_user_name(monkeypatch):
    monkeypatch.setenv("LOGNAME", "someone")
    assert annotations.local_user() == "someone"
