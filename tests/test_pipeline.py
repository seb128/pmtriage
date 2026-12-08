import datetime
import os

import pytest

from pmtriage import facts, policy, run, summary, teams
from pmtriage.store import Store
from pmtriage.writer import Writer

from .conftest import FIXTURES, ROOT
from .fakes import (
    ECLIB_START,
    FakeReader,
    FakeWriteLaunchpad,
    FilingWriter,
    RecordingWriter,
    live_like_reader,
    make_bug,
    no_client,
    spub,
)

EXCUSES = os.path.join(FIXTURES, "excuses_cruft.yaml")
NOW = datetime.datetime(2026, 11, 17, 20, 0, tzinfo=datetime.timezone.utc)


POLICY = os.path.join(ROOT, "policy.toml")
MAPPING = teams.load(os.path.join(FIXTURES, "team_mapping_sample.json"))


def _writer(tmp_path, policy_path=POLICY, mode="dry-run", mapping=MAPPING, connect=None, **kwargs):
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    return Writer(
        mode,
        policy.load(policy_path),
        state_dir=str(state),
        team_mapping=mapping,
        store=Store.open(str(state)),
        connect=connect or no_client,
        now=lambda: NOW,
        **kwargs,
    )


def leftovers(store, run_id):
    """The run's leftover-binary case lines: the case these tests are about,
    without the rows of every other case in ``run.CASES``."""
    return [c for c in summary.load(store, run_id).cases if c.case == "leftover-binary"]


def _run(tmp_path, reader, policy_path=POLICY, packages=None, writer=None):
    writer = writer or _writer(tmp_path, policy_path)
    store = writer.store  # one store for the pipeline and the writer, as in the CLI
    run_id = run.run_pipeline(
        store=store,
        reader=reader,
        writer=writer,
        excuses_path=EXCUSES,
        packages=packages,
        now=lambda: NOW,
    )
    return store, run_id


def test_dry_run_records_every_package_and_would_files_the_two_cruft_sources(tmp_path):
    writer = RecordingWriter(_writer(tmp_path))
    store, run_id = _run(tmp_path, live_like_reader(), writer=writer)
    result = summary.load(store, run_id)

    assert sorted(writer.calls) == [
        ("leftover-binary", "ubuntu/+source/brial", "would-file"),
        ("leftover-binary", "ubuntu/+source/eclib", "would-file"),
    ]

    assert result.packages_evaluated == 6
    assert result.launchpad_writes == 0
    assert result.devel_series == "tenacious"
    assert result.excuses_generated == datetime.datetime(2026, 11, 17, 19, 11, 3, 34413)
    outcomes = {(c.source, c.case): (c.outcome, c.reason) for c in result.cases}
    assert outcomes == {
        ("eclib", "leftover-binary"): ("would-file", "dry-run"),
        ("brial", "leftover-binary"): ("would-file", "dry-run"),
        ("kas", "leftover-binary"): ("not-matched", None),
        ("pcaff", "leftover-binary"): ("not-matched", None),
        ("debos", "leftover-binary"): ("not-matched", None),
        ("golang-github-containers-toolbox", "leftover-binary"): ("not-matched", None),
        # Blocked by shadow, another item in -proposed (slice 12's review).
        ("golang-github-containers-toolbox", "missing-from-ubuntu"): (
            "report-only",
            "waiting-in-proposed",
        ),
        # Every package gets a row for every case (ticket 03).
        **{
            (source, case): ("not-matched", None)
            for source in ("eclib", "brial", "kas", "pcaff", "debos")
            + ("golang-github-containers-toolbox",)
            for case in (
                "dropped-architecture",
                "ftbfs",
                "missing-from-ubuntu",
                "mir-requirement",
                "allowlist-needed",
            )
            if (source, case) != ("golang-github-containers-toolbox", "missing-from-ubuntu")
        },
    }
    brial = next(c for c in result.cases if c.source == "brial")
    assert brial.proposal.target == "ubuntu/+source/brial"
    assert brial.proposal.subscribers == ["ubuntu-archive"]


def test_launchpad_writes_counts_the_filed_decisions(tmp_path):
    writer = FilingWriter(_writer(tmp_path))
    store, run_id = _run(tmp_path, live_like_reader(), writer=writer)
    assert summary.load(store, run_id).launchpad_writes == 2
    assert sorted(o for _, _, o in writer.calls) == ["filed", "filed"]


def test_summary_text_lists_each_would_file_with_its_full_proposal(tmp_path):
    store, run_id = _run(tmp_path, live_like_reader())
    text = summary.render(summary.load(store, run_id))

    assert "6 packages evaluated" in text
    assert "0 Launchpad writes" in text
    section = text.split("leftover-binary", 1)[1]
    assert "would-file (dry-run, new): eclib" in section
    assert "would-file (dry-run, new): brial" in section
    assert "target: ubuntu/+source/eclib" in section
    assert "tags: tenacious update-excuse nbs leftover-binary" in section
    assert "subscribers: ubuntu-archive" in section
    assert "python3-brial 1.2.12-2: amd64, amd64v3, arm64, riscv64" in section


def test_summary_reads_the_latest_run_back_from_a_reopened_store(tmp_path):
    _run(tmp_path, live_like_reader())
    store, second = _run(tmp_path, live_like_reader())
    reopened = Store.open(str(tmp_path / "state"))
    assert summary.load(reopened).run_id == second
    assert summary.render(summary.load(reopened)) == summary.render(summary.load(store, second))


def test_failed_lookup_is_recorded_and_nothing_proposed(tmp_path):
    reader = live_like_reader()
    reader.failing = {"libec14"}
    store, run_id = _run(tmp_path, reader)
    eclib = next(c for c in summary.load(store, run_id).cases if c.source == "eclib")
    assert (eclib.outcome, eclib.proposal) == ("lookup-failed", None)
    assert "libec14" in eclib.detail


def test_case_without_a_policy_row_is_report_only(tmp_path):
    path = tmp_path / "policy.toml"
    path.write_text("schema-version = 1\n[cases]\n")
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=str(path))
    brial = next(c for c in summary.load(store, run_id).cases if c.source == "brial")
    assert (brial.outcome, brial.reason) == ("report-only", "no-policy-row")
    assert brial.proposal is not None


def test_case_still_within_its_wait_is_report_only(tmp_path):
    path = tmp_path / "policy.toml"
    path.write_text(
        'schema-version = 1\n[cases.leftover-binary]\nscope = "all"\nwait = "10d"\n'
        'file = { mode = "dry-run", cap = 10 }\n'
    )
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=str(path))
    outcomes = {c.source: (c.outcome, c.reason) for c in leftovers(store, run_id)}
    assert outcomes["brial"] == ("report-only", "waiting")  # 9.6 days old
    assert outcomes["eclib"] == ("would-file", "dry-run")  # 15.1 days old


def test_package_filter_evaluates_only_the_named_sources_and_is_partial(tmp_path):
    store, run_id = _run(tmp_path, live_like_reader(), packages=["brial"])
    result = summary.load(store, run_id)
    assert result.packages_evaluated == 1
    assert result.partial


def test_devel_series_lookup_failure_stops_before_any_case(tmp_path):
    class Broken(FakeReader):
        def devel_series(self):
            from pmtriage.lp_read import LookupFailedError

            raise LookupFailedError("down")

    import pytest

    with pytest.raises(run.RunError):
        _run(tmp_path, Broken())


def test_second_run_marks_would_files_still_pending_and_adds_no_snapshots(tmp_path):
    store, first = _run(tmp_path, live_like_reader())
    _, second = _run(tmp_path, live_like_reader())
    one, two = summary.load(store, first), summary.load(store, second)

    assert one.new_snapshots > 0
    assert two.new_snapshots == 0
    assert {c.source: c.pending for c in one.cases if c.outcome == "would-file"} == {
        "eclib": "new",
        "brial": "new",
    }
    assert {c.source: c.pending for c in two.cases if c.outcome == "would-file"} == {
        "eclib": "still pending",
        "brial": "still pending",
    }
    text = summary.render(two)
    assert "0 new snapshots" in text
    assert "would-file (dry-run, still pending): eclib" in text
    assert "leftover-binary: 2 matched; would-file 0 new, 2 still pending" in text


def test_a_would_file_after_a_run_where_it_was_report_only_is_new(tmp_path):
    path = tmp_path / "policy.toml"
    path.write_text("schema-version = 1\n[cases]\n")
    store, _ = _run(tmp_path, live_like_reader(), policy_path=str(path))
    _, second = _run(tmp_path, live_like_reader())
    pending = {c.source: c.pending for c in leftovers(store, second)}
    assert pending["eclib"] == "new"
    assert pending["kas"] is None


def test_identical_facts_are_stored_once_and_a_changed_package_adds_one(tmp_path):
    store, _ = _run(tmp_path, live_like_reader())
    before = store.snapshot_count()
    reader = live_like_reader()
    reader.publications["libec14"] = reader.publications["libec14"][:-1]
    _, second = _run(tmp_path, reader)
    # eclib's condition and proposal change (one architecture fewer); its facts do not.
    assert store.snapshot_count() == before + 2
    assert summary.load(store, second).new_snapshots == 2


# Is it already reported (slice 3)

AFTER_ECLIB = ECLIB_START + datetime.timedelta(days=3)


def _eclib(store, run_id):
    return next(c for c in summary.load(store, run_id).cases if c.source == "eclib")


def test_a_match_with_no_candidate_bug_would_file_and_records_its_blockage_start(tmp_path):
    store, run_id = _run(tmp_path, live_like_reader())
    eclib = _eclib(store, run_id)
    assert (eclib.outcome, eclib.blockage_start) == ("would-file", ECLIB_START)
    assert eclib.answers == []
    text = summary.render(summary.load(store, run_id))
    assert "blockage start 2025-10-27 18:32:17+00:00" in text
    assert "candidate bugs: none" in text


def test_a_covering_bug_makes_the_case_covered_and_the_writer_is_not_asked(tmp_path):
    bugs = [make_bug(2100001, tags=["update-excuse", "leftover-binary"], created=AFTER_ECLIB)]
    writer = RecordingWriter(_writer(tmp_path))
    store, run_id = _run(tmp_path, live_like_reader(bugs), writer=writer)
    eclib = _eclib(store, run_id)
    assert (eclib.outcome, eclib.bug) == ("covered", 2100001)
    assert [c for c in writer.calls if c[1] == "ubuntu/+source/eclib"] == []
    assert eclib.proposal is not None  # kept for review (ticket 03: "proposal if any")
    assert [(a.bug, a.verdict) for a in eclib.answers] == [(2100001, "covers")]
    text = summary.render(summary.load(store, run_id))
    assert "covered (LP: #2100001): eclib" in text
    assert "LP: #2100001 [case-tag, update-excuse]: covers" in text


def test_an_unsure_candidate_makes_the_case_report_only_with_the_bug_link(tmp_path):
    bugs = [make_bug(2100002, tags=["update-excuse", "nbs"], created=AFTER_ECLIB)]
    store, run_id = _run(tmp_path, live_like_reader(bugs))
    eclib = _eclib(store, run_id)
    assert (eclib.outcome, eclib.reason, eclib.bug) == ("report-only", "unsure-coverage", 2100002)
    result = summary.load(store, run_id)
    assert result.unsure_answers == 1
    text = summary.render(result)
    assert "report-only (unsure-coverage): eclib" in text
    assert "https://bugs.launchpad.net/bugs/2100002" in text
    assert "Bug coverage: 1 unsure" in text


def test_answers_are_recorded_one_per_candidate_with_the_answerer(tmp_path):
    bugs = [
        make_bug(1, tags=["leftover-binary"], created=AFTER_ECLIB),
        make_bug(2, tags=["update-excuse"], created=AFTER_ECLIB),
    ]
    store, run_id = _run(tmp_path, live_like_reader(bugs))
    rows = store.answers_for_run(run_id)
    assert sorted((r.input.bug.id, r.answer.verdict, r.unsure_source) for r in rows) == [
        (1, "covers", None),
        (2, "unsure", "declined"),
    ]
    assert {(r.point, r.answerer_kind, r.answerer_version) for r in rows} == {
        ("bug-coverage", "heuristic", "alpha-6")
    }


def test_a_search_that_fails_is_lookup_failed_and_never_would_file(tmp_path):
    reader = live_like_reader()
    reader.failing = {"tags:update-excuse"}
    writer = RecordingWriter(_writer(tmp_path))
    store, run_id = _run(tmp_path, reader, writer=writer)
    eclib = _eclib(store, run_id)
    assert eclib.outcome == "lookup-failed"
    assert writer.calls == []
    result = summary.load(store, run_id)
    assert result.failed_lookups == {"update-excuse-search": 2}
    assert "Lookups failed: update-excuse-search 2" in summary.render(result)


def test_measure_only_hits_never_change_the_outcome_and_are_listed(tmp_path):
    bugs = [make_bug(2100003, title="eclib: leftover libec14", created=AFTER_ECLIB)]
    store, run_id = _run(tmp_path, live_like_reader(bugs))
    eclib = _eclib(store, run_id)
    assert eclib.outcome == "would-file"
    text = summary.render(summary.load(store, run_id))
    assert "measure-only: LP: #2100003 [keyword:leftover, recent] eclib: leftover libec14" in text


def test_a_failed_measure_only_lookup_blocks_the_write(tmp_path):
    reader = live_like_reader()
    reader.failing = {"recent"}
    writer = RecordingWriter(_writer(tmp_path))
    store, run_id = _run(tmp_path, reader, writer=writer)
    assert _eclib(store, run_id).outcome == "lookup-failed"
    assert writer.calls == []


def test_a_failed_rule_lookup_is_counted_by_name(tmp_path):
    reader = live_like_reader()
    reader.failing = {"libec14"}
    store, run_id = _run(tmp_path, reader)
    assert summary.load(store, run_id).failed_lookups == {"binary-publications": 1}


def test_no_upload_newer_than_release_is_report_only(tmp_path):
    reader = live_like_reader()
    reader.sources["eclib"] = []
    store, run_id = _run(tmp_path, reader)
    eclib = _eclib(store, run_id)
    assert (eclib.outcome, eclib.reason) == ("report-only", "no-blockage-start")


def test_a_new_blockage_start_makes_a_would_file_new_again(tmp_path):
    store, _ = _run(tmp_path, live_like_reader())
    reader = live_like_reader()
    # eclib's uploads were all deleted, then a new one arrived: a new blockage.
    reader.sources["eclib"] = [
        spub("20260707-4", ECLIB_START, NOW - datetime.timedelta(days=2), "Deleted"),
        spub("20260707-5", NOW - datetime.timedelta(days=1)),
    ]
    _, second = _run(tmp_path, reader)
    pending = {c.source: c.pending for c in leftovers(store, second)}
    assert pending == {**pending, "eclib": "new", "brial": "still pending"}


def test_a_closed_linked_bug_is_listed_and_does_not_hold_the_filing(tmp_path, monkeypatch):
    from pmtriage import facts as facts_module

    real = facts_module.from_excuse

    def with_link(entry):
        f = real(entry)
        return f.model_copy(update={"linked_bugs": [2100009]}) if f.source == "eclib" else f

    monkeypatch.setattr(facts_module, "from_excuse", with_link)
    bugs = [make_bug(2100009, tags=["leftover-binary"], status="Fix Released")]
    store, run_id = _run(tmp_path, live_like_reader(bugs))
    assert _eclib(store, run_id).outcome == "would-file"
    text = summary.render(summary.load(store, run_id))
    assert "LP: #2100009 [linked]: linked, closed" in text


def test_a_failed_candidate_search_shows_candidates_as_unknown_not_none(tmp_path):
    reader = live_like_reader()
    reader.failing = {"tags:leftover-binary"}
    store, run_id = _run(tmp_path, reader)
    text = summary.render(summary.load(store, run_id))
    assert "candidate bugs: none" not in text
    assert "candidate bugs: unknown (lookup failed)" in text


def test_an_unsure_answer_with_no_answer_stored_is_counted_and_shown(tmp_path):
    from pmtriage.points.bug_coverage import BugCoverageInput, Problem
    from pmtriage.store import AnswerRecord

    store, run_id = _run(tmp_path, live_like_reader())
    package_id = store.add_package_evaluation(run_id, "x", "1", _facts_like())
    inp = BugCoverageInput(
        problem=Problem(case="leftover-binary", source="x", version="1", architectures=[]),
        bug=make_bug(7, source="x"),
        blockage_start=ECLIB_START,
        devel_series="tenacious",
    )
    store.add_case_evaluation(
        package_id,
        case="leftover-binary",
        outcome="report-only",
        reason="unsure-coverage",
        detail=None,
        condition=None,
        proposal=None,
        answers=[
            AnswerRecord(
                point="bug-coverage",
                input=inp,
                answerer_kind="model",
                answerer_version="m1",
                answer=None,
                unsure_source="check-failed",
                validation_errors=[("literal_error", ["verdict"])],
            )
        ],
        created_at=NOW,
    )
    result = summary.load(store, run_id)
    assert result.unsure_answers == 1
    x = next(c for c in result.cases if c.source == "x")
    assert [(a.bug, a.verdict) for a in x.answers] == [(7, "unsure (check-failed)")]


def _facts_like():
    from .fakes import package_facts

    return package_facts("x", old_version=None, new_version="1")


def test_bug_coverage_unsure_count_ignores_other_points(tmp_path):
    from pmtriage.points.bug_coverage import BugCoverageAnswer
    from pmtriage.store import AnswerRecord

    store, run_id = _run(tmp_path, live_like_reader())
    package_id = store.add_package_evaluation(run_id, "x", "1", _facts_like())
    store.add_case_evaluation(
        package_id,
        case="ftbfs",
        outcome="report-only",
        reason=None,
        detail=None,
        condition=None,
        proposal=None,
        answers=[
            AnswerRecord(
                point="failure-extraction",
                input=_facts_like(),
                answerer_kind="heuristic",
                answerer_version="1",
                answer=BugCoverageAnswer(verdict="unsure"),
                unsure_source="declined",
            )
        ],
        created_at=NOW,
    )
    assert summary.load(store, run_id).unsure_answers == 0


TEAM_POLICY = """
schema-version = 1
[cases.leftover-binary]
scope = { teams = ["test-team"] }
wait = "0h"
file = { mode = "dry-run", cap = 10 }
"""


def test_the_no_cruft_fixture_makes_leftover_binary_report_only(tmp_path):
    path = os.path.join(FIXTURES, "policy_no_cruft.toml")
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=path)
    outcomes = {c.source: (c.outcome, c.reason) for c in leftovers(store, run_id)}
    assert outcomes["eclib"] == ("report-only", "no-policy-row")
    assert outcomes["brial"] == ("report-only", "no-policy-row")


def test_a_team_scoped_case_outside_the_teams_is_report_only(tmp_path):
    path = tmp_path / "team.toml"
    path.write_text(TEAM_POLICY)
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=str(path))
    outcomes = {c.source: (c.outcome, c.reason) for c in leftovers(store, run_id)}
    assert outcomes["eclib"] == ("report-only", "out-of-scope")


def test_a_failed_team_mapping_read_is_lookup_failed_and_counted(tmp_path):
    path = tmp_path / "team.toml"
    path.write_text(TEAM_POLICY)
    writer = _writer(tmp_path, str(path), mapping=None)
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=str(path), writer=writer)
    result = summary.load(store, run_id)
    eclib = next(c for c in result.cases if c.source == "eclib")
    assert eclib.outcome == "lookup-failed"
    assert result.failed_lookups["team-mapping"] == 1  # one read failed, not one per case
    section = summary.render(result).split("leftover-binary:", 1)[1]
    assert "lookups failed: team-mapping 1" in section


def test_a_failed_team_mapping_read_wins_over_a_covering_bug(tmp_path):
    path = tmp_path / "team.toml"
    path.write_text(TEAM_POLICY)
    bugs = [make_bug(2100001, tags=["update-excuse", "leftover-binary"], created=AFTER_ECLIB)]
    writer = _writer(tmp_path, str(path), mapping=None)
    store, run_id = _run(tmp_path, live_like_reader(bugs), policy_path=str(path), writer=writer)
    assert _eclib(store, run_id).outcome == "lookup-failed"


def test_an_out_of_scope_match_is_not_looked_up_for_existing_bugs(tmp_path):
    path = tmp_path / "team.toml"
    path.write_text(TEAM_POLICY)
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=str(path))
    eclib = _eclib(store, run_id)
    assert (eclib.outcome, eclib.reason, eclib.coverage) == ("report-only", "out-of-scope", None)


def test_the_writer_is_asked_with_the_policy_row_and_the_case_is_kept(tmp_path, monkeypatch):
    from pmtriage.cases import leftover_binary

    real = leftover_binary.evaluate

    variant = {"case": "dropped-architecture", "policy_row": "dropped-architecture-narrowed"}

    class AsVariant:
        CASE = "dropped-architecture"

        @staticmethod
        def evaluate(*args, **kwargs):
            return [r.model_copy(update=variant) for r in real(*args, **kwargs)]

    from pmtriage import dedupe

    monkeypatch.setattr(run, "CASES", [AsVariant])
    monkeypatch.setitem(dedupe.KEYWORDS, "dropped-architecture", [])  # until slice 9
    writer = RecordingWriter(_writer(tmp_path))
    store, run_id = _run(tmp_path, live_like_reader(), writer=writer)
    assert ("dropped-architecture-narrowed", "ubuntu/+source/eclib", "would-file") in writer.calls
    assert _eclib_case(store, run_id, "dropped-architecture").outcome == "would-file"


def test_a_stop_file_present_at_the_start_holds_back_writes_and_tops_the_summary(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "STOP-WRITES").write_text("")
    store, run_id = _run(tmp_path, live_like_reader())
    result = summary.load(store, run_id)
    eclib = next(c for c in result.cases if c.source == "eclib")
    assert (eclib.outcome, eclib.reason) == ("would-file", "stopped")
    assert result.writes_stopped
    assert summary.render(result).startswith("writes stopped")


def test_a_run_without_the_stop_file_does_not_flag_it(tmp_path):
    store, run_id = _run(tmp_path, live_like_reader())
    result = summary.load(store, run_id)
    assert result.writes_stopped is False
    assert "writes stopped" not in summary.render(result)


def _eclib_case(store, run_id, case):
    return next(
        c for c in summary.load(store, run_id).cases if c.source == "eclib" and c.case == case
    )


def test_a_failed_team_mapping_read_is_counted_when_no_case_needs_it(tmp_path):
    writer = _writer(tmp_path, mapping=None)
    store, run_id = _run(tmp_path, live_like_reader(), writer=writer)
    result = summary.load(store, run_id)
    assert result.failed_lookups == {"team-mapping": 1}
    assert "Lookups failed: team-mapping 1" in summary.render(result)


NO_FILE_TEAM_POLICY = TEAM_POLICY.replace("file = {", "close = {")


@pytest.mark.parametrize("mapping", [MAPPING, None], ids=["mapping", "no-mapping"])
def test_a_team_row_without_file_is_no_policy_row_and_skips_dedupe(tmp_path, mapping):
    path = tmp_path / "team.toml"
    path.write_text(NO_FILE_TEAM_POLICY)
    writer = _writer(tmp_path, str(path), mapping=mapping)
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=str(path), writer=writer)
    eclib = _eclib(store, run_id)
    assert (eclib.outcome, eclib.reason, eclib.coverage) == ("report-only", "no-policy-row", None)


def test_no_policy_row_wins_over_a_covering_bug(tmp_path):
    path = os.path.join(FIXTURES, "policy_no_cruft.toml")
    bugs = [make_bug(2100001, tags=["update-excuse", "leftover-binary"], created=AFTER_ECLIB)]
    store, run_id = _run(tmp_path, live_like_reader(bugs), policy_path=path)
    eclib = _eclib(store, run_id)
    assert (eclib.outcome, eclib.reason) == ("report-only", "no-policy-row")


def test_a_run_recorded_before_run_level_lookups_counts_its_case_rows_once(tmp_path):
    """Before migration 0008 a failed team-mapping read was only on the case rows."""
    import sqlite3

    from pmtriage.store import DB_NAME

    path = tmp_path / "team.toml"
    path.write_text(TEAM_POLICY)
    writer = _writer(tmp_path, str(path), mapping=None)
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=str(path), writer=writer)
    store.close()
    conn = sqlite3.connect(str(tmp_path / "state" / DB_NAME))
    with conn:
        conn.execute("UPDATE run SET failed_lookups = NULL WHERE id = ?", (run_id,))
    conn.close()
    result = summary.load(Store.open(str(tmp_path / "state")), run_id)
    assert result.failed_lookups == {"team-mapping": 1}


def test_an_automatic_row_files_and_a_second_run_finds_the_own_bug(tmp_path):
    automatic = tmp_path / "automatic.toml"
    automatic.write_text(
        open(POLICY)
        .read()
        .replace(
            "[cases.leftover-binary]                  # britney reason cruft\n"
            'scope = "all"\nwait  = "0h"\nfile  = { mode = "dry-run"',
            '[cases.leftover-binary]\nscope = "all"\nwait  = "0h"\nfile  = { mode = "automatic"',
        )
    )
    lp = FakeWriteLaunchpad()

    def writer():
        return _writer(tmp_path, str(automatic), mode="unattended", connect=lambda: lp)

    store, first = _run(tmp_path, live_like_reader(), writer=writer())
    filed = {c.source: (c.outcome, c.bug) for c in leftovers(store, first)}
    assert sorted(b.title.split()[0] for b in lp.bugs_created) == ["brial", "eclib"]
    assert filed["brial"][0] == filed["eclib"][0] == "filed"
    assert {filed["brial"][1], filed["eclib"][1]} == {b.id for b in lp.bugs_created}
    assert summary.load(store, first).launchpad_writes == 2
    # the writer's intents share the run's store: every new snapshot is counted
    assert store.run(first).new_snapshots == store.snapshot_count()

    reader = live_like_reader()
    store, second = _run(tmp_path, reader, writer=writer())
    # matched exactly from the record, outside the coverage point: no
    # candidate search, no answer, and the only bugs read are the own bugs
    # read back at run start
    assert [c for c in reader.calls if c[0] == "search"] == []
    assert sorted(c for c in reader.calls if c[0] == "bug") == sorted(
        ("bug", b.id) for b in lp.bugs_created
    )
    assert store.answers_for_run(second) == []
    again = {
        (c.source, c.outcome, c.reason, c.bug)
        for c in leftovers(store, second)
        if c.source in ("brial", "eclib")
    }
    assert again == {
        ("brial", "covered", "own-bug", filed["brial"][1]),
        ("eclib", "covered", "own-bug", filed["eclib"][1]),
    }
    assert len(lp.bugs_created) == 2
    assert summary.load(store, second).launchpad_writes == 0
    rows = {c.source: c for c in store.case_evaluations(second) if c.case == "leftover-binary"}
    assert rows["brial"].blockage_start is not None
    assert rows["brial"].coverage.candidates == []


def test_a_write_connection_reset_mid_run_fails_that_write_and_the_run_finishes(tmp_path):
    """Run 67: Launchpad reset the write connection; the run went on."""
    automatic = tmp_path / "automatic.toml"
    automatic.write_text(
        open(POLICY)
        .read()
        .replace(
            "[cases.leftover-binary]                  # britney reason cruft\n"
            'scope = "all"\nwait  = "0h"\nfile  = { mode = "dry-run"',
            '[cases.leftover-binary]\nscope = "all"\nwait  = "0h"\nfile  = { mode = "automatic"',
        )
    )
    lp = FakeWriteLaunchpad()
    attempts = []

    def connect():
        # the first write's three attempts are reset; the next write connects
        attempts.append(1)
        if len(attempts) <= 3:
            raise ConnectionResetError(104, "Connection reset by peer")
        return lp

    writer = _writer(
        tmp_path, str(automatic), mode="unattended", connect=connect, sleep=lambda s: None
    )
    store, run_id = _run(tmp_path, live_like_reader(), writer=writer)

    outcomes = sorted(
        (c.outcome, c.failed_lookups)
        for c in leftovers(store, run_id)
        if c.source in ("brial", "eclib")
    )
    assert outcomes == [("filed", []), ("lookup-failed", ["write-target"])]
    result = summary.load(store, run_id)
    assert result.failed_lookups == {"write-target": 1}
    assert store.run(run_id).finished_at is not None
    assert len(lp.bugs_created) == 1


def _aged(source, current_age, requirement=0):
    age = {"age-requirement": requirement}
    if current_age is not None:
        age["current-age"] = current_age
    return facts.from_excuse({"source": source, "new-version": "1", "policy_info": {"age": age}})


def test_late_is_current_age_over_three_days_not_britneys_age_requirement():
    entries = [
        _aged("three", 3.0, requirement=10),  # exactly 3 days: not late
        _aged("young", 0.5, requirement=10),
        _aged("unknown", None, requirement=10),
        _aged("late", 3.01, requirement=0),
    ]
    assert [f.source for f in run.newest_late(entries, 10)] == ["late"]


def test_min_age_moves_the_floor():
    entries = [_aged("a", 0.5), _aged("b", 1.5), _aged("c", 4.0)]
    assert [f.source for f in run.newest_late(entries, 10, min_age=1.0)] == ["b", "c"]
    assert [f.source for f in run.newest_late(entries, 10, min_age=0)] == ["a", "b", "c"]


def test_newest_takes_the_n_youngest_late_and_ties_keep_the_excuses_order():
    entries = [
        _aged("old", 40.0),
        _aged("tie-first", 5.0),
        _aged("youngest", 3.5),
        _aged("tie-second", 5.0),
        _aged("middle", 9.0),
    ]
    assert [f.source for f in run.newest_late(entries, 3)] == [
        "youngest",
        "tie-first",
        "tie-second",
    ]
    assert run.newest_late(entries, 0) == run.newest_late(entries, -1) == []


def test_newest_run_is_partial_and_records_its_selection(tmp_path):
    writer = _writer(tmp_path)
    store = writer.store
    run_id = run.run_pipeline(
        store=store,
        reader=live_like_reader(),
        writer=writer,
        excuses_path=EXCUSES,
        newest=3,
        now=lambda: NOW,
    )
    result = summary.load(store, run_id)
    assert result.partial
    assert result.packages_evaluated == 3
    # Youngest late first: the toolbox 3.47, pcaff 8.09, then brial (9.60,
    # tied with kas, which follows it in the excuses); debos (0.0) is not late.
    assert store.run(run_id).packages == ["golang-github-containers-toolbox", "pcaff", "brial"]
