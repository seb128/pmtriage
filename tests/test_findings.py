"""Tests for grouping raw blocker entries into distinct findings.

The numbers asserted here come from the real ``reports/`` corpus, so they
double as documentation of why the grouping exists.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from pmtriage_lib import findings  # noqa: E402


def _facts(*entries):
    return {"autopkgtest": {"regressions": list(entries)}}


# --------------------------------------------------------------------------
# genuine_regressions
# --------------------------------------------------------------------------


def test_genuine_regressions_keeps_only_regression_results():
    facts = _facts(
        {"trigger": "a/1", "result": "REGRESSION"},
        {"trigger": "b/1", "result": "ALWAYSFAIL"},
        {"trigger": "c/1", "result": "OLD_PASS"},
        {"trigger": "d/1", "result": "RUNNING"},
        {"trigger": "e/1", "result": "NEUTRAL"},
    )
    assert [e["trigger"] for e in findings.genuine_regressions(facts)] == ["a/1"]


def test_genuine_regressions_defaults_missing_result_to_regression():
    """Entries written before ``result`` was recorded were regressions by construction."""
    facts = _facts({"trigger": "a/1"})
    assert len(findings.genuine_regressions(facts)) == 1


def test_genuine_regressions_is_case_insensitive():
    facts = _facts({"trigger": "a/1", "result": "regression"})
    assert len(findings.genuine_regressions(facts)) == 1


def test_genuine_regressions_on_absent_autopkgtest_block():
    assert findings.genuine_regressions({}) == []
    assert findings.genuine_regressions({"autopkgtest": {}}) == []
    assert findings.genuine_regressions({"autopkgtest": {"regressions": None}}) == []


def test_genuine_regressions_skips_malformed_entries():
    facts = _facts("not-a-dict", {"trigger": "a/1"})
    assert len(findings.genuine_regressions(facts)) == 1


# --------------------------------------------------------------------------
# autopkgtest_findings
# --------------------------------------------------------------------------


def test_arch_is_payload_not_identity():
    """The ``rich`` shape: 7 entries, 2 stories."""
    facts = _facts(
        *[{"trigger": "cmd2/2.7.0-1", "arch": a} for a in ("amd64", "arm64", "armhf")],
        {"trigger": "python-meshio/5.3.5-3", "arch": "s390x"},
    )
    result, deferred = findings.autopkgtest_findings(facts)
    assert [f["source"] for f in result] == ["cmd2", "python-meshio"]
    assert result[0]["arches"] == ["amd64", "arm64", "armhf"]
    assert deferred == []


def test_trigger_version_is_not_part_of_identity():
    """The same source at two versions is still one story."""
    facts = _facts(
        {"trigger": "cmd2/2.7.0-1", "arch": "amd64"},
        {"trigger": "cmd2/2.7.0-2", "arch": "arm64"},
    )
    result, _ = findings.autopkgtest_findings(facts)
    assert len(result) == 1
    assert result[0]["arches"] == ["amd64", "arm64"]


def test_findings_are_sorted_for_stable_output():
    facts = _facts(
        {"trigger": "zlib/1", "arch": "amd64"},
        {"trigger": "acl/1", "arch": "amd64"},
    )
    result, _ = findings.autopkgtest_findings(facts)
    assert [f["source"] for f in result] == ["acl", "zlib"]


def test_superseded_and_running_entries_are_deferred():
    facts = _facts(
        {"trigger": "a/1", "arch": "amd64", "latest_result": "pass"},
        {"trigger": "b/1", "arch": "amd64", "latest_result": "neutral"},
        {"trigger": "c/1", "arch": "amd64", "latest_result": "running"},
    )
    result, deferred = findings.autopkgtest_findings(facts)
    assert result == []
    assert deferred == ["a", "b", "c"]


def test_unknown_latest_result_is_not_treated_as_resolved():
    """Absence of evidence is not evidence of a pass."""
    facts = _facts(
        {"trigger": "a/1", "arch": "amd64", "latest_result": "unknown"},
        {"trigger": "b/1", "arch": "amd64"},
    )
    result, deferred = findings.autopkgtest_findings(facts)
    assert [f["source"] for f in result] == ["a", "b"]
    assert deferred == []


def test_source_still_failing_on_one_arch_is_not_deferred():
    facts = _facts(
        {"trigger": "cmd2/1", "arch": "amd64", "latest_result": "pass"},
        {"trigger": "cmd2/1", "arch": "s390x", "latest_result": "fail"},
    )
    result, deferred = findings.autopkgtest_findings(facts)
    assert len(result) == 1
    assert result[0]["arches"] == ["s390x"]
    assert deferred == []


def test_non_regression_entries_never_become_findings():
    facts = _facts(
        {"trigger": "a/1", "arch": "amd64", "result": "ALWAYSFAIL"},
        {"trigger": "b/1", "arch": "amd64", "result": "REGRESSION"},
    )
    result, _ = findings.autopkgtest_findings(facts)
    assert [f["source"] for f in result] == ["b"]


def test_entries_are_carried_through_for_the_agent_to_read():
    entry = {"trigger": "cmd2/1", "arch": "amd64", "log": "http://example/log.gz"}
    result, _ = findings.autopkgtest_findings(_facts(entry))
    assert result[0]["entries"] == [entry]


def test_missing_trigger_does_not_crash():
    result, _ = findings.autopkgtest_findings(_facts({"arch": "amd64"}))
    assert result[0]["source"] == "unknown"


# --------------------------------------------------------------------------
# merging findings that share a failure line
# --------------------------------------------------------------------------


def _reg(trigger, arch="s390x", fingerprint=None):
    entry = {"trigger": trigger, "arch": arch, "latest_result": "fail"}
    if fingerprint is not None:
        entry["failure-fingerprint"] = fingerprint
    return entry


def test_shared_failure_line_merges_different_trigger_sources():
    """The gprbuild shape: three consumers, one TASKING_ERROR, one finding."""
    tasking = "a1b2c3d4e5f6"
    facts = _facts(
        _reg("ada-bar-codes/005-3build2", fingerprint=[tasking, "111111111111"]),
        _reg("gprconfig-kb/25.0.0-2", fingerprint=[tasking, "222222222222"]),
        _reg("libtemplates-parser/25.0.0-2build3", fingerprint=[tasking]),
    )
    result, _ = findings.autopkgtest_findings(facts)
    assert len(result) == 1
    f = result[0]
    assert f["shared-failure"] is True
    assert f["sources"] == ["ada-bar-codes", "gprconfig-kb", "libtemplates-parser"]
    assert len(f["entries"]) == 3


def test_merge_is_transitive():
    facts = _facts(
        _reg("a/1", fingerprint=["aaaaaaaaaaaa"]),
        _reg("b/1", fingerprint=["aaaaaaaaaaaa", "bbbbbbbbbbbb"]),
        _reg("c/1", fingerprint=["bbbbbbbbbbbb"]),
    )
    result, _ = findings.autopkgtest_findings(facts)
    assert [f["sources"] for f in result] == [["a", "b", "c"]]


def test_distinct_failures_stay_separate():
    facts = _facts(
        _reg("a/1", fingerprint=["aaaaaaaaaaaa"]),
        _reg("b/1", fingerprint=["bbbbbbbbbbbb"]),
    )
    result, _ = findings.autopkgtest_findings(facts)
    assert [f["source"] for f in result] == ["a", "b"]
    assert not any(f.get("shared-failure") for f in result)


def test_missing_fingerprints_never_merge():
    """No evidence of a shared cause is not a shared cause."""
    facts = _facts(_reg("a/1"), _reg("b/1"), _reg("c/1", fingerprint=[]))
    result, _ = findings.autopkgtest_findings(facts)
    assert [f["source"] for f in result] == ["a", "b", "c"]


def test_merged_finding_unions_arches():
    facts = _facts(
        _reg("a/1", arch="s390x", fingerprint=["aaaaaaaaaaaa"]),
        _reg("b/1", arch="armhf", fingerprint=["aaaaaaaaaaaa"]),
    )
    result, _ = findings.autopkgtest_findings(facts)
    assert result[0]["arches"] == ["armhf", "s390x"]
