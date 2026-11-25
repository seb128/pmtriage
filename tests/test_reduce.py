"""Tests for the package-level reducer: the AGENTS.md multi-reason rule."""

from pmtriage_lib.reduce import summarise


def test_linked_bug_skip_does_not_cover_a_blocker_that_needs_a_bug():
    s = summarise(
        ["autopkgtest", "missingbuild"],
        ["investigate-bug-already-linked", "investigate-autopkgtest", "investigate-ftbfs"],
        [{"op": "skip"}, {"op": "nothing-to-do"}, {"op": "file-bug"}],
    )
    assert s["op"] == "file-bug"
    assert s["linked-bug"] == ["skip"]
    assert any("linked bug does not settle it" in n for n in s["notes"])


def test_all_quiet_reasons_with_linked_bug_can_skip():
    s = summarise(
        ["depends"],
        ["investigate-bug-already-linked", "investigate-unsatisfiable-dep"],
        [{"op": "skip"}, {"op": "skip"}],
    )
    assert s["op"] == "skip" and s["complete"] is True
    assert "notes" not in s


def test_unaddressed_reason_marks_quiet_verdict_incomplete():
    """cruft has no dispatcher branch."""
    s = summarise(["autopkgtest", "cruft"], ["investigate-autopkgtest"], [{"op": "nothing-to-do"}])
    assert s["op"] == "nothing-to-do"
    assert s["complete"] is False
    assert s["unaddressed"] == ["cruft"]


def test_unaddressed_reason_does_not_downgrade_a_write():
    s = summarise(["autopkgtest", "cruft"], ["investigate-autopkgtest"], [{"op": "file-bug"}])
    assert s["op"] == "file-bug" and s["complete"] is True
    assert s["unaddressed"] == ["cruft"]


def test_unparsed_or_unknown_outranks_quiet_verdicts():
    s = summarise(
        ["autopkgtest", "depends"],
        ["investigate-autopkgtest", "investigate-dependencies-only"],
        [{"op": "agent-output-invalid"}, {"op": "nothing-to-do"}],
    )
    assert s["op"] == "agent-output-invalid"
    s = summarise(["depends"], ["investigate-dependencies-only"], [{"op": "unknown"}])
    assert s["op"] == "unknown"


def test_several_findings_for_one_reason_are_all_listed():
    s = summarise(
        ["autopkgtest"],
        ["investigate-autopkgtest"] * 3,
        [{"op": "nothing-to-do"}, {"op": "file-bug"}, {"op": "nothing-to-do"}],
    )
    assert s["by-reason"] == {"autopkgtest": ["nothing-to-do", "file-bug", "nothing-to-do"]}
    assert s["op"] == "file-bug"


def test_no_reasons_no_actions():
    assert summarise([], [], []) == {"op": "nothing-to-do", "complete": True, "by-reason": {}}


def test_removal_proposal_sets_other_bugs_aside():
    """emoslib: a removal makes the CMake FTBFS bug moot."""
    from pmtriage_lib.reduce import apply_removal_precedence

    skills = ["investigate-debian-removal", "investigate-autopkgtest", "investigate-ftbfs"]
    actions = [
        {"op": "file-bug", "title": "RM: emoslib"},
        {"op": "nothing-to-do"},
        {"op": "file-bug", "title": "FTBFS"},
    ]
    assert apply_removal_precedence(skills, actions) == 1
    assert actions[2]["op"] == "skip" and actions[2]["proposed-op"] == "file-bug"
    assert actions[0]["op"] == "file-bug"
    s = summarise(["autopkgtest", "missingbuild"], skills, actions)
    assert s["op"] == "file-bug"
    assert s["by-reason"] == {"autopkgtest": ["nothing-to-do"], "missingbuild": ["skip"]}


def test_no_removal_proposed_leaves_other_bugs_alone():
    from pmtriage_lib.reduce import apply_removal_precedence

    skills = ["investigate-debian-removal", "investigate-ftbfs"]
    actions = [{"op": "nothing-to-do"}, {"op": "file-bug"}]
    assert apply_removal_precedence(skills, actions) == 0
    assert actions[1]["op"] == "file-bug"


def test_removal_is_reported_separately_from_linked_bug():
    s = summarise(
        ["missingbuild"],
        ["investigate-debian-removal", "investigate-ftbfs"],
        [{"op": "file-bug"}, {"op": "skip"}],
    )
    assert s["debian-removal"] == ["file-bug"]
    assert "linked-bug" not in s


def test_build_skill_answers_no_binaries():
    s = summarise(
        ["autopkgtest", "no-binaries"],
        ["investigate-autopkgtest", "investigate-ftbfs"],
        [{"op": "nothing-to-do"}, {"op": "file-bug"}],
    )
    assert s["by-reason"]["no-binaries"] == ["file-bug"]
    assert s["complete"] is True and "unaddressed" not in s


def test_autopkgtest_following_build_is_addressed_not_triaged():
    s = summarise(
        ["autopkgtest", "no-binaries"],
        ["investigate-ftbfs"],
        [{"op": "file-bug"}],
        follows_build=True,
    )
    assert s["by-reason"] == {"autopkgtest": ["follows-build"], "no-binaries": ["file-bug"]}
    assert "unaddressed" not in s
