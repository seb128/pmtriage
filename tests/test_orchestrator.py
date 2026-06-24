"""Tests for orchestrator token-accounting logic."""

from __future__ import annotations

import json
import subprocess
import sys
import os



sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from pmtriage_lib import orchestrator


def _make_step_finish(inp, out, reasoning=0, cache_read=0, cache_write=0, cost=0.0):
    return json.dumps(
        {
            "type": "step_finish",
            "part": {
                "type": "step-finish",
                "tokens": {
                    "input": inp,
                    "output": out,
                    "reasoning": reasoning,
                    "total": inp + out + reasoning,
                    "cache": {"read": cache_read, "write": cache_write},
                },
                "cost": cost,
            },
        }
    )


def _run_with_events(monkeypatch, events, returncode=0):
    """Stub Popen so run_orchestrator processes the given event lines (opencode backend)."""
    monkeypatch.delenv("PMTRIAGE_ORCHESTRATOR", raising=False)
    lines = [e + "\n" for e in events]

    _lines = lines
    _rc = returncode

    class FakePopen:
        stdout = iter(_lines)

        def wait(self):
            self.returncode = _rc

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: FakePopen())
    import io
    buf = io.StringIO()
    from pmtriage_lib.status import Status
    st = Status(enabled=True, stream=buf)
    orchestrator.run_orchestrator("testpkg", check=False, status=st)
    return buf.getvalue().splitlines()


def test_single_step_tokens(monkeypatch):
    events = [_make_step_finish(1000, 200, cost=0.01)]
    logged = _run_with_events(monkeypatch, events)
    summary = next(msg for msg in logged if "tokens:" in msg)
    assert "in=1,000" in summary
    assert "out=200" in summary
    assert "generated=1,200" in summary
    assert "cost=$0.0100" in summary


def test_multi_step_accumulates(monkeypatch):
    events = [
        _make_step_finish(500, 100, cost=0.005),
        '{"type": "text", "part": {"text": "hello"}}',  # ignored
        _make_step_finish(300, 50, cost=0.003),
    ]
    logged = _run_with_events(monkeypatch, events)
    summary = next(msg for msg in logged if "tokens:" in msg)
    assert "in=800" in summary
    assert "out=150" in summary
    assert "cost=$0.0080" in summary


def test_reasoning_shown_when_nonzero(monkeypatch):
    events = [_make_step_finish(1000, 200, reasoning=400, cost=0.02)]
    logged = _run_with_events(monkeypatch, events)
    summary = next(msg for msg in logged if "tokens:" in msg)
    assert "reasoning=400" in summary
    assert "generated=1,600" in summary


def test_cache_read_shown_when_nonzero(monkeypatch):
    events = [_make_step_finish(100, 50, cache_read=8000, cost=0.001)]
    logged = _run_with_events(monkeypatch, events)
    summary = next(msg for msg in logged if "tokens:" in msg)
    assert "cache_read=8,000" in summary
    assert "processed=8,150" in summary  # 100+50+8000


def test_bad_json_lines_skipped(monkeypatch):
    events = [
        "not-json\n",
        _make_step_finish(100, 20, cost=0.001),
    ]
    logged = _run_with_events(monkeypatch, events)
    summary = next(msg for msg in logged if "tokens:" in msg)
    assert "in=100" in summary


def test_agy_backend_drains_stdout_and_logs_finish(monkeypatch):
    monkeypatch.setenv("PMTRIAGE_ORCHESTRATOR", "agy")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: _make_agy_popen(0))
    import io
    from pmtriage_lib.status import Status
    buf = io.StringIO()
    st = Status(enabled=True, stream=buf)
    orchestrator.run_orchestrator("testpkg", check=False, status=st)
    logged = buf.getvalue()
    assert "agy finished" in logged


def _make_agy_popen(returncode):
    class FakeAgyPopen:
        stdout = iter(["some output\n", "more output\n"])
        def wait(self):
            self.returncode = returncode
    return FakeAgyPopen()


def test_agy_backend_uses_print_flag(monkeypatch):
    monkeypatch.setenv("PMTRIAGE_ORCHESTRATOR", "agy")
    captured_cmd = []
    def fake_popen(cmd, **kw):
        captured_cmd.extend(cmd)
        return _make_agy_popen(0)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    orchestrator.run_orchestrator("testpkg", check=False)
    assert captured_cmd[0] == "agy"
    assert "--print" in captured_cmd
    assert "--dangerously-skip-permissions" in captured_cmd


def test_unknown_backend_raises(monkeypatch):
    monkeypatch.setenv("PMTRIAGE_ORCHESTRATOR", "badtool")
    import pytest
    with pytest.raises(orchestrator.OrchestratorError, match="unknown PMTRIAGE_ORCHESTRATOR"):
        orchestrator.run_orchestrator("testpkg")
