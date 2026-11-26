"""Interpretation point **failure extraction** (slice 11; tickets 02, 03)."""

import datetime

import pytest

from pmtriage.points import failure_extraction as fe

from .fakes import sbuild_log


def test_the_failing_stage_is_the_build_section_of_the_log():
    log = sbuild_log(["dh_auto_build", "make: *** [all] Error 1"])
    stage = fe.failing_stage(log)
    lines = log.splitlines()
    assert lines[stage.start : stage.end] == [
        "",
        "dh_auto_build",
        "make: *** [all] Error 1",
        "",
    ]


def _input(log, architecture="amd64"):
    return fe.FailureExtractionInput(
        source="fontpens",
        version="0.4.0-1",
        architecture=architecture,
        log="0" * 64,
        stage=fe.failing_stage(log),
    )


def _extract(log, answerer=fe.heuristic):
    return fe.extract(_input(log), log, answerer=answerer)


@pytest.mark.parametrize(
    ("line", "label"),
    [
        ("make[1]: *** [debian/rules:12: override_dh_auto_test] Error 1", "testsuite-failure"),
        (
            "dpkg-gensymbols: error: some symbols or patterns disappeared",
            "dpkg-gensymbols-mismatch",
        ),
        ("dh_missing: error: missing files, aborting", "dh-missing-files"),
        ("configure: error: C compiler cannot create executables", "configure-error"),
        (
            "src/widget.c:42:5: error: 'foo' undeclared (first use in this function)",
            "compiler-error",
        ),
        # The old matcher's missing-library-or-header (build plan, choices).
        ("/usr/bin/ld: cannot find -lfoo: No such file or directory", "compiler-error"),
        ("E: Build killed with signal TERM after 150 minutes of inactivity", "builder-failure"),
        ("cp: error writing 'out/big.o': No space left on device", "builder-failure"),
    ],
)
def test_each_label_quotes_its_line_verbatim(line, label):
    log = sbuild_log(["dh_auto_build", f"   {line}  ", "make: *** [binary] Error 2"])
    extraction = _extract(log)
    assert extraction.unsure_source is None
    assert extraction.answer == fe.FailureExtractionAnswer(
        outcome="found", label=label, excerpt=[f"   {line}  "]
    )


def _answering(*lines, label="compiler-error"):
    """An answerer that says ``lines``, as a model might."""

    def answerer(inp, log):
        return fe.FailureExtractionAnswer(outcome="found", label=label, excerpt=list(lines))

    return answerer


LOG = sbuild_log(["dh_auto_build", "src/a.c:1:1: error: boom", "make: *** [all] Error 1"])


def test_an_excerpt_altered_by_one_character_fails_the_verbatim_check():
    extraction = _extract(LOG, _answering("dh_auto_build", "src/a.c:1:1: error: Boom"))
    assert extraction.unsure_source == "check-failed"
    assert extraction.errors == [("not_verbatim", ["excerpt", 1])]
    assert extraction.effective == fe.UNSURE
    # What the answerer said is kept, for evaluation.
    assert extraction.answer.excerpt[1] == "src/a.c:1:1: error: Boom"


def test_a_real_line_outside_the_failing_stage_fails_the_stage_check():
    extraction = _extract(LOG, _answering("E: Build failure (dpkg-buildpackage died)"))
    assert extraction.unsure_source == "check-failed"
    assert extraction.errors == [("outside_stage", ["excerpt", 0])]


def test_no_signature_is_an_unsure_the_heuristic_declined():
    extraction = _extract(sbuild_log(["dh_auto_build", "make: *** [all] Error 1"]))
    assert (extraction.answer, extraction.unsure_source, extraction.errors) == (
        fe.UNSURE,
        "declined",
        None,
    )


def test_a_log_without_a_build_stage_is_declined():
    extraction = _extract("Fail-Stage: build\nsrc/a.c:1:1: error: boom\n")
    assert extraction.unsure_source == "declined"


def test_the_wrapper_lines_reporting_a_failed_step_are_no_excerpt():
    # They say a step failed, not why: the heuristic declines rather than
    # call them a compiler error (probe of 692 logs, build plan slice 11).
    log = sbuild_log(
        [
            "dh_auto_build: error: make -j4 returned exit code 2",
            "make: *** [debian/rules:8: binary] Error 25",
            "dpkg-buildpackage: error: debian/rules binary subprocess failed with exit status 2",
        ]
    )
    assert _extract(log).unsure_source == "declined"


def test_the_store_keeps_the_two_unsure_sources_apart_and_the_summary_counts_them(tmp_path):
    from pmtriage import summary
    from pmtriage.store import AnswerRecord, Store

    from .fakes import package_facts

    at = datetime.datetime(2026, 11, 21, tzinfo=datetime.timezone.utc)
    store = Store.open(str(tmp_path / "state"))
    run_id = store.start_run(
        started_at=at,
        mode="dry-run",
        excuses_generated=at,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )
    package = store.add_package_evaluation(run_id, "fontpens", "0.4.0-1", package_facts())
    declined = _extract(sbuild_log(["make: *** [all] Error 1"]))
    failed = _extract(LOG, _answering("src/a.c:1:1: error: Boom"))
    records = [
        AnswerRecord(
            point=fe.POINT,
            input=e.input,
            answerer_kind="heuristic",
            answerer_version=fe.HEURISTIC_VERSION,
            answer=e.answer,
            unsure_source=e.unsure_source,
            validation_errors=e.errors,
        )
        for e in (declined, failed)
    ]
    store.add_case_evaluation(
        package,
        case="ftbfs",
        outcome="report-only",
        reason="builder-failure",
        detail=None,
        condition=None,
        proposal=None,
        answers=records,
        created_at=at,
    )
    rows = store.answers_for_run(run_id)
    assert [(a.unsure_source, a.validation_errors) for a in rows] == [
        ("declined", None),
        ("check-failed", [("not_verbatim", ["excerpt", 0])]),
    ]
    text = summary.render(summary.load(store, run_id))
    assert "failure extraction: 2 answers, 2 unsure (declined 1, check failed 1)" in text


@pytest.mark.parametrize(
    "fields",
    [
        {"outcome": "unsure", "label": "compiler-error"},
        {"outcome": "unsure", "excerpt": ["src/a.c:1:1: error: boom"]},
        {"outcome": "found", "label": "compiler-error"},
        {"outcome": "found", "excerpt": ["src/a.c:1:1: error: boom"]},
    ],
)
def test_found_has_both_a_label_and_lines_and_unsure_has_neither(fields):
    # Review of slice 11: lines on an unsure answer would skip the checks
    # and pass for a decline.
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        fe.FailureExtractionAnswer.model_validate(fields)


def test_trim_keeps_the_root_cause_above_the_conclusion_and_drops_the_rest():
    # From the old tests/test_buildlog.py: the error sits just above
    # dpkg-buildpackage's conclusion; output far above it, or after it,
    # is not the failure.
    lines = ["configure: error: optional feature disabled, continuing"]
    lines += [f"build step {i}" for i in range(300)]
    lines += [
        "dh_auto_test: error: make check returned exit code 2",
        "make[1]: *** [debian/rules:25: override_dh_auto_test] Error 25",
        "dpkg-buildpackage: error: debian/rules binary subprocess failed",
    ]
    lines += [f"scan-for-processes teardown {i}" for i in range(20)]
    window = fe.trim(lines)
    assert "dh_auto_test: error: make check returned exit code 2" in window
    assert lines[0] not in window
    assert "scan-for-processes teardown 19" not in window
    answer = _extract(sbuild_log(lines)).answer
    assert (answer.label, answer.excerpt) == (
        "testsuite-failure",
        ["dh_auto_test: error: make check returned exit code 2"],
    )


def test_a_specific_signature_wins_over_the_generic_compiler_error():
    # From the old tests/test_buildlog.py, with a label that still exists:
    # the compiler-error line comes first, the specific label still wins.
    log = sbuild_log(
        [
            "src/a.c:1:1: error: boom",
            "dpkg-gensymbols: error: some symbols or patterns disappeared",
        ]
    )
    assert _extract(log).answer.label == "dpkg-gensymbols-mismatch"
