"""Case ``mir-requirement`` (slice 13): a binary of the package in main
depends on a binary in universe (tickets 01, 04, 05)."""

import datetime

import pytest

from pmtriage import teams
from pmtriage.cases import mir_requirement
from pmtriage.facts import ComponentMismatch
from pmtriage.lp_read import Bug, BugTask
from pmtriage.proposals import TaskProposal

from .fakes import UTC, FakeReader, package_facts, pub

MAPPING = teams.TeamMapping(
    teams={
        "foundations-bugs": ["python3-defaults", "mod-wsgi"],
        "debcrafters-packages": ["paramiko", "mod-wsgi"],
    }
)


def _facts(source="python3-defaults", version="3.14.8-1", needs=()):
    mismatches = [
        ComponentMismatch(binary=b, dependency=d, architectures=list(a)) for b, d, a in needs
    ]
    return package_facts(
        source, old_version="3.14.7-3", new_version=version, component_mismatches=mismatches
    )


PYTHON3_DEFAULTS = _facts(
    needs=[
        ("python3-all", "python3.15", ["amd64", "s390x"]),
        ("python3-all-dev", "python3.15-dev", ["amd64"]),
    ]
)


def _universe(*binaries, source="python3.15"):
    return {b: [pub("amd64", source, "3.15.2-1", pocket="Release")] for b in binaries}


def _reader(publications=None, components=None, bugs=(), failing=()):
    return FakeReader(
        publications=_universe("python3.15", "python3.15-dev")
        if publications is None
        else publications,
        components=components or {"python3.15": {"Release": "universe"}},
        bugs=bugs,
        failing=failing,
    )


def _evaluate(facts=PYTHON3_DEFAULTS, reader=None, team_mapping=MAPPING):
    [result] = mir_requirement.evaluate(
        facts, reader or _reader(), series="tenacious", team_mapping=team_mapping
    )
    return result


def test_two_binaries_needing_one_universe_source_give_one_bug_with_both_tasks():
    result = _evaluate()
    assert result.status == "matched"
    assert result.update is None
    p = result.proposal
    assert p.target == "ubuntu/+source/python3-defaults"
    assert p.title == "[MIR] python3.15"
    assert p.tags == ["tenacious", "update-excuse", "mir-requirement"]
    assert p.subscribers == ["ubuntu-mir"]
    assert p.assignee == "foundations-bugs"
    assert p.other_tasks == [
        TaskProposal(target="ubuntu/+source/python3.15", status="Incomplete", assignee=None)
    ]
    # The binaries to promote, and the excuse lines it was read from, one
    # line per (binary, dependency) with its architectures.
    assert "python3.15, python3.15-dev" in p.body
    assert "- python3-all depends on python3.15 (amd64, s390x)\n" in p.body
    assert "- python3-all-dev depends on python3.15-dev (amd64)\n" in p.body
    assert "cannot depend on" not in p.body
    assert result.condition.dependency_source == "python3.15"
    assert result.condition.architectures() == ["amd64", "s390x"]


PARAMIKO = _facts(
    "paramiko", "5.0.0-1", needs=[("python3-paramiko", "python3-invoke", ["amd64", "arm64"])]
)
CREATED = datetime.datetime(2025, 6, 1, tzinfo=UTC)


def _task(package, status):
    return BugTask(target=f"{package} (Ubuntu)", package=package, series=None, status=status)


def _mir_bug(bug_id, *tasks, title="[MIR] python-invoke (paramiko dependency)", tags=()):
    return Bug(
        id=bug_id,
        title=title,
        description="",
        tags=list(tags),
        created=CREATED,
        tasks=[_task(p, s) for p, s in tasks],
    )


def _paramiko(*bugs, failing=(), team_mapping=MAPPING):
    reader = _reader(
        publications=_universe("python3-invoke", source="python-invoke"),
        components={"python-invoke": {"Release": "universe"}},
        bugs=bugs,
        failing=failing,
    )
    return _evaluate(PARAMIKO, reader, team_mapping=team_mapping)


def test_an_open_mir_bug_without_the_package_gets_the_task_the_tags_and_a_comment():
    bug = _mir_bug(2138736, ("python-invoke", "In Progress"), tags=["tenacious"])
    result = _paramiko(bug)
    assert (result.status, result.proposal) == ("matched", None)
    u = result.update
    assert u.bug == 2138736
    assert u.add_task == TaskProposal(
        target="ubuntu/+source/paramiko", assignee="debcrafters-packages"
    )
    assert u.add_tags == ["update-excuse"]  # tenacious it has; never the case tag
    assert u.subscribers == []
    assert u.comment == (
        "paramiko 5.0.0-1 in tenacious-proposed now needs python-invoke in main: "
        "python3-paramiko depends on python3-invoke (proposed-migration excuse)."
    )


def test_an_open_task_for_the_package_on_the_mir_bug_covers_it():
    bug = _mir_bug(2138736, ("python-invoke", "In Progress"), ("paramiko", "New"))
    result = _paramiko(bug)
    assert (result.status, result.bug, result.update, result.proposal) == (
        "covered",
        2138736,
        None,
        None,
    )


def test_a_closed_task_for_the_package_on_the_mir_bug_is_report_only():
    bug = _mir_bug(2138736, ("python-invoke", "In Progress"), ("paramiko", "Won't Fix"))
    result = _paramiko(bug)
    assert (result.status, result.bug, result.update) == ("task-closed", 2138736, None)


def test_a_closed_mir_bug_does_not_count():
    result = _paramiko(_mir_bug(2000001, ("python-invoke", "Fix Released")))
    assert result.status == "matched"
    assert result.proposal.title == "[MIR] python-invoke"


def test_an_open_bug_not_titled_mir_does_not_count():
    other = _mir_bug(2000002, ("python-invoke", "New"), title="python-invoke: mirror of docs")
    assert _paramiko(other).proposal is not None


def test_the_mir_title_is_matched_whatever_its_case_and_leading_spaces():
    bug = _mir_bug(2000003, ("python-invoke", "New"), title="  [mir] python-invoke")
    assert _paramiko(bug).update.bug == 2000003


@pytest.mark.parametrize(
    ("bugs", "status", "bug"),
    [
        # An open task anywhere covers, the lowest number first.
        (
            [
                ((2000009, ("python-invoke", "New")), ()),
                ((2000008, ("python-invoke", "New"), ("paramiko", "Won't Fix")), ()),
                ((2000007, ("python-invoke", "New"), ("paramiko", "New")), ()),
                ((2000006, ("python-invoke", "New"), ("paramiko", "Confirmed")), ()),
            ],
            "covered",
            2000006,
        ),
        # Else a closed task.
        (
            [
                ((2000009, ("python-invoke", "New")), ()),
                ((2000008, ("python-invoke", "New"), ("paramiko", "Invalid")), ()),
            ],
            "task-closed",
            2000008,
        ),
        # Else several without the package: which one to edit is a guess.
        (
            [((2000009, ("python-invoke", "New")), ()), ((2000005, ("python-invoke", "New")), ())],
            "several-mir-bugs",
            None,
        ),
    ],
)
def test_several_mir_bugs(bugs, status, bug):
    result = _paramiko(
        *[_mir_bug(i, *tasks, title=f"[MIR] python-invoke {i}") for (i, *tasks), _ in bugs]
    )
    assert (result.status, result.bug, result.update, result.proposal) == (status, bug, None, None)
    if status == "several-mir-bugs":
        assert "2000005" in result.detail and "2000009" in result.detail


DOTNET10 = _facts(
    "dotnet10",
    "10.0.115-10.0.15-0ubuntu1",
    needs=[
        ("dotnet-hostfxr-10.0", "dotnet-host-10.0", ["amd64"]),
        ("dotnet-hostfxr-10.0", "dotnet-host-11.0", ["amd64"]),
    ],
)


def _dotnet(components):
    reader = _reader(
        publications={
            **_universe("dotnet-host-10.0", source="dotnet10"),
            **_universe("dotnet-host-11.0", source="dotnet11"),
        },
        components=components,
    )
    return _evaluate(DOTNET10, reader)


def test_a_dependency_whose_source_is_in_main_is_report_only():
    result = _dotnet({"dotnet10": {"Release": "main"}, "dotnet11": {"Release": "main"}})
    assert (result.status, result.proposal, result.update) == ("source-in-main", None, None)
    assert "dotnet-host-10.0 (dotnet10)" in result.detail
    assert "dotnet-host-11.0 (dotnet11)" in result.detail


def test_a_source_in_main_is_named_beside_the_one_needing_a_mir():
    result = _dotnet({"dotnet10": {"Release": "main"}, "dotnet11": {"Release": "universe"}})
    assert result.status == "matched"
    assert result.proposal.title == "[MIR] dotnet11"
    assert [n.dependency for n in result.condition.needs] == ["dotnet-host-11.0"]
    assert "in main already: dotnet-host-10.0 (dotnet10)" in result.detail
    # Still blocking: the bug names it as another blocker (journal #31).
    assert result.set_aside == [
        "binaries in main depend on dotnet-host-10.0, in universe though their source "
        "dotnet10 is in main"
    ]
    assert result.blocker == "binaries in main depend on dotnet-host-11.0, of dotnet11 in universe"


def test_a_package_whose_sources_are_all_in_main_records_them_set_aside():
    result = _dotnet({"dotnet10": {"Release": "main"}, "dotnet11": {"Release": "main"}})
    assert len(result.set_aside) == 2 and "dotnet11 is in main" in result.set_aside[1]
    assert result.blocker is None  # named by what it set aside


def test_a_new_source_only_in_proposed_is_judged_by_its_proposed_component():
    result = _dotnet({"dotnet10": {"Proposed": "main"}, "dotnet11": {"Release": "main"}})
    assert result.status == "source-in-main"


def test_a_source_promoted_in_proposed_only_is_in_main():
    # Promoted, its new version not migrated yet: no MIR to ask for.
    result = _dotnet(
        {"dotnet10": {"Release": "main"}, "dotnet11": {"Release": "universe", "Proposed": "main"}}
    )
    assert result.status == "source-in-main"


def test_a_source_with_no_component_read_is_not_confirmed():
    result = _evaluate(reader=_reader(components={"python3.15": {}}))
    assert (result.status, result.proposal, result.update) == ("not-confirmed", None, None)
    assert "python3.15 (no component)" in result.detail


def test_several_sources_needing_a_mir_give_one_proposal_each_in_source_order():
    """One bug per dependency source (slice 13a): each its own result,
    keyed on its source, with the binaries that need it."""
    reader = _reader(
        publications={
            **_universe("dotnet-host-11.0", source="dotnet11"),
            **_universe("dotnet-host-10.0", source="dotnet10"),
        },
        components={"dotnet10": {"Release": "universe"}, "dotnet11": {"Release": "universe"}},
    )
    results = mir_requirement.evaluate(DOTNET10, reader, series="tenacious", team_mapping=MAPPING)
    assert [(r.status, r.proposal.title) for r in results] == [
        ("matched", "[MIR] dotnet10"),
        ("matched", "[MIR] dotnet11"),
    ]
    assert [r.condition.shared_key() for r in results] == ["dotnet10", "dotnet11"]
    assert [[n.dependency for n in r.condition.needs] for r in results] == [
        ["dotnet-host-10.0"],
        ["dotnet-host-11.0"],
    ]
    assert [r.join.shared_key for r in results] == ["dotnet10", "dotnet11"]


@pytest.mark.parametrize(
    "publications, components, unconfirmed",
    [
        # python3.15-dev has no publication: its source is unknown.
        (_universe("python3.15"), None, "python3.15-dev (no publication)"),
        # python3.15-dev's source has no component read.
        (
            {**_universe("python3.15"), **_universe("python3.15-dev", source="python3.15-x")},
            {"python3.15": {"Release": "universe"}, "python3.15-x": {}},
            "python3.15-x (no component)",
        ),
    ],
)
def test_one_dependency_unconfirmed_beside_one_needing_a_mir_writes_nothing(
    publications, components, unconfirmed
):
    # It may be a second source needing a MIR: one bug for the first would
    # take the package's key, and the second could never be filed.
    result = _evaluate(reader=_reader(publications=publications, components=components))
    assert (result.status, result.proposal, result.update) == ("not-confirmed", None, None)
    assert unconfirmed in result.detail
    assert "needs in main: python3.15" in result.detail


@pytest.mark.parametrize(
    "components",
    [
        # dotnet10 in main beside dotnet11 unread: not "source in main".
        {"dotnet10": {"Release": "main"}, "dotnet11": {}},
        # Two sources in universe beside an unknown one: not "several".
        {"dotnet10": {"Release": "universe"}, "dotnet11": {"Release": "universe"}},
    ],
)
def test_an_unconfirmed_dependency_makes_the_package_not_confirmed_whatever_else(components):
    facts = _facts(
        "dotnet10",
        "10.0.115-10.0.15-0ubuntu1",
        needs=[
            ("dotnet-hostfxr-10.0", "dotnet-host-10.0", ["amd64"]),
            ("dotnet-hostfxr-10.0", "dotnet-host-11.0", ["amd64"]),
            ("dotnet-hostfxr-10.0", "dotnet-host-12.0", ["amd64"]),
        ],
    )
    reader = _reader(
        publications={
            **_universe("dotnet-host-10.0", source="dotnet10"),
            **_universe("dotnet-host-11.0", source="dotnet11"),
        },
        components=components,
    )
    result = _evaluate(facts, reader)
    assert (result.status, result.proposal) == ("not-confirmed", None)
    assert "dotnet-host-12.0 (no publication)" in result.detail


def test_a_dependency_with_no_publication_is_not_confirmed():
    reader = _reader(publications={})
    result = _evaluate(reader=reader)
    assert result.status == "not-confirmed"
    assert "python3.15" in result.detail


def test_an_excuse_with_no_mismatch_line_is_not_matched():
    assert _evaluate(_facts(needs=[])).status == "not-matched"
    old = package_facts("python3-defaults")  # a payload from before they were read
    assert _evaluate(old).status == "not-matched"


@pytest.mark.parametrize(
    ("source", "assignee", "subscribers"),
    [
        ("paramiko", "debcrafters-packages", []),
        ("mod-wsgi", None, ["debcrafters-packages", "foundations-bugs"]),
        ("hello", None, []),
    ],
)
def test_the_package_task_goes_to_its_one_team_else_its_teams_are_subscribed(
    source, assignee, subscribers
):
    facts = _facts(source, "1.0-1", needs=[("python3-x", "python3-invoke", ["amd64"])])
    reader = _reader(
        publications=_universe("python3-invoke", source="python-invoke"),
        components={"python-invoke": {"Release": "universe"}},
    )
    filing = _evaluate(facts, reader).proposal
    assert (filing.assignee, filing.subscribers) == (assignee, ["ubuntu-mir", *subscribers])
    reader.bugs[2138736] = _mir_bug(2138736, ("python-invoke", "New"))
    update = _evaluate(facts, reader).update
    assert (update.add_task.assignee, update.subscribers) == (assignee, subscribers)


def test_without_the_team_mapping_nothing_is_proposed():
    assert _evaluate(team_mapping=None).status == "lookup-failed"
    result = _paramiko(_mir_bug(2138736, ("python-invoke", "New")), team_mapping=None)
    assert (result.status, result.update) == ("lookup-failed", None)
    # Counted once on the run, as the writer's failed read.
    assert result.failed_lookups == []


@pytest.mark.parametrize(
    ("failing", "lookup"),
    [
        ("python3-invoke", "dependency-source"),
        ("component:python-invoke", "dependency-component"),
        ("search:python-invoke", "mir-search"),
        ("bug:2138736", "mir-bug"),
    ],
)
def test_every_read_the_decision_needs_failing_is_lookup_failed(failing, lookup):
    result = _paramiko(_mir_bug(2138736, ("python-invoke", "New")), failing=[failing])
    assert (result.status, result.failed_lookups) == ("lookup-failed", [lookup])
    assert (result.proposal, result.update) == (None, None)


def test_two_binaries_needing_the_same_universe_binary_give_one_proposal():
    facts = _facts(
        needs=[
            ("python3-all", "python3.15", ["amd64"]),
            ("python3-all-dbg", "python3.15", ["amd64"]),
        ]
    )
    result = _evaluate(facts)
    assert result.proposal.title == "[MIR] python3.15"
    assert [n.binary for n in result.condition.needs] == ["python3-all", "python3-all-dbg"]
    assert "Binaries of python3.15 needed in main: python3.15\n" in result.proposal.body


def test_a_confirmed_source_in_main_is_kept_beside_one_not_confirmed():
    # Kimi's and GPT's second review: no filing, but still a blocker the
    # package's other bugs name.
    result = _dotnet({"dotnet10": {"Release": "main"}, "dotnet11": {}})
    assert result.status == "not-confirmed"
    assert result.set_aside == [
        "binaries in main depend on dotnet-host-10.0, in universe though their source "
        "dotnet10 is in main"
    ]
