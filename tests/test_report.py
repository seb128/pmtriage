"""``pmtriage report`` (ticket 10, slice 16): the accuracy figure and the
promotion report, read-only views of the store."""

import datetime

from pmtriage import cli, report, summary
from pmtriage.points import bug_coverage, failure_extraction
from pmtriage.points.bug_coverage import BugCoverageAnswer, BugCoverageInput, Problem
from pmtriage.points.failure_extraction import FailureExtractionAnswer, FailureExtractionInput
from pmtriage.proposals import FileBugProposal, UpdateOtherProposal, UpdateOwnProposal
from pmtriage.store import AnswerRecord, Store

from .fakes import make_bug, package_facts

AT = datetime.datetime(2026, 11, 26, 10, 0, tzinfo=datetime.timezone.utc)
FOUND = FailureExtractionAnswer(
    outcome="found", excerpt=["a.c:3: error: x"], label="compiler-error"
)
UNSURE = FailureExtractionAnswer(outcome="unsure")


def _run(store, mode="dry-run", *, day=0, commit="c0ffee0"):
    return store.start_run(
        started_at=AT + datetime.timedelta(days=day),
        mode=mode,
        excuses_generated=AT,
        devel_series="tenacious",
        pipeline_commit=commit,
        config_hash="x",
        partial=False,
    )


def _extraction_input(source, architecture="amd64"):
    return FailureExtractionInput(
        source=source, version="2", architecture=architecture, log="0" * 64, stage=None
    )


def _extraction(answer=FOUND, *, source="foo", version="alpha-1", unsure=None):
    errors = [("not-in-log", ["excerpt", 0])] if unsure == "check-failed" else None
    return AnswerRecord(
        point=failure_extraction.POINT,
        input=_extraction_input(source),
        answerer_kind="heuristic",
        answerer_version=version,
        answer=answer,
        unsure_source=unsure,
        validation_errors=errors,
    )


def _coverage(source="foo", bug=2200001, version="alpha-6"):
    return AnswerRecord(
        point=bug_coverage.POINT,
        input=BugCoverageInput(
            problem=Problem(case="ftbfs", source=source, version="2", architectures=[]),
            bug=make_bug(bug, source, title=f"{source} fails to build"),
            blockage_start=AT,
            devel_series="tenacious",
        ),
        answerer_kind="heuristic",
        answerer_version=version,
        answer=BugCoverageAnswer(verdict="does-not-cover"),
        unsure_source=None,
    )


def _evaluate(store, run_id, source="foo", *, answers=(), outcome="report-only", reason=None):
    """One package and one ftbfs case evaluation; the ids of its answers."""
    package = store.add_package_evaluation(run_id, source, "2", package_facts(source=source))
    case_id = store.add_case_evaluation(
        package,
        case="ftbfs",
        outcome=outcome,
        reason=reason,
        detail=None,
        condition=None,
        proposal=None,
        answers=list(answers),
        created_at=AT,
    )
    return package, case_id, [a.id for a in store.answers(case_id)]


def _annotate(
    store,
    *,
    answer_id=None,
    case_evaluation_id=None,
    package_evaluation_id=None,
    assessment="right",
    part=None,
    note=None,
):
    return store.add_annotation(
        answer_id=answer_id,
        case_evaluation_id=case_evaluation_id,
        package_evaluation_id=package_evaluation_id,
        assessment=assessment,
        part=part,
        correct_answer=None,
        source="human-reviewed",
        who="tester",
        created_at=AT,
        note=note,
    )


def _line(lines, point, version):
    [found] = [x for x in lines if (x.point, x.answerer_version) == (point, version)]
    return found


def test_an_input_answered_in_several_runs_counts_once_and_its_latest_annotation_wins(tmp_path):
    store = Store.open(str(tmp_path))
    _, _, [first] = _evaluate(store, _run(store), answers=[_extraction()])
    _, _, [second] = _evaluate(store, _run(store, day=1), answers=[_extraction()])
    _annotate(store, answer_id=first, assessment="right")
    _annotate(store, answer_id=second, assessment="wrong", part="excerpt")

    line = _line(report.accuracy(store), failure_extraction.POINT, "alpha-1")

    assert (line.inputs, line.annotated, line.right, line.wrong) == (1, 1, 0, 1)


def test_a_new_answerer_version_starts_its_own_row(tmp_path):
    store = Store.open(str(tmp_path))
    _, _, [old] = _evaluate(store, _run(store), answers=[_extraction(version="alpha-1")])
    _evaluate(store, _run(store, day=1), answers=[_extraction(version="alpha-2")])
    _annotate(store, answer_id=old, assessment="wrong", part="label")

    lines = report.accuracy(store)

    old_line = _line(lines, failure_extraction.POINT, "alpha-1")
    new_line = _line(lines, failure_extraction.POINT, "alpha-2")
    assert (old_line.inputs, old_line.annotated, old_line.wrong) == (1, 1, 1)
    assert (new_line.inputs, new_line.annotated, new_line.right, new_line.wrong) == (1, 0, 0, 0)


def test_unsure_answers_are_counted_apart_with_the_reviewed_ones_split(tmp_path):
    store = Store.open(str(tmp_path))
    run_id = _run(store)
    _, _, [declined_right] = _evaluate(
        store, run_id, "aa", answers=[_extraction(UNSURE, source="aa", unsure="declined")]
    )
    _, _, [declined_missed] = _evaluate(
        store, run_id, "ab", answers=[_extraction(UNSURE, source="ab", unsure="declined")]
    )
    # Its excerpt was not in the log: thrown away, so unsure as well.
    _, _, [check_failed] = _evaluate(
        store, run_id, "ac", answers=[_extraction(source="ac", unsure="check-failed")]
    )
    _evaluate(store, run_id, "ad", answers=[_extraction(UNSURE, source="ad", unsure="declined")])
    _, _, [sure] = _evaluate(store, run_id, "ae", answers=[_extraction(source="ae")])
    _annotate(store, answer_id=declined_right, assessment="right")
    _annotate(store, answer_id=declined_missed, assessment="wrong", part="excerpt")
    _annotate(store, answer_id=check_failed, assessment="wrong", part="excerpt")
    _annotate(store, answer_id=sure, assessment="right")

    line = _line(report.accuracy(store), failure_extraction.POINT, "alpha-1")

    assert (line.inputs, line.annotated, line.right, line.wrong) == (5, 4, 1, 0)
    assert (line.unsure, line.rightly_unsure, line.missed) == (4, 1, 2)


def test_annotations_on_case_and_package_evaluations_are_not_answers(tmp_path):
    store = Store.open(str(tmp_path))
    package, case_id, _ = _evaluate(store, _run(store), answers=[_coverage(), _extraction()])
    _annotate(store, case_evaluation_id=case_id, assessment="wrong", part="case")
    _annotate(store, package_evaluation_id=package, assessment="right")

    lines = report.accuracy(store)

    assert [(x.point, x.answerer_version, x.inputs, x.annotated) for x in lines] == [
        (bug_coverage.POINT, "alpha-6", 1, 0),
        (failure_extraction.POINT, "alpha-1", 1, 0),
    ]


def test_accuracy_renders_one_line_per_point_and_version_with_raw_counts():
    lines = [
        report.AccuracyLine(
            bug_coverage.POINT,
            "heuristic",
            "alpha-6",
            inputs=7,
            annotated=1,
            right=1,
            wrong=0,
            unsure=5,
        ),
        report.AccuracyLine(
            failure_extraction.POINT,
            "heuristic",
            "alpha-1",
            inputs=859,
            annotated=9,
            right=6,
            wrong=3,
            unsure=102,
            rightly_unsure=1,
            missed=1,
        ),
    ]

    assert report.render_accuracy(lines) == (
        "Accuracy: per interpretation point and answerer version, over distinct inputs\n"
        "bug-coverage heuristic alpha-6: 7 inputs, 1 annotated; right 1, wrong 0; "
        "unsure 5 (reviewed: 0 rightly unsure, 0 missed)\n"
        "failure-extraction heuristic alpha-1: 859 inputs, 9 annotated; right 6, wrong 3; "
        "unsure 102 (reviewed: 1 rightly unsure, 1 missed)\n"
    )


def test_accuracy_with_no_answers_says_so():
    assert report.render_accuracy([]).endswith("no interpretation answers recorded yet\n")


# The promotion report.

FILING = FileBugProposal(
    target="ubuntu/+source/foo",
    title="foo: leftover binaries block migration",
    body="Old binaries are left in the release pocket.",
    tags=["update-excuse", "leftover-binary"],
    subscribers=[],
)
JOINING = UpdateOwnProposal(bug=2200010, shared_key="mir:libbar", comment="bar needs it too")
EDITING = UpdateOtherProposal(bug=2200020, add_tags=["update-excuse"], comment="blocks foo")


def _decide(
    store,
    run_id,
    source="foo",
    *,
    case="leftover-binary",
    outcome="would-file",
    reason="dry-run",
    proposal=FILING,
    start=AT,
    answers=(),
    subject=None,
    answered=None,
    bug=None,
):
    """One package with a case evaluation the writer decided."""
    package = store.add_package_evaluation(run_id, source, "2", package_facts(source=source))
    return store.add_case_evaluation(
        package,
        case=case,
        outcome=outcome,
        reason=reason,
        detail=None,
        condition=None,
        proposal=proposal,
        blockage_start=start,
        answers=list(answers),
        created_at=AT,
        subject=subject,
        answered=answered,
        bug=bug,
    )


def _group(groups, case, kind):
    [found] = [g for g in groups if (g.case, g.kind) == (case, kind)]
    return found


def test_runs_with_no_decision_for_a_case_neither_add_lines_nor_push_earlier_ones_out(tmp_path):
    store = Store.open(str(tmp_path))
    decided = []
    for day in range(4):
        run_id = _run(store, day=day)
        decided.append(run_id)
        _decide(store, run_id)
    for day in range(4, 9):
        # Later runs that decided nothing for leftover-binary.
        _evaluate(store, _run(store, day=day))

    group = _group(report.promotion(store, runs=3), "leftover-binary", "file")

    assert [line.run_id for line in group.lines] == decided[1:]


def test_each_write_kind_counts_its_held_back_writes_per_run(tmp_path):
    store = Store.open(str(tmp_path))
    first = _run(store)
    _decide(store, first, "aa", case="mir-requirement", proposal=JOINING, outcome="would-update")
    second = _run(store, day=1)
    # aa again: still pending; ab: new.
    _decide(store, second, "aa", case="mir-requirement", proposal=JOINING, outcome="would-update")
    _decide(store, second, "ab", case="mir-requirement", proposal=JOINING, outcome="would-update")
    _decide(
        store,
        second,
        "ac",
        case="mir-requirement",
        proposal=JOINING,
        outcome="would-update",
        reason="cap-exceeded",
    )
    _decide(
        store,
        second,
        "ad",
        case="mir-requirement",
        proposal=EDITING,
        outcome="would-update",
        reason="stopped",
    )
    # Out of scope: a proposal was built, but no write was decided.
    _decide(
        store, second, "ae", case="mir-requirement", outcome="report-only", reason="out-of-scope"
    )

    groups = report.promotion(store)

    # By case, then in the write kinds' order (ticket 05).
    assert [(g.case, g.kind) for g in groups] == [
        ("mir-requirement", "update-own"),
        ("mir-requirement", "update-other"),
    ]
    own = _group(groups, "mir-requirement", "update-own").lines[-1]
    assert (own.new, own.pending, own.cap_exceeded, own.stopped) == (2, 1, 1, 0)
    other = _group(groups, "mir-requirement", "update-other").lines
    assert [(x.run_id, x.new, x.stopped) for x in other] == [(second, 1, 1)]


def test_interactive_runs_count_answers_and_unattended_runs_count_writes(tmp_path):
    store = Store.open(str(tmp_path))
    asked = _run(store, "interactive")
    accepted = _decide(
        store,
        asked,
        "aa",
        outcome="filed",
        reason=None,
        answered="yes",
        answers=[_extraction(source="aa"), _extraction(source="ab")],
    )
    _decide(store, asked, "ab", outcome="filed", reason="follow-up-failed", answered="yes")
    # Answered y, then Launchpad refused the bug.
    _decide(store, asked, "ac", outcome="report-only", reason="write-failed", answered="yes")
    _decide(store, asked, "ad", outcome="would-file", reason="declined", answered="no")
    # One y annotates the case evaluation and every answer it was built from.
    _annotate(store, case_evaluation_id=accepted)
    for answer in store.answers(accepted):
        _annotate(store, answer_id=answer.id)
    alone = _run(store, "unattended", day=1)
    _decide(store, alone, "ba", outcome="filed", reason=None)
    _decide(store, alone, "bb", outcome="would-file", reason="cap-exceeded")
    dry = _run(store, day=2)
    reviewed = _decide(store, dry, "ca")
    _annotate(store, case_evaluation_id=reviewed)

    lines = _group(report.promotion(store), "leftover-binary", "file").lines

    assert [(x.mode, x.yes, x.no, x.written) for x in lines] == [
        ("interactive", 3, 1, 2),
        ("unattended", 0, 0, 1),
        ("dry-run", 0, 0, 0),
    ]


def test_a_yes_counts_whatever_then_happened_to_the_write(tmp_path):
    store = Store.open(str(tmp_path))
    asked = _run(store, "interactive")
    _decide(store, asked, "aa", outcome="would-file", reason="stopped", answered="yes")
    # The write target could not be read after the yes.
    _decide(store, asked, "ab", outcome="lookup-failed", reason=None, answered="yes")
    _decide(store, asked, "ac", outcome="would-file", reason="declined", answered="no")
    # The bug re-read after the yes now covers the package.
    _decide(
        store,
        asked,
        "ba",
        case="mir-requirement",
        proposal=EDITING,
        outcome="covered",
        reason="covers",
        answered="yes",
    )
    # Never asked: review later judged this covered row right.
    reviewed = _decide(
        store,
        asked,
        "bb",
        case="mir-requirement",
        proposal=EDITING,
        outcome="covered",
        reason="own-bug",
    )
    _annotate(store, case_evaluation_id=reviewed)

    groups = report.promotion(store)

    [filing] = _group(groups, "leftover-binary", "file").lines
    assert (filing.yes, filing.no, filing.written, filing.stopped) == (2, 1, 0, 1)
    [editing] = _group(groups, "mir-requirement", "update-other").lines
    assert (editing.yes, editing.no) == (1, 0)


def test_the_last_five_wrong_annotations_show_their_key_and_reason(tmp_path):
    store = Store.open(str(tmp_path))
    asked = _run(store, "interactive")
    for n in range(5):
        declined = _decide(store, asked, f"a{n}", outcome="would-file", reason="declined")
        _annotate(
            store, case_evaluation_id=declined, assessment="wrong", part="case", note=f"reason {n}"
        )
    # An n on the excerpt lands on the extraction answer, not the case.
    declined = _decide(
        store,
        asked,
        "b0",
        outcome="would-file",
        reason="declined",
        start=AT + datetime.timedelta(hours=1),
        answers=[_extraction(source="b0")],
    )
    [answer] = store.answers(declined)
    _annotate(
        store, answer_id=answer.id, assessment="wrong", part="excerpt", note="the cmake line"
    )
    # Never a write decision: review's wrongs on these are not the case's record.
    package, out_of_scope, [extraction] = _evaluate(
        store, asked, "c0", answers=[_extraction(source="c0")], reason="out-of-scope"
    )
    _annotate(store, answer_id=extraction, assessment="wrong", part="excerpt")
    _annotate(store, package_evaluation_id=package, assessment="wrong", part="case")

    wrong = _group(report.promotion(store), "leftover-binary", "file").wrong

    assert [(w.source, w.part, w.note) for w in wrong] == [
        ("b0", "excerpt", "the cmake line"),
        ("a4", "case", "reason 4"),
        ("a3", "case", "reason 3"),
        ("a2", "case", "reason 2"),
        ("a1", "case", "reason 1"),
    ]
    assert (wrong[0].case, wrong[0].blockage_start) == (
        "leftover-binary",
        AT + datetime.timedelta(hours=1),
    )


def test_a_would_update_of_one_write_kind_leaves_the_other_kind_new(tmp_path):
    """update-other and update-own are both would-update: an earlier one of
    one kind does not make the first of the other still pending."""
    store = Store.open(str(tmp_path))
    first = _run(store)
    _decide(store, first, "aa", case="mir-requirement", proposal=EDITING, outcome="would-update")
    second = _run(store, day=1)
    _decide(store, second, "aa", case="mir-requirement", proposal=JOINING, outcome="would-update")

    own = _group(report.promotion(store), "mir-requirement", "update-own").lines
    [line] = summary.load(store, second).cases

    assert [(x.new, x.pending) for x in own] == [(1, 0)]
    assert line.pending == "new"


def test_a_wrong_annotation_names_the_subject_that_tells_decisions_apart(tmp_path):
    store = Store.open(str(tmp_path))
    asked = _run(store, "interactive")
    for dependency in ("libbar", "libbaz"):
        declined = _decide(
            store,
            asked,
            case="mir-requirement",
            outcome="would-file",
            reason="declined",
            subject=f"mir:{dependency}",
        )
        _annotate(store, case_evaluation_id=declined, assessment="wrong", part="case")

    wrong = _group(report.promotion(store), "mir-requirement", "file").wrong

    assert [w.subject for w in wrong] == ["mir:libbaz", "mir:libbar"]
    assert "foo mir-requirement mir:libbaz 2026-11-26" in report.render_promotion(
        report.promotion(store), runs=10
    )


def test_groups_come_by_case_then_in_the_write_kinds_order(tmp_path):
    store = Store.open(str(tmp_path))
    run_id = _run(store)
    _decide(store, run_id, "aa", case="mir-requirement", proposal=EDITING, outcome="would-update")
    _decide(store, run_id, "ab", case="mir-requirement", proposal=FILING)
    _decide(store, run_id, "ac", case="ftbfs", proposal=FILING)

    assert [(g.case, g.kind) for g in report.promotion(store)] == [
        ("ftbfs", "file"),
        ("mir-requirement", "file"),
        ("mir-requirement", "update-other"),
    ]


def _own_task(store, run_id, source="hello", bug=3000001, case="leftover-binary"):
    """An own bug filed for ``source``; its task's id."""
    from pmtriage.cases.leftover_binary import LeftoverCondition
    from pmtriage.store import OwnBugKey

    condition = LeftoverCondition.model_validate({"new_version": "2", "leftovers": []})
    intent = store.add_filing_intent(
        run_id,
        OwnBugKey(source=source, case=case, blockage_start=AT),
        proposal=FILING,
        filed_version="2",
        condition=condition,
        created_at=AT,
    )
    store.set_intent_bug(intent, bug)
    store.finish_filing(
        intent, task_link=f"https://lp/ubuntu/+source/{source}/+bug/{bug}", finished_at=AT
    )
    return store.own_bug(bug).tasks[0].id


def _close(store, run_id, task, outcome="would-close", reason="dry-run", **kwargs):
    store.add_close_evaluation(
        run_id,
        task,
        outcome=outcome,
        reason=reason,
        status="Fix Released" if outcome in ("closed", "would-close") or reason else None,
        comment="gone" if outcome in ("closed", "would-close") or reason else None,
        failed_lookups=[],
        created_at=AT,
        **kwargs,
    )


def test_closes_get_one_line_per_run_that_decided_one(tmp_path):
    store = Store.open(str(tmp_path))
    filing = _run(store, "unattended")
    tasks = [_own_task(store, filing, f"p{n}", 3000001 + n) for n in range(5)]
    asked = _run(store, "interactive", day=1)
    _close(store, asked, tasks[0], "closed", None, answered="yes")
    _close(store, asked, tasks[1], "closed", "follow-up-failed", answered="yes")
    _close(store, asked, tasks[2], "report-only", "write-failed", answered="yes")
    _close(store, asked, tasks[3], "would-close", "declined", answered="no", note="back again")
    # No evidence: no close decided.
    _close(store, asked, tasks[4], "still-holds", None)
    dry = _run(store, day=2)
    _close(store, dry, tasks[3])
    _close(store, dry, tasks[4])
    _close(store, dry, tasks[2], "would-close", "cap-exceeded")
    _close(store, dry, tasks[1], "would-close", "stopped")

    groups = {(g.case, g.kind): g for g in report.promotion(store)}
    group = groups[("leftover-binary", "close")]

    assert (group.case, group.kind) == ("leftover-binary", "close")
    assert [(x.run_id, x.mode, x.yes, x.no, x.written, x.write_failed) for x in group.lines] == [
        (asked, "interactive", 3, 1, 2, 1),
        (dry, "dry-run", 0, 0, 0, 0),
    ]
    last = group.lines[-1]
    # p3's would-close was declined in the run before: still pending.
    assert (last.new, last.pending, last.cap_exceeded, last.stopped) == (3, 1, 1, 1)

    # The own bugs this fixture files have no case evaluation of their own
    # (``_own_task`` never writes one): as a crash leaves none, the
    # filing run's five bugs are reconstructed from their intents, one
    # ``filed`` line (backlog "Filings a crash left without a case
    # evaluation").
    filed = groups[("leftover-binary", "file")]
    [line] = filed.lines
    assert (line.run_id, line.mode, line.written) == (filing, "unattended", 5)


def _comment(store, run_id, task, outcome="would-comment", reason="dry-run", **kwargs):
    store.add_comment_evaluation(
        run_id,
        task,
        outcome=outcome,
        reason=reason,
        comment="still failing",
        human_closed=False,
        failed_lookups=[],
        created_at=AT,
        **kwargs,
    )


def test_update_comments_count_with_the_joins_of_their_case(tmp_path):
    store = Store.open(str(tmp_path))
    filing = _run(store, "unattended")
    tasks = [_own_task(store, filing, f"p{n}", 3000001 + n, "mir-requirement") for n in range(4)]
    first = _run(store, day=1)
    _comment(store, first, tasks[0])
    asked = _run(store, "interactive", day=2)
    _decide(
        store,
        asked,
        "aa",
        case="mir-requirement",
        proposal=JOINING,
        outcome="updated",
        reason=None,
        answered="yes",
    )
    _comment(store, asked, tasks[0], "commented", None, answered="yes")
    _comment(store, asked, tasks[1], "report-only", "write-failed", answered="yes")
    _comment(store, asked, tasks[2], "would-comment", "declined", answered="no", note="flaky")
    # Builds still pending: no comment decided.
    _comment(store, asked, tasks[3], "report-only", "builds-pending")
    dry = _run(store, day=3)
    _comment(store, dry, tasks[2])
    _comment(store, dry, tasks[0])

    groups = {(g.case, g.kind): g for g in report.promotion(store)}
    group = groups[("mir-requirement", "update-own")]

    assert (group.case, group.kind) == ("mir-requirement", "update-own")
    assert [
        (x.run_id, x.yes, x.no, x.written, x.write_failed, x.new, x.pending) for x in group.lines
    ] == [
        (first, 0, 0, 0, 0, 1, 0),
        (asked, 3, 1, 2, 1, 1, 0),
        (dry, 0, 0, 0, 0, 0, 2),
    ]

    # The own bugs this fixture files have no case evaluation of their own
    # (``_own_task`` never writes one): reconstructed from their intents,
    # one ``filed`` line on the filing run (backlog "Filings a crash left
    # without a case evaluation").
    filed = groups[("mir-requirement", "file")]
    [line] = filed.lines
    assert (line.run_id, line.mode, line.written) == (filing, "unattended", 4)


def test_the_reasons_for_an_n_on_a_close_or_a_comment_are_listed_newest_first(tmp_path):
    store = Store.open(str(tmp_path))
    filing = _run(store, "unattended")
    tasks = [_own_task(store, filing, f"p{n}", 3000001 + n) for n in range(7)]
    asked = _run(store, "interactive", day=1)
    for n in range(6):
        _close(store, asked, tasks[n], "would-close", "declined", answered="no", note=f"no {n}")
    # An n with no reason given lists nothing.
    _close(store, asked, tasks[6], "would-close", "declined", answered="no")
    _comment(store, asked, tasks[0], "would-comment", "declined", answered="no", note="flaky")

    groups = report.promotion(store)

    close = _group(groups, "leftover-binary", "close")
    assert [(d.run_id, d.package, d.bug, d.note) for d in close.declined] == [
        (asked, "p5", 3000006, "no 5"),
        (asked, "p4", 3000005, "no 4"),
        (asked, "p3", 3000004, "no 3"),
        (asked, "p2", 3000003, "no 2"),
        (asked, "p1", 3000002, "no 1"),
    ]
    comment = _group(groups, "leftover-binary", "update-own")
    assert [(d.package, d.note) for d in comment.declined] == [("p0", "flaky")]


def test_n_reasons_recorded_at_the_same_moment_keep_their_order(tmp_path):
    """Review (Gemini): ties on the time are broken by the row, newest first."""
    store = Store.open(str(tmp_path))
    filing = _run(store, "unattended")
    tasks = [_own_task(store, filing, f"p{n}", 3000001 + n) for n in range(3)]
    asked = _run(store, "interactive", day=1)
    for n in (2, 0, 1):
        _close(store, asked, tasks[n], "would-close", "declined", answered="no", note=f"no {n}")

    close = _group(report.promotion(store), "leftover-binary", "close")

    assert [d.note for d in close.declined] == ["no 1", "no 0", "no 2"]


def test_promotion_renders_one_line_per_run_then_the_wrong_reasons():
    groups = [
        report.PromotionGroup(
            "ftbfs",
            "file",
            [
                report.RunLine(38, AT, "289b61f", "interactive", yes=1, no=2, written=1, new=2),
                report.RunLine(
                    58,
                    AT + datetime.timedelta(days=1),
                    "916958b",
                    "dry-run",
                    new=1,
                    pending=2,
                    cap_exceeded=1,
                    stopped=3,
                ),
            ],
            [
                report.WrongLine(38, "libraw", "ftbfs", AT, "label", "dpkg-gensymbols", "seb", AT),
            ],
        ),
        report.PromotionGroup(
            "mir-requirement",
            "update-other",
            [report.RunLine(40, AT, "1bbed88", "unattended", written=3)],
        ),
    ]

    assert report.render_promotion(groups, runs=10) == (
        "Promotion: per case and write kind, the last 10 runs with a decision\n"
        "\n"
        "ftbfs file\n"
        "  run 38 2026-11-26 interactive 289b61f: y 1, n 2, written 1; "
        "would-file 2 new, 0 pending; cap-exceeded 0, stopped 0, write-failed 0\n"
        "  run 58 2026-11-27 dry-run 916958b: written 0; "
        "would-file 1 new, 2 pending; cap-exceeded 1, stopped 3, write-failed 0\n"
        "  last wrong annotations:\n"
        "    2026-11-26 run 38, libraw ftbfs 2026-11-26 10:00:00+00:00: "
        "label: dpkg-gensymbols (seb)\n"
        "\n"
        "mir-requirement update-other\n"
        "  run 40 2026-11-26 unattended 1bbed88: written 3; "
        "would-update 0 new, 0 pending; cap-exceeded 0, stopped 0, write-failed 0\n"
        "  last wrong annotations: none\n"
    )


def test_closes_and_update_comments_render_their_own_words_and_the_n_reasons():
    groups = [
        report.PromotionGroup(
            "leftover-binary",
            "close",
            [
                report.RunLine(68, AT, "07d0b5f", "interactive", yes=2, written=2),
                report.RunLine(69, AT, "07d0b5f", "dry-run", new=1, pending=1, write_failed=1),
            ],
            declined=[report.DeclinedLine(68, 2175001, "hello", "binary back", AT)],
        ),
        report.PromotionGroup(
            "leftover-binary",
            "update-own",
            [report.RunLine(69, AT, "07d0b5f", "dry-run", new=1)],
        ),
    ]

    assert report.render_promotion(groups, runs=10) == (
        "Promotion: per case and write kind, the last 10 runs with a decision\n"
        "\n"
        "leftover-binary close\n"
        "  run 68 2026-11-26 interactive 07d0b5f: y 2, n 0, closed 2; "
        "would-close 0 new, 0 pending; cap-exceeded 0, stopped 0, write-failed 0\n"
        "  run 69 2026-11-26 dry-run 07d0b5f: closed 0; "
        "would-close 1 new, 1 pending; cap-exceeded 0, stopped 0, write-failed 1\n"
        "  last n reasons:\n"
        "    2026-11-26 run 68, LP: #2175001 hello: binary back\n"
        "\n"
        "leftover-binary update-own\n"
        "  run 69 2026-11-26 dry-run 07d0b5f: written 0; "
        "would-update 1 new, 0 pending; cap-exceeded 0, stopped 0, write-failed 0\n"
        "  last wrong annotations: none\n"
        "  last n reasons: none\n"
    )


def test_promotion_with_no_decision_says_so():
    assert report.render_promotion([], runs=10).endswith("no write decided yet\n")


# The command.


def test_report_accuracy_prints_the_figure(tmp_path, capsys):
    store = Store.open(str(tmp_path))
    _evaluate(store, _run(store), answers=[_extraction()])
    store.close()

    assert cli.main(["report", "accuracy", "--state-dir", str(tmp_path)]) == 0

    assert "failure-extraction heuristic alpha-1: 1 inputs" in capsys.readouterr().out


def test_report_promotion_prints_the_runs_asked_for(tmp_path, capsys):
    store = Store.open(str(tmp_path))
    for day in range(3):
        _decide(store, _run(store, day=day))
    store.close()

    assert cli.main(["report", "promotion", "--runs", "2", "--state-dir", str(tmp_path)]) == 0

    out = capsys.readouterr().out
    assert "the last 2 runs" in out
    assert [line.split()[1] for line in out.splitlines() if line.startswith("  run ")] == [
        "2",
        "3",
    ]


def test_report_promotion_refuses_runs_below_one(tmp_path, capsys):
    Store.open(str(tmp_path)).close()

    assert cli.main(["report", "promotion", "--runs", "0", "--state-dir", str(tmp_path)]) == 2
    assert "--runs must be at least 1" in capsys.readouterr().err


def test_report_on_a_missing_store_fails_without_creating_one(tmp_path, capsys):
    state = tmp_path / "state"

    assert cli.main(["report", "accuracy", "--state-dir", str(state)]) == 1

    assert "no store" in capsys.readouterr().err
    assert not state.exists()


def _leftover_condition():
    from pmtriage.cases.leftover_binary import LeftoverCondition

    return LeftoverCondition.model_validate({"new_version": "2", "leftovers": []})


def test_a_filing_with_its_own_case_evaluation_is_never_reconstructed(tmp_path):
    """Review (2026-12-06, Kimi and Gemini): the regression the retrofitted
    ``_own_task`` fixtures never proved on their own. A filing that
    completes normally has an intent *and* a case evaluation for the same
    run; ``missing_filing_evaluations`` must see the case evaluation and
    stay empty, so promotion counts it once, not twice."""
    from pmtriage.store import OwnBugKey

    store = Store.open(str(tmp_path))
    run_id = _run(store, "interactive")
    intent = store.add_filing_intent(
        run_id,
        OwnBugKey(source="foo", case="leftover-binary", blockage_start=AT),
        proposal=FILING,
        filed_version="2",
        condition=_leftover_condition(),
        created_at=AT,
        answered="yes",
    )
    store.set_intent_bug(intent, 3000050)
    store.finish_filing(
        intent, task_link="https://lp/ubuntu/+source/foo/+bug/3000050", finished_at=AT
    )
    _decide(
        store,
        run_id,
        "foo",
        outcome="filed",
        reason=None,
        answered="yes",
        bug=3000050,
    )

    assert store.missing_filing_evaluations() == []
    [group] = report.promotion(store)
    [line] = group.lines
    assert (line.yes, line.written) == (1, 1)


def test_a_write_failed_filing_later_adopted_is_not_also_reconstructed(tmp_path):
    """Regression (2026-12-06, Kimi and Gemini): ``createBug`` can raise
    *after* Launchpad already made the bug, so the run that saw
    ``write-failed`` still writes a real case evaluation for it, with no
    bug number of its own yet (the intent stays pending, ``bug`` NULL). A
    later run's recovery search then adopts the bug Launchpad made,
    setting the intent's bug. Matching the reconstruction by bug number
    alone missed that case evaluation (``NULL != bug``) and double-counted
    the filing as both ``write-failed`` and ``filed``; it is now matched by
    the filing's own identity (run, source, case, blockage start) instead."""
    from pmtriage.store import OwnBugKey

    store = Store.open(str(tmp_path))
    run_id = _run(store, "interactive")
    intent = store.add_filing_intent(
        run_id,
        OwnBugKey(source="foo", case="leftover-binary", blockage_start=AT),
        proposal=FILING,
        filed_version="2",
        condition=_leftover_condition(),
        created_at=AT,
        answered="yes",
    )
    # The run itself does not crash: createBug raised, caught, and recorded
    # as its own real case evaluation, same run, bug still unknown.
    _decide(
        store,
        run_id,
        "foo",
        outcome="report-only",
        reason="write-failed",
        answered="yes",
    )
    assert store.missing_filing_evaluations() == []

    # A later run's recovery finds the one bug Launchpad actually created
    # and adopts it onto the still-pending intent.
    store.set_intent_bug(intent, 3000099)
    store.finish_filing(
        intent, task_link="https://lp/ubuntu/+source/foo/+bug/3000099", finished_at=AT
    )

    assert store.missing_filing_evaluations() == []
    [group] = report.promotion(store)
    [line] = group.lines
    assert (line.yes, line.written, line.write_failed) == (1, 0, 1)


def test_subject_tells_apart_two_crashed_filings_for_the_same_package(tmp_path):
    """Review (2026-12-06, Kimi and Gemini): a package can have more than
    one result for a case in the same run, each its own subject (a MIR
    bug per dependency, slice 13a). dep-a's ``createBug`` failed (caught,
    recorded as its own real ``write-failed`` case evaluation, bug still
    unknown); dep-b's bug was created but the process crashed before any
    case evaluation at all was written for it. Without the subject, dep-a's
    write-failed evaluation (same run, source, case and blockage start)
    would wrongly count as dep-b's too, and dep-b's filing would never be
    reconstructed."""
    from pmtriage.store import OwnBugKey

    store = Store.open(str(tmp_path))
    run_id = _run(store, "interactive")
    store.add_filing_intent(
        run_id,
        OwnBugKey(source="paramiko", case="mir-requirement", blockage_start=AT, shared="dep-a"),
        proposal=FILING,
        filed_version="2",
        condition=_leftover_condition(),
        created_at=AT,
        answered="yes",
    )
    _decide(
        store,
        run_id,
        "paramiko",
        case="mir-requirement",
        outcome="report-only",
        reason="write-failed",
        subject="dep-a",
        answered="yes",
    )
    # dep-b's filing crashed before this run wrote any case evaluation for
    # it, its bug known (``createBug`` returned; the process died before
    # ``run.py`` got back control).
    crashed = store.add_filing_intent(
        run_id,
        OwnBugKey(source="paramiko", case="mir-requirement", blockage_start=AT, shared="dep-b"),
        proposal=FILING,
        filed_version="2",
        condition=_leftover_condition(),
        created_at=AT,
        answered="yes",
    )
    store.set_intent_bug(crashed, 3000071)
    store.finish_filing(
        crashed, task_link="https://lp/ubuntu/+source/paramiko/+bug/3000071", finished_at=AT
    )

    [missing] = store.missing_filing_evaluations()
    assert (missing.source, missing.case, missing.bug) == ("paramiko", "mir-requirement", 3000071)

    groups = {(g.case, g.kind): g for g in report.promotion(store)}
    [line] = groups[("mir-requirement", "file")].lines
    assert (line.yes, line.written, line.write_failed) == (2, 1, 1)


def test_a_crash_with_no_case_evaluation_at_all_reconstructs_the_interactive_yes(tmp_path):
    """The actual target shape of the fix: an interactive run crashes
    after the bug is created and before ``run.py`` writes any case
    evaluation at all for it (not merely before the follow-ups finish). A
    later run's recovery finishes it; promotion must still show the first
    run's filing, with its ``yes``."""
    from pmtriage.store import OwnBugKey

    store = Store.open(str(tmp_path))
    crashed_run = _run(store, "interactive")
    intent = store.add_filing_intent(
        crashed_run,
        OwnBugKey(source="foo", case="leftover-binary", blockage_start=AT),
        proposal=FILING,
        filed_version="2",
        condition=_leftover_condition(),
        created_at=AT,
        answered="yes",
    )
    store.set_intent_bug(intent, 3000080)
    # No case_evaluation is ever written by crashed_run: the process died
    # before run.py got back control. A later run's recovery finishes the
    # follow-ups left undone.
    recovering_run = _run(store, "unattended", day=1)
    store.finish_filing(
        intent, task_link="https://lp/ubuntu/+source/foo/+bug/3000080", finished_at=AT
    )
    store.add_recovery(
        recovering_run, intent, outcome="finished", reason=None, bug=3000080, matches=None
    )

    [missing] = store.missing_filing_evaluations()
    assert missing.run_id == crashed_run
    assert missing.answered == "yes"

    groups = {(g.case, g.kind): g for g in report.promotion(store)}
    [line] = groups[("leftover-binary", "file")].lines
    assert (line.run_id, line.yes, line.written) == (crashed_run, 1, 1)
