"""The bug-coverage interpretation point and its alpha heuristic (tickets 02, 04)."""

import datetime

import pytest
from pydantic import ValidationError

from pmtriage.lp_read import Bug, BugTask
from pmtriage.points import bug_coverage
from pmtriage.points.bug_coverage import BugCoverageAnswer, BugCoverageInput, Problem

UTC = datetime.timezone.utc
START = datetime.datetime(2026, 11, 2, 11, 12, tzinfo=UTC)
BEFORE = START - datetime.timedelta(days=200)
AFTER = START + datetime.timedelta(days=1)


def bug(created=BEFORE, tags=(), title="eclib breaks things", description="", tasks=None):
    return Bug(
        id=2100000,
        title=title,
        description=description,
        tags=list(tags),
        created=created,
        tasks=tasks
        if tasks is not None
        else [BugTask(target="eclib (Ubuntu)", package="eclib", series=None, status="New")],
    )


def ask(b, case="leftover-binary"):
    return bug_coverage.heuristic(
        BugCoverageInput(
            problem=Problem(
                case=case, source="eclib", version="20260707-4", architectures=["amd64"]
            ),
            bug=b,
            blockage_start=START,
            devel_series="tenacious",
        )
    ).verdict


def test_old_bug_with_no_devel_task_and_no_version_mention_does_not_cover():
    assert ask(bug(tags=["leftover-binary"])) == "does-not-cover"


def test_rule_one_needs_all_three_conditions():
    devel_task = BugTask(
        target="eclib (Ubuntu Tenacious)", package="eclib", series="tenacious", status="New"
    )
    assert ask(bug(tasks=[devel_task])) == "unsure"
    assert ask(bug(description="seen with 20260707-4 in proposed")) == "unsure"
    assert ask(bug(title="eclib 20260707-4 leftover")) == "unsure"
    assert ask(bug(created=AFTER)) == "unsure"


def test_a_task_on_an_older_series_does_not_stop_rule_one():
    old = BugTask(
        target="eclib (Ubuntu Questing)", package="eclib", series="questing", status="New"
    )
    assert ask(bug(tasks=[old])) == "does-not-cover"


def test_bug_with_the_case_tag_covers():
    assert ask(bug(created=AFTER, tags=["update-excuse", "leftover-binary"])) == "covers"


def test_bug_filed_on_an_earlier_upload_of_the_same_blockage_still_covers():
    earlier_in_blockage = START + datetime.timedelta(hours=1)
    assert ask(bug(created=earlier_in_blockage, tags=["leftover-binary"])) == "covers"


def test_nbs_alone_is_unsure_for_leftover_binary():
    assert ask(bug(created=AFTER, tags=["update-excuse", "nbs"])) == "unsure"


def test_linked_bug_without_the_case_tag_is_unsure():
    assert ask(bug(created=AFTER, tags=["update-excuse"])) == "unsure"


def test_another_case_tag_is_unsure():
    assert ask(bug(created=AFTER, tags=["ftbfs"])) == "unsure"


def test_the_heuristic_has_a_version():
    assert bug_coverage.HEURISTIC_VERSION


def test_answer_refuses_unknown_verdicts_and_keys():
    with pytest.raises(ValidationError):
        BugCoverageAnswer(verdict="maybe")
    with pytest.raises(ValidationError):
        BugCoverageAnswer.model_validate({"verdict": "covers", "why": "tag"})


def test_a_devel_task_counts_only_if_open_and_on_this_source():
    other = BugTask(
        target="rust-coreutils (Ubuntu Tenacious)",
        package="rust-coreutils",
        series="tenacious",
        status="New",
    )
    closed = BugTask(
        target="eclib (Ubuntu Tenacious)", package="eclib", series="tenacious", status="Invalid"
    )
    assert ask(bug(tasks=[other])) == "does-not-cover"
    assert ask(bug(tasks=[closed])) == "does-not-cover"


def ask_version(text, version="20260707-4"):
    b = bug(description=text)
    return bug_coverage.heuristic(
        BugCoverageInput(
            problem=Problem(
                case="leftover-binary", source="eclib", version=version, architectures=["amd64"]
            ),
            bug=b,
            blockage_start=START,
            devel_series="tenacious",
        )
    ).verdict


def test_a_version_mention_is_the_whole_version():
    assert ask_version("fails with 1.2-10", version="1.2-1") == "does-not-cover"
    assert ask_version("fails with 11.2-1", version="1.2-1") == "does-not-cover"
    assert ask_version("fails with 1.2-1.", version="1.2-1") == "unsure"
    assert ask_version("eclib_1.2-1_amd64.deb", version="1.2-1") == "unsure"
    assert ask_version("(1.2-1)", version="1.2-1") == "unsure"
    assert ask_version("eclib_1.2-1.dsc", version="1.2-1") == "unsure"
    assert ask_version("eclib_1.2-1.debian.tar.xz", version="1.2-1") == "unsure"
    assert ask_version("fails with 1.2-1.1", version="1.2-1") == "does-not-cover"


def test_a_version_with_an_epoch_is_mentioned_with_or_without_it():
    assert ask_version("seen in 3.12-1ubuntu2", version="1:3.12-1ubuntu2") == "unsure"
    assert ask_version("seen in 1:3.12-1ubuntu2", version="1:3.12-1ubuntu2") == "unsure"
    assert ask_version("seen in 2:3.12-1ubuntu2", version="1:3.12-1ubuntu2") == "does-not-cover"


def ask_about(b, case, subject):
    return bug_coverage.heuristic(
        BugCoverageInput(
            problem=Problem(
                case=case,
                source="eclib",
                version="20260707-4",
                architectures=["amd64"],
                subject=subject,
            ),
            bug=b,
            blockage_start=START,
            devel_series="tenacious",
        )
    ).verdict


@pytest.mark.parametrize(
    "case, title, subject, verdict",
    [
        # A human MIR bug for A, with a task on the package, and a new
        # requirement for B: B is not held back (review of slice 13a).
        ("mir-requirement", "[MIR] python-invoke", "python-bcrypt", "does-not-cover"),
        ("mir-requirement", "[MIR] python-invoke", "python-invoke", "unsure"),
        # Not parsed for sure: a wrong does-not-cover files a duplicate.
        ("mir-requirement", "[MIR] python-invoke, python-bcrypt", "python-bcrypt", "unsure"),
        ("mir-requirement", "python-invoke needs a MIR", "python-bcrypt", "unsure"),
        (
            "allowlist-needed",
            "tcl9.1 is not built on i386, needed by eclib",
            "glew/i386",
            "does-not-cover",
        ),
        (
            "allowlist-needed",
            "eclib should stop using tcl9.1 on i386",
            "glew/i386",
            "does-not-cover",
        ),
        (
            "allowlist-needed",
            "tcl9.1 is not built on i386, needed by eclib",
            "tcl9.1/i386",
            "unsure",
        ),
    ],
)
def test_a_bug_positively_about_another_subject_does_not_cover(case, title, subject, verdict):
    assert ask_about(bug(created=AFTER, title=title), case, subject) == verdict


MIR_TAG = ["mir-requirement"]


def test_an_old_bug_for_the_same_subject_is_not_dismissed_by_age():
    """A subject spans blockage starts (review of slice 13b)."""
    old = bug(created=BEFORE, title="[MIR] python-invoke", tags=MIR_TAG)
    assert ask_about(old, "mir-requirement", "python-invoke") == "covers"


def test_a_bug_whose_subject_is_not_read_stays_unsure_whatever_its_tag_or_age():
    title = "[MIR] python-invoke, python-bcrypt"
    recent = bug(created=AFTER, title=title, tags=MIR_TAG)
    old = bug(created=BEFORE, title=title)
    assert ask_about(recent, "mir-requirement", "python-bcrypt") == "unsure"
    assert ask_about(old, "mir-requirement", "python-bcrypt") == "unsure"
