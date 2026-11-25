"""Tests for the base-facts builder (the primary deterministic seam).

Driven by a fixture excuses entry plus an injected devel series and a stubbed
``bug_show`` (the only launchpadlib read used by ``--recheck-bugs``). Asserts on
the normalized ``facts.yaml`` content, never on LLM output.
"""

import os

import pytest
from pmtriage_lib import excuses
from pmtriage_lib.facts import build_facts
from pmtriage_lib.launchpad import BugSummary

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "excuses_full_sample.yaml")
TEAM_MAPPING_FIXTURE = os.path.join(
    os.path.dirname(__file__), "fixtures", "team_mapping_sample.json"
)
TEAM = "test-team"
SERIES = "stonking"


@pytest.fixture
def data():
    return excuses.load_full_excuses(FIXTURE)


def _facts(data, package, **kwargs):
    entry = excuses.find_package_in_full(data, package)
    assert entry is not None
    return build_facts(entry, devel_series=SERIES, **kwargs)


def test_packages_for_team():
    mapping = excuses.load_team_mapping(TEAM_MAPPING_FIXTURE)
    pkgs = excuses.packages_for_team(mapping, TEAM)
    assert "widget" in pkgs
    assert "gadget" in pkgs


def test_packages_for_team_unknown_raises():
    mapping = excuses.load_team_mapping(TEAM_MAPPING_FIXTURE)
    with pytest.raises(KeyError, match="no-such-team"):
        excuses.packages_for_team(mapping, "no-such-team")


def test_find_package_in_full(data):
    entry = excuses.find_package_in_full(data, "gadget")
    assert entry is not None
    assert entry["source"] == "gadget"
    assert excuses.find_package_in_full(data, "nonexistent") is None


def test_team_filter_excludes_not_in_proposed(data):
    """packages_for_team may return packages not in proposed; filter them out."""
    mapping = excuses.load_team_mapping(TEAM_MAPPING_FIXTURE)
    team_pkgs = excuses.packages_for_team(mapping, TEAM)
    in_proposed = [p for p in team_pkgs if excuses.find_package_in_full(data, p) is not None]
    assert "notinproposed" not in in_proposed
    assert "widget" in in_proposed


def test_outputs_up_to_date(tmp_path):
    from pmtriage_lib import prep

    reports = tmp_path / "reports"
    skills = tmp_path / "skills"
    pkg_dir = reports / "widget"
    pkg_dir.mkdir(parents=True)
    (skills / "investigate-ftbfs").mkdir(parents=True)
    facts_file = pkg_dir / "facts.yaml"
    skill = skills / "investigate-ftbfs" / "SKILL.md"
    agents = tmp_path / "AGENTS.md"

    kwargs = {"reports_dir": str(reports), "skills_dir": str(skills), "agents_path": str(agents)}

    # No outputs yet -> stale.
    facts_file.write_text("package: widget")
    skill.write_text("r")
    agents.write_text("rules")
    assert prep.outputs_up_to_date("widget", **kwargs) is False

    # Outputs newer than facts + knowledge -> fresh.
    (pkg_dir / "report.md").write_text("r")
    (pkg_dir / "action.yaml").write_text("op: skip")
    now = os.path.getmtime(pkg_dir / "action.yaml") + 10
    os.utime(pkg_dir / "report.md", (now, now))
    os.utime(pkg_dir / "action.yaml", (now, now))
    assert prep.outputs_up_to_date("widget", **kwargs) is True

    # Touch facts.yaml newer than outputs -> stale.
    newer = now + 10
    os.utime(facts_file, (newer, newer))
    assert prep.outputs_up_to_date("widget", **kwargs) is False

    # Editing a SKILL.md also invalidates.  Phase 11 moved the playbook here
    # but left the freshness check globbing the removed playbook/ directory,
    # so skill edits silently reused stale reports.
    os.utime(facts_file, (now - 100, now - 100))
    os.utime(skill, (newer, newer))
    assert prep.outputs_up_to_date("widget", **kwargs) is False

    # So does editing AGENTS.md, which now holds the cross-cutting rules that
    # used to live in playbook/rules.md.
    os.utime(skill, (now - 100, now - 100))
    os.utime(agents, (newer, newer))
    assert prep.outputs_up_to_date("widget", **kwargs) is False


def test_outputs_with_unparsed_reply_are_never_fresh(tmp_path):
    """An unparsed agent reply is not a result; the next run must retry it."""
    from pmtriage_lib import prep

    reports = tmp_path / "reports"
    pkg_dir = reports / "widget"
    pkg_dir.mkdir(parents=True)
    agents = tmp_path / "AGENTS.md"
    agents.write_text("rules")
    (pkg_dir / "facts.yaml").write_text("package: widget")
    (pkg_dir / "report.md").write_text("r")
    (pkg_dir / "action.yaml").write_text(
        "actions:\n- op: skip\n- op: agent-output-invalid\n  parse: no-yaml\n"
    )
    later = os.path.getmtime(pkg_dir / "facts.yaml") + 10
    for name in ("report.md", "action.yaml"):
        os.utime(pkg_dir / name, (later, later))
    kwargs = {
        "reports_dir": str(reports),
        "skills_dir": str(tmp_path / "none"),
        "agents_path": str(agents),
    }
    assert prep.outputs_up_to_date("widget", **kwargs) is False

    (pkg_dir / "action.yaml").write_text("actions:\n- op: skip\n")
    os.utime(pkg_dir / "action.yaml", (later, later))
    assert prep.outputs_up_to_date("widget", **kwargs) is True


def test_facts_up_to_date(tmp_path):
    from pmtriage_lib import prep

    reports = tmp_path / "reports"
    pkg_dir = reports / "widget"
    pkg_dir.mkdir(parents=True)
    excuses_file = tmp_path / "excuses.yaml"

    kwargs = {"excuses_path": str(excuses_file), "reports_dir": str(reports)}

    # No facts.yaml yet -> stale.
    excuses_file.write_text("x")
    assert prep.facts_up_to_date("widget", **kwargs) is False

    # facts.yaml newer than excuses -> fresh.
    facts = pkg_dir / "facts.yaml"
    facts.write_text("package: widget")
    now = os.path.getmtime(excuses_file) + 10
    os.utime(facts, (now, now))
    assert prep.facts_up_to_date("widget", **kwargs) is True

    # Touch excuses newer than facts -> stale.
    os.utime(excuses_file, (now + 10, now + 10))
    assert prep.facts_up_to_date("widget", **kwargs) is False


def test_widget_core_fields(data):
    facts = _facts(data, "widget")
    assert facts["package"] == "widget"
    assert "team" not in facts
    assert facts["devel-series"] == SERIES
    assert facts["current-version"] == "1.0-1"
    assert facts["candidate-version"] == "1.0-2"
    assert facts["is-candidate"] is False
    assert facts["reasons"] == ["autopkgtest"]
    assert facts["verdict"] == "REJECTED_CANNOT_DETERMINE_IF_PERMANENT"


def test_widget_autopkgtest_summary(data):
    facts = _facts(data, "widget")
    apt = facts["autopkgtest"]
    assert apt["counts"] == {"REGRESSION": 1, "PASS": 1}
    regressions = apt["regressions"]
    assert len(regressions) == 1
    assert regressions[0]["trigger"] == "helper/2.0"
    assert regressions[0]["arch"] == "amd64"
    assert regressions[0]["result"] == "REGRESSION"
    assert regressions[0]["log"].endswith("log.gz")
    assert regressions[0]["history"] == "https://autopkgtest.example/widget/amd64"


def test_component_mismatches_extracted(data):
    facts = _facts(data, "univpkg")
    assert "component-mismatches" in facts
    mismatches = facts["component-mismatches"]
    # Two arch lines for the same binary→dep pair should be deduplicated to one.
    assert len(mismatches) == 1
    assert mismatches[0]["binary"] == "univpkg-utils"
    assert mismatches[0]["dep"] == "newlib"
    assert mismatches[0]["dep-component"] == "universe"


def test_no_component_mismatches_when_absent(data):
    facts = _facts(data, "widget")
    assert "component-mismatches" not in facts


def test_widget_linked_bugs_default_no_recheck(data):
    facts = _facts(data, "widget")
    assert facts["recheck-bugs"] is False
    assert facts["linked-bugs"] == [{"id": "987654", "source": "update-excuse"}]
    assert "recheck" not in facts["linked-bugs"][0]


def test_gadget_is_dependencies_only(data):
    facts = _facts(data, "gadget")
    assert facts["is-candidate"] is True
    assert facts["reasons"] == ["depends"]
    assert facts["dependencies"]["blocked-by"] == ["libfoo"]
    assert "missing-builds" not in facts
    assert "autopkgtest" not in facts  # empty dict -> omitted
    assert "linked-bugs" not in facts


def test_excuses_html_is_stripped(data):
    facts = _facts(data, "widget")
    assert all("<" not in line for line in facts["excuses"])


def test_recheck_matching_bug_sets_flags(data):
    def fake_bug_show(bug_id):
        return BugSummary(
            bug_id=bug_id,
            title="widget 1.0-2 fails autopkgtest in stonking",
            description="Regression seen with widget 1.0-2 on stonking amd64.",
        )

    facts = _facts(data, "widget", recheck_bugs=True, bug_show=fake_bug_show)
    assert facts["recheck-bugs"] is True
    recheck = facts["linked-bugs"][0]["recheck"]
    assert recheck["mentions-candidate-version"] is True
    assert recheck["mentions-devel-series"] is True
    assert "Regression" in recheck["description-excerpt"]


def test_recheck_outdated_bug_flags_false(data):
    def fake_bug_show(bug_id):
        return BugSummary(
            bug_id=bug_id,
            title="widget: FTBFS in resolute",
            description="widget 1.0-1 FTBFS in resolute due to unrelated issue.",
        )

    facts = _facts(data, "sprocket", recheck_bugs=True, bug_show=fake_bug_show)
    recheck = facts["linked-bugs"][0]["recheck"]
    # candidate is 3.0-2 / series stonking — neither appears in the outdated bug
    assert recheck["mentions-candidate-version"] is False
    assert recheck["mentions-devel-series"] is False


def test_recheck_bug_error_is_captured(data):
    def boom(bug_id):
        raise RuntimeError("launchpad down")

    facts = _facts(data, "widget", recheck_bugs=True, bug_show=boom)
    assert facts["linked-bugs"][0]["recheck"]["error"] == "launchpad down"


def test_recheck_devel_series_task_outranks_text_flags(data):
    # The acl case: description predates the series (text flags false), but the
    # bug carries a Launchpad task on the devel series -> authoritative coverage.
    def fake_bug_show(bug_id):
        return BugSummary(
            bug_id=bug_id,
            title="sprocket: FTBFS in resolute",
            description="sprocket 1.0-1 FTBFS in resolute due to a testsuite issue.",
            series_tasks=[
                {
                    "package": "sprocket",
                    "series": "resolute",
                    "status": "Confirmed",
                    "assignee": "jdoe",
                },
                {
                    "package": "sprocket",
                    "series": "stonking",
                    "status": "Confirmed",
                    "assignee": "jdoe",
                },
            ],
        )

    facts = _facts(data, "sprocket", recheck_bugs=True, bug_show=fake_bug_show)
    recheck = facts["linked-bugs"][0]["recheck"]
    assert recheck["mentions-devel-series"] is False
    assert recheck["targets-devel-series"] is True
    assert recheck["devel-series-task"]["series"] == "stonking"
    assert len(recheck["series-tasks"]) == 2


def test_recheck_series_task_for_other_package_does_not_cover(data):
    # The bug has a devel-series task, but for a *different* package -> not covered.
    def fake_bug_show(bug_id):
        return BugSummary(
            bug_id=bug_id,
            title="shared bug",
            description="affects two packages",
            series_tasks=[
                {
                    "package": "other-pkg",
                    "series": "stonking",
                    "status": "Confirmed",
                    "assignee": "jdoe",
                },
            ],
        )

    facts = _facts(data, "sprocket", recheck_bugs=True, bug_show=fake_bug_show)
    recheck = facts["linked-bugs"][0]["recheck"]
    assert recheck["targets-devel-series"] is False
    assert "series-tasks" not in recheck


def test_recheck_series_tasks_without_devel_series(data):
    def fake_bug_show(bug_id):
        return BugSummary(
            bug_id=bug_id,
            title="sprocket: FTBFS in resolute",
            description="old failure",
            series_tasks=[
                {
                    "package": "sprocket",
                    "series": "resolute",
                    "status": "New",
                    "assignee": None,
                }
            ],
        )

    facts = _facts(data, "sprocket", recheck_bugs=True, bug_show=fake_bug_show)
    recheck = facts["linked-bugs"][0]["recheck"]
    assert recheck["targets-devel-series"] is False
    assert recheck["series-tasks"] == [
        {
            "package": "sprocket",
            "series": "resolute",
            "status": "New",
            "assignee": None,
        }
    ]


def test_recheck_no_series_tasks(data):
    def fake_bug_show(bug_id):
        return BugSummary(bug_id=bug_id, title="t", description="d")

    facts = _facts(data, "sprocket", recheck_bugs=True, bug_show=fake_bug_show)
    recheck = facts["linked-bugs"][0]["recheck"]
    assert recheck["targets-devel-series"] is False
    assert "series-tasks" not in recheck


# ---------------------------------------------------------------------------
# Direct unit tests for _autopkgtest_summary (pure function)
# ---------------------------------------------------------------------------


def _atp_summary(raw: dict):
    """Call the internal summary function directly."""
    import os
    import sys

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
    from pmtriage_lib.facts import _autopkgtest_summary

    return _autopkgtest_summary(raw)


def test_atp_all_pass():
    raw = {"widget/1.0": {"amd64": ["PASS", "https://example/log.gz"]}}
    s = _atp_summary(raw)
    assert s["counts"] == {"PASS": 1}
    assert s["regressions"] == []


def test_atp_alwaysfail_only():
    raw = {
        "curl/unknown": {
            "i386": ["ALWAYSFAIL", "https://example/log.gz"],
            "riscv64": ["ALWAYSFAIL", "https://example/log2.gz"],
        }
    }
    s = _atp_summary(raw)
    assert s["counts"].get("REGRESSION", 0) == 0
    assert s["counts"]["ALWAYSFAIL"] == 2
    # ALWAYSFAIL is pre-existing/non-blocking — not included in regressions list.
    assert s["regressions"] == []


def test_atp_genuine_regression():
    raw = {
        "curl/8.18.0-1ubuntu2": {
            "armhf": ["REGRESSION", "https://example/armhf/log.gz"],
            "arm64": ["PASS", "https://example/arm64/log.gz"],
        }
    }
    s = _atp_summary(raw)
    assert s["counts"]["REGRESSION"] == 1
    assert s["counts"]["PASS"] == 1
    regs = [r for r in s["regressions"] if r["result"] == "REGRESSION"]
    assert len(regs) == 1
    assert regs[0]["trigger"] == "curl/8.18.0-1ubuntu2"
    assert regs[0]["arch"] == "armhf"
    assert regs[0]["log"] == "https://example/armhf/log.gz"


def test_atp_mixed_libpsl_like():
    """Mirrors the libpsl case: 1 REGRESSION + multiple ALWAYSFAIL."""
    raw = {
        "curl/8.18.0-1ubuntu2": {
            "armhf": ["REGRESSION", "https://example/r.gz"],
            "amd64v3": ["ALWAYSFAIL", "https://example/a.gz"],
        },
        "libsoup2.4/unknown": {
            "amd64": ["ALWAYSFAIL", "https://example/b.gz"],
        },
    }
    s = _atp_summary(raw)
    assert s["counts"]["REGRESSION"] == 1
    assert s["counts"]["ALWAYSFAIL"] == 2
    assert len(s["regressions"]) == 1
    assert s["regressions"][0]["trigger"] == "curl/8.18.0-1ubuntu2"


def test_atp_running_not_in_regression_counts():
    raw = {
        "widget/1.0": {
            "amd64": ["RUNNING", None],
        }
    }
    s = _atp_summary(raw)
    assert s["counts"].get("REGRESSION", 0) == 0
    assert s["counts"]["RUNNING"] == 1
    # RUNNING is not a REGRESSION — not included in regressions list.
    assert s["regressions"] == []


def test_atp_no_log_url():
    """Entries with no log URL are still counted."""
    raw = {"pkg/1.0": {"amd64": "REGRESSION"}}
    s = _atp_summary(raw)
    assert s["counts"]["REGRESSION"] == 1
    assert "log" not in s["regressions"][0]


def test_atp_history_url_captured():
    """History URL (index 2) is captured in regression entries."""
    raw = {
        "pkg/1.0": {
            "amd64": [
                "REGRESSION",
                "https://example/log.gz",
                "https://example/history",
                None,
                None,
            ],
        }
    }
    s = _atp_summary(raw)
    reg = s["regressions"][0]
    assert reg["log"] == "https://example/log.gz"
    assert reg["history"] == "https://example/history"


def test_atp_history_url_absent_when_null():
    """No history key when the history URL slot is null."""
    raw = {
        "pkg/1.0": {
            "amd64": ["REGRESSION", "https://example/log.gz", None, None, None],
        }
    }
    s = _atp_summary(raw)
    assert "history" not in s["regressions"][0]


# --- _component_mismatches unit tests ---


def test_component_mismatches_basic():
    from pmtriage_lib.facts import _component_mismatches

    lines = [
        "pkg-utils/amd64 in main cannot depend on libfoo in universe",
        "pkg-utils/arm64 in main cannot depend on libfoo in universe",
    ]
    result = _component_mismatches(lines)
    assert len(result) == 1  # deduplicated
    assert result[0] == {"binary": "pkg-utils", "dep": "libfoo", "dep-component": "universe"}


def test_component_mismatches_multiple_deps():
    from pmtriage_lib.facts import _component_mismatches

    lines = [
        "pkg-utils/amd64 in main cannot depend on libfoo in universe",
        "pkg-extras/amd64 in main cannot depend on libbar in universe",
    ]
    result = _component_mismatches(lines)
    assert len(result) == 2
    deps = {r["dep"] for r in result}
    assert deps == {"libfoo", "libbar"}


def test_component_mismatches_empty():
    from pmtriage_lib.facts import _component_mismatches

    assert _component_mismatches(["Migration status: BLOCKED", "0 days old"]) == []


# ---------------------------------------------------------------------------
# is_reportable_ftbfs
# ---------------------------------------------------------------------------


def test_is_reportable_ftbfs_true(tmp_path):
    from pmtriage_lib import prep

    pkg_dir = tmp_path / "mypkg"
    pkg_dir.mkdir()
    (pkg_dir / "builds.yaml").write_text("classification:\n  reportable-ftbfs: true\n")
    assert prep.is_reportable_ftbfs("mypkg", reports_dir=str(tmp_path)) is True


def test_is_reportable_ftbfs_false(tmp_path):
    from pmtriage_lib import prep

    pkg_dir = tmp_path / "mypkg"
    pkg_dir.mkdir()
    (pkg_dir / "builds.yaml").write_text("classification:\n  reportable-ftbfs: false\n")
    assert prep.is_reportable_ftbfs("mypkg", reports_dir=str(tmp_path)) is False


def test_is_reportable_ftbfs_no_file(tmp_path):
    from pmtriage_lib import prep

    assert prep.is_reportable_ftbfs("ghost", reports_dir=str(tmp_path)) is False
