"""Is it already reported (ticket 04): candidate bugs, coverage answers,
measure-only sources and the lookup-failure rule, against a fake Launchpad."""

import datetime

from pmtriage import dedupe
from pmtriage.facts import PackageFacts
from pmtriage.points.bug_coverage import Problem

from .fakes import ECLIB_START, UTC, live_like_reader, make_bug

PROBLEM = Problem(
    case="leftover-binary", source="eclib", version="20260707-4", architectures=["amd64"]
)
AFTER = ECLIB_START + datetime.timedelta(days=3)


def facts(linked=()):
    return PackageFacts(
        source="eclib",
        old_version="20250122-2",
        new_version="20260707-4",
        reasons=["cruft"],
        current_age=15.1,
        old_binaries_left=[],
        old_binaries={},
        missing_builds=[],
        missing_build_on=[],
        linked_bugs=list(linked),
    )


def check(reader, linked=()):
    return dedupe.check(facts(linked), PROBLEM, reader, series="tenacious", key_held=key_not_held)


def key_not_held(start):
    return False


def verdicts(result):
    return {a.input.bug.id: a.answer.verdict for a in result.answers}


def test_no_candidates_gives_no_answers_and_the_blockage_start():
    result = check(live_like_reader())
    assert result.coverage.blockage_start == ECLIB_START
    assert result.coverage.candidates == []
    assert result.answers == []
    assert result.coverage.failed_lookups == []


def test_candidates_are_linked_case_tagged_and_update_excuse_bugs_each_answered():
    bugs = [
        make_bug(1, tags=["leftover-binary"], created=AFTER),
        make_bug(2, tags=["update-excuse"], created=AFTER),
        make_bug(3, tags=["nbs"], created=AFTER),  # linked only
        make_bug(4, tags=["update-excuse", "leftover-binary"], created=AFTER),
        make_bug(5, tags=["unrelated"], created=AFTER),  # not a candidate
    ]
    result = check(live_like_reader(bugs), linked=[3, 4])
    found = {c.bug: c.found_by for c in result.coverage.candidates}
    assert found == {
        3: ["linked"],
        4: ["linked", "case-tag", "update-excuse"],
        1: ["case-tag"],
        2: ["update-excuse"],
    }
    assert verdicts(result) == {1: "covers", 2: "unsure", 3: "unsure", 4: "covers"}
    assert all(a.input.blockage_start == ECLIB_START for a in result.answers)


def test_closed_bugs_are_found_only_when_linked():
    bugs = [
        make_bug(1, tags=["leftover-binary"], created=AFTER, status="Fix Released"),
        make_bug(2, tags=["leftover-binary"], created=AFTER, status="Invalid"),
    ]
    result = check(live_like_reader(bugs), linked=[2])
    assert [c.bug for c in result.coverage.candidates] == [2]
    assert result.coverage.linked_closed == [2]
    assert result.answers == []


def test_measure_only_lists_keyword_and_recent_hits_beside_the_candidates():
    bugs = [
        make_bug(10, title="please remove leftover binary libec14", created=AFTER),
        make_bug(11, title="crash on start", created=AFTER),
        make_bug(12, title="old", created=ECLIB_START - datetime.timedelta(days=1)),
        make_bug(13, tags=["update-excuse"], created=AFTER),  # a candidate, not repeated
    ]
    result = check(live_like_reader(bugs))
    hits = {h.bug: h.found_by for h in result.coverage.measure_only}
    assert hits == {10: ["keyword:leftover", "recent"], 11: ["recent"]}
    assert [c.bug for c in result.coverage.candidates] == [13]
    assert verdicts(result) == {13: "unsure"}  # measure-only hits are never asked


def test_recent_bugs_are_capped_at_the_five_newest():
    bugs = [make_bug(20 + i, created=AFTER + datetime.timedelta(hours=i)) for i in range(7)]
    result = check(live_like_reader(bugs))
    assert [h.bug for h in result.coverage.measure_only] == [26, 25, 24, 23, 22]


def test_every_lookup_failure_is_named():
    cases = {
        "source:eclib": "source-publications",
        "tags:leftover-binary": "case-tag-search",
        "tags:update-excuse": "update-excuse-search",
        "bug:3": "bug",
        "text:leftover": "keyword-search",
        "recent": "recent-bugs",
    }
    for failing, lookup in cases.items():
        reader = live_like_reader([make_bug(3, created=AFTER)])
        reader.failing = {failing}
        result = check(reader, linked=[3])
        assert lookup in result.coverage.failed_lookups, failing


def test_no_upload_newer_than_release_has_no_blockage_start_and_asks_nothing():
    reader = live_like_reader([make_bug(1, tags=["leftover-binary"], created=AFTER)])
    reader.sources["eclib"] = []
    result = check(reader)
    assert result.coverage.blockage_start is None
    assert result.answers == []
    assert result.coverage.failed_lookups == []


def test_a_failed_publication_read_asks_nothing():
    reader = live_like_reader([make_bug(1, tags=["leftover-binary"], created=AFTER)])
    reader.failing = {"source:eclib"}
    result = check(reader)
    assert result.coverage.blockage_start is None
    assert result.answers == []
    assert result.coverage.failed_lookups == ["source-publications"]


def test_blockage_start_is_aware_utc():
    assert check(live_like_reader()).coverage.blockage_start.tzinfo == UTC


def test_a_linked_bug_with_no_open_task_on_this_source_is_listed_not_asked():
    bugs = [
        make_bug(1, tags=["leftover-binary"], created=AFTER, status="Fix Released"),
        make_bug(2, source="rust-coreutils", tags=["update-excuse"], created=AFTER),
        make_bug(3, tags=["leftover-binary"], created=AFTER, status="Opinion"),
    ]
    result = check(live_like_reader(bugs), linked=[1, 2, 3])
    assert result.coverage.linked_closed == [1, 2]
    assert verdicts(result) == {3: "covers"}


def test_each_failed_read_is_counted():
    reader = live_like_reader([make_bug(3, created=AFTER), make_bug(4, created=AFTER)])
    reader.failing = {"bug:3", "bug:4", "text:leftover", "text:cruft"}
    result = check(reader, linked=[3, 4])
    assert sorted(result.coverage.failed_lookups) == [
        "bug",
        "bug",
        "keyword-search",
        "keyword-search",
    ]


def test_a_failed_series_read_is_a_failed_lookup():
    reader = live_like_reader()
    reader.failing = {"series"}
    result = check(reader)
    assert result.coverage.failed_lookups == ["source-publications"]
    assert result.coverage.blockage_start is None


def test_a_key_held_for_the_blockage_start_is_matched_before_any_candidate_lookup():
    reader = live_like_reader(bugs=[make_bug(7, tags=["leftover-binary"], created=AFTER)])
    asked = []

    def key_held(start):
        asked.append(start)
        return True

    result = dedupe.check(
        facts(linked=[7]), PROBLEM, reader, series="tenacious", key_held=key_held
    )
    assert asked == [ECLIB_START]  # looked up by the blockage start
    assert result.key_held
    assert result.coverage.blockage_start == ECLIB_START
    assert (result.coverage.candidates, result.answers) == ([], [])
    assert [c for c in reader.calls if c[0] in ("search", "bug")] == []


def test_without_a_held_key_the_candidates_are_asked_as_before():
    reader = live_like_reader(bugs=[make_bug(7, tags=["leftover-binary"], created=AFTER)])
    result = dedupe.check(
        facts(linked=[7]), PROBLEM, reader, series="tenacious", key_held=key_not_held
    )
    assert not result.key_held
    assert verdicts(result) == {7: "covers"}
