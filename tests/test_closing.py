"""Fix evidence for closing pmtriage's own bugs (ticket 04; slice 17): read
from publication records, per case, never from the package leaving the
excuses; and its near-misses."""

import datetime

import pytest

from pmtriage import closing
from pmtriage.cases.allowlist_needed import AllowlistNeededCondition
from pmtriage.cases.dropped_architecture import DroppedArchitectureCondition
from pmtriage.cases.ftbfs import FtbfsCondition
from pmtriage.cases.leftover_binary import LeftoverCondition
from pmtriage.cases.mir_requirement import MirRequirementCondition
from pmtriage.cases.missing_from_ubuntu import MissingFromUbuntuCondition
from pmtriage.facts import ComponentMismatch
from pmtriage.lp_read import LookupFailedError
from pmtriage.store import OwnBugKey, OwnBugRow, OwnTaskRow

from .fakes import FakeArchive, FakeReader, build, deb_stanza, package_facts, pub, spub

UTC = datetime.timezone.utc
START = datetime.datetime(2026, 10, 1, tzinfo=UTC)
FILED = datetime.datetime(2026, 11, 20, tzinfo=UTC)
LATER = datetime.datetime(2026, 11, 27, tzinfo=UTC)

LEFTOVER = LeftoverCondition.model_validate(
    {
        "new_version": "2.0-1",
        "leftovers": [
            {
                "binary": "libhello1",
                "source_version": "1.0-1",
                "binary_version": "1.0-1",
                "architectures": ["amd64"],
            }
        ],
    }
)


def _own(condition, source="hello", case="leftover-binary", version="2.0-1", tasks=None, **key):
    tasks = tasks or [
        OwnTaskRow(
            id=1,
            package=source,
            task_link=f"link/{source}",
            blockage_start=START,
            version=version,
        )
    ]
    return OwnBugRow(
        id=1,
        key=OwnBugKey(source, case, START, **key),
        bug=7,
        tasks=tasks,
        filed_version=version,
        condition=condition,
        filed_in_run=1,
        intent_id=1,
        filed_at=FILED,
        last_commented=None,
        closed_at=None,
        closed_status=None,
        human_reopened=False,
        management_ended=False,
    )


def _evidence(own, reader, view=None, task=None, statuses=None, closing_now=frozenset()):
    return closing.evidence(
        own,
        task or own.tasks[0],
        reader=reader,
        series="tenacious",
        view=view or closing.RunView(),
        statuses=statuses or {},
        closing=set(closing_now),
    )


# Every case: migration and deletion


def test_a_migration_of_the_filed_version_is_fix_released():
    reader = FakeReader(release={"hello": [spub("2.0-1", LATER)]})
    found = _evidence(_own(LEFTOVER), reader)
    assert found.status == "Fix Released"
    assert "hello 2.0-1 migrated to tenacious on 2026-11-27" in found.comment
    assert "https://launchpad.net/ubuntu/+source/hello/2.0-1" in found.comment


def test_a_migration_of_a_later_version_counts_too():
    reader = FakeReader(release={"hello": [spub("2.1-1", LATER)]})
    assert _evidence(_own(LEFTOVER), reader).status == "Fix Released"


@pytest.mark.parametrize(
    "release",
    [
        [spub("1.0-1", START)],  # the old version, still in release
        [spub("2.0-1", LATER, series="stonking")],  # another series
    ],
)
def test_no_migration_of_the_filed_version_in_the_series_is_no_evidence(release):
    reader = FakeReader(
        {"libhello1": [pub("amd64", "hello", "1.0-1")]}, release={"hello": release}
    )
    assert _evidence(_own(LEFTOVER), reader) is None


def test_a_deletion_with_nothing_newer_is_invalid_citing_the_record():
    deleted = spub(
        "2.0-1",
        START,
        LATER,
        "Deleted",
        removed_by="ubuntu-archive-bot",
        removal_comment="FTBFS for weeks",
    )
    reader = FakeReader(
        {"libhello1": [pub("amd64", "hello", "1.0-1")]}, sources={"hello": [deleted]}
    )
    found = _evidence(_own(LEFTOVER), reader)
    assert found.status == "Invalid"
    assert (
        "hello 2.0-1 was deleted from tenacious-proposed by ~ubuntu-archive-bot on 2026-11-27"
        in found.comment
    )
    assert 'Removal comment: "FTBFS for weeks".' in found.comment


@pytest.mark.parametrize(
    "pubs",
    [
        # superseded by a newer upload: the same blockage
        [spub("2.0-1", START, LATER), spub("2.1-1", LATER)],
        # deleted while a newer upload is there
        [spub("2.0-1", START, LATER, "Deleted"), spub("2.1-1", LATER)],
        # deleted in an older series only, still published in this one
        [spub("2.0-1", START, LATER, "Deleted", series="stonking"), spub("2.0-1", START)],
    ],
)
def test_no_deletion_evidence_while_the_blockage_goes_on(pubs):
    reader = FakeReader({"libhello1": [pub("amd64", "hello", "1.0-1")]}, sources={"hello": pubs})
    assert _evidence(_own(LEFTOVER), reader) is None


def test_a_failed_publication_read_raises():
    reader = FakeReader(failing={"release:hello"})
    with pytest.raises(LookupFailedError):
        _evidence(_own(LEFTOVER), reader)


# Leftover binary


def test_leftover_binaries_gone_from_proposed_are_fix_released():
    reader = FakeReader({"libhello1": [pub("amd64", "hello", "2.0-1")]})
    found = _evidence(_own(LEFTOVER), reader)
    assert found.status == "Fix Released"
    assert "no longer published in tenacious-proposed: libhello1 1.0-1" in found.comment


def test_a_leftover_binary_still_published_is_no_evidence():
    reader = FakeReader({"libhello1": [pub("amd64", "hello", "1.0-1")]})
    assert _evidence(_own(LEFTOVER), reader) is None


# Dropped architecture

DROPPED = DroppedArchitectureCondition.model_validate(
    {
        "new_version": "2.0-1",
        "dropped": [
            {
                "architecture": "armhf",
                "variant": "narrowed",
                "evidence": "Architecture: any-amd64",
                "binaries": [{"binary": "hello", "version": "1.0-1", "pockets": ["Release"]}],
            }
        ],
    }
)


def test_stale_binaries_gone_from_the_release_pocket_are_fix_released():
    reader = FakeReader({"hello": [pub("amd64", "hello", "1.0-1", pocket="Release")]})
    found = _evidence(_own(DROPPED, case="dropped-architecture"), reader)
    assert found.status == "Fix Released"
    assert "armhf: hello 1.0-1" in found.comment


def test_a_stale_binary_still_in_release_is_no_evidence():
    reader = FakeReader({"hello": [pub("armhf", "hello", "1.0-1", pocket="Release")]})
    assert _evidence(_own(DROPPED, case="dropped-architecture"), reader) is None


def test_a_close_of_a_dropped_architecture_bug_uses_its_variant_row():
    assert closing.policy_row(_own(DROPPED, case="dropped-architecture")) == (
        "dropped-architecture-narrowed"
    )


# FTBFS

FTBFS = FtbfsCondition.model_validate(
    {
        "new_version": "2.0-1",
        "kind": "regression",
        "failed": [
            {"architecture": "amd64", "build_log_url": "https://x/amd64", "log": None},
            {"architecture": "arm64", "build_log_url": "https://x/arm64", "log": None},
        ],
    }
)


def _ftbfs_reader(builds, version="2.0-1", pubs=None):
    return FakeReader(
        sources={"hello": pubs or [spub(version, START)]},
        builds={("hello", version): builds},
    )


def test_a_build_on_every_failing_architecture_is_fix_released():
    reader = _ftbfs_reader(
        [build("amd64", "Successfully built"), build("arm64", "Successfully built")]
    )
    found = _evidence(_own(FTBFS, case="ftbfs"), reader)
    assert found.status == "Fix Released"
    assert "hello 2.0-1 built successfully on amd64, arm64" in found.comment


def test_an_architecture_still_building_is_no_evidence():
    reader = _ftbfs_reader(
        [build("amd64", "Successfully built"), build("arm64", "Currently building")]
    )
    assert _evidence(_own(FTBFS, case="ftbfs"), reader) is None


def test_a_newer_upload_counts_only_once_it_built():
    pubs = [spub("2.0-1", START, LATER), spub("2.1-1", LATER)]
    building = _ftbfs_reader([build("amd64", "Needs building")], "2.1-1", pubs)
    assert _evidence(_own(FTBFS, case="ftbfs"), building) is None
    built = _ftbfs_reader(
        [build("amd64", "Successfully built"), build("arm64", "Successfully built")],
        "2.1-1",
        pubs,
    )
    assert "hello 2.1-1 built successfully" in _evidence(_own(FTBFS, case="ftbfs"), built).comment


def test_the_architectures_failing_in_this_run_count():
    """The latest run's failing set, not the filed one (ticket 04)."""
    now_failing = FTBFS.model_copy(update={"failed": FTBFS.failed[:1]})
    view = closing.RunView()
    view.add("hello", "ftbfs", closing.Result("would-file", None, None, now_failing))
    reader = _ftbfs_reader(
        [build("amd64", "Successfully built"), build("arm64", "Failed to build")]
    )
    assert _evidence(_own(FTBFS, case="ftbfs"), reader, view).status == "Fix Released"


def test_a_failed_build_read_raises():
    reader = _ftbfs_reader([])
    reader.failing = {"builds:hello/2.0-1"}
    with pytest.raises(LookupFailedError):
        _evidence(_own(FTBFS, case="ftbfs"), reader)


# Missing from Ubuntu

MISSING = MissingFromUbuntuCondition.model_validate(
    {
        "new_version": "2.0-1",
        "unmet": [
            {
                "architecture": "amd64",
                "path": "runtime",
                "binary": "hello",
                "relation": "libfoo1 (>= 2)",
                "quoted": "hello/amd64 has unsatisfiable dependency",
            }
        ],
    }
)


def test_a_missing_package_now_in_the_archive_is_fix_released():
    archive = FakeArchive({"amd64": {"proposed": [deb_stanza("libfoo1", "2.1-1")]}})
    found = _evidence(_own(MISSING, case="missing-from-ubuntu"), FakeReader(archive=archive))
    assert found.status == "Fix Released"
    assert "libfoo1 (>= 2) on amd64" in found.comment


def test_a_missing_package_too_old_is_no_evidence():
    archive = FakeArchive({"amd64": {"release": [deb_stanza("libfoo1", "1.0-1")]}})
    assert (
        _evidence(_own(MISSING, case="missing-from-ubuntu"), FakeReader(archive=archive)) is None
    )


def test_a_failed_index_read_raises():
    reader = FakeReader(archive=FakeArchive(failing={"amd64"}))
    with pytest.raises(LookupFailedError):
        _evidence(_own(MISSING, case="missing-from-ubuntu"), reader)


# New MIR requirement

MIR = MirRequirementCondition(
    new_version="2.0-1",
    dependency_source="python-invoke",
    needs=[ComponentMismatch(binary="hello", dependency="python3-invoke", architectures=["all"])],
)


def _mir_own():
    tasks = [
        OwnTaskRow(1, "hello", "link/hello", START, "2.0-1"),
        OwnTaskRow(2, "python-invoke", "link/python-invoke", None, None),
    ]
    return _own(MIR, case="mir-requirement", tasks=tasks, shared="python-invoke")


def _mir_view(*results):
    view = closing.RunView()
    view.facts["hello"] = package_facts("hello", new_version="2.0-1", component_mismatches=[])
    for r in results:
        view.add("hello", "mir-requirement", r)
    return view


def test_an_excuse_no_longer_listing_the_dependency_is_fix_released():
    view = _mir_view(closing.Result("not-matched", None, None, None))
    found = _evidence(_mir_own(), FakeReader(), view)
    assert found.status == "Fix Released"
    assert "no longer lists a dependency on python-invoke in universe" in found.comment


def test_an_excuse_still_listing_the_dependency_is_no_evidence():
    view = _mir_view(closing.Result("covered", "own-bug", "python-invoke", MIR))
    assert _evidence(_mir_own(), FakeReader(), view) is None


def test_a_package_gone_from_the_excuses_is_no_mir_evidence():
    """Leaving the excuses is never evidence: only migration is."""
    assert _evidence(_mir_own(), FakeReader(), closing.RunView()) is None


def test_a_mir_lookup_failure_this_run_is_no_evidence():
    view = _mir_view(closing.Result("lookup-failed", None, None, None))
    assert _evidence(_mir_own(), FakeReader(), view) is None


def test_the_mir_task_itself_is_never_pmtriages_to_close():
    own = _mir_own()
    view = _mir_view(closing.Result("not-matched", None, None, None))
    assert _evidence(own, FakeReader(), view, task=own.tasks[1]) is None


# Allowlist needed: the dependency's task (ticket 13)

ALLOWLIST = AllowlistNeededCondition.model_validate(
    {
        "new_version": "7.387.0-2",
        "architecture": "i386",
        "dependency_source": "rust-dolby-vision",
        "needs": [
            {"path": "build", "binary": None, "relation": "libdovi-dev", "quoted": "libdovi-dev"}
        ],
        "candidates": [
            {
                "source": "rust-dolby-vision",
                "version": "3.3.1-1",
                "binaries": ["libdovi-dev"],
                "closure": [],
            }
        ],
    }
)


def _allowlist_own():
    tasks = [
        OwnTaskRow(1, "libplacebo", "link/libplacebo", START, "7.387.0-2"),
        OwnTaskRow(2, "rust-dolby-vision", "link/rust-dolby-vision", None, None),
    ]
    return _own(
        ALLOWLIST,
        source="libplacebo",
        case="allowlist-needed",
        version="7.387.0-2",
        tasks=tasks,
        shared="rust-dolby-vision/i386",
    )


def test_a_dependency_built_on_the_partial_architecture_is_fix_released():
    own = _allowlist_own()
    reader = FakeReader(
        release={"rust-dolby-vision": [spub("3.3.1-1", START)]},
        builds={("rust-dolby-vision", "3.3.1-1"): [build("i386", "Successfully built")]},
    )
    found = _evidence(own, reader, task=own.tasks[1], statuses={"libplacebo": "New"})
    assert found.status == "Fix Released"
    assert "rust-dolby-vision 3.3.1-1 built successfully on i386" in found.comment


def test_a_dependency_never_built_is_invalid_once_every_blocked_task_is_closed():
    own = _allowlist_own()
    reader = FakeReader(release={"rust-dolby-vision": [spub("3.3.1-1", START)]})
    task = own.tasks[1]
    assert _evidence(own, reader, task=task, statuses={"libplacebo": "New"}) is None
    found = _evidence(own, reader, task=task, statuses={"libplacebo": "Fix Released"})
    assert found.status == "Invalid"
    assert "rust-dolby-vision is no longer needed on i386" in found.comment
    # a blocked task this run closes counts as closed
    closed_now = _evidence(
        own, reader, task=task, statuses={"libplacebo": "New"}, closing_now={"libplacebo"}
    )
    assert closed_now.status == "Invalid"


def test_a_blocked_allowlist_task_closes_only_on_its_blockage_clearing():
    own = _allowlist_own()
    assert _evidence(own, FakeReader()) is None
    reader = FakeReader(release={"libplacebo": [spub("7.387.0-2", LATER)]})
    assert _evidence(own, reader).status == "Fix Released"
