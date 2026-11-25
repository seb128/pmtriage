"""Tests for the observation layer: parse classification, output parsing,
summarising and export.

These cover the parts of the metrics work that exist to *measure* known
weaknesses rather than to fix them, so the assertions are mostly about
keeping the categories distinct -- an outage must never be indistinguishable
from a verdict.
"""

import json
import os

from pmtriage_lib import metrics
from pmtriage_lib.orchestrator import classify_parse, parse_agent_output

# --- classify_parse ---------------------------------------------------------


def test_classify_parse_ok():
    assert classify_parse({"op": "file-bug", "target": "ubuntu/+source/x"}) == "ok"


def test_classify_parse_scalar_is_no_yaml():
    """A quoted log line parses as a YAML string, not a verdict."""
    assert classify_parse("2307s # FAIL: gtk+/treeview.test") == "no-yaml"


def test_classify_parse_genuine_unknown_verdict_is_ok():
    """An agent that deliberately answers 'unknown' has parsed fine.

    The extractor no longer fabricates ``op: unknown``, so an ``unknown`` op
    is always the agent's own classification (AGENTS.md "When unsure").
    """
    action = {"op": "unknown", "reason": "does not match any documented case"}
    assert classify_parse(action) == "ok"


def test_classify_parse_backend_error():
    """An opencode outage exits 0 and prints a JSON error payload.

    JSON is a subset of YAML, so it parses cleanly and is recorded as if it
    were a verdict.  This is the discrimination the metric exists for.
    """
    action = {"error": {"name": "UnknownError", "data": {}}, "ref": "err_bdac596c"}
    assert classify_parse(action) == "backend-error"


def test_classify_parse_no_op_field():
    assert classify_parse({"target": "ubuntu/+source/x"}) == "no-op-field"


def test_classify_parse_non_mapping():
    assert classify_parse(["not", "a", "mapping"]) == "no-yaml"


# --- parse_agent_output -----------------------------------------------------


def test_parse_agent_output_plain_text_passes_through():
    text = "```yaml\nop: skip\n```"
    out, usage = parse_agent_output(text)
    assert out == text
    assert usage == {}


def test_parse_agent_output_empty():
    assert parse_agent_output("") == ("", {})


def test_parse_agent_output_json_error_payload_stays_text():
    """A backend error payload is valid JSON but not an event stream.

    It must reach the caller as text so classify_parse can recognise it
    rather than being silently swallowed by the NDJSON path.
    """
    payload = json.dumps({"error": {"name": "UnknownError"}, "ref": "err_1"})
    out, usage = parse_agent_output(payload)
    assert out == payload
    assert usage == {}


def test_parse_agent_output_ndjson_sums_tokens_and_text():
    lines = [
        {"type": "text", "part": {"text": "op: "}},
        {"type": "text", "part": {"text": "skip"}},
        {
            "type": "step_finish",
            "part": {
                "tokens": {
                    "input": 10,
                    "output": 5,
                    "reasoning": 2,
                    "cache": {"read": 3, "write": 1},
                },
                "cost": 0.002,
            },
        },
        {
            "type": "step_finish",
            "part": {"tokens": {"input": 1, "output": 1, "cache": {}}, "cost": 0.001},
        },
    ]
    out, usage = parse_agent_output("\n".join(json.dumps(x) for x in lines))
    assert out == "op: skip"
    assert usage["tokens"] == {
        "input": 11,
        "output": 6,
        "reasoning": 2,
        "cache-read": 3,
        "cache-write": 1,
    }
    assert round(usage["cost"], 4) == 0.003


def test_parse_agent_output_ndjson_tolerates_junk_lines():
    """A malformed line must not cost the whole stream."""
    stream = "\n".join(
        [
            json.dumps({"type": "text", "part": {"text": "hello"}}),
            "not json at all",
            json.dumps({"type": "text", "part": {"text": " world"}}),
        ]
    )
    out, _ = parse_agent_output(stream)
    assert out == "hello world"


# --- summarise --------------------------------------------------------------


def _run(**kw):
    record = {
        "schema": 1,
        "ts": "2026-09-25T11:00:00+00:00",
        "package": "pkg",
        "reasons": ["autopkgtest"],
        "counts": {"tasks": 1, "agent-calls": 1, "deterministic": 0},
        "tasks": [
            {
                "skill": "s",
                "op": "nothing-to-do",
                "parse": "ok",
                "resolved-without-agent": False,
                "cost": 0.5,
                "tokens": {"input": 100, "output": 50},
            }
        ],
    }
    record.update(kw)
    return record


def test_summarise_empty():
    out = metrics.summarise([], None)
    assert out["runs"] == 0
    assert out["deterministic-share"] is None
    assert out["coverage"] is None


def test_summarise_counts_runs_and_packages():
    out = metrics.summarise([_run(package="a"), _run(package="b"), _run(package="a")], None)
    assert out["runs"] == 3
    assert out["packages"] == 2


def test_summarise_excludes_gate_records_from_run_counts():
    """Gate records share the file but are not triage runs.

    Counting them would inflate the run total and skew every per-run average.
    """
    gate = {
        "kind": "gate",
        "package": "a",
        "decisions": [{"op": "file-bug", "decision": "approved"}],
    }
    out = metrics.summarise([_run(), gate], None)
    assert out["runs"] == 1
    assert out["gate-decisions"] == {"approved": 1}


def test_summarise_deterministic_share():
    det = _run(tasks=[{"op": "skip", "resolved-without-agent": True}])
    out = metrics.summarise([_run(), det], None)
    assert out["deterministic-share"] == 0.5
    assert out["agent-calls"] == 1


def test_summarise_tokens_and_cost_only_from_agent_tasks():
    det = _run(tasks=[{"op": "skip", "resolved-without-agent": True, "cost": 99.0}])
    out = metrics.summarise([_run(), det], None)
    assert out["cost"] == 0.5
    assert out["tokens"] == 150


def test_summarise_parse_histogram():
    bad = _run(
        tasks=[{"op": "unknown", "parse": "backend-error", "resolved-without-agent": False}]
    )
    out = metrics.summarise([_run(), bad], None)
    assert out["parse"] == {"ok": 1, "backend-error": 1}


def test_summarise_coverage_against_population():
    population = {"sources-in-proposed": 1000}
    out = metrics.summarise([_run(package="a"), _run(package="b")], population)
    assert out["coverage"] == 0.002
    assert out["in-proposed"] == 1000


def test_summarise_groups_by_reason():
    out = metrics.summarise([_run(reasons=["autopkgtest", "depends"]), _run()], None)
    assert out["by-reason"]["autopkgtest"]["runs"] == 2
    assert out["by-reason"]["depends"]["runs"] == 1


# --- export -----------------------------------------------------------------


def test_export_copies_records(tmp_path):
    src = tmp_path / "cache"
    metrics.record_run(package="a", reasons=["depends"], directory=str(src))
    dest = tmp_path / "out"
    written = metrics.export(str(dest), directory=str(src))
    assert written
    assert len(metrics.read(os.path.join(str(dest), metrics.RUNS_FILENAME))) == 1


def test_export_is_idempotent(tmp_path):
    """Exporting twice must not duplicate history.

    Successive exports from different VMs should accumulate into one trail,
    which only works if re-exporting the same records is a no-op.
    """
    src = tmp_path / "cache"
    metrics.record_run(package="a", reasons=["depends"], directory=str(src))
    dest = str(tmp_path / "out")
    metrics.export(dest, directory=str(src))
    metrics.export(dest, directory=str(src))
    assert len(metrics.read(os.path.join(dest, metrics.RUNS_FILENAME))) == 1


def test_export_accumulates_new_records(tmp_path):
    src = tmp_path / "cache"
    dest = str(tmp_path / "out")
    metrics.record_run(package="a", reasons=["depends"], directory=str(src))
    metrics.export(dest, directory=str(src))
    metrics.record_run(package="b", reasons=["autopkgtest"], directory=str(src))
    metrics.export(dest, directory=str(src))
    records = metrics.read(os.path.join(dest, metrics.RUNS_FILENAME))
    assert {r["package"] for r in records} == {"a", "b"}


def test_export_with_nothing_recorded(tmp_path):
    assert metrics.export(str(tmp_path / "out"), directory=str(tmp_path / "empty")) == []


def test_summarise_counts_agent_calls_by_model():
    """Legacy records carry model "" -- they must read as unrecorded, not vanish."""
    runs = [
        _run(
            tasks=[
                {
                    "op": "skip",
                    "parse": "ok",
                    "resolved-without-agent": False,
                    "model": "github-copilot/claude-sonnet-5",
                }
            ]
        ),
        _run(tasks=[{"op": "skip", "parse": "ok", "resolved-without-agent": False, "model": ""}]),
        _run(tasks=[{"op": "skip", "resolved-without-agent": True}]),
    ]
    s = metrics.summarise(runs, None)
    assert s["models"] == {"github-copilot/claude-sonnet-5": 1, "unrecorded": 1}
