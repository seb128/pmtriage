"""Allowlist needed through the pipeline (slice 13b): one bug per
(dependency source, architecture) joined by later blocked packages, a
package needing two sources, the report-only reasons in the summary, and
a declined request."""

import datetime
import os

import pytest

from pmtriage import run, summary

from .conftest import FIXTURES
from .fakes import (
    UTC,
    FakeArchive,
    FakeReader,
    FakeWriteLaunchpad,
    build,
    close_on_record,
    deb_stanza,
    source_stanza,
    spub,
)
from .test_pipeline import NOW, _writer

EXCUSES = os.path.join(FIXTURES, "excuses_allowlist_needed.yaml")
UPLOADED = datetime.datetime(2026, 11, 1, tzinfo=UTC)
VERSIONS = {
    "sqlite3": ("3.53.0-1", "3.54.1-2", "tcl9.1-dev"),
    "expect": ("5.45.4-4", "5.45.4-5", "tcl9.1-dev"),
    "harfbuzz": ("14.3.0+ds-1", "14.4.0+ds-1", "libglew-dev, libglfw3-dev"),
    "jpeg-xl": ("0.12.0-1", "0.13.0-1ubuntu1", "libgoogle-perftools-dev"),
}
#: Dependency binary -> (source, version), built on amd64 only.
DEPENDENCIES = {
    "tcl9.1-dev": ("tcl9.1", "9.1.0-1"),
    "libglew-dev": ("glew", "2.2.0-4"),
    "libglfw3-dev": ("glfw3", "3.4-3"),
    "libgoogle-perftools-dev": ("google-perftools", "2.16-1"),
}


def _archive():
    amd64 = [
        deb_stanza(b, v, Source=s, Architecture="amd64") for b, (s, v) in DEPENDENCIES.items()
    ]
    i386 = [
        deb_stanza(f"lib{s}-bin", old, Source=s, Architecture="i386")
        for s, (old, _, _) in VERSIONS.items()
    ]
    return FakeArchive(
        {"amd64": {"release": amd64}, "i386": {"release": i386}},
        release_sources=[source_stanza(s, v, [b]) for b, (s, v) in DEPENDENCIES.items()],
    )


def _reader(bugs=()):
    records = {
        (s, new): [build("i386", "Dependency wait", dependencies=deps, source=s, version=new)]
        for s, (_, new, deps) in VERSIONS.items()
    }
    records[("google-perftools", "2.16-1")] = [
        build("i386", "Failed to build", source="google-perftools", version="2.16-1")
    ]
    return FakeReader(
        archive=_archive(),
        builds=records,
        sources={s: [spub(new, UPLOADED)] for s, (_, new, _) in VERSIONS.items()},
        bugs=bugs,
    )


def _run(tmp_path, writer=None, reader=None, packages=None):
    writer = writer or _writer(tmp_path)
    run_id = run.run_pipeline(
        store=writer.store,
        reader=reader or _reader(),
        writer=writer,
        excuses_path=EXCUSES,
        packages=packages,
        now=lambda: NOW,
    )
    return writer.store, run_id


def _rows(store, run_id):
    return [c for c in summary.load(store, run_id).cases if c.case == "allowlist-needed"]


def test_every_package_gets_its_allowlist_outcome_in_a_dry_run(tmp_path):
    store, run_id = _run(tmp_path)
    rows = [
        (c.source, c.outcome, c.reason, c.proposal.title if c.proposal else None)
        for c in _rows(store, run_id)
    ]
    assert rows == [
        ("sqlite3", "would-file", "dry-run", "tcl9.1 is not built on i386, needed by sqlite3"),
        # Joins sqlite3's would-file: one bug per dependency source.
        ("expect", "would-update", "dry-run", None),
        ("harfbuzz", "would-file", "dry-run", "glew is not built on i386, needed by harfbuzz"),
        ("harfbuzz", "would-file", "dry-run", "glfw3 is not built on i386, needed by harfbuzz"),
        ("jpeg-xl", "report-only", "dependency-build-failed", None),
    ]


AUTOMATIC = """
schema-version = 1

[cases.allowlist-needed]
scope = "all"
wait  = "0h"
file         = { mode = "automatic", cap = 10 }
update-own   = { mode = "automatic", cap = 10 }
update-other = { mode = "automatic", cap = 10 }
"""


def _unattended(tmp_path, lp):
    path = tmp_path / "policy.toml"
    path.write_text(AUTOMATIC)
    return _writer(tmp_path, policy_path=str(path), mode="unattended", connect=lambda: lp)


def test_two_blocked_packages_on_one_dependency_give_one_bug_and_an_update_own(tmp_path):
    lp = FakeWriteLaunchpad()
    store, run_id = _run(
        tmp_path, writer=_unattended(tmp_path, lp), packages=["sqlite3", "expect"]
    )
    [filed] = lp.bugs_created
    assert filed.title == "tcl9.1 is not built on i386, needed by sqlite3"
    rows = {c.source: c for c in _rows(store, run_id)}
    assert (rows["sqlite3"].outcome, rows["sqlite3"].bug) == ("filed", filed.id)
    assert (rows["expect"].outcome, rows["expect"].bug) == ("updated", filed.id)
    assert filed.added == ["ubuntu/+source/tcl9.1", "ubuntu/+source/expect"]
    assert filed.comments == [rows["expect"].update.comment]
    [own] = store.own_bugs_not_closed()
    assert own.key.shared == "tcl9.1/i386"
    assert [c.source for c in own.condition.candidates] == ["tcl9.1"]


def _as_read(filed, *statuses):
    """The bug ``filed`` as Launchpad shows it, its tasks set to ``statuses``."""
    from pmtriage.lp_read import Bug, BugTask

    return Bug(
        id=filed.id,
        title=filed.title,
        description=filed.description,
        tags=list(filed.tags),
        created=NOW,
        tasks=[
            BugTask(target=f"{p} (Ubuntu)", package=p, series=None, status=s) for p, s in statuses
        ],
    )


def test_a_declined_own_bug_stops_absorbing_and_the_next_package_is_asked_to_stop(tmp_path):
    lp = FakeWriteLaunchpad()
    _run(tmp_path, writer=_unattended(tmp_path, lp), packages=["sqlite3"])
    [filed] = lp.bugs_created
    declined = _as_read(filed, ("sqlite3", "New"), ("tcl9.1", "Won't Fix"))

    store, run_id = _run(
        tmp_path,
        writer=_unattended(tmp_path, lp),
        reader=_reader([declined]),
        packages=["sqlite3", "expect"],
    )
    rows = {c.source: c for c in _rows(store, run_id)}
    # Already on the declined bug: nothing new, nothing posted there.
    assert (rows["sqlite3"].outcome, rows["sqlite3"].reason) == ("report-only", "declined")
    assert filed.comments == [] and filed.added == ["ubuntu/+source/tcl9.1"]
    stop = lp.bugs_created[1]
    assert stop.title == "expect should stop using tcl9.1 on i386"
    assert (rows["expect"].outcome, rows["expect"].bug) == ("filed", stop.id)
    assert stop.added == []
    assert f"LP: #{filed.id}" in stop.description
    keys = {o.bug: o.key for o in store.own_bugs_not_closed()}
    assert keys[stop.id].declined == "tcl9.1/i386"
    assert keys[stop.id].source == "expect"


def test_a_candidate_with_an_own_bug_is_joined_over_the_first_listed(tmp_path):
    lp = FakeWriteLaunchpad()
    _run(tmp_path, writer=_unattended(tmp_path, lp), packages=["sqlite3"])
    [filed] = lp.bugs_created
    reader = _reader([_as_read(filed, ("sqlite3", "New"), ("tcl9.1", "New"))])
    _, new, _ = VERSIONS["expect"]
    reader.builds[("expect", new)] = [
        build("i386", "Dependency wait", dependencies="tcl9.0-dev | tcl9.1-dev")
    ]
    reader.archive.indexes["amd64"]["release"].append(
        deb_stanza("tcl9.0-dev", "9.0.2-1", Source="tcl9.0", Architecture="amd64")
    )
    reader.archive.release_sources.append(source_stanza("tcl9.0", "9.0.2-1", ["tcl9.0-dev"]))

    store, run_id = _run(
        tmp_path, writer=_unattended(tmp_path, lp), reader=reader, packages=["expect"]
    )
    [row] = _rows(store, run_id)
    assert (row.outcome, row.bug) == ("updated", filed.id)
    assert len(lp.bugs_created) == 1
    assert filed.added == ["ubuntu/+source/tcl9.1", "ubuntu/+source/expect"]


def test_a_declined_own_bug_does_not_draw_a_package_with_another_alternative(tmp_path):
    lp = FakeWriteLaunchpad()
    _run(tmp_path, writer=_unattended(tmp_path, lp), packages=["sqlite3"])
    [filed] = lp.bugs_created
    reader = _reader([_as_read(filed, ("sqlite3", "New"), ("tcl9.1", "Won't Fix"))])
    _, new, _ = VERSIONS["expect"]
    reader.builds[("expect", new)] = [
        build("i386", "Dependency wait", dependencies="tcl9.1-dev | tcl9.0-dev")
    ]
    reader.archive.indexes["amd64"]["release"].append(
        deb_stanza("tcl9.0-dev", "9.0.2-1", Source="tcl9.0", Architecture="amd64")
    )
    reader.archive.release_sources.append(source_stanza("tcl9.0", "9.0.2-1", ["tcl9.0-dev"]))

    store, run_id = _run(
        tmp_path, writer=_unattended(tmp_path, lp), reader=reader, packages=["expect"]
    )
    [row] = _rows(store, run_id)
    assert row.outcome == "filed"
    assert lp.bugs_created[1].title == "tcl9.0 is not built on i386, needed by expect"


def _declined_request(number, source):
    from pmtriage.lp_read import Bug, BugTask

    return Bug(
        id=number,
        title=f"Please add {source} to the i386 allowlist",
        description="",
        tags=[],
        created=NOW,
        tasks=[
            BugTask(target=f"{source} (Ubuntu)", package=source, series=None, status="Won't Fix")
        ],
    )


def test_a_second_declined_dependency_of_one_package_is_a_new_proposal(tmp_path):
    from .test_pipeline import _writer as dry_writer

    writer = dry_writer(tmp_path)
    reader = _reader([_declined_request(801, "glew")])
    _run(tmp_path, writer=writer, reader=reader, packages=["harfbuzz"])
    reader = _reader([_declined_request(801, "glew"), _declined_request(802, "glfw3")])
    store, run_id = _run(
        tmp_path, writer=dry_writer(tmp_path), reader=reader, packages=["harfbuzz"]
    )
    pending = {
        c.proposal.title: c.pending for c in summary.load(store, run_id).cases if c.proposal
    }
    assert pending == {
        "harfbuzz should stop using glew on i386": "still pending",
        "harfbuzz should stop using glfw3 on i386": "new",
    }


def test_an_own_request_closed_otherwise_than_wont_fix_is_not_a_decline(tmp_path):
    lp = FakeWriteLaunchpad()
    _run(tmp_path, writer=_unattended(tmp_path, lp), packages=["sqlite3"])
    [filed] = lp.bugs_created
    reader = _reader([_as_read(filed, ("sqlite3", "New"), ("tcl9.1", "Invalid"))])
    _, new, _ = VERSIONS["expect"]
    reader.builds[("expect", new)] = [
        build("i386", "Dependency wait", dependencies="tcl9.1-dev | tcl9.0-dev")
    ]
    reader.archive.indexes["amd64"]["release"].append(
        deb_stanza("tcl9.0-dev", "9.0.2-1", Source="tcl9.0", Architecture="amd64")
    )
    reader.archive.release_sources.append(source_stanza("tcl9.0", "9.0.2-1", ["tcl9.0-dev"]))

    store, run_id = _run(
        tmp_path, writer=_unattended(tmp_path, lp), reader=reader, packages=["expect"]
    )
    [row] = _rows(store, run_id)
    assert (row.outcome, row.reason, row.bug) == ("report-only", "shared-task-closed", filed.id)
    assert len(lp.bugs_created) == 1


def test_a_dependency_on_its_way_is_listed_among_the_dependencies_with_nothing_to_file(
    tmp_path,
):
    reader = _reader()
    reader.builds[("google-perftools", "2.16-1")] = [
        build("i386", "Needs building", source="google-perftools", version="2.16-1")
    ]
    store, run_id = _run(tmp_path, reader=reader, packages=["jpeg-xl"])
    text = summary.render(summary.load(store, run_id))
    deps = text[text.index("Recognised, nothing to file: 1") :]
    assert "  dependency building: 1" in deps
    assert "dependency building: google-perftools 2.16-1 on i386" in deps


def test_a_package_a_person_added_to_a_declined_own_bug_gets_nothing_new(tmp_path):
    lp = FakeWriteLaunchpad()
    _run(tmp_path, writer=_unattended(tmp_path, lp), packages=["sqlite3"])
    [filed] = lp.bugs_created
    declined = _as_read(filed, ("sqlite3", "New"), ("tcl9.1", "Won't Fix"), ("expect", "New"))

    store, run_id = _run(
        tmp_path, writer=_unattended(tmp_path, lp), reader=_reader([declined]), packages=["expect"]
    )
    [row] = _rows(store, run_id)
    assert (row.outcome, row.reason, row.bug) == ("report-only", "declined", filed.id)
    assert len(lp.bugs_created) == 1


def test_a_later_blockage_reopens_the_packages_task_on_the_open_request(tmp_path):
    """Slice 18a: expect's task was closed in an earlier blockage; the
    request stays open for sqlite3."""
    lp = FakeWriteLaunchpad()
    _run(tmp_path, writer=_unattended(tmp_path, lp), packages=["sqlite3", "expect"])
    [filed] = lp.bugs_created
    filed.task("ubuntu/+source/expect").hold("Fix Released")
    writer = _unattended(tmp_path, lp)
    close_on_record(writer.store, filed.id, "expect")
    reader = _reader(
        [_as_read(filed, ("sqlite3", "New"), ("tcl9.1", "New"), ("expect", "Fix Released"))]
    )
    reuploaded = UPLOADED + datetime.timedelta(days=12)
    reader.sources["expect"] = [spub(VERSIONS["expect"][1], reuploaded)]

    store, run_id = _run(tmp_path, writer=writer, reader=reader, packages=["expect"])

    [row] = _rows(store, run_id)
    assert (row.outcome, row.reason, row.bug) == ("updated", None, filed.id)
    assert filed.task("ubuntu/+source/expect").status == "New"
    assert filed.comments[-1] == row.update.comment
    [task] = [t for t in store.own_bug(filed.id).tasks if t.package == "expect"]
    assert (task.blockage_start, task.closed_at) == (reuploaded, None)


def _reblocked_expect(tmp_path, closed_by, mode="unattended"):
    """Both blocked tasks of a request closed earlier, expect's by
    ``closed_by``; expect blocked again, its filed upload migrated since:
    fix evidence for the earlier blockage, none for this one. The
    Launchpad, the request, the writer and the reader of the next run."""
    lp = FakeWriteLaunchpad()
    _run(tmp_path, writer=_unattended(tmp_path, lp), packages=["sqlite3", "expect"])
    [filed] = lp.bugs_created
    path = tmp_path / "policy.toml"
    path.write_text(AUTOMATIC + 'close        = { mode = "automatic", cap = 10 }\n')
    writer = _writer(tmp_path, policy_path=str(path), mode=mode, connect=lambda: lp)
    for package in ("sqlite3", "expect"):
        filed.task(f"ubuntu/+source/{package}").hold("Fix Released")
        if package == "sqlite3" or closed_by == "pmtriage":
            close_on_record(writer.store, filed.id, package)
    reader = _reader(
        [
            _as_read(
                filed, ("sqlite3", "Fix Released"), ("tcl9.1", "New"), ("expect", "Fix Released")
            )
        ]
    )
    earlier = VERSIONS["expect"][0]
    writer.store._conn.execute(
        "UPDATE intent SET filed_version = ? WHERE id = "
        "(SELECT intent_id FROM own_bug_task WHERE package = 'expect')",
        (earlier,),
    )
    writer.store._conn.commit()
    reader.release["expect"] = [spub(earlier, UPLOADED)]
    reader.sources["expect"] = [
        spub(VERSIONS["expect"][1], UPLOADED + datetime.timedelta(days=12))
    ]
    for message in filed.messages:
        # The join's comment, worded as the reopen's: before this run.
        message.date_created = UPLOADED
    return lp, filed, writer, reader


def _closes(store, run_id):
    """The close check's outcome per package, this run."""
    return {c.package: c.outcome for c in store.close_evaluations(run_id)}


@pytest.mark.parametrize("comment_fails", [False, True], ids=["done", "reopen-pending"])
@pytest.mark.parametrize("closed_by", ["pmtriage", "a person"])
def test_a_reopened_task_is_open_for_the_close_check_of_its_run(
    tmp_path, closed_by, comment_fails
):
    """Review (Gemini, Kimi): the reopen keeps expect's task and the
    dependency's open, though the run read expect's task closed; whoever
    closed it, and whether or not the reopen's comment went through. A
    reopen still pending is not closed on the earlier upload's evidence."""
    from .fakes import LaunchpadWriteError

    lp, filed, writer, reader = _reblocked_expect(tmp_path, closed_by)
    if comment_fails:
        lp._fail["comment"] = LaunchpadWriteError("timeout")

    store, run_id = _run(tmp_path, writer=writer, reader=reader, packages=["expect"])

    [row] = _rows(store, run_id)
    assert row.outcome == "updated"
    assert bool(store.pending_updates()) == comment_fails
    assert filed.task("ubuntu/+source/expect").status == "New"
    assert filed.task("ubuntu/+source/tcl9.1").status == "New"
    checks = _closes(store, run_id)
    assert "closed" not in (checks.get("expect"), checks.get("tcl9.1"))


@pytest.mark.parametrize("closed_by", ["pmtriage", "a person"])
def test_a_reopen_launchpad_took_unrecorded_keeps_the_dependency_open(tmp_path, closed_by):
    """Review (Kimi): Launchpad set expect's task New but the write
    failed, no step recorded: the reopen is pending, the task open on
    Launchpad, so the dependency's task stays open."""
    from .fakes import LaunchpadWriteError

    lp, filed, writer, reader = _reblocked_expect(tmp_path, closed_by)
    lp._fail_after["status"] = LaunchpadWriteError("timeout")

    store, run_id = _run(tmp_path, writer=writer, reader=reader, packages=["expect"])

    [pending] = store.pending_updates()
    assert pending.steps == []
    assert filed.task("ubuntu/+source/expect").status == "New"
    assert filed.task("ubuntu/+source/tcl9.1").status == "New"
    checks = _closes(store, run_id)
    assert "closed" not in (checks.get("expect"), checks.get("tcl9.1"))


def test_a_reopen_pending_from_an_earlier_run_is_not_closed_on_old_evidence(tmp_path):
    """Review (Gemini, Kimi): a person had closed expect's task; the
    reopen's comment failed, and the next run, a dry run, cannot finish
    it: no close of expect on the earlier upload's evidence, nor would-close."""
    from .fakes import LaunchpadWriteError

    lp, filed, writer, reader = _reblocked_expect(tmp_path, "a person")
    lp._fail["comment"] = LaunchpadWriteError("timeout")
    store, _ = _run(tmp_path, writer=writer, reader=reader, packages=["expect"])
    assert store.pending_updates()
    lp._fail.clear()
    reader.bugs[filed.id] = _as_read(
        filed, ("sqlite3", "Fix Released"), ("tcl9.1", "New"), ("expect", "New")
    )
    dry = _writer(
        tmp_path, policy_path=str(tmp_path / "policy.toml"), mode="dry-run", connect=lambda: lp
    )

    store, run_id = _run(tmp_path, writer=dry, reader=reader, packages=["expect"])

    assert store.pending_updates()
    checks = _closes(store, run_id)
    assert checks.get("expect") not in ("closed", "would-close")
    assert checks.get("tcl9.1") not in ("closed", "would-close")
