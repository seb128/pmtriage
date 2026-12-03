"""A bug that is not the only blocker (backlog, journal #31): when another
case matched the same package, whatever its outcome, or the case set some
excuse lines aside, the body says its remedy is one of the blockers and
names the others, without asking for them."""

import types

import pytest

from pmtriage import run
from pmtriage.cases import RuleResult, SetAside
from pmtriage.cases.ftbfs import FailedArchitecture, FtbfsCondition
from pmtriage.cases.leftover_binary import Leftover, LeftoverCondition
from pmtriage.cases.mir_requirement import MirRequirementCondition
from pmtriage.facts import ComponentMismatch
from pmtriage.texts import others

from .fakes import FakeWriteLaunchpad, live_like_reader
from .test_pipeline import _run
from .test_recovery_pipeline import _unattended

V = "1.0-1"


def _ftbfs(*arches, status="matched"):
    failed = [FailedArchitecture(architecture=a, build_log_url="u", log=None) for a in arches]
    condition = FtbfsCondition(new_version=V, kind="regression", failed=failed)
    return RuleResult(case="ftbfs", status=status, condition=condition if arches else None)


def _leftover():
    condition = LeftoverCondition(
        new_version=V,
        leftovers=[
            Leftover(
                binary="libec14",
                source_version="0.9-1",
                binary_version="0.9-1",
                architectures=["amd64"],
            )
        ],
    )
    return RuleResult(case="leftover-binary", status="matched", condition=condition)


def _mir(dependency_source, *dependencies, set_aside=()):
    needs = [
        ComponentMismatch(binary="b", dependency=d, architectures=["amd64"])
        for d in dependencies
    ]
    condition = MirRequirementCondition(
        new_version=V, dependency_source=dependency_source, needs=needs
    )
    return RuleResult(
        case="mir-requirement", status="matched", condition=condition, set_aside=list(set_aside)
    )


def test_alone_a_result_names_no_other_blocker():
    leftover = _leftover()
    assert others.blockers(leftover, [leftover]) == []


@pytest.mark.parametrize("status", ["not-matched", "lookup-failed", "not-confirmed"])
def test_a_case_that_did_not_match_is_no_other_blocker(status):
    leftover = _leftover()
    assert others.blockers(leftover, [leftover, RuleResult(case="ftbfs", status=status)]) == []


def test_another_match_is_named_from_its_condition_whatever_its_outcome():
    leftover = _leftover()
    failing = _ftbfs("amd64", "arm64")
    assert others.blockers(leftover, [leftover, failing]) == [
        "fails to build on amd64, arm64 (ftbfs)"
    ]
    assert others.blockers(failing, [leftover, failing]) == [
        "binaries an earlier upload built, still published in -proposed: libec14 "
        "(leftover-binary)"
    ]


def test_a_report_only_result_without_a_condition_is_named_by_its_case():
    leftover = _leftover()
    builder = _ftbfs(status="builder-failure")
    assert others.blockers(leftover, [leftover, builder]) == ["fails to build (ftbfs)"]


def test_lines_the_case_set_aside_are_named_on_its_own_bug():
    # dotnet10 (journal #31): its own binaries in universe, their source in main.
    aside = SetAside(source="dotnet10", binaries=["dotnet-host-10.0", "dotnet-runtime-10.0"])
    mir = _mir("dotnet11", "dotnet-host-11.0", set_aside=[aside])
    assert others.blockers(mir, [mir]) == [
        "binaries in main depend on dotnet-host-10.0, dotnet-runtime-10.0, in universe "
        "though their source dotnet10 is in main (mir-requirement)"
    ]


def test_another_dependency_source_of_the_same_case_is_named_once():
    aside = SetAside(source="dotnet10", binaries=["dotnet-host-10.0"])
    first = _mir("dotnet11", "dotnet-host-11.0", set_aside=[aside])
    second = _mir("dotnet12", "dotnet-host-12.0", set_aside=[aside])
    assert others.blockers(first, [first, second]) == [
        "binaries in main depend on dotnet-host-10.0, in universe though their source "
        "dotnet10 is in main (mir-requirement)",
        "binaries in main depend on dotnet-host-12.0, of dotnet12 in universe (mir-requirement)",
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
        return [_ftbfs("riscv64").model_copy(update={"status": "builder-failure"})]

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
        "- fails to build on riscv64 (ftbfs)\n"
    )
    assert "one of the things blocking" not in bodies["brial"]


def test_no_body_asks_as_if_its_remedy_were_enough(tmp_path):
    lp = FakeWriteLaunchpad()
    _run(tmp_path, live_like_reader(), writer=_unattended(tmp_path, lp))
    for bug in lp.bugs_created:
        assert "so that proposed-migration can advance" not in bug.description
