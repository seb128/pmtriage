"""Where a source goes in the summary (slice 14): exactly one of four
places, with ``reduce.py``'s two rules re-keyed to cases."""

from dataclasses import dataclass

import pytest

from pmtriage import partition
from pmtriage.builds import ArchitectureBuild, BuildFacts, BuildsReadFailed
from pmtriage.debian import DebianStatus

from .fakes import package_facts


@dataclass(frozen=True)
class Row:
    case: str
    outcome: str
    reason: str | None = None
    bug: int | None = None


def _builds(*states):
    return BuildFacts(
        candidate=[],
        release=None,
        missing=[ArchitectureBuild(architecture=f"a{i}", state=s) for i, s in enumerate(states)],
    )


def _place(rows=(), **facts):
    facts.setdefault("is_candidate", False)
    facts.setdefault("autopkgtest_verdict", "REJECTED_PERMANENTLY")
    return partition.place(package_facts("foo", **facts), list(rows))


def test_a_valid_candidate_is_recognised():
    p = _place(is_candidate=True)
    assert (p.place, p.group) == ("recognised", partition.CANDIDATE)


def test_a_block_hint_is_recognised_nothing_to_file():
    p = _place(reasons=["block"], block_bugs=[2165786])
    assert (p.place, p.group) == ("recognised", partition.BLOCK_HINT)


@pytest.mark.parametrize("verdict", [None, "REJECTED_SOMETHING_NEW"])
def test_an_autopkgtest_verdict_not_known_is_report_only_but_no_regression(verdict):
    p = _place(reasons=["autopkgtest"], autopkgtest_verdict=verdict)
    assert (p.place, p.group) == (
        "report-only",
        f"autopkgtest, verdict {verdict or 'not recorded'}",
    )


def test_a_dependency_wait_beside_a_pending_build_is_recognised():
    rows = [Row("missing-from-ubuntu", "report-only", "waiting-in-proposed")]
    p = _place(rows, reasons=["missingbuild"], builds=_builds("dependency-wait", "pending"))
    assert (p.place, p.group) == (
        "recognised",
        partition.DEPENDENCY_GROUPS["waiting-in-proposed"],
    )


def test_a_dependency_case_does_not_account_for_a_build_it_does_not_wait_on():
    # Gemini's review: missing from Ubuntu matched on depends must not hide
    # an architecture with no build record.
    rows = [Row("missing-from-ubuntu", "covered", bug=7)]
    p = _place(rows, reasons=["depends", "missingbuild"], builds=_builds("no-record"))
    assert p.place == "nothing matched"
    assert ("missingbuild", "unaddressed") in [(s.reason, s.state) for s in p.reasons]


def test_a_dependency_case_accounts_for_the_architectures_waiting_on_it():
    rows = [Row("missing-from-ubuntu", "would-file", "dry-run")]
    p = _place(rows, reasons=["missingbuild"], builds=_builds("dependency-wait"))
    assert p.place == "case outcomes"
    assert [(s.reason, s.state) for s in p.reasons] == [("missingbuild", "case")]


def test_no_reason_and_only_covered_is_a_case_outcome():
    # Gemini's review: dotnet10's MIR bug covering it.
    assert _place([Row("mir-requirement", "covered", bug=9)]).place == "case outcomes"


def test_no_reason_and_a_dependency_group_is_recognised():
    rows = [Row("missing-from-ubuntu", "report-only", "waiting-in-proposed")]
    assert _place(rows).place == "recognised"


def test_facts_from_before_the_candidate_flag_are_not_blocked_nothing_matched():
    # Kimi's review: None is "not recorded", not "something blocks it".
    p = _place(is_candidate=None)
    assert (p.place, p.group) == ("recognised", partition.NO_REASON)


def test_an_autopkgtest_regression_is_report_only_with_its_reason():
    p = _place(reasons=["autopkgtest"], autopkgtest_verdict="REJECTED_PERMANENTLY")
    assert (p.place, p.group) == ("report-only", partition.AUTOPKGTEST)


def test_autopkgtests_still_running_are_recognised():
    p = _place(reasons=["autopkgtest"], autopkgtest_verdict="REJECTED_TEMPORARILY")
    assert (p.place, p.group) == ("recognised", partition.AUTOPKGTEST_RUNNING)


def test_autopkgtests_waiting_on_the_build_follow_the_build_reason():
    # 593 of 607 temporary verdicts on 2026-11-25 had builds missing.
    p = _place(
        reasons=["autopkgtest", "missingbuild"],
        autopkgtest_verdict="REJECTED_TEMPORARILY",
        builds=_builds("failed"),
    )
    assert p.place == "nothing matched"
    p = _place(
        reasons=["autopkgtest", "missingbuild"],
        autopkgtest_verdict="REJECTED_TEMPORARILY",
        builds=_builds("pending"),
    )
    assert (p.place, p.group) == ("recognised", "pending or running")


def test_a_block_hint_does_not_hide_an_autopkgtest_regression():
    # sqitch and netgen-lvs on 2026-11-25.
    p = _place(reasons=["autopkgtest", "block"], block_bugs=[2165786])
    assert (p.place, p.group) == ("report-only", partition.AUTOPKGTEST)


def test_a_reason_pmtriage_does_not_know_is_report_only():
    p = _place(reasons=["something-new"])
    assert (p.place, p.group) == ("report-only", "unrecognised reason something-new")


def test_a_case_outcome_places_the_source_under_its_case():
    rows = [Row("ftbfs", "would-file", "dry-run"), Row("leftover-binary", "not-matched")]
    p = _place(rows, reasons=["missingbuild", "autopkgtest"], builds=_builds("failed"))
    assert p.place == "case outcomes"


def test_a_depends_with_nothing_matched_is_blocked_nothing_matched():
    rows = [Row(c, "not-matched") for c in ("missing-from-ubuntu", "mir-requirement")]
    p = _place(rows, reasons=["depends"])
    assert p.place == "nothing matched"
    assert [(s.reason, s.state) for s in p.reasons] == [("depends", "unaddressed")]


def test_a_dependency_group_is_recognised_not_a_case_outcome():
    rows = [Row("missing-from-ubuntu", "report-only", "waiting-in-proposed")]
    p = _place(rows, reasons=["depends"])
    assert (p.place, p.group) == (
        "recognised",
        partition.DEPENDENCY_GROUPS["waiting-in-proposed"],
    )


def test_a_dependency_wait_resolved_by_a_dependency_group_is_in_one_place():
    # mypy on 2026-11-22: waiting in -proposed, and its build "not yet
    # classified" in a dependency wait (build plan backlog).
    rows = [Row("missing-from-ubuntu", "report-only", "waiting-in-proposed")]
    p = _place(rows, reasons=["missingbuild"], builds=_builds("dependency-wait", "built"))
    assert (p.place, p.group) == (
        "recognised",
        partition.DEPENDENCY_GROUPS["waiting-in-proposed"],
    )


@pytest.mark.parametrize(
    ("states", "place", "group"),
    [
        (("pending",), "recognised", "pending or running"),
        (("built",), "recognised", "unpublished or in NEW"),
        (("failing-in-release",), "recognised", "already failing in release"),
        (("builder-fault",), "report-only", "builder fault"),
        (("dependencies-uninstallable",), "report-only", "build-dependencies not installable"),
        (("failed", "pending"), "nothing matched", None),
        (("dependency-wait",), "nothing matched", None),
        # Mixed states, each accounted for (Kimi's review).
        (("pending", "failing-in-release"), "recognised", "pending or running"),
        (("pending", "builder-fault"), "report-only", "builder fault"),
        (("failed", "builder-fault"), "report-only", "builder fault"),
        (("built", "built"), "recognised", "unpublished or in NEW"),
    ],
)
def test_build_groups_are_placed_by_their_state(states, place, group):
    p = _place(reasons=["missingbuild"], builds=_builds(*states))
    assert (p.place, p.group) == (place, group)


def test_a_failed_build_read_is_report_only():
    p = _place(reasons=["missingbuild"], builds=BuildsReadFailed(failed_lookup="candidate-builds"))
    assert (p.place, p.group) == ("report-only", "build records could not be read")


def test_all_reasons_recognised_is_recognised_in_the_first_group():
    rows = [Row("missing-from-ubuntu", "report-only", "waiting-in-proposed")]
    p = _place(rows, reasons=["block", "depends"])
    assert (p.place, p.group) == ("recognised", partition.BLOCK_HINT)


def test_one_unaddressed_reason_keeps_a_recognised_source_unplaced():
    p = _place(reasons=["block", "depends"])
    assert p.place == "nothing matched"


def test_never_covered_while_another_reason_is_unaddressed():
    rows = [Row("leftover-binary", "covered", bug=42)]
    p = _place(rows, reasons=["cruft", "depends"])
    assert p.place == "nothing matched"
    assert p.notes == ["covered: leftover-binary by LP: #42"]


def test_never_covered_while_another_reason_is_report_only():
    rows = [Row("leftover-binary", "covered", bug=42)]
    p = _place(rows, reasons=["cruft", "autopkgtest"])
    assert (p.place, p.group) == ("report-only", partition.AUTOPKGTEST)


def test_covered_with_every_other_reason_recognised_stays_covered():
    rows = [Row("leftover-binary", "covered", bug=42)]
    assert _place(rows, reasons=["cruft", "block"]).place == "case outcomes"


def test_a_would_file_beside_an_unaddressed_reason_stays_a_case_outcome():
    rows = [Row("leftover-binary", "would-file", "dry-run")]
    assert _place(rows, reasons=["cruft", "depends"]).place == "case outcomes"


@pytest.mark.parametrize("status", ["removed-from-debian", "removed-from-testing"])
def test_a_debian_removal_sets_the_other_proposals_aside(status):
    rows = [Row("ftbfs", "report-only", partition.DEBIAN_REMOVAL)]
    p = _place(
        rows,
        reasons=["missingbuild"],
        builds=_builds("failed"),
        debian=DebianStatus(status=status),
    )
    assert (p.place, p.group) == ("report-only", f"Debian removed the package ({status})")
    assert p.notes == ["set aside: ftbfs"]


@pytest.mark.parametrize("status", ["unknown", "in-testing", "unstable-only", "ubuntu-only"])
def test_any_other_debian_status_changes_nothing(status):
    p = _place(reasons=["autopkgtest"], debian=DebianStatus(status=status))
    assert p.group == partition.AUTOPKGTEST


def test_not_a_candidate_with_no_reason_and_nothing_matched():
    # dotnet10 on 2026-11-25: main-on-universe lines and no britney reason.
    assert _place([Row("mir-requirement", "not-matched")]).place == "nothing matched"


def test_a_case_row_reporting_a_dependency_not_built_is_report_only():
    rows = [Row("missing-from-ubuntu", "report-only", "dependency-not-built")]
    p = _place(rows, reasons=["depends"])
    assert (p.place, p.group) == (
        "report-only",
        partition.DEPENDENCY_REPORT_ONLY["dependency-not-built"],
    )


def test_a_covered_dependency_does_not_hide_a_dependency_not_built():
    # Both reviewers, second round.
    rows = [
        Row("allowlist-needed", "covered", bug=5),
        Row("missing-from-ubuntu", "report-only", "dependency-not-built"),
    ]
    p = _place(rows, reasons=["depends"])
    assert (p.place, p.group) == (
        "report-only",
        partition.DEPENDENCY_REPORT_ONLY["dependency-not-built"],
    )
    assert p.notes == ["covered: allowlist-needed by LP: #5"]


def test_a_failed_build_read_with_its_lookup_failed_rows_is_report_only():
    rows = [Row("ftbfs", "lookup-failed"), Row("dropped-architecture", "lookup-failed")]
    p = _place(
        rows, reasons=["missingbuild"], builds=BuildsReadFailed(failed_lookup="candidate-builds")
    )
    assert (p.place, p.group) == ("report-only", "build records could not be read")


def test_a_failed_lookup_of_a_case_is_report_only_not_nothing_matched():
    p = _place([Row("missing-from-ubuntu", "lookup-failed")], reasons=["depends"])
    assert (p.place, p.group) == ("report-only", "lookup failed (missing-from-ubuntu)")


def test_a_failed_lookup_beside_a_would_file_stays_a_case_outcome():
    rows = [Row("ftbfs", "lookup-failed"), Row("leftover-binary", "would-file", "dry-run")]
    assert _place(rows, reasons=["cruft", "missingbuild"]).place == "case outcomes"


@pytest.mark.parametrize("outcome", ["covered", "would-file"])
def test_a_dependency_case_on_a_wait_does_not_hide_a_dependency_not_built(outcome):
    # Third round: through the build reason's dependency wait.
    rows = [
        Row("allowlist-needed", outcome, bug=5),
        Row("missing-from-ubuntu", "report-only", "dependency-not-built"),
    ]
    p = _place(rows, reasons=["missingbuild"], builds=_builds("dependency-wait"))
    reasons = [(s.reason, s.state, s.label) for s in p.reasons]
    assert reasons == [
        ("missingbuild", "report-only", partition.DEPENDENCY_REPORT_ONLY["dependency-not-built"])
    ]


def test_an_ftbfs_elsewhere_does_not_hide_a_dependency_not_built_on_a_wait():
    rows = [
        Row("ftbfs", "covered", bug=6),
        Row("missing-from-ubuntu", "report-only", "dependency-not-built"),
    ]
    p = _place(rows, reasons=["missingbuild"], builds=_builds("dependency-wait", "failed"))
    assert p.place == "report-only"
    assert p.notes == ["covered: ftbfs by LP: #6"]


def test_a_dependency_lookup_failed_on_a_wait_is_report_only():
    rows = [Row("allowlist-needed", "lookup-failed")]
    p = _place(rows, reasons=["missingbuild"], builds=_builds("dependency-wait"))
    assert (p.place, p.group) == ("report-only", "lookup failed (allowlist-needed)")


def test_a_failed_lookup_beside_a_dependency_group_is_not_nothing_to_file():
    rows = [
        Row("missing-from-ubuntu", "report-only", "waiting-in-proposed"),
        Row("allowlist-needed", "lookup-failed"),
    ]
    p = _place(rows, reasons=["depends"])
    assert (p.place, p.group) == ("report-only", "lookup failed (allowlist-needed)")


def test_an_unclassified_build_state_shows_launchpads_own():
    from pmtriage import builds, summary

    def rec(arch, state):
        return builds.BuildRecord(
            architecture=arch,
            series="tenacious",
            state=state,
            build_log_url=None,
            dependencies=None,
        )

    found = builds.BuildFacts(
        candidate=[
            rec("riscv64", "Cancelled build"),
            rec("riscv64", "Failed to upload"),  # an older series: not the one that counts
            rec("amd64", "Failed to upload"),
            rec("s390x", "Needs building"),
        ],
        release=None,
        missing=[
            builds.ArchitectureBuild(architecture="amd64", state="other"),
            builds.ArchitectureBuild(architecture="riscv64", state="other"),
            builds.ArchitectureBuild(architecture="s390x", state="pending"),
        ],
    )
    assert summary._missing_text(found) == (
        "amd64 Failed to upload, riscv64 Cancelled build, s390x pending"
    )
