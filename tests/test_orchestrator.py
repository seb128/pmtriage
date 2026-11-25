"""Tests for the Python dispatcher and the agent invocation seam.

The previous version of this file tested the ``opencode --format json`` token
accounting and the ``agy`` backend, neither of which still exists: Phase 11
replaced the single-prompt orchestrator with a per-skill dispatcher, and the
``agy`` backend has since been dropped in favour of opencode alone.

``build_dispatcher_tasks`` is the routing logic, so its current behaviour is
pinned here -- including the grouping of autopkgtest regressions into one
finding per trigger source, and the deterministic verdict for the case where
every regression has already been superseded.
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
# extract_action -- fail-closed verdict extraction
# --------------------------------------------------------------------------


def test_extract_action_from_fenced_block():
    text = "Reasoning here.\n\n```yaml\nop: skip\nreason: covered\n```\n"
    action, report, parse, source = orchestrator.extract_action(text)
    assert action == {"op": "skip", "reason": "covered"}
    assert (parse, source) == ("ok", "yaml-block")
    assert "Reasoning here." in report
    assert "op: skip" not in report  # the block is stripped from the report


def test_extract_action_from_unlabelled_fence():
    action, _, parse, source = orchestrator.extract_action("text\n```\nop: nothing-to-do\n```\n")
    assert action["op"] == "nothing-to-do"
    assert (parse, source) == ("ok", "bare-block")


def test_extract_action_falls_back_to_whole_text():
    action, _, parse, source = orchestrator.extract_action("op: skip\nreason: r\n")
    assert action["op"] == "skip"
    assert source == "whole-text"


def test_extract_action_skips_quoted_log_before_verdict():
    """Regression: adwaita-icon-theme 51.0-1, second run (2026-09-23).

    The agent quoted the failing log line in a bare fence, then gave a valid
    verdict in a ```yaml block.  The old regex took the *first* fence, parsed
    the log line as a string, and recorded a fabricated ``op: unknown``.
    """
    text = (
        "### Step 2: Log analysis\n"
        "```\n2307s # FAIL: gtk+/treeview.test (Child process killed by signal 6)\n```\n"
        "Chronic s390x flake.\n\n"
        "```yaml\nop: nothing-to-do\nreason: >\n  pre-existing flake\n"
        'notes:\n  - "consider a gtk+3.0 bug"\n```\n'
    )
    action, report, parse, source = orchestrator.extract_action(text)
    assert action["op"] == "nothing-to-do"
    assert action["notes"] == ["consider a gtk+3.0 bug"]
    assert (parse, source) == ("ok", "yaml-block")
    assert "treeview.test" in report  # the quoted evidence stays in the report


def test_extract_action_prefers_last_yaml_block():
    """An example block quoted early must not beat the final verdict."""
    text = (
        "The skill template looks like:\n```yaml\nop: file-bug\ntarget: x\n```\n"
        "But here it does not apply.\n```yaml\nop: nothing-to-do\n```\n"
    )
    action, report, _, _ = orchestrator.extract_action(text)
    assert action["op"] == "nothing-to-do"
    assert "op: file-bug" in report


def test_extract_action_tagged_beats_later_bare_block():
    text = "```yaml\nop: skip\n```\nthen a log:\n```\nop: file-bug\n```\n"
    action, _, _, source = orchestrator.extract_action(text)
    assert action["op"] == "skip"
    assert source == "yaml-block"


def test_extract_action_prose_is_not_a_verdict():
    action, report, parse, source = orchestrator.extract_action("I could not determine anything.")
    assert action is None
    assert (parse, source) == ("no-yaml", "none")
    assert report == "I could not determine anything."


def test_extract_action_broken_yaml_is_not_a_verdict():
    action, _, parse, _ = orchestrator.extract_action("```yaml\nop: [unclosed\n```")
    assert action is None
    assert parse == "no-yaml"


def test_extract_action_mapping_without_op():
    action, _, parse, _ = orchestrator.extract_action("```yaml\nreason: forgot op\n```")
    assert action is None
    assert parse == "no-op-field"


def test_extract_action_backend_error_payload():
    """opencode exits 0 on backend failure and prints a JSON error object."""
    payload = '{"error": {"name": "UnknownError", "data": {}}, "ref": "err_bdac596c"}'
    action, _, parse, _ = orchestrator.extract_action(payload)
    assert action is None
    assert parse == "backend-error"


def test_extract_action_empty_reply():
    action, _, parse, _ = orchestrator.extract_action("")
    assert action is None
    assert parse == "no-yaml"


def test_invalid_action_is_not_executable():
    from pmtriage_lib import actions

    placeholder = orchestrator.invalid_action("no-yaml")
    assert placeholder["op"] == actions.INVALID_OP
    with pytest.raises(actions.ActionError):
        actions.validate_action(placeholder)
    with pytest.raises(actions.ActionError):
        actions.execute_action(placeholder)


# --------------------------------------------------------------------------
# build_dispatcher_tasks
# --------------------------------------------------------------------------


def _skills(facts, builds=None):
    return [t["skill"] for t in orchestrator.build_dispatcher_tasks("p", facts, builds)]


def test_no_reasons_yields_no_tasks():
    assert orchestrator.build_dispatcher_tasks("p", {}, None) == []


def test_linked_bugs_routes_to_bug_already_linked():
    assert _skills({"linked-bugs": ["2138215"]}) == ["investigate-bug-already-linked"]


def test_autopkgtest_groups_regressions_by_trigger_source():
    """One agent call per trigger source, not per (trigger, arch) entry.

    ``rich`` is the canonical case: 7 regression entries that are really 2
    stories, because ``cmd2`` fails on 6 architectures with one root cause.
    The architectures are payload of the finding, not part of its identity.
    """
    facts = {
        "reasons": ["autopkgtest"],
        "autopkgtest": {
            "regressions": [
                {"trigger": "cmd2/2.7.0-1", "arch": "amd64"},
                {"trigger": "cmd2/2.7.0-1", "arch": "arm64"},
                {"trigger": "cmd2/2.7.0-1", "arch": "s390x"},
                {"trigger": "python-meshio/5.3.5-3", "arch": "amd64"},
            ]
        },
    }
    tasks = orchestrator.build_dispatcher_tasks("p", facts, None)
    assert [t["skill"] for t in tasks] == ["investigate-autopkgtest"] * 2
    assert "cmd2" in tasks[0]["instruction"]
    assert "amd64, arm64, s390x" in tasks[0]["instruction"]
    assert "python-meshio" in tasks[1]["instruction"]


def test_autopkgtest_ignores_entries_that_are_not_regressions():
    """ALWAYSFAIL/RUNNING entries are pre-existing or unfinished, never blockers.

    ``facts.py`` filters these out when writing, but reports generated before
    that filter existed still carry them and must not reach the agent.
    """
    facts = {
        "reasons": ["autopkgtest"],
        "autopkgtest": {
            "regressions": [
                {"trigger": "a/1", "arch": "amd64", "result": "ALWAYSFAIL"},
                {"trigger": "b/2", "arch": "amd64", "result": "RUNNING"},
                {"trigger": "c/3", "arch": "amd64", "result": "REGRESSION"},
            ]
        },
    }
    tasks = orchestrator.build_dispatcher_tasks("p", facts, None)
    assert len(tasks) == 1
    assert "'c'" in tasks[0]["instruction"]


def test_autopkgtest_all_superseded_yields_a_deterministic_verdict():
    """cracklib2's shape: every regression already answered by a later run.

    The verdict is "nothing to do", and it is reachable from the history
    pages alone -- so it must not cost an agent call, and must not silently
    degrade into "no recognizable issues".
    """
    facts = {
        "reasons": ["autopkgtest"],
        "autopkgtest": {
            "regressions": [
                {"trigger": "a/1", "arch": "amd64", "latest_result": "pass"},
                {"trigger": "b/2", "arch": "arm64", "latest_result": "running"},
            ]
        },
    }
    tasks = orchestrator.build_dispatcher_tasks("p", facts, None)
    assert len(tasks) == 1
    assert tasks[0]["action"]["op"] == "nothing-to-do"
    assert "instruction" not in tasks[0]
    assert "still in progress" in tasks[0]["summary"]


def test_autopkgtest_with_no_genuine_regression_yields_a_deterministic_verdict():
    """The excuse blames autopkgtest but every entry is ALWAYSFAIL/RUNNING.

    Without an explicit verdict this package would produce no tasks at all and
    be reported as "no recognizable issues found", which is not the same thing
    as "nothing is blocking".
    """
    facts = {
        "reasons": ["autopkgtest"],
        "autopkgtest": {
            "counts": {"ALWAYSFAIL": 4, "RUNNING": 52},
            "regressions": [
                {"trigger": "a/1", "arch": "amd64", "result": "RUNNING"},
                {"trigger": "b/2", "arch": "arm64", "result": "ALWAYSFAIL"},
            ],
        },
    }
    tasks = orchestrator.build_dispatcher_tasks("p", facts, None)
    assert len(tasks) == 1
    assert tasks[0]["action"]["op"] == "nothing-to-do"
    assert "ALWAYSFAIL=4" in tasks[0]["summary"]


def test_autopkgtest_unknown_latest_result_is_still_investigated():
    """Absence of evidence is not evidence of a pass.

    83% of the corpus has no ``latest_result`` because the history fetch did
    not reach it. Treating that as "resolved" would silently drop real
    regressions.
    """
    facts = {
        "reasons": ["autopkgtest"],
        "autopkgtest": {
            "regressions": [
                {"trigger": "a/1", "arch": "amd64", "latest_result": "unknown"},
                {"trigger": "b/2", "arch": "amd64"},
            ]
        },
    }
    assert len(orchestrator.build_dispatcher_tasks("p", facts, None)) == 2


def test_autopkgtest_partially_superseded_source_is_still_investigated():
    """One arch passing later does not clear a source that still fails elsewhere."""
    facts = {
        "reasons": ["autopkgtest"],
        "autopkgtest": {
            "regressions": [
                {"trigger": "cmd2/2.7.0-1", "arch": "amd64", "latest_result": "pass"},
                {"trigger": "cmd2/2.7.0-1", "arch": "s390x", "latest_result": "fail"},
            ]
        },
    }
    tasks = orchestrator.build_dispatcher_tasks("p", facts, None)
    assert len(tasks) == 1
    assert "instruction" in tasks[0]
    assert "s390x" in tasks[0]["instruction"]
    assert "amd64" not in tasks[0]["instruction"]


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
    assert written["actions"] == []
    assert written["summary"]["op"] == "nothing-to-do"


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
        orchestrator,
        "_run_agent",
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
    monkeypatch.setattr(orchestrator, "_run_agent", _fake_run("", returncode=1))
    with pytest.raises(orchestrator.OrchestratorError):
        orchestrator.run_orchestrator("widget")


def test_run_orchestrator_tolerates_failure_when_check_is_false(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"reasons": ["missingbuild"]}))
    monkeypatch.setattr(orchestrator, "_run_agent", _fake_run("", returncode=1))
    orchestrator.run_orchestrator("widget", check=False)
    written = yaml.safe_load((pkg_paths / "action.yaml").read_text())
    assert written["actions"][0]["op"] == "agent-output-invalid"
    assert written["actions"][0]["parse"] == "no-yaml"


def test_run_orchestrator_records_parse_and_source(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"reasons": ["missingbuild"]}))
    monkeypatch.setattr(
        orchestrator,
        "_run_agent",
        _fake_run("```\nlog line\n```\n```yaml\nop: nothing-to-do\n```"),
    )
    records = orchestrator.run_orchestrator("widget")
    assert records[0]["parse"] == "ok"
    assert records[0]["verdict-source"] == "yaml-block"
    written = yaml.safe_load((pkg_paths / "action.yaml").read_text())
    assert written["actions"][0]["op"] == "nothing-to-do"


def test_run_orchestrator_backend_error_is_not_a_verdict(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"reasons": ["missingbuild"]}))
    monkeypatch.setattr(
        orchestrator, "_run_agent", _fake_run('{"error": {"name": "UnknownError"}}')
    )
    records = orchestrator.run_orchestrator("widget")
    assert records[0]["parse"] == "backend-error"
    written = yaml.safe_load((pkg_paths / "action.yaml").read_text())
    assert written["actions"][0]["op"] == "agent-output-invalid"
    assert "error" not in written["actions"][0]  # the payload is not recorded as fields


def test_run_orchestrator_reads_builds_yaml_for_routing(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"reasons": ["missingbuild"]}))
    (pkg_paths / "builds.yaml").write_text(
        yaml.safe_dump({"classification": {"sub-verdict": "nbs"}})
    )
    captured: list[list[str]] = []
    monkeypatch.setattr(
        orchestrator,
        "_run_agent",
        _fake_run("```yaml\nop: nothing-to-do\n```", captured=captured),
    )
    orchestrator.run_orchestrator("widget")
    assert "investigate-nbs" in captured[0][-1]


# --------------------------------------------------------------------------
# builds.yaml / facts.yaml version agreement
# --------------------------------------------------------------------------


def test_stale_builds_for_another_candidate_is_not_trusted():
    """Observed in the corpus: facts at 51.0-1 beside builds still at 50.0-2.

    ``sub-verdict`` picks the skill, so routing on a mismatched builds.yaml
    would classify the wrong version's build records. Falling through to the
    FTBFS skill is safe because it re-reads the build records itself.
    """
    facts = {"reasons": ["missingbuild"], "candidate-version": "51.0-1"}
    builds = {"candidate-version": "50.0-2", "classification": {"sub-verdict": "nbs"}}
    assert _skills(facts, builds) == ["investigate-ftbfs"]


def test_builds_matching_the_candidate_are_trusted():
    facts = {"reasons": ["missingbuild"], "candidate-version": "51.0-1"}
    builds = {"candidate-version": "51.0-1", "classification": {"sub-verdict": "nbs"}}
    assert _skills(facts, builds) == ["investigate-nbs"]


def test_builds_without_a_version_stamp_are_still_trusted():
    """Older builds.yaml files predate the stamp; do not regress on them."""
    facts = {"reasons": ["missingbuild"], "candidate-version": "51.0-1"}
    builds = {"classification": {"sub-verdict": "nbs"}}
    assert _skills(facts, builds) == ["investigate-nbs"]


# --------------------------------------------------------------------------
# model pinning and provenance
# --------------------------------------------------------------------------


def test_models_are_pinned_by_default():
    assert config.DEFAULT_MODEL
    assert config.DEFAULT_PATCH_MODEL
    # Independent tiers: separately configurable, even when they currently
    # hold the same model (journal #7).


def _one_task_run(pkg_paths, monkeypatch, captured):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"reasons": ["missingbuild"]}))
    monkeypatch.setattr(
        orchestrator,
        "_run_agent",
        _fake_run("```yaml\nop: nothing-to-do\n```", captured=captured),
    )


def test_run_records_configured_model(pkg_paths, monkeypatch):
    captured: list[list[str]] = []
    _one_task_run(pkg_paths, monkeypatch, captured)
    monkeypatch.setattr(config, "MODEL", "github-copilot/some-model")
    records = orchestrator.run_orchestrator("widget")
    assert records[0]["model"] == "github-copilot/some-model"
    assert captured[0][captured[0].index("--model") + 1] == "github-copilot/some-model"


def test_run_with_opted_out_model_records_opencode_default(pkg_paths, monkeypatch):
    """PMTRIAGE_MODEL="" lets opencode choose -- but the record must say so."""
    captured: list[list[str]] = []
    _one_task_run(pkg_paths, monkeypatch, captured)
    monkeypatch.setattr(config, "MODEL", "")
    records = orchestrator.run_orchestrator("widget")
    assert "--model" not in captured[0]
    assert records[0]["model"] == config.OPENCODE_DEFAULT


def test_shared_failure_becomes_one_agent_call():
    facts = {
        "reasons": ["autopkgtest"],
        "autopkgtest": {
            "regressions": [
                {
                    "trigger": t,
                    "arch": "s390x",
                    "latest_result": "fail",
                    "failure-fingerprint": ["a1b2c3d4e5f6"],
                }
                for t in ("ada-bar-codes/1", "gprconfig-kb/1", "libtemplates-parser/1")
            ]
        },
    }
    tasks = orchestrator.build_dispatcher_tasks("gprbuild", facts, None)
    assert len(tasks) == 1
    text = tasks[0]["instruction"]
    for source in ("ada-bar-codes", "gprconfig-kb", "libtemplates-parser"):
        assert source in text
    assert "ONE bug" in text


def test_duplicate_bug_targets_are_flagged_not_merged():
    actions = [
        {"op": "file-bug", "target": "ubuntu/+source/gprbuild", "title": "a"},
        {
            "op": "file-bug",
            "target": "ubuntu/+source/gprbuild",
            "title": "b",
            "notes": ["existing"],
        },
        {"op": "file-bug", "target": "ubuntu/+source/other", "title": "c"},
        {"op": "nothing-to-do"},
    ]
    assert orchestrator.flag_duplicate_bugs(actions) == 2
    assert len(actions) == 4  # nothing merged or dropped
    assert "2 file-bug proposals" in actions[0]["notes"][0]
    assert actions[1]["notes"][0] == "existing"
    assert "notes" not in actions[2]


def test_run_agent_kills_process_group_on_timeout(tmp_path):
    """A child of the agent must not outlive the limit."""
    import time as _t

    marker = tmp_path / "survived"
    script = f"(sleep 3; touch {marker}) & sleep 30"
    started = _t.monotonic()
    with pytest.raises(orchestrator.AgentTimeoutError):
        orchestrator._run_agent(["sh", "-c", script], cwd=str(tmp_path), timeout=1, capture=True)
    assert _t.monotonic() - started < 10
    _t.sleep(3.5)
    assert not marker.exists()


def test_timeout_records_placeholder_and_continues(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(
        yaml.safe_dump(
            {
                "reasons": ["autopkgtest"],
                "autopkgtest": {"regressions": [{"trigger": "a/1"}, {"trigger": "b/2"}]},
            }
        )
    )
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if len(calls) == 1:
            raise orchestrator.AgentTimeoutError("agent call exceeded 1s and was killed")
        return _fake_run("```yaml\nop: nothing-to-do\n```")(cmd, **kwargs)

    monkeypatch.setattr(orchestrator, "_run_agent", run)
    records = orchestrator.run_orchestrator("widget")
    assert [r["parse"] for r in records] == ["timeout", "ok"]
    written = yaml.safe_load((pkg_paths / "action.yaml").read_text())
    assert [a["op"] for a in written["actions"]] == ["agent-output-invalid", "nothing-to-do"]


def test_build_cmd_passes_title():
    cmd = orchestrator.build_cmd("x", "m", "pmtriage p s 123")
    assert cmd[cmd.index("--title") + 1] == "pmtriage p s 123"


def test_run_records_usage_from_session_db(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(yaml.safe_dump({"reasons": ["missingbuild"]}))
    seen = {}

    def fake_usage(title, path=None):
        seen["title"] = title
        return {"tokens": {"output": 7}, "cost": 0.12, "sessions": 2}

    monkeypatch.setattr(orchestrator.usage, "session_usage", fake_usage)
    captured: list[list[str]] = []
    monkeypatch.setattr(
        orchestrator, "_run_agent", _fake_run("```yaml\nop: nothing-to-do\n```", captured=captured)
    )
    records = orchestrator.run_orchestrator("widget")
    assert records[0]["cost"] == 0.12 and records[0]["sessions"] == 2
    assert captured[0][captured[0].index("--title") + 1] == seen["title"]


def test_action_file_carries_package_summary(pkg_paths, monkeypatch):
    (pkg_paths / "facts.yaml").write_text(
        yaml.safe_dump(
            {
                "reasons": ["autopkgtest", "cruft"],
                "linked-bugs": [{"id": "1"}],
                "autopkgtest": {"regressions": [{"trigger": "a/1"}]},
            }
        )
    )
    replies = iter(["```yaml\nop: skip\n```", "```yaml\nop: file-bug\ntarget: t\n```"])
    monkeypatch.setattr(
        orchestrator, "_run_agent", lambda cmd, **k: _fake_run(next(replies))(cmd, **k)
    )
    orchestrator.run_orchestrator("widget")
    written = yaml.safe_load((pkg_paths / "action.yaml").read_text())
    s = written["summary"]
    assert s["op"] == "file-bug"
    assert s["by-reason"] == {"autopkgtest": ["file-bug"], "cruft": []}
    assert s["unaddressed"] == ["cruft"]
    assert [a["op"] for a in written["actions"]] == ["skip", "file-bug"]


def test_debian_removal_is_dispatched_first():
    facts = {"reasons": ["missingbuild"], "debian-status": {"status": "removed-from-debian"}}
    tasks = orchestrator.build_dispatcher_tasks("emoslib", facts, None)
    assert tasks[0]["skill"] == "investigate-debian-removal"
    assert "removed-from-debian" in tasks[0]["instruction"]


def test_package_in_testing_gets_no_removal_task():
    facts = {"reasons": ["missingbuild"], "debian-status": {"status": "in-testing"}}
    skills = [t["skill"] for t in orchestrator.build_dispatcher_tasks("x", facts, None)]
    assert "investigate-debian-removal" not in skills


def test_no_binaries_is_routed_as_a_missing_build():
    """mokomaze: new package, fails to build everywhere; reasons carry no missingbuild."""
    facts = {"reasons": ["autopkgtest", "no-binaries"]}
    builds = {"classification": {"sub-verdict": "ftbfs"}}
    skills = [t["skill"] for t in orchestrator.build_dispatcher_tasks("mokomaze", facts, builds)]
    assert "investigate-ftbfs" in skills
    assert "no-binaries" in orchestrator.ROUTED_REASONS


def test_autopkgtest_waiting_on_build_is_not_dispatched():
    """mokomaze: no binaries anywhere, so there is nothing to test."""
    facts = {"reasons": ["autopkgtest", "no-binaries"], "autopkgtest": {"regressions": []}}
    builds = {"classification": {"sub-verdict": "ftbfs"}}
    skills = [t["skill"] for t in orchestrator.build_dispatcher_tasks("mokomaze", facts, builds)]
    assert skills == ["investigate-ftbfs"]


def test_real_regression_is_still_triaged_beside_a_build_failure():
    facts = {
        "reasons": ["autopkgtest", "missingbuild"],
        "autopkgtest": {
            "regressions": [{"trigger": "a/1", "arch": "amd64", "result": "REGRESSION"}]
        },
    }
    skills = [t["skill"] for t in orchestrator.build_dispatcher_tasks("x", facts, None)]
    assert "investigate-autopkgtest" in skills
