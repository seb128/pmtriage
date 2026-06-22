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

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "excuses_sample.yaml")
TEAM = "test-team"
SERIES = "stonking"


@pytest.fixture
def data():
    return excuses.load_excuses(FIXTURE)


def _facts(data, package, **kwargs):
    entry = excuses.find_package_anywhere(data, package)
    assert entry is not None
    return build_facts(entry, devel_series=SERIES, **kwargs)


def test_package_names_ignores_regressing_other(data):
    assert excuses.package_names(data, TEAM) == ["widget", "gadget", "sprocket"]


def test_find_package_anywhere_without_team(data):
    entry = excuses.find_package_anywhere(data, "gadget")
    assert entry is not None
    assert entry["package_in_proposed"] == "gadget"
    assert excuses.find_package_anywhere(data, "nonexistent") is None


def test_outputs_up_to_date(tmp_path):
    from pmtriage_lib import prep

    reports = tmp_path / "reports"
    playbook = tmp_path / "playbook"
    pkg_dir = reports / "widget"
    pkg_dir.mkdir(parents=True)
    playbook.mkdir()
    excuses_file = tmp_path / "excuses.yaml"
    rule = playbook / "rules.md"

    kwargs = dict(
        excuses_path=str(excuses_file),
        reports_dir=str(reports),
        playbook_dir=str(playbook),
    )

    # No outputs yet -> stale.
    excuses_file.write_text("x")
    rule.write_text("r")
    assert prep.outputs_up_to_date("widget", **kwargs) is False

    # Outputs newer than inputs -> fresh.
    (pkg_dir / "report.md").write_text("r")
    (pkg_dir / "action.yaml").write_text("op: skip")
    now = os.path.getmtime(pkg_dir / "action.yaml") + 10
    os.utime(pkg_dir / "report.md", (now, now))
    os.utime(pkg_dir / "action.yaml", (now, now))
    assert prep.outputs_up_to_date("widget", **kwargs) is True

    # Touch an input newer than the outputs -> stale again.
    newer = now + 10
    os.utime(excuses_file, (newer, newer))
    assert prep.outputs_up_to_date("widget", **kwargs) is False

    # A newer playbook file also invalidates.
    os.utime(excuses_file, (now - 100, now - 100))
    os.utime(rule, (newer, newer))
    assert prep.outputs_up_to_date("widget", **kwargs) is False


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
