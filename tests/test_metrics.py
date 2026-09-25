"""Tests for the metrics run history."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from pmtriage_lib import metrics  # noqa: E402

# --- location ---


def test_metrics_dir_honours_override(monkeypatch):
    monkeypatch.setenv("PMTRIAGE_METRICS_DIR", "/tmp/somewhere")
    assert metrics.metrics_dir() == "/tmp/somewhere"


def test_metrics_dir_defaults_under_xdg_cache(monkeypatch):
    monkeypatch.delenv("PMTRIAGE_METRICS_DIR", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", "/tmp/cache")
    assert metrics.metrics_dir() == "/tmp/cache/pmtriage/metrics"


def test_metrics_dir_falls_back_to_home(monkeypatch):
    monkeypatch.delenv("PMTRIAGE_METRICS_DIR", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    assert metrics.metrics_dir().endswith(os.path.join(".cache", "pmtriage", "metrics"))


# --- append / read ---


def test_append_creates_directories(tmp_path):
    path = str(tmp_path / "deep" / "nested" / "runs.jsonl")
    assert metrics.append(path, {"a": 1}) is True
    assert os.path.exists(path)


def test_append_is_one_line_per_record(tmp_path):
    path = str(tmp_path / "runs.jsonl")
    metrics.append(path, {"a": 1})
    metrics.append(path, {"a": 2})
    assert len(open(path).read().strip().splitlines()) == 2
    assert [r["a"] for r in metrics.read(path)] == [1, 2]


def test_append_never_raises_on_bad_path(tmp_path):
    """A metrics failure must not cost the verdict that produced it."""
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    warnings = []
    ok = metrics.append(str(blocker / "runs.jsonl"), {"a": 1}, warn=warnings.append)
    assert ok is False
    assert warnings


def test_append_never_raises_on_unserialisable(tmp_path):
    path = str(tmp_path / "runs.jsonl")
    assert metrics.append(path, {"bad": object()}) is True  # default=str handles it


def test_read_missing_file_is_empty(tmp_path):
    assert metrics.read(str(tmp_path / "nope.jsonl")) == []


def test_read_skips_corrupt_lines(tmp_path):
    """A truncated final line costs that record, not the whole history."""
    path = tmp_path / "runs.jsonl"
    path.write_text('{"a": 1}\n{"a": 2\n{"a": 3}\n')
    assert [r["a"] for r in metrics.read(str(path))] == [1, 3]


def test_read_skips_non_object_lines(tmp_path):
    path = tmp_path / "runs.jsonl"
    path.write_text('{"a": 1}\n["not an object"]\n')
    assert len(metrics.read(str(path))) == 1


# --- run records ---


def test_record_run_counts_agent_and_deterministic_tasks(tmp_path):
    rec = metrics.record_run(
        package="foo",
        reasons=["autopkgtest"],
        tasks=[
            {"skill": "a", "resolved-without-agent": True, "op": "nothing-to-do"},
            {"skill": "b", "op": "file-bug"},
            {"skill": "c", "op": "skip"},
        ],
        directory=str(tmp_path),
    )
    assert rec["counts"] == {"tasks": 3, "agent-calls": 2, "deterministic": 1}


def test_record_run_is_written_to_runs_file(tmp_path):
    metrics.record_run(package="foo", directory=str(tmp_path))
    written = metrics.read(metrics.runs_path(str(tmp_path)))
    assert written[0]["package"] == "foo"
    assert written[0]["schema"] == metrics.SCHEMA


def test_record_run_sorts_reasons_for_stable_grouping(tmp_path):
    rec = metrics.record_run(
        package="foo", reasons=["depends", "autopkgtest"], directory=str(tmp_path)
    )
    assert rec["reasons"] == ["autopkgtest", "depends"]


def test_gate_decisions_are_separate_records(tmp_path):
    """The gate runs in a later `pmtriage execute`, and may never run at all."""
    metrics.record_run(package="foo", directory=str(tmp_path))
    metrics.record_gate(
        package="foo",
        decisions=[{"op": "file-bug", "decision": "approved"}],
        directory=str(tmp_path),
    )
    records = metrics.read(metrics.runs_path(str(tmp_path)))
    assert len(records) == 2
    assert records[1]["kind"] == "gate"


def _all_keys(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield key
            yield from _all_keys(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from _all_keys(item)


def test_records_carry_no_untrusted_text(tmp_path):
    """Only counts, enums and identifiers -- never log or bug prose.

    Checked on keys rather than on the serialised blob: `reasons` is a list of
    blocker enums and legitimately contains the substring "reason".
    """
    rec = metrics.record_run(
        package="foo",
        tasks=[{"skill": "investigate-ftbfs", "op": "file-bug", "parse": "ok"}],
        directory=str(tmp_path),
    )
    prose = {"body", "title", "reason", "note", "failure_excerpt", "instruction", "summary"}
    assert prose.isdisjoint(set(_all_keys(rec)))


# --- population ---


def _src(*reasons):
    return {"reason": list(reasons)}


def test_population_counts_reasons_and_multi_reason():
    stats = metrics.population_stats(
        [_src("autopkgtest"), _src("autopkgtest", "depends"), _src("depends")],
        routed={"autopkgtest", "depends"},
    )
    assert stats["sources-in-proposed"] == 3
    assert stats["reasons"] == {"autopkgtest": 2, "depends": 2}
    assert stats["multi-reason"] == 1


def test_population_reasons_are_ordered_by_frequency():
    stats = metrics.population_stats(
        [_src("a"), _src("b"), _src("b"), _src("c"), _src("c"), _src("c")],
        routed=set(),
    )
    assert list(stats["reasons"]) == ["c", "b", "a"]


def test_population_reports_unrouted_reasons():
    stats = metrics.population_stats(
        [_src("autopkgtest"), _src("no-binaries", "depends")],
        routed={"autopkgtest", "depends"},
    )
    assert stats["unrouted-reasons"] == ["no-binaries"]


def test_unroutable_excludes_sources_routed_by_another_reason():
    """no-binaries is unrouted, but a source carrying it also carries depends.

    Those still get a partial verdict, so counting them as unroutable would
    overstate the gap.
    """
    stats = metrics.population_stats(
        [_src("no-binaries", "depends"), _src("no-binaries")],
        routed={"depends"},
    )
    assert stats["unroutable"] == 1


def test_population_handles_sources_with_no_reasons():
    stats = metrics.population_stats([{}, _src("depends")], routed={"depends"})
    assert stats["sources-in-proposed"] == 2
    assert stats["unroutable"] == 0


def test_record_population_goes_to_its_own_file(tmp_path):
    metrics.record_population(stats={"sources-in-proposed": 5}, directory=str(tmp_path))
    assert metrics.read(metrics.population_path(str(tmp_path)))[0]["sources-in-proposed"] == 5
    assert metrics.read(metrics.runs_path(str(tmp_path))) == []


def test_population_age_none_when_empty(tmp_path):
    assert metrics.latest_population_age_hours(str(tmp_path)) is None


def test_population_age_is_recent_after_recording(tmp_path):
    metrics.record_population(stats={"sources-in-proposed": 1}, directory=str(tmp_path))
    age = metrics.latest_population_age_hours(str(tmp_path))
    assert age is not None and age < 0.1
