"""A bug that is not the only blocker (backlog, journal #31): when another
case matched the same package, whatever its outcome, or the case set some
excuse lines aside, the body says its remedy is one of the blockers and
names the others, without asking for them."""

import types

import pytest

from pmtriage import run
from pmtriage.cases import RuleResult
from pmtriage.texts import others

from .fakes import FakeWriteLaunchpad, live_like_reader
from .test_pipeline import _run
from .test_recovery_pipeline import _unattended

V = "1.0-1"
LEFTOVER = RuleResult(case="leftover-binary", status="matched", blocker="binaries left: libec14")


def test_alone_a_result_names_no_other_blocker():
    assert others.blockers(LEFTOVER, [LEFTOVER]) == []


@pytest.mark.parametrize(
    "status", ["not-matched", "lookup-failed", "not-confirmed", "not-on-architecture"]
)
def test_a_result_that_blocks_nothing_is_not_named(status):
    other = RuleResult(case="ftbfs", status=status, blocker="x")
    assert others.blockers(LEFTOVER, [LEFTOVER, other]) == []


def test_another_result_is_named_by_its_line_whatever_its_outcome():
    covered = RuleResult(case="ftbfs", status="covered", blocker="fails to build on amd64")
    assert others.blockers(LEFTOVER, [LEFTOVER, covered]) == ["fails to build on amd64 (ftbfs)"]
    assert others.blockers(covered, [LEFTOVER, covered]) == [
        "binaries left: libec14 (leftover-binary)"
    ]


def test_a_result_without_a_line_is_named_by_its_case_and_never_misread():
    unnamed = RuleResult(case="ftbfs", status="builder-failure")
    assert others.blockers(LEFTOVER, [LEFTOVER, unnamed]) == [
        "a blockage pmtriage recognises as ftbfs (ftbfs)"
    ]


def test_what_a_case_set_aside_is_named_on_its_own_bug_and_on_the_others():
    mir = RuleResult(
        case="mir-requirement", status="matched", blocker="needs dotnet11", set_aside=["in main"]
    )
    assert others.blockers(mir, [mir]) == ["in main (mir-requirement)"]
    assert others.blockers(LEFTOVER, [LEFTOVER, mir]) == [
        "needs dotnet11 (mir-requirement)",
        "in main (mir-requirement)",
    ]


@pytest.mark.parametrize("status", ["not-confirmed", "lookup-failed"])
def test_what_a_result_set_aside_is_named_whatever_its_own_status(status):
    unsure = RuleResult(case="mir-requirement", status=status, set_aside=["in main"])
    assert others.blockers(LEFTOVER, [LEFTOVER, unsure]) == ["in main (mir-requirement)"]


def test_a_result_with_only_lines_set_aside_is_named_by_them_alone():
    in_main = RuleResult(case="mir-requirement", status="source-in-main", set_aside=["in main"])
    assert others.blockers(LEFTOVER, [LEFTOVER, in_main]) == ["in main (mir-requirement)"]


def test_a_line_several_results_share_is_named_once():
    first = RuleResult(case="mir-requirement", status="matched", blocker="a", set_aside=["s"])
    second = RuleResult(case="mir-requirement", status="matched", blocker="b", set_aside=["s"])
    assert others.blockers(first, [first, second]) == [
        "s (mir-requirement)",
        "b (mir-requirement)",
    ]


def test_the_paragraph_names_the_package_and_asks_nothing():
    text = others.paragraph("eclib", V, ["fails to build on amd64 (ftbfs)"])
    assert text == (
        "This is one of the things blocking eclib 1.0-1; proposed-migration also reports:\n"
        "- fails to build on amd64 (ftbfs)\n"
    )


def _with_ftbfs_on(monkeypatch, source):
    """The real cases, and an ftbfs result beside them for ``source``."""

    def evaluate(facts, reader, **kwargs):
        if facts.source != source:
            return [RuleResult(case="ftbfs", status="not-matched")]
        return [RuleResult(case="ftbfs", status="builder-failure", blocker="fails on riscv64")]

    fake = types.SimpleNamespace(CASE="ftbfs", evaluate=evaluate)
    monkeypatch.setattr(run, "CASES", [*run.CASES, fake])


def test_a_filed_body_names_the_other_blockers_of_its_package(tmp_path, monkeypatch):
    _with_ftbfs_on(monkeypatch, "eclib")
    lp = FakeWriteLaunchpad()

    _run(tmp_path, live_like_reader(), writer=_unattended(tmp_path, lp))

    bodies = {b.title.split()[0]: b.description for b in lp.bugs_created}
    assert bodies["eclib"].endswith(
        "This is one of the things blocking eclib 20260707-4; "
        "proposed-migration also reports:\n"
        "- fails on riscv64 (ftbfs)\n"
    )
    assert "one of the things blocking" not in bodies["brial"]


def test_no_body_asks_as_if_its_remedy_were_enough(tmp_path):
    lp = FakeWriteLaunchpad()
    _run(tmp_path, live_like_reader(), writer=_unattended(tmp_path, lp))
    for bug in lp.bugs_created:
        assert "so that proposed-migration can advance" not in bug.description
