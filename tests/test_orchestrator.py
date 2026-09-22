"""Tests for the Python dispatcher and the agent invocation seam.

The previous version of this file tested the ``opencode --format json`` token
accounting and the ``agy`` backend, neither of which still exists: Phase 11
replaced the single-prompt orchestrator with a per-skill dispatcher, and the
``agy`` backend has since been dropped in favour of opencode alone.

``build_dispatcher_tasks`` is the routing logic, so its current behaviour is
pinned here -- including the per-regression fan-out, which is a known cost
problem rather than intended design (see the note on that test).
"""

from __future__ import annotations

import os
import sys

import pytest
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from pmtriage_lib import config, orchestrator  # noqa: E402

# --------------------------------------------------------------------------
# build_cmd
# --------------------------------------------------------------------------


def test_build_cmd_uses_opencode_run():
    cmd = orchestrator.build_cmd("do the thing")
    assert cmd[0] == "opencode"
    assert cmd[1] == "run"
    assert cmd[-1] == "do the thing"


def test_build_cmd_auto_approves_permissions():
    """Runs are non-interactive: nobody is there to answer a prompt."""
    assert "--auto" in orchestrator.build_cmd("x")


def test_build_cmd_omits_model_when_unset():
    assert "--model" not in orchestrator.build_cmd("x", "")


def test_build_cmd_passes_model_when_set():
    cmd = orchestrator.build_cmd("x", "github-copilot/claude-sonnet-4.5")
    assert "--model" in cmd
    assert cmd[cmd.index("--model") + 1] == "github-copilot/claude-sonnet-4.5"


# --------------------------------------------------------------------------
# _extract_yaml
# --------------------------------------------------------------------------


def test_extract_yaml_from_fenced_block():
    text = "Reasoning here.\n\n```yaml\nop: skip\nreason: covered\n```\n"
    action, report = orchestrator._extract_yaml(text)
    assert action == {"op": "skip", "reason": "covered"}
    assert "Reasoning here." in report
    assert "op: skip" not in report  # the block is stripped from the report


def test_extract_yaml_from_unlabelled_fence():
    action, _ = orchestrator._extract_yaml("text\n```\nop: nothing-to-do\n```\n")
    assert action["op"] == "nothing-to-do"


def test_extract_yaml_falls_back_to_whole_text():
    action, _ = orchestrator._extract_yaml("op: skip\nreason: r\n")
    assert action["op"] == "skip"


def test_extract_yaml_returns_unknown_on_prose():
    """Known weak point: a prose-only answer is recorded as a real action.

    It fails open into action.yaml rather than signalling failure, which is
    why a chunk of the existing corpus carries ``op: unknown``.
    """
    action, report = orchestrator._extract_yaml("I could not determine anything.")
    assert action["op"] == "unknown"
    assert "malformed YAML" in action["reason"]
    assert report == "I could not determine anything."


def test_extract_yaml_returns_unknown_on_broken_yaml():
    action, _ = orchestrator._extract_yaml("```yaml\nop: [unclosed\n```")
    assert action["op"] == "unknown"


# --------------------------------------------------------------------------
# build_dispatcher_tasks
# --------------------------------------------------------------------------


def _skills(facts, builds=None):
    return [t["skill"] for t in orchestrator.build_dispatcher_tasks("p", facts, builds)]


def test_no_reasons_yields_no_tasks():
    assert orchestrator.build_dispatcher_tasks("p", {}, None) == []


def test_linked_bugs_routes_to_bug_already_linked():
    assert _skills({"linked-bugs": ["2138215"]}) == ["investigate-bug-already-linked"]


def test_autopkgtest_fans_out_one_task_per_regression():
    """Pins the current fan-out: one agent call per regression entry.

    This is the behaviour that makes a package like cracklib2 (56 regressions)
    cost 57 agent invocations for what is really one story.  Clustering them
    is planned; this test documents what it is changing from.
    """
    facts = {
        "reasons": ["autopkgtest"],
        "autopkgtest": {
            "regressions": [
                {"trigger": "curl/8.18.0-1ubuntu2"},
                {"trigger": "wget/1.25.0-2"},
            ]
        },
    }
    tasks = orchestrator.build_dispatcher_tasks("p", facts, None)
    assert [t["skill"] for t in tasks] == ["investigate-autopkgtest"] * 2
    assert "curl/8.18.0-1ubuntu2" in tasks[0]["instruction"]
    assert "wget/1.25.0-2" in tasks[1]["instruction"]


def test_component_mismatch_routes_to_mir():
    facts = {"component-mismatches": [{"dep": "libfoo"}]}
    tasks = orchestrator.build_dispatcher_tasks("p", facts, None)
    assert tasks[0]["skill"] == "report-mir"
    assert "libfoo" in tasks[0]["instruction"]


def test_unsatisfiable_binaries_route_to_their_skill():
    facts = {"unsatisfiable-binaries": ["libheif1"]}
    assert _skills(facts) == ["investigate-unsatisfiable-dep"]


@pytest.mark.parametrize(
    "sub_verdict,expected",
    [
        ("nbs", "investigate-nbs"),
        ("arch-restriction-nbs", "investigate-arch-restriction-nbs"),
        ("ftbfs", "investigate-ftbfs"),
        (None, "investigate-ftbfs"),
    ],
)
def test_missingbuild_routes_on_sub_verdict(sub_verdict, expected):
    facts = {"reasons": ["missingbuild"]}
    builds = {"classification": {"sub-verdict": sub_verdict}}
    assert _skills(facts, builds) == [expected]


def test_missingbuild_without_builds_yaml_defaults_to_ftbfs():
    assert _skills({"reasons": ["missingbuild"]}, None) == ["investigate-ftbfs"]


def test_depends_alone_routes_to_dependencies_only():
    assert _skills({"reasons": ["depends"]}) == ["investigate-dependencies-only"]


def test_depends_suppressed_when_a_specific_dep_case_matched():
    """component-mismatches/unsatisfiable already explain the ``depends``."""
    facts = {"reasons": ["depends"], "component-mismatches": [{"dep": "libfoo"}]}
    assert "investigate-dependencies-only" not in _skills(facts)


def test_multi_reason_package_dispatches_every_blocker():
    """autopkgtest + missingbuild is the most common shape in the corpus."""
    facts = {
        "reasons": ["autopkgtest", "missingbuild"],
        "autopkgtest": {"regressions": [{"trigger": "t/1"}]},
    }
    builds = {"classification": {"sub-verdict": "ftbfs"}}
    assert _skills(facts, builds) == ["investigate-autopkgtest", "investigate-ftbfs"]


# --------------------------------------------------------------------------
# run_orchestrator
# --------------------------------------------------------------------------


@pytest.fixture
def pkg_paths(tmp_path, monkeypatch):
    """Point the per-package report paths at a temporary directory."""
    pkg_dir = tmp_path / "reports" / "widget"
    pkg_dir.mkdir(parents=True)
    monkeypatch.setattr(config, "PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(config, "facts_path", lambda p, *a, **k: str(pkg_dir / "facts.yaml"))
    monkeypatch.setattr(config, "action_path", lambda p, *a, **k: str(pkg_dir / "action.yaml"))
    monkeypatch.setattr(config, "report_path", lambda p, *a, **k: str(pkg_dir / "report.md"))
    return pkg_dir


def _fake_run(stdout, returncode=0, captured=None):
    class Proc:
        pass

    def run(cmd, **kwargs):
        if captured is not None:
            captured.append(cmd)
        proc = Proc()
        proc.stdout = stdout
        proc.stderr = ""
        proc.returncode = returncode
        return proc

    return run


def test_run_orchestrator_writes_empty_actions_when_nothing_to_do(pkg_paths):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"package": "widget"}))
    orchestrator.run_orchestrator("widget")
    written = yaml.safe_load((pkg_paths / "action.yaml").read_text())
    assert written == {"actions": []}


def test_run_orchestrator_aggregates_actions_and_report(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(
        yaml.safe_dump(
            {
                "reasons": ["autopkgtest"],
                "autopkgtest": {"regressions": [{"trigger": "a/1"}, {"trigger": "b/2"}]},
            }
        )
    )
    monkeypatch.setattr(
        orchestrator.subprocess,
        "run",
        _fake_run("Because reasons.\n```yaml\nop: nothing-to-do\nreason: flake\n```"),
    )
    orchestrator.run_orchestrator("widget")

    written = yaml.safe_load((pkg_paths / "action.yaml").read_text())
    assert [a["op"] for a in written["actions"]] == ["nothing-to-do", "nothing-to-do"]

    report = (pkg_paths / "report.md").read_text()
    assert "# Triage Report for widget" in report
    assert "## investigate-autopkgtest" in report
    assert "Because reasons." in report


def test_run_orchestrator_raises_on_agent_failure(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"reasons": ["missingbuild"]}))
    monkeypatch.setattr(orchestrator.subprocess, "run", _fake_run("", returncode=1))
    with pytest.raises(orchestrator.OrchestratorError):
        orchestrator.run_orchestrator("widget")


def test_run_orchestrator_tolerates_failure_when_check_is_false(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"reasons": ["missingbuild"]}))
    monkeypatch.setattr(orchestrator.subprocess, "run", _fake_run("", returncode=1))
    orchestrator.run_orchestrator("widget", check=False)
    written = yaml.safe_load((pkg_paths / "action.yaml").read_text())
    assert written["actions"][0]["op"] == "unknown"


def test_run_orchestrator_reads_builds_yaml_for_routing(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"reasons": ["missingbuild"]}))
    (pkg_paths / "builds.yaml").write_text(
        yaml.safe_dump({"classification": {"sub-verdict": "nbs"}})
    )
    captured: list[list[str]] = []
    monkeypatch.setattr(
        orchestrator.subprocess,
        "run",
        _fake_run("```yaml\nop: nothing-to-do\n```", captured=captured),
    )
    orchestrator.run_orchestrator("widget")
    assert "investigate-nbs" in captured[0][-1]
