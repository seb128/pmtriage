"""Tests for the pmtriage CLI dispatch and execute replay.

The orchestrator, fetch, and prep are stubbed so no network or Launchpad calls
occur; we assert that subcommands route correctly and that ``execute`` replays a
recorded structured action.
"""

import importlib.util
import os

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_cli():
    """Import the top-level ``pmtriage`` script (no .py extension) as a module."""
    path = os.path.join(ROOT, "pmtriage")
    spec = importlib.util.spec_from_loader(
        "pmtriage_cli",
        importlib.machinery.SourceFileLoader("pmtriage_cli", path),
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def cli():
    return _load_cli()


@pytest.fixture
def stub_prep(cli, monkeypatch):
    calls = []

    def fake_write_facts(package, *, recheck_bugs=False, **kwargs):
        calls.append({"package": package, "recheck_bugs": recheck_bugs})
        return f"/tmp/{package}/facts.yaml"

    monkeypatch.setattr(cli.prep, "write_facts", fake_write_facts)
    monkeypatch.setattr(cli.prep, "facts_up_to_date", lambda *a, **k: False)
    monkeypatch.setattr(cli.prep, "outputs_up_to_date", lambda *a, **k: False)
    monkeypatch.setattr(cli.fetch, "ensure_fresh_full", lambda **k: "/tmp/excuses_full.yaml")
    monkeypatch.setattr(
        cli.fetch, "ensure_fresh_team_mapping", lambda **k: "/tmp/team_mapping.json"
    )
    # Default: empty mapping so any name is treated as a package, not a team.
    monkeypatch.setattr(cli.excuses, "load_team_mapping", lambda path: {})
    monkeypatch.setattr(
        cli.excuses,
        "packages_for_team",
        lambda mapping, name: (_ for _ in ()).throw(KeyError(name)),
    )

    runs = []
    monkeypatch.setattr(
        cli.orchestrator,
        "run_orchestrator",
        lambda package, **k: runs.append(package),
    )
    return {"facts": calls, "runs": runs}


def test_package_dispatch(cli, stub_prep):
    rc = cli.main(["widget"])
    assert rc == 0
    assert stub_prep["facts"] == [{"package": "widget", "recheck_bugs": False}]
    assert stub_prep["runs"] == ["widget"]


def test_package_skips_when_up_to_date(cli, stub_prep, monkeypatch, capsys):
    monkeypatch.setattr(cli.prep, "facts_up_to_date", lambda *a, **k: True)
    monkeypatch.setattr(cli.prep, "outputs_up_to_date", lambda *a, **k: True)
    rc = cli.main(["widget"])
    assert rc == 0
    assert stub_prep["facts"] == []
    assert stub_prep["runs"] == []
    assert "up to date" in capsys.readouterr().err


def test_force_reruns_even_when_up_to_date(cli, stub_prep, monkeypatch):
    monkeypatch.setattr(cli.prep, "facts_up_to_date", lambda *a, **k: True)
    monkeypatch.setattr(cli.prep, "outputs_up_to_date", lambda *a, **k: True)
    rc = cli.main(["widget", "--force"])
    assert rc == 0
    assert stub_prep["runs"] == ["widget"]


def test_unparsed_agent_reply_fails_the_run(cli, stub_prep, monkeypatch, capsys):
    """A reply with no verdict must not look like a successful triage."""
    monkeypatch.setattr(
        cli.orchestrator,
        "run_orchestrator",
        lambda package, **k: [
            {"skill": "s", "resolved-without-agent": False, "parse": "backend-error"}
        ],
    )
    rc = cli.main(["widget"])
    assert rc == 1
    assert "could not be parsed (backend-error)" in capsys.readouterr().err


def test_invalid_placeholder_summary_is_loud(cli):
    summary = cli._action_summary({"op": "agent-output-invalid", "parse": "no-yaml"})
    assert "NO VERDICT" in summary and "no-yaml" in summary


def test_facts_up_to_date_skips_facts_but_runs_orchestrator(cli, stub_prep, monkeypatch):
    """When facts are fresh but outputs are stale, skip write_facts but run orchestrator."""
    monkeypatch.setattr(cli.prep, "facts_up_to_date", lambda *a, **k: True)
    rc = cli.main(["widget"])
    assert rc == 0
    assert stub_prep["facts"] == []  # write_facts skipped
    assert stub_prep["runs"] == ["widget"]  # orchestrator still ran


def test_package_recheck_flag_propagates(cli, stub_prep):
    cli.main(["widget", "--recheck-bugs"])
    assert stub_prep["facts"][0]["recheck_bugs"] is True


def test_team_dispatch_iterates_packages(cli, stub_prep, monkeypatch):
    monkeypatch.setattr(
        cli.excuses, "load_team_mapping", lambda path: {"test-team": ["a", "b", "c"]}
    )
    monkeypatch.setattr(cli.excuses, "load_full_excuses", lambda path: {"sources": []})
    monkeypatch.setattr(cli.excuses, "packages_for_team", lambda mapping, team: ["a", "b", "c"])
    monkeypatch.setattr(cli.excuses, "find_package_in_full", lambda data, pkg: {"source": pkg})
    rc = cli.main(["test-team"])
    assert rc == 0
    assert [c["package"] for c in stub_prep["facts"]] == ["a", "b", "c"]
    assert stub_prep["runs"] == ["a", "b", "c"]


def test_execute_replays_recorded_action(cli, tmp_path, monkeypatch):
    pkg_dir = tmp_path / "widget"
    pkg_dir.mkdir()
    action_file = pkg_dir / "action.yaml"
    action_file.write_text(yaml.safe_dump({"op": "skip", "reason": "bug 5 linked"}))

    monkeypatch.setattr(cli.config, "REPORTS_DIR", str(tmp_path))
    monkeypatch.setattr(
        cli.config, "action_path", lambda name: str(tmp_path / name / "action.yaml")
    )

    rc = cli.main(["execute", "widget"])
    assert rc == 0


def test_execute_missing_action_errors(cli, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        cli.config, "action_path", lambda name: str(tmp_path / name / "action.yaml")
    )
    rc = cli.main(["execute", "ghost"])
    assert rc == 1
    assert "no recorded action" in capsys.readouterr().err


def test_verbose_emits_progress(cli, stub_prep, capsys):
    cli.main(["widget", "-v"])
    err = capsys.readouterr().err
    assert "[pmtriage" in err


def test_quiet_by_default_no_progress_tags(cli, stub_prep, capsys):
    cli.main(["widget"])
    err = capsys.readouterr().err
    assert "[pmtriage" not in err


def test_gate_question_says_what_yes_does(cli):
    q = cli._gate_question({"op": "file-bug", "target": "ubuntu/+source/emoslib",
                            "subscribers": ["ubuntu-archive"]})
    assert "File this bug against ubuntu/+source/emoslib" in q
    assert "ubuntu-archive" in q
    q = cli._gate_question({"op": "retry-build", "target": "ubuntu/+source/x",
                            "arches": ["amd64", "s390x"]})
    assert "Retry the amd64, s390x build(s)" in q


def test_full_body_shown_before_approval(cli):
    body = "\n".join(f"line {i}" for i in range(30))
    action = {"op": "file-bug", "target": "t", "title": "x", "tags": [], "body": body}
    assert "more lines" in cli._action_summary(action)
    full = cli._action_summary(action, full_body=True)
    assert "line 29" in full and "more lines" not in full
