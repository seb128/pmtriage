"""``pmtriage review`` (ticket 10, slice 15): a sample of what an
interactive run never shows, judged one item at a time and recorded as
annotations at once. Measurement only: it never reaches Launchpad."""

import datetime
import random
import warnings

import pytest

from pmtriage import cli, interactive, review
from pmtriage.partition import MissedBlockage
from pmtriage.points import bug_coverage, failure_extraction
from pmtriage.points.bug_coverage import BugCoverageAnswer, BugCoverageInput, CoveringBug, Problem
from pmtriage.points.failure_extraction import FailureExtractionAnswer, FailureExtractionInput
from pmtriage.store import AnswerRecord, Store

from .fakes import ScriptedPrompter, make_bug, package_facts, sbuild_log

AT = datetime.datetime(2026, 11, 26, 10, 0, tzinfo=datetime.timezone.utc)
BUILD_LINES = [
    "gcc -c a.c",
    "a.c:3:1: error: expected ';' before '}' token",
    "make[1]: *** [Makefile:4: a.o] Error 1",
    "dh_auto_build: error: make -j4 returned exit code 2",
]


def _run(store):
    return store.start_run(
        started_at=AT,
        mode="dry-run",
        excuses_generated=AT,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )


def _covered(store, run_id, source, bug=2200001, extra_answers=()):
    package = store.add_package_evaluation(
        run_id, source, "2", package_facts(source=source, reasons=["cruft"])
    )
    inp = BugCoverageInput(
        problem=Problem(case="leftover-binary", source=source, version="2", architectures=[]),
        bug=make_bug(bug, source, title=f"{source}: leftover binaries"),
        blockage_start=AT,
        devel_series="tenacious",
    )
    return store.add_case_evaluation(
        package,
        case="leftover-binary",
        outcome="covered",
        reason=None,
        detail="old binaries left: lib" + source,
        condition=None,
        proposal=None,
        blockage_start=AT,
        bug=bug,
        answers=[
            AnswerRecord(
                point=bug_coverage.POINT,
                input=inp,
                answerer_kind="heuristic",
                answerer_version="alpha-6",
                answer=BugCoverageAnswer(verdict="covers"),
                unsure_source=None,
            ),
            *extra_answers,
        ],
        created_at=AT,
    )


def _extraction(store, run_id, source, lines=BUILD_LINES):
    log = sbuild_log(lines)
    digest = store.put_file(log.encode())
    package = store.add_package_evaluation(
        run_id, source, "2", package_facts(source=source, reasons=["missingbuild"])
    )
    inp = FailureExtractionInput(
        source=source,
        version="2",
        architecture="amd64",
        log=digest,
        stage=failure_extraction.failing_stage(log),
    )
    extraction = failure_extraction.extract(inp, log)
    return store.add_case_evaluation(
        package,
        case="ftbfs",
        outcome="would-file",
        reason=None,
        detail=None,
        condition=None,
        proposal=None,
        answers=[
            AnswerRecord(
                point=failure_extraction.POINT,
                input=inp,
                answerer_kind="heuristic",
                answerer_version=failure_extraction.HEURISTIC_VERSION,
                answer=extraction.answer,
                unsure_source=extraction.unsure_source,
            )
        ],
        created_at=AT,
    )


def _unmatched(store, run_id, source):
    """Blocked by ``depends``, and no case said anything."""
    return store.add_package_evaluation(
        run_id, source, "2", package_facts(source=source, reasons=["depends"])
    )


@pytest.fixture
def store(tmp_path):
    s = Store.open(str(tmp_path / "state"))
    run_id = _run(s)
    for source in ("aa", "ab", "ac"):
        _covered(s, run_id, source)
    for source in ("ba", "bb", "bc"):
        _extraction(s, run_id, source)
    for source in ("ca", "cb", "cc"):
        _unmatched(s, run_id, source)
    return s


def _review(store, answers, *, count=2, buckets=review.BUCKETS, pager=None, seed=1):
    prompter = ScriptedPrompter(answers)
    result = review.review(
        store,
        prompter,
        buckets=buckets,
        count=count,
        rng=random.Random(seed),
        pager=pager or (lambda text: None),
        who="seb",
        now=lambda: AT,
    )
    return result, prompter


def _items(store, count=2, buckets=review.BUCKETS):
    return review.sample(store, store.latest_run_id(), buckets, count, random.Random(1))


def test_sampling_offers_up_to_count_items_per_bucket(store):
    items = _items(store)
    assert [i.bucket for i in items] == ["covered"] * 2 + ["extraction"] * 2 + [
        "nothing-matched"
    ] * 2
    assert {i.source for i in items[:2]} <= {"aa", "ab", "ac"}
    assert {i.source for i in items[2:4]} <= {"ba", "bb", "bc"}
    assert {i.source for i in items[4:]} <= {"ca", "cb", "cc"}


def test_sampling_can_focus_on_one_bucket(store):
    items = _items(store, count=5, buckets=("nothing-matched",))
    assert sorted(i.source for i in items) == ["ca", "cb", "cc"]


def test_a_source_placed_elsewhere_is_not_offered_as_nothing_matched(store):
    sources = {i.source for i in _items(store, count=10) if i.bucket == "nothing-matched"}
    assert sources == {"ca", "cb", "cc"}


def test_already_annotated_inputs_are_not_offered_again_in_a_later_run(store):
    first = {(i.bucket, i.source) for i in _items(store, count=1)}
    _review(store, ["y"] * 3, count=1)  # the same sample: the same seed
    later = _run(store)
    for source in ("aa", "ab", "ac"):
        _covered(store, later, source)
    for source in ("ba", "bb", "bc"):
        _extraction(store, later, source)
    for source in ("ca", "cb", "cc"):
        _unmatched(store, later, source)
    offered = {(i.bucket, i.source) for i in _items(store, count=10)}
    # The extraction inputs are the same for all three logs but their
    # source: each is its own input.
    assert len(offered) == 9 - 3
    assert not first & offered


def test_yes_on_a_covered_item_is_right_on_the_case_and_its_covers_answer(store):
    _review(store, ["y"], count=1, buckets=("covered",))
    rows = store.annotations(store.latest_run_id())
    assert [
        (r.assessment, r.case_evaluation_id is not None, r.answer_id is not None) for r in rows
    ] == [
        ("right", True, False),
        ("right", False, True),
    ]
    assert {r.who for r in rows} == {"seb"}
    assert {r.source for r in rows} == {"human-reviewed"}


def test_no_covering_bug_lands_on_the_covers_answer_and_is_listed_unreported(store):
    result, _ = _review(store, ["n", "b", "none", "wrong package"], count=1, buckets=("covered",))
    [row] = store.annotations(store.latest_run_id())
    assert (row.assessment, row.part, row.note) == ("wrong", "coverage", "wrong package")
    assert row.answer_id is not None
    assert row.correct_answer == BugCoverageAnswer(verdict="does-not-cover")
    [line] = result.unreported
    assert "leftover-binary" in line


def test_another_covering_bug_is_recorded_on_the_case_evaluation(store):
    result, _ = _review(store, ["n", "b", "#2300000", ""], count=1, buckets=("covered",))
    rows = store.annotations(store.latest_run_id())
    on_case = [r for r in rows if r.case_evaluation_id is not None]
    on_answer = [r for r in rows if r.answer_id is not None]
    assert [r.correct_answer for r in on_case] == [CoveringBug(bug=2300000)]
    assert [r.correct_answer for r in on_answer] == [BugCoverageAnswer(verdict="does-not-cover")]
    assert result.unreported == []


def test_a_case_that_does_not_apply_is_judged_on_the_case_evaluation(store):
    _review(store, ["n", "c", ""], count=1, buckets=("covered",))
    [row] = store.annotations(store.latest_run_id())
    assert (row.part, row.case_evaluation_id is not None) == ("case", True)


def test_yes_on_an_extraction_is_right_on_its_answer(store):
    _review(store, ["y"], count=1, buckets=("extraction",))
    [row] = store.annotations(store.latest_run_id())
    assert (row.assessment, row.answer_id is not None) == ("right", True)


def _stage_numbers(store):
    """The 1-based log line numbers of the build stage's lines."""
    [item] = _items(store, count=1, buckets=("extraction",))
    return item.log_lines.index(BUILD_LINES[0]) + 1


def test_a_corrected_excerpt_is_stored_verbatim_from_the_line_range(store):
    first = _stage_numbers(store)
    _review(store, ["n", "e", f"{first + 1}-{first + 2}", ""], count=1, buckets=("extraction",))
    [row] = store.annotations(store.latest_run_id())
    assert row.part == "excerpt"
    assert row.correct_answer == FailureExtractionAnswer(
        outcome="found", label="compiler-error", excerpt=BUILD_LINES[1:3]
    )


def test_a_line_range_outside_the_log_is_refused_at_once(store):
    first = _stage_numbers(store)
    _, prompter = _review(
        store,
        ["n", "e", "9999-10000", "0", "x-y", f"{first + 2}-{first + 1}", f"{first + 1}", ""],
        count=1,
        buckets=("extraction",),
    )
    refusals = [t for t in prompter.shown if "refused" in t]
    assert len(refusals) == 4
    [row] = store.annotations(store.latest_run_id())
    assert row.correct_answer.excerpt == [BUILD_LINES[1]]


def test_a_corrected_label_keeps_the_excerpt(store):
    _review(store, ["n", "l", "configure-error", ""], count=1, buckets=("extraction",))
    [row] = store.annotations(store.latest_run_id())
    assert row.correct_answer == FailureExtractionAnswer(
        outcome="found", label="configure-error", excerpt=[BUILD_LINES[1]]
    )


def test_the_stages_last_lines_are_titled_as_context_not_the_answer(store):
    _, prompter = _review(store, ["y"], count=1, buckets=("extraction",))
    assert "its last lines, for context, not the answer:" in prompter.shown[0]


def test_v_pages_the_whole_failing_stage_then_asks_again(store):
    paged = []
    _review(store, ["v", "y"], count=1, buckets=("extraction",), pager=paged.append)
    [text] = paged
    assert BUILD_LINES[1] in text
    assert "Setting up libfoo-dev" not in text  # another stage
    assert len(store.annotations(store.latest_run_id())) == 1


@pytest.mark.parametrize(
    ("bucket", "question"),
    [
        ("covered", "Does that bug cover this blockage? [y]es, [n]o, [s]kip, [q]uit: "),
        (
            "extraction",
            "Are the excerpt and label right? [y]es, [n]o, [s]kip, [q]uit, [v]iew stage: ",
        ),
        ("nothing-matched", "Is it right that no case matched? [y]es, [n]o, [s]kip, [q]uit: "),
    ],
)
def test_each_question_spells_out_its_keys(store, bucket, question):
    _, prompter = _review(store, ["q"], count=1, buckets=(bucket,))
    assert prompter.asked == [question]


def test_an_empty_stage_offers_no_view(tmp_path):
    s = Store.open(str(tmp_path / "state"))
    _run(s)
    _empty_stage_item(s, unsure=True)
    _, prompter = _review(s, ["q"], count=1, buckets=("extraction",))
    assert prompter.asked == ["Are the excerpt and label right? [y]es, [n]o, [s]kip, [q]uit: "]


def test_a_missed_blockage_names_the_case_that_should_have_matched(store):
    result, _ = _review(
        store, ["n", "missing-from-ubuntu", ""], count=1, buckets=("nothing-matched",)
    )
    [row] = store.annotations(store.latest_run_id())
    assert row.package_evaluation_id is not None
    assert row.correct_answer == MissedBlockage(case="missing-from-ubuntu")
    [line] = result.unreported
    assert "missing-from-ubuntu" in line


def test_a_missed_blockage_with_no_case_yet(store):
    _, prompter = _review(
        store, ["n", "autopkgtest", "none", ""], count=1, buckets=("nothing-matched",)
    )
    [row] = store.annotations(store.latest_run_id())
    assert row.correct_answer == MissedBlockage(case=None)


def test_skip_records_nothing_and_quit_keeps_earlier_answers(store):
    result, prompter = _review(store, ["s", "y", "q"], count=3, buckets=("nothing-matched",))
    assert len(store.annotations(store.latest_run_id())) == 1
    assert result.reviewed == 1
    assert prompter.answers == []


def test_each_answer_is_written_before_the_next_question(store):
    seen = []

    def count_rows(question):
        seen.append(len(store.annotations(store.latest_run_id())))

    prompter = ScriptedPrompter(["y", "y"], on_ask=count_rows)
    review.review(
        store,
        prompter,
        buckets=("nothing-matched",),
        count=2,
        rng=random.Random(1),
        pager=lambda text: None,
        who="seb",
        now=lambda: AT,
    )
    assert seen == [0, 1]


def test_a_second_review_of_the_same_record_is_a_new_row(store):
    _review(store, ["y"], count=1, buckets=("nothing-matched",))
    [first] = store.annotations(store.latest_run_id())
    # Annotations are append-only: judged again (by another tool, say), the
    # record gets a second row and the first is kept.
    from pmtriage import annotations

    annotations.record(
        store,
        annotations.Annotation(
            package_evaluation_id=first.package_evaluation_id,
            assessment="wrong",
            part="case",
            correct_answer=MissedBlockage(case=None),
            source="human-reviewed",
            who="seb",
            created_at=AT,
        ),
    )
    assert [r.assessment for r in store.annotations(store.latest_run_id())] == ["right", "wrong"]


def test_the_command_never_builds_a_launchpad_client(store, tmp_path, monkeypatch, capsys):
    def refuse(*args, **kwargs):
        raise AssertionError("a Launchpad client was built")

    monkeypatch.setattr(cli, "LaunchpadReader", refuse)
    monkeypatch.setattr(cli, "Writer", refuse)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # httplib2's pyparsing deprecations
        import launchpadlib.launchpad

    monkeypatch.setattr(launchpadlib.launchpad.Launchpad, "login_anonymously", refuse)
    monkeypatch.setattr(launchpadlib.launchpad.Launchpad, "login_with", refuse)
    prompter = ScriptedPrompter(["y", "n", "ftbfs", ""])
    monkeypatch.setattr(review, "TerminalPrompter", lambda: prompter)
    monkeypatch.setattr(interactive, "is_terminal", lambda: True)
    status = cli.main(
        [
            "review",
            "--state-dir",
            str(tmp_path / "state"),
            "--bucket",
            "nothing-matched",
            "--count",
            "2",
        ]
    )
    assert status == 0
    out = capsys.readouterr().out
    assert "Unreported blockages" in out
    assert len(store.annotations(store.latest_run_id())) == 2


def test_the_command_refuses_input_that_is_not_a_terminal(store, tmp_path, monkeypatch):
    monkeypatch.setattr(interactive, "is_terminal", lambda: False)
    assert cli.main(["review", "--state-dir", str(tmp_path / "state")]) == 2
    assert store.annotations(store.latest_run_id()) == []


def test_a_covered_found_by_its_task_is_not_called_pmtriage_s_own(tmp_path):
    s = Store.open(str(tmp_path / "state"))
    run_id = _run(s)
    package = s.add_package_evaluation(run_id, "aa", "2", package_facts(source="aa"))
    s.add_case_evaluation(
        package,
        case="mir-requirement",
        outcome="covered",
        reason="mir-bug",
        detail=None,
        condition=None,
        proposal=None,
        bug=2200009,
    )
    _, prompter = _review(s, ["s"], count=1, buckets=("covered",))
    assert "covered by an existing task (mir-bug)" in prompter.shown[0]
    assert "own record" not in prompter.shown[0]


def test_the_command_ends_quietly_when_nothing_is_left(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(interactive, "is_terminal", lambda: True)
    s = Store.open(str(tmp_path / "state"))
    _run(s)
    assert cli.main(["review", "--state-dir", str(tmp_path / "state")]) == 0
    assert "nothing to review" in capsys.readouterr().out


def test_other_on_an_extraction_is_recorded_on_its_answer(store):
    _review(store, ["n", "o", "odd log"], count=1, buckets=("extraction",))
    [row] = store.annotations(store.latest_run_id())
    assert (row.part, row.answer_id is not None, row.note) == ("other", True, "odd log")


def test_reviewing_an_extraction_leaves_its_covered_case_to_review(tmp_path):
    s = Store.open(str(tmp_path / "state"))
    run_id = _run(s)
    log = sbuild_log(BUILD_LINES)
    inp = FailureExtractionInput(
        source="aa",
        version="2",
        architecture="amd64",
        log=s.put_file(log.encode()),
        stage=failure_extraction.failing_stage(log),
    )
    # The extraction answer beside the coverage answer, on the same evaluation.
    extraction = AnswerRecord(
        point=failure_extraction.POINT,
        input=inp,
        answerer_kind="heuristic",
        answerer_version="x",
        answer=failure_extraction.UNSURE,
        unsure_source="declined",
    )
    _covered(s, run_id, "aa", extra_answers=[extraction])
    _review(s, ["y"], count=1, buckets=("extraction",))
    assert [i.bucket for i in _items(s, count=5)] == ["covered"]


def _empty_stage_item(store, unsure):
    log = sbuild_log([])
    inp = FailureExtractionInput(
        source="dd",
        version="2",
        architecture="amd64",
        log=store.put_file(log.encode()),
        stage=failure_extraction.Stage(start=8, end=8),
    )
    package = store.add_package_evaluation(
        store.latest_run_id(), "dd", "2", package_facts(source="dd", reasons=["missingbuild"])
    )
    answer = (
        failure_extraction.UNSURE
        if unsure
        else FailureExtractionAnswer(outcome="found", label="other", excerpt=["x"])
    )
    store.add_case_evaluation(
        package,
        case="ftbfs",
        outcome="would-file",
        reason=None,
        detail=None,
        condition=None,
        proposal=None,
        answers=[
            AnswerRecord(
                point=failure_extraction.POINT,
                input=inp,
                answerer_kind="heuristic",
                answerer_version="x",
                answer=answer,
                unsure_source="declined" if unsure else None,
            )
        ],
        created_at=AT,
    )


def test_an_empty_stage_offers_no_excerpt_correction(tmp_path):
    s = Store.open(str(tmp_path / "state"))
    _run(s)
    _empty_stage_item(s, unsure=True)
    _, prompter = _review(s, ["n", "e", "l", "o", ""], count=1, buckets=("extraction",))
    assert "[e]xcerpt" not in prompter.asked[1]
    assert "[l]abel" not in prompter.asked[1]
    [row] = s.annotations(s.latest_run_id())
    assert row.part == "other"


def test_an_empty_stage_still_allows_a_label_correction_keeping_the_excerpt(tmp_path):
    s = Store.open(str(tmp_path / "state"))
    _run(s)
    _empty_stage_item(s, unsure=False)
    _review(s, ["n", "l", "compiler-error", ""], count=1, buckets=("extraction",))
    [row] = s.annotations(s.latest_run_id())
    assert row.correct_answer.excerpt == ["x"]


def test_a_check_failed_answer_is_corrected_as_unsure(tmp_path):
    """Its excerpt failed the checks: a label correction asks for a new one."""
    s = Store.open(str(tmp_path / "state"))
    run_id = _run(s)
    # A check-failed answer: found, but its excerpt is not in the log.
    log = sbuild_log(BUILD_LINES)
    inp = FailureExtractionInput(
        source="bz",
        version="2",
        architecture="amd64",
        log=s.put_file(log.encode()),
        stage=failure_extraction.failing_stage(log),
    )
    package = s.add_package_evaluation(run_id, "bz", "2", package_facts(source="bz"))
    s.add_case_evaluation(
        package,
        case="ftbfs",
        outcome="would-file",
        reason=None,
        detail=None,
        condition=None,
        proposal=None,
        answers=[
            AnswerRecord(
                point=failure_extraction.POINT,
                input=inp,
                answerer_kind="heuristic",
                answerer_version="x",
                answer=FailureExtractionAnswer(
                    outcome="found", label="other", excerpt=["not in the log"]
                ),
                unsure_source="check-failed",
                validation_errors=[("not_verbatim", ["excerpt", 0])],
            )
        ],
        created_at=AT,
    )
    [item] = _items(s, count=5)
    first = item.log_lines.index(BUILD_LINES[1]) + 1
    _review(s, ["n", "l", "compiler-error", f"{first}", ""], count=5, buckets=("extraction",))
    [row] = s.annotations(run_id)
    assert row.correct_answer == FailureExtractionAnswer(
        outcome="found", label="compiler-error", excerpt=[BUILD_LINES[1]]
    )


def test_a_block_excerpt_s_blank_lines_are_numbered_where_the_block_is():
    # Review of alpha-2: a blank line inside a quoted block is not the
    # stage's first blank line.
    from types import SimpleNamespace

    log = ["", "x", "header", "", "body", "", "header", "", "body"]
    item = SimpleNamespace(shown=(0, len(log)), log_lines=log)
    assert review._line_numbers(item, ["header", "", "body"]) == [3, 4, 5]
    assert review._line_numbers(item, ["body", "x"]) == [5, 2]
