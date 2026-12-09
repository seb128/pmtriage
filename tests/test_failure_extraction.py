"""Interpretation point **failure extraction** (slice 11; tickets 02, 03)."""

import datetime
import pathlib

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
        ("FAILED tests/test_widget.py::test_draw - AssertionError", "testsuite-failure"),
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
        # Not a compiler's diagnostic: quoted, labelled ``other`` (journal #32).
        ("Error: debian/control needs updating from debian/control.in.", "other"),
    ],
)
def test_each_label_quotes_its_line_verbatim(line, label):
    log = sbuild_log(["dh_auto_build", f"{line}  ", "make: *** [binary] Error 2"])
    extraction = _extract(log)
    assert extraction.unsure_source is None
    assert extraction.answer == fe.FailureExtractionAnswer(
        outcome="found", label=label, excerpt=[f"{line}  "]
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


def test_the_window_is_the_end_of_the_step_that_failed():
    # Output far above the failing step, or after its failure, is not the
    # failure; nor are the lines saying the step failed (alpha-2).
    lines = ["configure: error: optional feature disabled, continuing"]
    lines += [f"build step {i}" for i in range(300)]
    lines += [
        "   dh_auto_test -a",
        "test 1 ... ok",
        "dh_auto_test: error: make check returned exit code 2",
        "make[1]: *** [debian/rules:25: override_dh_auto_test] Error 25",
        "dpkg-buildpackage: error: debian/rules binary subprocess failed",
    ]
    lines += [f"scan-for-processes teardown {i}" for i in range(20)]
    window = fe.trim(lines)
    assert window.lines == lines[302:306]
    assert window.test_step
    assert _extract(sbuild_log(lines)).unsure_source == "declined"


def test_parallel_make_s_error_is_found_above_and_below_its_first_failure():
    # Journal #32: xilinx-runtime's error 434 lines above the conclusion;
    # with -j, a compiler's error can also come out after make's.
    error = "src/machdep.c:457:32: error: '_PATH_SCOREFILE' undeclared"
    for at in ("above", "below"):
        lines = ["   dh_auto_build"]
        lines += [error] if at == "above" else []
        lines += ["make[1]: *** [GNUmakefile:18: main.o] Error 1"]
        lines += [f"cc -c file{i}.c" for i in range(300)]
        lines += [error] if at == "below" else []
        lines += [
            "dh_auto_build: error: make -j8 returned exit code 2",
            "dpkg-buildpackage: error: debian/rules build subprocess failed",
        ]
        answer = _extract(sbuild_log(lines)).answer
        assert (answer.label, answer.excerpt) == ("compiler-error", [error])


def test_a_command_echo_is_never_evidence():
    # Journal #23: 147 of 285 testsuite-failure answers quoted it.
    log = sbuild_log(
        [
            "   dh_auto_test -a",
            "   debian/rules override_dh_auto_test",
            "make[1]: *** [debian/rules:12: override_dh_auto_test] Error 1",
        ]
    )
    assert _extract(log).unsure_source == "declined"


def test_an_unnamed_error_in_the_test_step_is_a_testsuite_failure():
    log = sbuild_log(
        [
            "   debian/rules override_dh_auto_test",
            "Traceback (most recent call last):",
            '  File "run.py", line 3, in <module>',
            "ConnectionError: (2059, 'plugin cannot be loaded')",
            "make[1]: *** [debian/rules:15: override_dh_auto_test] Error 1",
        ]
    )
    answer = _extract(log).answer
    assert (answer.label, answer.excerpt) == (
        "testsuite-failure",
        ["ConnectionError: (2059, 'plugin cannot be loaded')"],
    )


def test_an_error_line_is_preferred_to_a_warning_line_of_its_signature():
    log = sbuild_log(
        [
            "   dh_makeshlibs -a",
            "dpkg-gensymbols: warning: some new symbols appeared",
            "dpkg-gensymbols: error: some symbols or patterns disappeared",
            "dh_makeshlibs: error: failing due to earlier errors",
        ]
    )
    assert _extract(log).answer.excerpt == [
        "dpkg-gensymbols: error: some symbols or patterns disappeared"
    ]


def test_a_bug_quotes_a_long_line_cut_and_the_answer_keeps_it_whole():
    line = "AssertionError: " + "x" * 6000
    assert fe.quoted(line) == line[: fe.MAX_QUOTED_LINE] + " [...]"
    assert fe.quoted("short") == "short"


def test_an_empty_build_stage_is_declined():
    # Review of alpha-2: an empty window, not an IndexError.
    assert fe.trim([]) == fe.Window(lines=[], test_step=False)
    assert _extract(sbuild_log([])).unsure_source == "declined"


def test_a_test_step_is_known_by_its_failure_line_without_an_echo():
    # Review of alpha-2 (httrack): no echo, and make's line comes first.
    window = fe.trim(
        [
            "Ran 3 tests, ConnectionError: (2059, 'refused')",
            "make[1]: *** [Makefile:900: check] Error 1",
            "dh_auto_test: error: make -j4 check returned exit code 2",
            "dpkg-buildpackage: error: debian/rules binary subprocess failed",
        ]
    )
    assert window.test_step


def test_a_debhelper_name_with_digits_starts_its_step():
    # Review of alpha-2: dh_python3 was missed, the window reached back
    # into dh_auto_test's step.
    lines = [
        "   dh_auto_test -O--buildsystem=pybuild",
        "test.c:1:1: warning: unused",
        "   dh_python3 -O--buildsystem=pybuild",
        "E: dh_python3 dh_python3:190: no package to act on",
        "dh_python3: error: failing",
        "dpkg-buildpackage: error: debian/rules binary subprocess failed",
    ]
    window = fe.trim(lines)
    assert (window.lines, window.test_step) == (lines[3:], False)


def test_cmake_s_configuring_incomplete_ends_the_window_whatever_failed_first():
    # Review of alpha-2: a try-compile's make line before it, then the
    # CMakeCache.txt dump.
    lines = [
        "   dh_auto_configure -a",
        "CMake Error at CMakeLists.txt:3 (find_package):",
        "make[1]: *** [CMakeFiles/cmTC.dir/build.make:98: cmTC.o] Error 1",
        "-- Configuring incomplete, errors occurred!",
        "SOME_CACHE_VAR:STRING=error: stale cache value",
        "dh_auto_configure: error: cmake returned exit code 1",
        "dpkg-buildpackage: error: debian/rules binary subprocess failed",
    ]
    assert fe.trim(lines).lines == lines[1:4]
    assert _extract(sbuild_log(lines)).answer.label == "configure-error"


def test_without_an_echo_the_window_starts_within_the_stage_s_tail():
    # Review of alpha-2 (libreoffice): a make error far up a rules file
    # without dh made an 11,847-line window.
    lines = ["make[2]: *** [old.mk:1: ignored] Error 1 (ignored)"]
    lines += [f"build {i}" for i in range(1000)]
    lines += [
        "a.c:1:1: error: boom",
        "make: *** [debian/rules:8: build] Error 2",
        "dpkg-buildpackage: error: debian/rules build subprocess failed",
    ]
    window = fe.trim(lines)
    assert lines[0] not in window.lines
    assert window.lines[-3:] == lines[-3:]


@pytest.mark.parametrize(
    ("line", "label"),
    [
        ("PHP Fatal error:  Uncaught Error: Class not found", "testsuite-failure"),
        ("Some test(s) failed.", "testsuite-failure"),
    ],
)
def test_review_of_alpha_2_s_pattern_slips(line, label):
    # PHP's Fatal error is not a compiler's; Automake says test(s).
    log = sbuild_log(["   dh_auto_test", line, "make[1]: *** [Makefile:9: check] Error 1"])
    assert _extract(log).answer.label == label


FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "buildlogs"

#: Trimmed logs of runs 38, 58 and 63, with the lines Sebastien named as
#: right (journal #24, #32; build plan backlog "alpha-2").
RIGHT = {
    # Run 38: the FAIL: block and its traceback, not the assertion alone.
    "autopkgtest_6.2_amd64": (
        "testsuite-failure",
        [
            "FAIL: test_build_parallel (__main__.NullRunner.test_build_parallel)",
            "--build-parallel option",
            "Traceback (most recent call last):",
            '  File "/<<PKGBUILDDIR>>/tests/autopkgtest", line 2276, in test_build_parallel',
            '    self.assertRegex(err, r"(?m)^BUILD_OPTIONS=.*\\bparallel=17\\b")',
            "    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^",
            '  File "/<<PKGBUILDDIR>>/tests/autopkgtest", line 427, in assertRegex',
            "    super().assertRegex(text, regex, msg=None)",
            "    ~~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^",
            "AssertionError: Regex didn't match: ...",  # the line is 6 KB
        ],
    ),
    # Run 38: dh_makeshlibs failed, not the tests; the error, not the warning.
    "libraw_0.22.3-1exp1_armhf": (
        "dpkg-gensymbols-mismatch",
        [
            "dpkg-gensymbols: error: some symbols or patterns disappeared in the symbols file:"
            " see diff output below"
        ],
    ),
    "libraw_0.22.3-1exp1_i386": (
        "dpkg-gensymbols-mismatch",
        [
            "dpkg-gensymbols: error: some symbols or patterns disappeared in the symbols file:"
            " see diff output below"
        ],
    ),
    # Run 58: the missing REQUIRED package and the CMake Error (4344-4350),
    # not the wrapper, 3,000 lines of CMakeCache.txt above the conclusion
    # (over 200 in the fixture, so only Configuring incomplete reaches it).
    "koko_26.08.3-0ubuntu1_riscv64": (
        "configure-error",
        [
            "-- The following REQUIRED packages have not been found:",
            "",
            " * KF6KirigamiAppComponents",
            "   Required for Shortcuts configuration",
            "",
            "CMake Error at /usr/share/cmake-4.4/Modules/FeatureSummary.cmake:869 (message):",
            "  feature_summary() Error: REQUIRED package(s) are missing, aborting CMake",
            "  run.",
        ],
    ),
    # Run 58: the test's block down to the assertion (2668-2673), not
    # cargo's rerun hint, nor the backtrace.
    "rust-rust-apt_0.11.3-2_arm64": (
        "testsuite-failure",
        [
            "---- records::fields stdout ----",
            "",
            "thread 'records::fields' (11549) panicked at tests/records.rs:11:9:",
            "assertion `left == right` failed",
            '  left: "Ubuntu Developers <ubuntu-devel-discuss@lists.ubuntu.com>"',
            ' right: "APT Development Team <deity@lists.debian.org>"',
        ],
    ),
    # Run 63: not a compiler error; the next line names the option.
    "apache-arrow_26.0.1-1_arm64": (
        "other",
        [
            "ERROR: Unrecognized options in pyproject.toml:",
            "  tool.scikit-build.sdist.force-include -> Did you mean: "
            "tool.scikit-build.sdist.include, tool.scikit-build.sdist.exclude, "
            "tool.scikit-build.sdist.inclusion-mode?",
        ],
    ),
    "plpgsql-check_2.11.1-1_s390x": (
        "other",
        [
            "Error: debian/control needs updating from debian/control.in. "
            "Run 'pg_buildext updatecontrol'."
        ],
    ),
    # Run 63: the OperationalError (2736), not make's echo of the target.
    "geoalchemy2_0.21.0~rc0-1_amd64": (
        "testsuite-failure",
        [
            'MySQLdb._exceptions.OperationalError: (2059, "Authentication plugin '
            "'mysql_native_password' cannot be loaded: ...",
        ],
    ),
    # Run 63: parallel make built on for 434 lines past the error (216 in
    # the fixture: still beyond alpha-1's 150-line window).
    "xilinx-runtime_2.8.743-0ubuntu14_arm64": (
        "compiler-error",
        [
            "/<<PKGBUILDDIR>>/src/runtime_src/core/common/config_reader.cpp:136:51: "
            "error: expected unqualified-id before ‘&’ token"
        ],
    ),
}


@pytest.mark.parametrize("name", sorted(RIGHT))
def test_the_reviewed_logs_get_the_lines_named_right(name):
    log = (FIXTURES / f"{name}.log").read_text(encoding="utf-8")
    extraction = _extract(log)
    assert extraction.unsure_source is None
    label, lines = RIGHT[name]
    answer = extraction.answer
    assert answer.label == label
    # A line ending in "..." is named by its start.
    named = [
        got[: len(want) - 3] + "..." if want.endswith("...") else got
        for got, want in zip(answer.excerpt, lines, strict=False)
    ]
    assert (len(answer.excerpt), named) == (len(lines), lines)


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
