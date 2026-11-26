"""The annotation writer (tickets 03, 10): one judgement on exactly one
record, from the local user, append-only."""

import datetime
import sqlite3

import pytest
from pydantic import ValidationError

from pmtriage import annotations
from pmtriage.annotations import Annotation
from pmtriage.partition import MissedBlockage
from pmtriage.points.bug_coverage import BugCoverageAnswer, CoveringBug
from pmtriage.points.failure_extraction import FailureExtractionAnswer
from pmtriage.store import DB_NAME, Store

AT = datetime.datetime(2026, 11, 19, 10, 0, tzinfo=datetime.timezone.utc)


@pytest.fixture
def case_id(tmp_path):
    from .fakes import package_facts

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
    facts = package_facts(reasons=["cruft"], current_age=3.0)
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


FOUND = FailureExtractionAnswer(outcome="found", label="compiler-error", excerpt=["a.c: error: x"])


def test_a_wrong_label_on_an_extraction_answer_can_carry_the_correct_answer():
    a = Annotation.model_validate(_wrong(answer_id=1, part="label", correct_answer=FOUND))
    assert a.correct_answer == FOUND


def _wrong(**kw):
    return {
        "assessment": "wrong",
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
        Annotation.model_validate(_wrong(case_evaluation_id=1, assessment="right"))


def test_a_recorded_annotation_reads_back_with_its_typed_correct_answer(case_id):
    store, run_id, case = case_id
    annotations.record(store, Annotation.model_validate(_wrong(case_evaluation_id=case)))
    [row] = store.annotations(run_id)
    assert (row.case_evaluation_id, row.assessment, row.part, row.who, row.created_at) == (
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
            _wrong(case_evaluation_id=case, assessment="right", part=None, correct_answer=None)
        ),
    )
    assert [a.assessment for a in store.annotations(run_id)] == ["wrong", "right"]
    conn = sqlite3.connect(str(tmp_path / "state" / DB_NAME))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        with conn:
            conn.execute("UPDATE annotation SET verdict = 'right' WHERE id = ?", (first,))


def test_who_is_the_local_user_name(monkeypatch):
    monkeypatch.setenv("LOGNAME", "someone")
    assert annotations.local_user() == "someone"


@pytest.mark.parametrize(
    "fields",
    [
        # a right annotation has no correct answer
        {"assessment": "right", "part": None},
        # a coverage correction names its correct answer
        {"correct_answer": None},
        # each correct answer on the record it fits
        {"answer_id": 1, "case_evaluation_id": None},
        {"correct_answer": BugCoverageAnswer(verdict="covers")},
        # case and other judge the case evaluation
        {"part": "case", "answer_id": 1, "case_evaluation_id": None, "correct_answer": None},
        # excerpt and label judge the extraction answer, not the case
        {"part": "excerpt", "correct_answer": None},
        # an extraction answer corrects only an excerpt or a label
        {"part": "other", "correct_answer": FOUND},
        {"answer_id": 1, "case_evaluation_id": None, "correct_answer": FOUND},
    ],
)
def test_an_annotation_refuses_fields_that_do_not_fit_together(fields):
    with pytest.raises(ValidationError):
        Annotation.model_validate({**_wrong(case_evaluation_id=1), **fields})


def _package(store, run_id, source="eclib"):
    from .fakes import package_facts

    return store.add_package_evaluation(run_id, source, "2", package_facts(source=source))


def test_a_missed_blockage_is_judged_on_its_package_evaluation(case_id):
    store, run_id, _ = case_id
    package = _package(store, run_id, "foo")
    missed = MissedBlockage(case="ftbfs")
    annotations.record(
        store,
        Annotation.model_validate(
            _wrong(package_evaluation_id=package, part="case", correct_answer=missed)
        ),
    )
    [row] = store.annotations(run_id)
    assert (row.package_evaluation_id, row.part, row.correct_answer) == (package, "case", missed)


def test_a_missed_blockage_may_name_no_case_but_never_an_unknown_one():
    assert MissedBlockage(case=None).case is None
    with pytest.raises(ValidationError, match="unknown case"):
        MissedBlockage(case="autopkgtest")


@pytest.mark.parametrize(
    "fields",
    [
        # a package evaluation is judged as a whole: part case only
        {"part": "other", "correct_answer": MissedBlockage(case=None)},
        {"part": "case", "correct_answer": None},
        # a missed blockage corrects only a package evaluation
        {"package_evaluation_id": None, "case_evaluation_id": 1, "part": "case"},
        # one record only
        {"case_evaluation_id": 1},
    ],
)
def test_a_package_annotation_refuses_fields_that_do_not_fit(fields):
    base = _wrong(package_evaluation_id=1, part="case", correct_answer=MissedBlockage(case=None))
    with pytest.raises(ValidationError):
        Annotation.model_validate({**base, **fields})


def test_no_bug_covering_a_case_evaluation_is_a_does_not_cover_correction():
    a = Annotation.model_validate(
        _wrong(case_evaluation_id=1, correct_answer=BugCoverageAnswer(verdict="does-not-cover"))
    )
    assert a.correct_answer == BugCoverageAnswer(verdict="does-not-cover")


def test_annotated_inputs_are_found_in_a_later_run_by_their_hash(case_id):
    store, run_id, _ = case_id
    first = _package(store, run_id, "foo")
    annotations.record(
        store,
        Annotation(
            package_evaluation_id=first,
            assessment="right",
            source="human-reviewed",
            who="seb",
            created_at=AT,
        ),
    )
    later = store.start_run(
        started_at=AT,
        mode="dry-run",
        excuses_generated=AT,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )
    same = _package(store, later, "foo")
    _package(store, later, "bar")
    assert store.annotated_packages(later) == {same}
