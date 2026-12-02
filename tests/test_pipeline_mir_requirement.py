"""New MIR requirement through the pipeline (slice 13): every outcome in
the summary, the update path beside the filing path, dedupe on the
dependency across packages, and recovery of an ``update-other``."""

import datetime
import os
import re

import pytest

from pmtriage import run, summary, teams
from pmtriage.lp_read import Bug, BugTask

from .conftest import FIXTURES
from .fakes import (
    UTC,
    Crash,
    FakeReader,
    FakeWriteLaunchpad,
    ScriptedPrompter,
    _Person,
    close_on_record,
    pub,
    spub,
)
from .test_pipeline import NOW, _writer

EXCUSES = os.path.join(FIXTURES, "excuses_mir_requirement.yaml")
UPLOADED = datetime.datetime(2026, 11, 1, tzinfo=UTC)
AFTER = datetime.datetime(2026, 11, 5, tzinfo=UTC)
MAPPING = teams.TeamMapping(
    teams={
        "foundations-bugs": ["python3-defaults", "dotnet10"],
        "debcrafters-packages": ["paramiko", "libdata-optlist-perl", "libsub-exporter-perl"],
        "desktop-packages": ["libgweather"],
        "ubuntu-server": ["amavisd-new"],
    }
)
VERSIONS = {
    "python3-defaults": "3.14.8-1",
    "paramiko": "5.0.0-1",
    "libgweather": "4.6.0-5",
    "libdata-optlist-perl": "0.115-1",
    "libsub-exporter-perl": "0.992-1",
    "dotnet10": "10.0.115-10.0.15-0ubuntu1",
    "amavisd-new": "1:2.15.0-2ubuntu1",
}
#: Universe binary -> its source.
BUILT_BY = {
    "python3.15": "python3.15",
    "python3.15-dev": "python3.15",
    "python3-invoke": "python-invoke",
    "gweather-locations": "gweather-locations",
    "libparams-someutil-perl": "libparams-someutil-perl",
    "dotnet-host-10.0": "dotnet10",
    "dotnet-host-11.0": "dotnet11",
    "libzmq-ffi-perl": "libzmq-ffi-perl",
}
PYTHON_INVOKE_MIR = 2138736
GWEATHER_MIR = 2174989


def _task(package, status="New"):
    return BugTask(target=f"{package} (Ubuntu)", package=package, series=None, status=status)


def _bug(bug_id, title, *tasks, created=AFTER, tags=()):
    return Bug(
        id=bug_id,
        title=title,
        description="",
        tags=list(tags),
        created=created,
        tasks=[_task(*t) for t in tasks],
    )


#: The tags pmtriage files its MIR bugs with: the read-back finds its case tag.
OWN_TAGS = ("tenacious", "update-excuse", "mir-requirement")

BUGS = [
    _bug(PYTHON_INVOKE_MIR, "[MIR] python-invoke (paramiko dependency)", ("python-invoke",)),
    _bug(GWEATHER_MIR, "[MIR] gweather-locations", ("gweather-locations",), ("libgweather",)),
    # Linked on the excuses, no case tag, filed since the blockage start.
    _bug(2190001, "paramiko: autopkgtest regression", ("paramiko",)),
    _bug(2190002, "amavisd-new: something else", ("amavisd-new",)),
]


def _reader(bugs=BUGS):
    return FakeReader(
        publications={b: [pub("amd64", s, "1-1", pocket="Release")] for b, s in BUILT_BY.items()},
        components={
            s: {"Release": "main" if s == "dotnet10" else "universe"}
            for s in set(BUILT_BY.values())
        },
        sources={s: [spub(v, UPLOADED)] for s, v in VERSIONS.items()},
        bugs=bugs,
    )


def _run(tmp_path, writer=None, reader=None, packages=None):
    writer = writer or _writer(tmp_path, mapping=MAPPING)
    run_id = run.run_pipeline(
        store=writer.store,
        reader=reader or _reader(),
        writer=writer,
        excuses_path=EXCUSES,
        packages=packages,
        now=lambda: NOW,
    )
    return writer.store, run_id


def _cases(store, run_id):
    return {c.source: c for c in summary.load(store, run_id).cases if c.case == "mir-requirement"}


def test_every_package_gets_its_mir_outcome_in_a_dry_run(tmp_path):
    store, run_id = _run(tmp_path)
    cases = _cases(store, run_id)
    assert {s: (c.outcome, c.reason, c.bug) for s, c in cases.items()} == {
        "python3-defaults": ("would-file", "dry-run", None),
        # The linked, untagged bug is not asked about: the MIR bug is edited.
        "paramiko": ("would-update", "dry-run", PYTHON_INVOKE_MIR),
        "libgweather": ("covered", "mir-bug", GWEATHER_MIR),
        "libdata-optlist-perl": ("would-file", "dry-run", None),
        # As in a live run: one bug per dependency, the first package's,
        # joined by update-own; it has no number in a dry run (slice 13a).
        "libsub-exporter-perl": ("would-update", "dry-run", None),
        "dotnet10": ("would-file", "dry-run", None),
        # A new filing still goes through "is it already reported".
        "amavisd-new": ("report-only", "unsure-coverage", 2190002),
    }
    assert cases["dotnet10"].proposal.title == "[MIR] dotnet11"
    assert "in main already: dotnet-host-10.0 (dotnet10)" in cases["dotnet10"].detail
    assert cases["paramiko"].update.add_task.target == "ubuntu/+source/paramiko"


def test_the_summary_shows_both_tasks_and_the_edits_of_an_update(tmp_path):
    store, run_id = _run(tmp_path)
    text = summary.render(summary.load(store, run_id))
    assert "[MIR] python3.15" in text
    assert "also affects: ubuntu/+source/python3.15, set Incomplete, unassigned" in text
    assert f"would update LP: #{PYTHON_INVOKE_MIR}" in text
    assert "add a task on paramiko" in text
    assert "add tags tenacious update-excuse" in text
    assert "comment 'paramiko 5.0.0-1 in tenacious-proposed now needs python-invoke" in text


def test_the_summary_counts_would_updates_apart_and_lists_no_search_it_did_not_make(tmp_path):
    store, run_id = _run(tmp_path)
    text = summary.render(summary.load(store, run_id))
    assert "; would-file 3 new, 0 still pending; would-update 2 new, 0 still pending" in text
    start = text.index("would-update (LP: #2138736")
    paramiko = re.split(r"\n  (?! )", text[start:])[0]  # up to the next entry
    # The update path makes no candidate-bug search (ticket 04).
    assert "candidate bugs" not in paramiko
    assert "blockage start" in paramiko
    # Nor does a package held by pmtriage's own record (ticket 04).
    start = text.index("would-update (dry-run, new): libsub-exporter-perl")
    held = re.split(r"\n  (?! )", text[start:])[0]
    assert "candidate bugs" not in held
    assert "blockage start" in held
    assert "would join the bug this run's would-file for libparams-someutil-perl" in held


def test_a_package_held_by_another_ones_mir_bug_makes_no_candidate_search(tmp_path):
    reader = _reader()
    store, run_id = _run(tmp_path, reader=reader)
    assert _cases(store, run_id)["libsub-exporter-perl"].outcome == "would-update"
    searched = {c[1] for c in reader.calls if c[0] == "search"}
    assert "libdata-optlist-perl" in searched  # the first package's coverage
    assert "libsub-exporter-perl" not in searched


def test_would_files_and_would_updates_are_new_then_still_pending(tmp_path):
    store, first = _run(tmp_path)
    store, second = _run(tmp_path)
    assert _cases(store, first)["paramiko"].pending == "new"
    assert _cases(store, second)["paramiko"].pending == "still pending"
    assert _cases(store, second)["python3-defaults"].pending == "still pending"


AUTOMATIC = """
schema-version = 1

[cases.mir-requirement]
scope = "all"
wait  = "0h"
file         = { mode = "automatic", cap = 10 }
update-own   = { mode = "automatic", cap = 10 }
update-other = { mode = "automatic", cap = 10 }
"""

#: A row with no ``file`` or ``update-other``: only a join is due.
ONLY_UPDATE_OWN = "\n".join(
    line for line in AUTOMATIC.splitlines() if not line.startswith(("file", "update-other"))
)


def _unattended(tmp_path, lp, policy=AUTOMATIC, **kwargs):
    path = tmp_path / "policy.toml"
    path.write_text(policy)
    return _writer(
        tmp_path,
        policy_path=str(path),
        mode="unattended",
        mapping=MAPPING,
        connect=lambda: lp,
        **kwargs,
    )


def _human_mir_bug(lp):
    lp._next_bug = PYTHON_INVOKE_MIR
    bug = lp.add_bug(
        "python-invoke",
        created=UPLOADED,
        owner=_Person("~mir-reviewer"),
        title="[MIR] python-invoke (paramiko dependency)",
    )
    lp._next_bug = 3000001
    return bug


def test_two_packages_needing_one_dependency_file_one_bug_in_one_run(tmp_path):
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    store, run_id = _run(tmp_path, writer=_unattended(tmp_path, lp))
    cases = _cases(store, run_id)
    filed = [b for b in lp.bugs_created if b.title == "[MIR] libparams-someutil-perl"]
    assert len(filed) == 1
    assert (cases["libdata-optlist-perl"].outcome, cases["libdata-optlist-perl"].bug) == (
        "filed",
        filed[0].id,
    )
    # The second joins pmtriage's own bug by update-own (slice 13a).
    joined = cases["libsub-exporter-perl"]
    assert (joined.outcome, joined.reason, joined.bug) == ("updated", None, filed[0].id)
    assert filed[0].added == [
        "ubuntu/+source/libparams-someutil-perl",
        "ubuntu/+source/libsub-exporter-perl",
    ]
    assert filed[0].comments == [joined.update.comment]
    assert store.run(run_id).launchpad_writes == sum(
        c.outcome in ("filed", "updated") for c in summary.load(store, run_id).cases
    )


def test_an_update_is_a_launchpad_write_of_the_run(tmp_path):
    lp = FakeWriteLaunchpad()
    bug = _human_mir_bug(lp)
    store, run_id = _run(tmp_path, writer=_unattended(tmp_path, lp))
    assert _cases(store, run_id)["paramiko"].outcome == "updated"
    assert bug.added == ["ubuntu/+source/paramiko"]
    writes = sum(c.outcome in ("filed", "updated") for c in summary.load(store, run_id).cases)
    assert store.run(run_id).launchpad_writes == writes


def test_a_mir_bug_pmtriage_filed_in_an_earlier_run_is_its_own(tmp_path):
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    store, _ = _run(tmp_path, writer=_unattended(tmp_path, lp))
    [own] = [b for b in lp.bugs_created if b.title == "[MIR] libparams-someutil-perl"]
    # The next run's search finds it, with both packages' tasks.
    bugs = [
        *BUGS,
        _bug(
            own.id,
            own.title,
            ("libdata-optlist-perl",),
            ("libparams-someutil-perl",),
            ("libsub-exporter-perl",),
        ),
    ]
    store, run_id = _run(tmp_path, writer=_unattended(tmp_path, lp), reader=_reader(bugs))
    cases = _cases(store, run_id)
    assert (cases["libdata-optlist-perl"].outcome, cases["libdata-optlist-perl"].bug) == (
        "covered",
        own.id,
    )
    # Its task is on the bug the search found: covered, as by any MIR bug.
    assert (cases["libsub-exporter-perl"].reason, cases["libsub-exporter-perl"].bug) == (
        "mir-bug",
        own.id,
    )


def test_an_own_mir_bug_the_search_misses_holds_an_update_of_a_human_one(tmp_path):
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    store, _ = _run(tmp_path, writer=_unattended(tmp_path, lp))
    [own] = [b for b in lp.bugs_created if b.title == "[MIR] libparams-someutil-perl"]
    # Search lag: Launchpad lists a human's MIR bug on the dependency,
    # not the one pmtriage filed.
    human = _bug(2190009, "[MIR] libparams-someutil-perl", ("libparams-someutil-perl",))
    store, run_id = _run(
        tmp_path, writer=_unattended(tmp_path, lp), reader=_reader([*BUGS, human])
    )
    cases = _cases(store, run_id)
    # The package pmtriage filed for, and the one that joined its bug:
    # neither is added to the human's bug.
    assert (cases["libdata-optlist-perl"].outcome, cases["libdata-optlist-perl"].bug) == (
        "covered",
        own.id,
    )
    assert (cases["libsub-exporter-perl"].reason, cases["libsub-exporter-perl"].bug) == (
        "own-bug",
        own.id,
    )


def _first_package_filed(tmp_path, lp):
    """A run for the first package only: the second has not joined yet."""
    _human_mir_bug(lp)
    _run(tmp_path, writer=_unattended(tmp_path, lp), packages=["libdata-optlist-perl"])
    [own] = [b for b in lp.bugs_created if b.title == "[MIR] libparams-someutil-perl"]
    return own


@pytest.mark.parametrize("renamed", [False, True])
def test_a_person_closing_the_first_packages_task_does_not_hold_the_next(tmp_path, renamed):
    """Per-task read-back (slice 13a): the first package's task closed,
    the MIR still open, a later package joins; found by the search or not."""
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    title = "libparams-someutil-perl: needed by Perl modules" if renamed else own.title
    bugs = [
        *BUGS,
        _bug(
            own.id,
            title,
            ("libdata-optlist-perl", "Won't Fix"),
            ("libparams-someutil-perl", "New"),
            tags=OWN_TAGS,
        ),
    ]
    store, run_id = _run(tmp_path, writer=_unattended(tmp_path, lp), reader=_reader(bugs))
    cases = _cases(store, run_id)
    # From the record's read-back, whether the search finds the bug or not
    # (slice 18a): the bug is pmtriage's own.
    assert (cases["libdata-optlist-perl"].outcome, cases["libdata-optlist-perl"].reason) == (
        "report-only",
        "human-closed",
    )
    joined = cases["libsub-exporter-perl"]
    assert (joined.outcome, joined.bug) == ("updated", own.id)
    assert [b.title for b in lp.bugs_created].count("[MIR] libparams-someutil-perl") == 1


@pytest.mark.parametrize("renamed", [False, True])
def test_a_join_needs_only_the_update_own_write_kind(tmp_path, renamed):
    """The policy row is checked for the write the record leads to: a join
    is an update-own, whatever the case proposed before the record was
    read (a filing, or an update of the bug its search found)."""
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    title = "libparams-someutil-perl: needed by Perl modules" if renamed else own.title
    bugs = [
        *BUGS,
        _bug(
            own.id,
            title,
            ("libdata-optlist-perl", "New"),
            ("libparams-someutil-perl", "Incomplete"),
            tags=OWN_TAGS,
        ),
    ]
    store, run_id = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp, policy=ONLY_UPDATE_OWN),
        reader=_reader(bugs),
        packages=["libsub-exporter-perl"],
    )
    joined = _cases(store, run_id)["libsub-exporter-perl"]
    assert (joined.outcome, joined.reason, joined.bug) == ("updated", None, own.id)
    assert own.added[-1] == "ubuntu/+source/libsub-exporter-perl"


def test_a_result_that_joins_nothing_is_still_held_by_its_own_write_kind(tmp_path):
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    store, run_id = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp, policy=ONLY_UPDATE_OWN),
        packages=["python3-defaults", "paramiko"],
    )
    cases = _cases(store, run_id)
    assert {s: (c.outcome, c.reason) for s, c in cases.items()} == {
        "python3-defaults": ("report-only", "no-policy-row"),
        "paramiko": ("report-only", "no-policy-row"),
    }
    assert lp.bugs_created == []


@pytest.mark.parametrize("renamed", [False, True])
def test_a_closed_mir_task_on_an_own_bug_holds_the_next_package(tmp_path, renamed):
    """The MIR itself settled: a person decides what the next package
    gets, never a second bug, found by the search or not."""
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    title = "libparams-someutil-perl: needed by Perl modules" if renamed else own.title
    bugs = [
        *BUGS,
        _bug(
            own.id,
            title,
            ("libdata-optlist-perl", "New"),
            ("libparams-someutil-perl", "Won't Fix"),
            tags=OWN_TAGS,
        ),
    ]
    store, run_id = _run(tmp_path, writer=_unattended(tmp_path, lp), reader=_reader(bugs))
    case = _cases(store, run_id)["libsub-exporter-perl"]
    assert (case.outcome, case.reason, case.bug) == ("report-only", "shared-task-closed", own.id)
    assert [b.title for b in lp.bugs_created].count("[MIR] libparams-someutil-perl") == 1
    assert own.added == ["ubuntu/+source/libparams-someutil-perl"]
    # Each task on record is read back: the MIR's close is listed, on its
    # package.
    text = summary.render(summary.load(store, run_id))
    assert (
        "closed by a human (Won't Fix) on libparams-someutil-perl: "
        f"libdata-optlist-perl mir-requirement, LP: #{own.id}"
    ) in text


def test_a_crashed_update_is_finished_at_the_next_run_and_listed(tmp_path):
    lp = FakeWriteLaunchpad(fail={"comment": Crash()})
    bug = _human_mir_bug(lp)
    writer = _unattended(tmp_path, lp)
    try:
        _run(tmp_path, writer=writer)
    except Crash:
        pass
    lp._fail.clear()
    # A human added the package's task: the next evaluation finds it covered.
    reader = _reader(
        [
            _bug(
                PYTHON_INVOKE_MIR,
                "[MIR] python-invoke (paramiko dependency)",
                ("python-invoke",),
                ("paramiko",),
            ),
            *BUGS[1:],
        ]
    )
    store, run_id = _run(tmp_path, writer=_unattended(tmp_path, lp), reader=reader)
    assert len(bug.comments) == 1
    text = summary.render(summary.load(store, run_id))
    [line] = [x for x in text.splitlines() if "update-other for paramiko" in x]
    assert line.strip().startswith("finished: update-other for paramiko mir-requirement")
    assert line.endswith(f"LP: #{PYTHON_INVOKE_MIR}")


@pytest.mark.parametrize(
    ("answers", "outcome", "assessment"),
    [
        (["y"], "updated", "right"),
        (["n", "c", ""], "would-update", "wrong"),
    ],
)
def test_an_interactive_answer_on_an_update_is_an_annotation(
    tmp_path, monkeypatch, answers, outcome, assessment
):
    monkeypatch.setenv("LOGNAME", "sebastien")
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    prompter = ScriptedPrompter(answers)
    writer = _writer(
        tmp_path, mode="interactive", mapping=MAPPING, connect=lambda: lp, prompter=prompter
    )
    store, run_id = _run(tmp_path, writer=writer, packages=["paramiko"])
    [case] = [c for c in store.case_evaluations(run_id) if c.case == "mir-requirement"]
    assert case.outcome == outcome
    assert [(a.case_evaluation_id, a.assessment) for a in store.annotations(run_id)] == [
        (case.id, assessment)
    ]


def test_a_crashed_update_whose_task_a_person_closed_is_finished_and_listed(tmp_path):
    # A finished recovery with a reason is stored and the run goes on.
    lp = FakeWriteLaunchpad(fail={"comment": Crash()})
    bug = _human_mir_bug(lp)
    try:
        _run(tmp_path, writer=_unattended(tmp_path, lp))
    except Crash:
        pass
    lp._fail.clear()
    task = bug.task("ubuntu/+source/paramiko")
    task.status = "Won't Fix"
    task.lp_save()

    store, run_id = _run(tmp_path, writer=_unattended(tmp_path, lp))

    assert bug.comments == []
    text = summary.render(summary.load(store, run_id))
    [line] = [x for x in text.splitlines() if "update-other for paramiko" in x]
    assert line.strip().startswith("finished (task-closed): update-other for paramiko")


def test_a_crashed_filing_whose_task_a_person_closed_is_adopted_and_listed(tmp_path):
    lp = FakeWriteLaunchpad(fail_after={"createBug": Crash()})
    _human_mir_bug(lp)
    try:
        _run(tmp_path, writer=_unattended(tmp_path, lp))
    except Crash:
        pass
    lp._fail_after.clear()
    [filed] = lp.bugs_created
    filed.status = "Won't Fix"  # the task on the blocked package
    filed.lp_save()

    store, run_id = _run(tmp_path, writer=_unattended(tmp_path, lp))

    assert filed.subscribers == []
    text = summary.render(summary.load(store, run_id))
    [line] = [x for x in text.splitlines() if f"LP: #{filed.id}" in x and "intent" in x]
    assert line.strip().startswith("adopted (task-closed): ")


# --- several MIRs for one package (slice 13a) -------------------------------


def _two_mirs_reader(bugs=BUGS, host="universe"):
    """dotnet10 needs dotnet11 in main, and dotnet-host-10.0's source too
    while that is in universe (made up: built by dotnet10 itself, in main,
    in the live excuses)."""
    reader = _reader(bugs)
    reader.publications["dotnet-host-10.0"] = [
        pub("amd64", "dotnet-host", "1-1", pocket="Release")
    ]
    reader.components["dotnet-host"] = {"Release": host}
    return reader


def test_one_package_needing_two_mirs_files_two_bugs(tmp_path):
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    store, run_id = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp),
        reader=_two_mirs_reader(),
        packages=["dotnet10"],
    )
    rows = [c for c in summary.load(store, run_id).cases if c.case == "mir-requirement"]
    assert [(c.outcome, c.proposal.title) for c in rows] == [
        ("filed", "[MIR] dotnet-host"),
        ("filed", "[MIR] dotnet11"),
    ]
    assert sorted(b.title for b in lp.bugs_created) == ["[MIR] dotnet-host", "[MIR] dotnet11"]
    assert {o.key.shared for o in store.own_bugs_not_closed()} == {"dotnet-host", "dotnet11"}


def test_two_mirs_of_one_package_each_count_against_the_cap(tmp_path):
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    writer = _unattended(tmp_path, lp)
    # One filing short of the row's cap of 10.
    writer.counts[("mir-requirement", "file")] = 9
    store, run_id = _run(
        tmp_path,
        writer=writer,
        reader=_two_mirs_reader(),
        packages=["dotnet10"],
    )
    rows = [c for c in summary.load(store, run_id).cases if c.case == "mir-requirement"]
    assert [(c.outcome, c.reason, c.proposal.title) for c in rows] == [
        ("filed", None, "[MIR] dotnet-host"),
        ("would-file", "cap-exceeded", "[MIR] dotnet11"),
    ]
    assert [b.title for b in lp.bugs_created] == ["[MIR] dotnet-host"]


def test_the_mir_bug_for_one_dependency_does_not_cover_another(tmp_path):
    """pmtriage's own bugs are matched from the record, by key (ticket 04):
    its MIR bug for dotnet11, carrying the case tag on dotnet10, says
    nothing about dotnet-host."""
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    writer = _unattended(tmp_path, lp)
    _run(tmp_path, writer=writer, reader=_two_mirs_reader(host="main"), packages=["dotnet10"])
    [first] = lp.bugs_created
    listed = Bug(
        id=first.id,
        title=first.title,
        description="",
        tags=["tenacious", "update-excuse", "mir-requirement"],
        created=AFTER,
        tasks=[_task("dotnet10"), _task("dotnet11")],
    )

    store, run_id = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp),
        reader=_two_mirs_reader([*BUGS, listed]),
        packages=["dotnet10"],
    )

    rows = {
        c.proposal.title if c.proposal else c.bug: (c.outcome, c.reason)
        for c in summary.load(store, run_id).cases
        if c.case == "mir-requirement"
    }
    # dotnet11's: its search finds the bug, with an open task on dotnet10.
    assert rows == {"[MIR] dotnet-host": ("filed", None), first.id: ("covered", "mir-bug")}


def test_a_second_mir_proposed_later_is_new_beside_the_first_still_pending(tmp_path):
    store, _ = _run(tmp_path, reader=_two_mirs_reader(host="main"), packages=["dotnet10"])
    store, run_id = _run(tmp_path, reader=_two_mirs_reader(), packages=["dotnet10"])
    rows = [c for c in summary.load(store, run_id).cases if c.case == "mir-requirement"]
    assert [(c.proposal.title, c.pending) for c in rows] == [
        ("[MIR] dotnet-host", "new"),
        ("[MIR] dotnet11", "still pending"),
    ]


def test_each_mir_of_one_package_is_asked_and_annotated_on_its_own(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGNAME", "sebastien")
    lp = FakeWriteLaunchpad()
    _human_mir_bug(lp)
    prompter = ScriptedPrompter(["y", "y"])
    writer = _writer(
        tmp_path, mode="interactive", mapping=MAPPING, connect=lambda: lp, prompter=prompter
    )
    store, run_id = _run(tmp_path, writer=writer, reader=_two_mirs_reader(), packages=["dotnet10"])
    cases = [c for c in store.case_evaluations(run_id) if c.case == "mir-requirement"]
    assert [c.outcome for c in cases] == ["filed", "filed"]
    assert [(a.case_evaluation_id, a.assessment) for a in store.annotations(run_id)] == [
        (cases[0].id, "right"),
        (cases[1].id, "right"),
    ]
    assert sorted(b.title for b in lp.bugs_created) == ["[MIR] dotnet-host", "[MIR] dotnet11"]


def test_a_joined_package_whose_task_is_gone_is_listed_on_its_package(tmp_path):
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    _run(tmp_path, writer=_unattended(tmp_path, lp), packages=["libsub-exporter-perl"])
    assert own.added[-1] == "ubuntu/+source/libsub-exporter-perl"
    # A person deleted the joined package's task; the filed one is open.
    bugs = [
        *BUGS,
        _bug(
            own.id,
            own.title,
            ("libdata-optlist-perl", "New"),
            ("libparams-someutil-perl", "Incomplete"),
            tags=OWN_TAGS,
        ),
    ]
    store, run_id = _run(
        tmp_path, writer=_unattended(tmp_path, lp), reader=_reader(bugs), packages=["amavisd-new"]
    )
    text = summary.render(summary.load(store, run_id))
    assert (
        f"no task on libsub-exporter-perl any more: libdata-optlist-perl mir-requirement, "
        f"LP: #{own.id}"
    ) in text


def test_a_human_mir_bug_for_one_dependency_does_not_hold_back_another(tmp_path):
    """Review of slice 13a: a person's MIR bug for dotnet11, with a task
    on dotnet10 and tagged update-excuse, is a candidate for dotnet-host
    too; its title names another subject, so it does not cover."""
    human = _bug(
        2190003,
        "[MIR] dotnet11",
        ("dotnet11",),
        ("dotnet10",),
        tags=("update-excuse",),
    )
    store, run_id = _run(tmp_path, reader=_two_mirs_reader([*BUGS, human]), packages=["dotnet10"])
    rows = {
        c.proposal.title if c.proposal else c.bug: (c.outcome, c.reason)
        for c in summary.load(store, run_id).cases
        if c.case == "mir-requirement"
    }
    assert rows == {
        "[MIR] dotnet-host": ("would-file", "dry-run"),
        2190003: ("covered", "mir-bug"),
    }


# Slice 18a: a later blockage on an open shared bug reopens its task.

REUPLOADED = datetime.datetime(2026, 11, 15, tzinfo=UTC)


def _closed_by_pmtriage(tmp_path, lp, own, package="libdata-optlist-perl"):
    """pmtriage closed ``package``'s task; the MIR stays open."""
    own.task(f"ubuntu/+source/{package}").hold("Fix Released")
    close_on_record(_writer(tmp_path).store, own.id, package)


def _reblocked_reader(own, status="Fix Released", tags=OWN_TAGS):
    """The first package blocked again: a later upload, a new blockage."""
    reader = _reader(
        [
            *BUGS,
            _bug(
                own.id,
                own.title,
                ("libdata-optlist-perl", status),
                ("libparams-someutil-perl", "Incomplete"),
                tags=tags,
            ),
        ]
    )
    reader.sources["libdata-optlist-perl"] = [spub(VERSIONS["libdata-optlist-perl"], REUPLOADED)]
    return reader


def test_a_later_blockage_reopens_the_packages_task_on_the_open_shared_bug_once(tmp_path):
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    _closed_by_pmtriage(tmp_path, lp, own)

    store, run_id = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp),
        reader=_reblocked_reader(own),
        packages=["libdata-optlist-perl"],
    )

    case = _cases(store, run_id)["libdata-optlist-perl"]
    assert (case.outcome, case.reason, case.bug) == ("updated", None, own.id)
    assert own.task("ubuntu/+source/libdata-optlist-perl").status == "New"
    assert own.comments[-1] == case.update.comment
    assert "libdata-optlist-perl 0.115-1" in own.comments[-1]
    [task] = [t for t in store.own_bug(own.id).tasks if t.package == "libdata-optlist-perl"]
    assert (task.blockage_start, task.closed_at) == (REUPLOADED, None)
    # The run read the task closed by pmtriage: its summary says so, not a
    # person's close, after the reopen as before.
    text = summary.render(summary.load(store, run_id))
    assert "closed by a human" not in text

    # The next run: the task is open again, for this blockage; the search
    # finds it covered, as any open task on a MIR bug.
    store, again = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp),
        reader=_reblocked_reader(own, status="New"),
        packages=["libdata-optlist-perl"],
    )
    case = _cases(store, again)["libdata-optlist-perl"]
    assert (case.outcome, case.reason, case.bug) == ("covered", "mir-bug", own.id)
    assert own.comments.count(own.comments[-1]) == 1


def test_a_later_blockage_reopens_nothing_on_a_bug_whose_case_tag_was_removed(tmp_path):
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    _closed_by_pmtriage(tmp_path, lp, own)
    comments = list(own.comments)

    store, run_id = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp),
        reader=_reblocked_reader(own, tags=("tenacious", "update-excuse")),
        packages=["libdata-optlist-perl"],
    )

    case = _cases(store, run_id)["libdata-optlist-perl"]
    assert (case.outcome, case.reason, case.bug) == ("report-only", "management-ended", own.id)
    assert own.task("ubuntu/+source/libdata-optlist-perl").status == "Fix Released"
    assert own.comments == comments


def test_a_reopen_with_a_new_version_is_the_runs_only_comment(tmp_path):
    """The reopen's comment names the new upload: the condition comment of
    the same run, on the filing package's task, says nothing more."""
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    _closed_by_pmtriage(tmp_path, lp, own)
    excuses = tmp_path / "excuses.yaml"
    excuses.write_text(
        open(EXCUSES).read().replace("new-version: 0.115-1", "new-version: 0.116-1")
    )
    reader = _reblocked_reader(own)
    reader.sources["libdata-optlist-perl"] = [spub("0.116-1", REUPLOADED)]
    before = len(own.comments)

    writer = _unattended(tmp_path, lp)
    run_id = run.run_pipeline(
        store=writer.store,
        reader=reader,
        writer=writer,
        excuses_path=str(excuses),
        packages=["libdata-optlist-perl"],
        now=lambda: NOW,
    )

    case = _cases(writer.store, run_id)["libdata-optlist-perl"]
    assert (case.outcome, case.reason) == ("updated", None)
    assert "0.116-1" in own.comments[-1]
    assert len(own.comments) == before + 1
    assert writer.store.comment_evaluations(run_id) == []

    # Nor the next run's: the reopen described this condition.
    writer = _unattended(tmp_path, lp)
    again = run.run_pipeline(
        store=writer.store,
        reader=_reblocked_reader(own, status="New"),
        writer=writer,
        excuses_path=str(excuses),
        packages=["libdata-optlist-perl"],
        now=lambda: NOW,
    )
    assert writer.store.comment_evaluations(again) == []
    assert len(own.comments) == before + 1


def test_a_reopen_still_pending_is_not_a_persons_reopen(tmp_path):
    """Review (Gemini): reopened on Launchpad, its comment failed; a dry
    run leaves the intent pending, and its read-back of the open task is
    pmtriage's own reopen, not a person's."""
    from .fakes import LaunchpadWriteError

    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    _closed_by_pmtriage(tmp_path, lp, own)
    lp._fail["comment"] = LaunchpadWriteError("timeout")
    store, run_id = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp),
        reader=_reblocked_reader(own),
        packages=["libdata-optlist-perl"],
    )
    case = _cases(store, run_id)["libdata-optlist-perl"]
    assert (case.outcome, case.reason) == ("updated", "follow-up-failed")
    assert [i.steps for i in store.pending_updates()] == [["reopen:libdata-optlist-perl"]]

    store, dry = _run(
        tmp_path,
        writer=_writer(tmp_path, mapping=MAPPING),
        reader=_reblocked_reader(own, status="New"),
        packages=["libdata-optlist-perl"],
    )

    [task] = [t for t in store.own_bug(own.id).tasks if t.package == "libdata-optlist-perl"]
    assert not task.human_reopened
    assert "reopened by a human" not in summary.render(summary.load(store, dry))


def test_another_mir_bug_for_the_dependency_does_not_stop_the_reopen(tmp_path):
    """Review (Kimi): pmtriage's own MIR bug is the one its record names,
    whatever other MIR bug the search finds for the dependency."""
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    _closed_by_pmtriage(tmp_path, lp, own)
    reader = _reblocked_reader(own)
    reader.bugs[2199999] = _bug(
        2199999, "[MIR] libparams-someutil-perl", ("libparams-someutil-perl",)
    )

    store, run_id = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp),
        reader=reader,
        packages=["libdata-optlist-perl"],
    )

    case = _cases(store, run_id)["libdata-optlist-perl"]
    assert (case.outcome, case.reason, case.bug) == ("updated", None, own.id)
    assert own.task("ubuntu/+source/libdata-optlist-perl").status == "New"


def _own_bug_read_back(own):
    """pmtriage's MIR bug as the search finds it: the package's task open."""
    return _bug(
        own.id,
        own.title,
        ("libdata-optlist-perl", "New"),
        ("libparams-someutil-perl", "Incomplete"),
        tags=OWN_TAGS,
    )


def test_a_new_version_of_a_package_covered_by_its_own_mir_bug_is_commented(tmp_path):
    """Journal #34: a package on pmtriage's MIR bug comes back covered
    (mir-bug); a new version in the same blockage is still a material
    change, commented once."""
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    before = len(own.comments)
    excuses = tmp_path / "excuses.yaml"
    excuses.write_text(
        open(EXCUSES).read().replace("new-version: 0.115-1", "new-version: 0.116-1")
    )
    reader = _reader([*BUGS, _own_bug_read_back(own)])
    # The same blockage: 0.116-1 superseded 0.115-1 in -proposed.
    reader.sources["libdata-optlist-perl"] = [
        spub("0.115-1", UPLOADED, ended=AFTER),
        spub("0.116-1", AFTER),
    ]

    def again():
        writer = _unattended(tmp_path, lp)
        return writer.store, run.run_pipeline(
            store=writer.store,
            reader=reader,
            writer=writer,
            excuses_path=str(excuses),
            packages=["libdata-optlist-perl"],
            now=lambda: NOW,
        )

    store, run_id = again()

    case = _cases(store, run_id)["libdata-optlist-perl"]
    assert (case.outcome, case.reason, case.bug) == ("covered", "mir-bug", own.id)
    [row] = store.comment_evaluations(run_id)
    assert (row.package, row.outcome) == ("libdata-optlist-perl", "commented")
    assert len(own.comments) == before + 1
    assert "version: now 0.116-1 (was 0.115-1)" in own.comments[-1]

    # Said once: the next run sees the same condition.
    store, later = again()
    assert store.comment_evaluations(later) == []
    assert len(own.comments) == before + 1


def _new_version_run(tmp_path, lp, bugs):
    """A run of libdata-optlist-perl at 0.116-1, same blockage, the search
    finding ``bugs``."""
    excuses = tmp_path / "excuses.yaml"
    excuses.write_text(
        open(EXCUSES).read().replace("new-version: 0.115-1", "new-version: 0.116-1")
    )
    reader = _reader(bugs)
    reader.sources["libdata-optlist-perl"] = [
        spub("0.115-1", UPLOADED, ended=AFTER),
        spub("0.116-1", AFTER),
    ]
    writer = _unattended(tmp_path, lp)
    return writer.store, run.run_pipeline(
        store=writer.store,
        reader=reader,
        writer=writer,
        excuses_path=str(excuses),
        packages=["libdata-optlist-perl"],
        now=lambda: NOW,
    )


def test_an_own_mir_bug_covering_beside_an_older_human_one_is_the_one_named(tmp_path):
    """Review: both have the package's open task; the own one is named, so
    its update comment is made."""
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    older = _bug(
        2100001,
        "[MIR] libparams-someutil-perl",
        ("libparams-someutil-perl",),
        ("libdata-optlist-perl",),
    )

    store, run_id = _new_version_run(tmp_path, lp, [*BUGS, older, _own_bug_read_back(own)])

    case = _cases(store, run_id)["libdata-optlist-perl"]
    assert (case.outcome, case.reason, case.bug) == ("covered", "mir-bug", own.id)
    [row] = store.comment_evaluations(run_id)
    assert row.outcome == "commented"


def test_a_closed_task_on_another_mir_bug_leaves_the_own_bug_to_its_record(tmp_path):
    """Review: the package's task closed on both its own MIR bug and an
    older one; the record decides (a person's close), not the other bug."""
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)
    older = _bug(
        2100001,
        "[MIR] libparams-someutil-perl",
        ("libparams-someutil-perl",),
        ("libdata-optlist-perl", "Invalid"),
    )
    closed_own = _bug(
        own.id,
        own.title,
        ("libdata-optlist-perl", "Won't Fix"),
        ("libparams-someutil-perl", "Incomplete"),
        tags=OWN_TAGS,
    )

    store, run_id = _new_version_run(tmp_path, lp, [*BUGS, older, closed_own])

    case = _cases(store, run_id)["libdata-optlist-perl"]
    assert (case.outcome, case.reason, case.bug) == ("report-only", "human-closed", own.id)


def test_a_package_covered_by_its_own_mir_bug_lists_no_candidate_search(tmp_path):
    """Review: the blockage start read for the update comment is no search."""
    lp = FakeWriteLaunchpad()
    own = _first_package_filed(tmp_path, lp)

    store, run_id = _new_version_run(tmp_path, lp, [*BUGS, _own_bug_read_back(own)])

    assert "candidate bugs: none" not in summary.render(summary.load(store, run_id))
