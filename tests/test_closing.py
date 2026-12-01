"""Fix evidence for closing pmtriage's own bugs (ticket 04; slice 17): read
from publication records, per case, never from the package leaving the
excuses; and its near-misses."""

import dataclasses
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


def _evidence(
    own, reader, view=None, task=None, statuses=None, closing_now=frozenset(), latest=None
):
    kwargs = {} if latest is None else {"latest": lambda source, case, start, subject: latest}
    return closing.evidence(
        own,
        task or own.tasks[0],
        reader=reader,
        series="tenacious",
        view=view or closing.RunView(),
        statuses=statuses or {},
        closing=set(closing_now),
        **kwargs,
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


def _with_condition(own, condition):
    return dataclasses.replace(own, condition=condition)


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


DOVI_I386 = deb_stanza("libdovi-dev", "3.3.1-1", Source="rust-dolby-vision", Architecture="i386")


def test_the_need_met_on_the_partial_architecture_is_fix_released():
    own = _allowlist_own()
    archive = FakeArchive({"i386": {"release": [DOVI_I386]}})
    found = _evidence(
        own, FakeReader(archive=archive), task=own.tasks[1], statuses={"libplacebo": "New"}
    )
    assert found.status == "Fix Released"
    assert "is now built on i386 in tenacious: libdovi-dev" in found.comment


def test_the_need_met_by_another_source_is_not_the_dependencys_fix():
    """Another provider meets it on i386: says nothing of this source."""
    own = _allowlist_own()
    other = deb_stanza("libdovi-dev", "3.3.1-1", Source="dovi-fork", Architecture="i386")
    archive = FakeArchive({"i386": {"release": [other]}})
    reader = FakeReader(archive=archive)
    assert _evidence(own, reader, task=own.tasks[1], statuses={"libplacebo": "New"}) is None


def test_through_a_chain_the_dependencys_own_binaries_are_the_evidence():
    need = ALLOWLIST.needs[0].model_copy(
        update={"relation": "libplacebo-dev-deps", "chain": ["middle"]}
    )
    own = _allowlist_own()
    own = _with_condition(own, ALLOWLIST.model_copy(update={"needs": [need]}))
    task = own.tasks[1]
    assert _evidence(own, FakeReader(), task=task, statuses={"libplacebo": "New"}) is None
    reader = FakeReader(archive=FakeArchive({"i386": {"release": [DOVI_I386]}}))
    found = _evidence(own, reader, task=task, statuses={"libplacebo": "New"})
    assert found.status == "Fix Released"


def test_a_binary_on_the_partial_architecture_that_misses_the_version_is_no_evidence():
    """A version constraint the built binary does not meet: the need stays
    unmet (ticket 13, amendment 2)."""
    need = ALLOWLIST.needs[0].model_copy(update={"relation": "libdovi-dev (<< 3)"})
    own = _allowlist_own()
    own = _with_condition(own, ALLOWLIST.model_copy(update={"needs": [need]}))
    archive = FakeArchive({"i386": {"release": [DOVI_I386]}})
    reader = FakeReader(archive=archive)
    assert _evidence(own, reader, task=own.tasks[1], statuses={"libplacebo": "New"}) is None


def test_a_build_that_no_longer_gives_the_needed_binary_is_no_evidence():
    """A newer version built on i386 but without libdovi-dev meets no need
    (ticket 13, amendment 2)."""
    own = _allowlist_own()
    reader = FakeReader(
        {"libdovi-dev": [pub("amd64", "rust-dolby-vision", "3.4-1", pocket="Release")]},
        release={"rust-dolby-vision": [spub("3.4-1", START)]},
        builds={("rust-dolby-vision", "3.4-1"): [build("i386", "Successfully built")]},
    )
    task = own.tasks[1]
    assert _evidence(own, reader, task=task, statuses={"libplacebo": "New"}) is None
    # and a successful build, its binary gone, is never "never built"
    closed = {"libplacebo": "Fix Released"}
    assert _evidence(own, reader, task=task, statuses=closed) is None


def test_a_superseded_successful_build_is_not_never_built():
    own = _allowlist_own()
    reader = FakeReader(
        release={"rust-dolby-vision": [spub("3.3.1-1", START, LATER)]},
        builds={("rust-dolby-vision", "3.3.1-1"): [build("i386", "Successfully built")]},
    )
    task = own.tasks[1]
    assert _evidence(own, reader, task=task, statuses={"libplacebo": "Fix Released"}) is None


def test_a_dependency_never_built_is_invalid_once_every_blocked_task_is_closed():
    own = _allowlist_own()
    reader = FakeReader(release={"rust-dolby-vision": [spub("3.3.1-1", START)]})
    task = own.tasks[1]
    assert _evidence(own, reader, task=task, statuses={"libplacebo": "New"}) is None
    found = _evidence(own, reader, task=task, statuses={"libplacebo": "Fix Released"})
    assert found.status == "Invalid"
    # a blocked task pmtriage closed and a person reopened is open
    assert _evidence(own, reader, task=task, statuses={"libplacebo": "Confirmed"}) is None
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


def test_a_pending_release_publication_is_no_migration():
    reader = FakeReader(
        {"libhello1": [pub("amd64", "hello", "1.0-1")]},
        release={"hello": [spub("2.0-1", LATER, status="Pending")]},
    )
    assert _evidence(_own(LEFTOVER), reader) is None


def test_a_deleted_superseding_upload_ends_the_blockage():
    """The blockage's newest upload deleted, nothing newer: Invalid, naming it."""
    pubs = [spub("2.0-1", START, FILED), spub("2.1-1", FILED, LATER, "Deleted")]
    reader = FakeReader({"libhello1": [pub("amd64", "hello", "1.0-1")]}, sources={"hello": pubs})
    found = _evidence(_own(LEFTOVER), reader)
    assert found.status == "Invalid"
    assert "hello 2.1-1 was deleted" in found.comment


def test_a_mixed_dropped_architecture_bug_closes_under_the_narrowed_row():
    virtual = DROPPED.dropped[0].model_copy(update={"variant": "virtual", "architecture": "i386"})
    mixed = DROPPED.model_copy(update={"dropped": [virtual, *DROPPED.dropped]})
    own = _own(mixed, case="dropped-architecture")
    assert closing.policy_row(own) == "dropped-architecture-narrowed"


def test_a_virtual_bug_now_narrowed_is_decided_by_the_narrowed_row():
    """An update comment says this run's condition: its row is the current
    variant's, not the filed one's (slice 18 review)."""
    virtual = DROPPED.dropped[0].model_copy(update={"variant": "virtual"})
    filed = DROPPED.model_copy(update={"dropped": [virtual]})
    own = _own(filed, case="dropped-architecture")
    assert closing.policy_row(own) == "dropped-architecture-virtual"
    assert closing.policy_row(own, DROPPED) == "dropped-architecture-narrowed"


def test_an_ftbfs_lookup_failure_this_run_is_a_lookup_failure_not_the_filed_set():
    view = closing.RunView()
    view.add("hello", "ftbfs", closing.Result("lookup-failed", None, None, None))
    reader = _ftbfs_reader(
        [build("amd64", "Successfully built"), build("arm64", "Successfully built")]
    )
    with pytest.raises(LookupFailedError):
        _evidence(_own(FTBFS, case="ftbfs"), reader, view)


def test_ftbfs_uses_the_latest_stored_failing_set_when_this_run_did_not_match():
    """A retry building on arm64: this run's ftbfs does not match; the
    latest stored condition (amd64 and arm64) still needs arm64 built."""
    only_amd64 = FTBFS.model_copy(update={"failed": FTBFS.failed[:1]})
    reader = _ftbfs_reader(
        [build("amd64", "Successfully built"), build("arm64", "Currently building")]
    )
    assert _evidence(_own(only_amd64, case="ftbfs"), reader, latest=FTBFS) is None


def test_a_source_in_main_mismatch_still_listed_is_no_mir_evidence():
    view = _mir_view(closing.Result("report-only", "source-in-main", None, None))
    assert _evidence(_mir_own(), FakeReader(), view) is None


def test_a_successful_build_behind_a_later_failure_is_not_never_built():
    own = _allowlist_own()
    reader = FakeReader(
        release={"rust-dolby-vision": [spub("3.3.1-1", START)]},
        builds={
            ("rust-dolby-vision", "3.3.1-1"): [
                build("i386", "Failed to build", series="tenacious"),
                build("i386", "Successfully built", series="stonking"),
            ]
        },
    )
    task = own.tasks[1]
    assert _evidence(own, reader, task=task, statuses={"libplacebo": "Fix Released"}) is None


def test_a_blocked_allowlist_task_closes_once_its_build_need_built():
    """Either remedy ends in a build on the partial architecture."""
    own = _allowlist_own()
    pubs = {"libplacebo": [spub("7.387.0-2", START)]}
    failing = FakeReader(
        sources=pubs, builds={("libplacebo", "7.387.0-2"): [build("i386", "Dependency wait")]}
    )
    assert _evidence(own, failing) is None
    building = FakeReader(
        sources=pubs, builds={("libplacebo", "7.387.0-2"): [build("i386", "Needs building")]}
    )
    assert _evidence(own, building) is None
    built = FakeReader(
        sources=pubs, builds={("libplacebo", "7.387.0-2"): [build("i386", "Successfully built")]}
    )
    found = _evidence(own, built)
    assert found.status == "Fix Released"
    assert "libplacebo 7.387.0-2 built successfully on i386" in found.comment


RUNTIME = ALLOWLIST.model_copy(
    update={
        "needs": [
            ALLOWLIST.needs[0].model_copy(
                update={"path": "runtime", "binary": "libplacebo349", "relation": "libdovi3"}
            )
        ]
    }
)


def _runtime_own():
    own = _allowlist_own()
    return _with_condition(own, RUNTIME)


def test_a_runtime_need_now_met_on_the_partial_architecture_closes_the_blocked_task():
    archive = FakeArchive({"i386": {"release": [deb_stanza("libdovi3", "3.3.1-1")]}})
    reader = FakeReader(sources={"libplacebo": [spub("7.387.0-2", START)]}, archive=archive)
    found = _evidence(_runtime_own(), reader)
    assert "libdovi3 is now in tenacious on i386" in found.comment


def test_a_new_upload_whose_binary_no_longer_depends_closes_the_blocked_task():
    stanza = deb_stanza(
        "libplacebo349", "7.387.0-3", Source="libplacebo", Architecture="i386", Depends="libc6"
    )
    archive = FakeArchive({"i386": {"proposed": [stanza]}})
    pubs = [spub("7.387.0-2", START, LATER), spub("7.387.0-3", LATER)]
    reader = FakeReader(sources={"libplacebo": pubs}, archive=archive)
    found = _evidence(_runtime_own(), reader)
    assert "libplacebo349 7.387.0-3 on i386 no longer depends on libdovi3" in found.comment
    # the same upload, still depending: no evidence
    still = deb_stanza(
        "libplacebo349", "7.387.0-3", Source="libplacebo", Architecture="i386", Depends="libdovi3"
    )
    reader.archive = FakeArchive({"i386": {"proposed": [still]}})
    assert _evidence(_runtime_own(), reader) is None


def test_dropped_architecture_reads_the_release_pocket_only():
    """A copy left in -proposed is leftover binary's case, with its own bug."""
    data = DROPPED.model_dump()
    data["dropped"][0]["binaries"][0]["pockets"] = ["Proposed", "Release"]
    both = DroppedArchitectureCondition.model_validate(data)
    reader = FakeReader({"hello": [pub("armhf", "hello", "1.0-1", pocket="Proposed")]})
    found = _evidence(_own(both, case="dropped-architecture"), reader)
    assert found.status == "Fix Released"
    assert "no longer in the tenacious release pocket: armhf: hello 1.0-1" in found.comment


def test_a_mir_dependency_set_aside_beside_another_is_still_listed():
    """python-invoke's line is still in the excuse, set aside by the case
    (its source in main by now) beside another source's: no evidence."""
    view = _mir_view(closing.Result("would-file", "dry-run", "python-fabric", None))
    view.facts["hello"] = package_facts(
        "hello",
        new_version="2.0-1",
        component_mismatches=[
            ComponentMismatch(binary="hello", dependency="python3-invoke", architectures=["all"]),
            ComponentMismatch(binary="hello", dependency="python3-fabric", architectures=["all"]),
        ],
    )
    reader = FakeReader(
        {
            "python3-invoke": [pub("amd64", "python-invoke", "2.2-1", pocket="Release")],
            "python3-fabric": [pub("amd64", "python-fabric", "3.2-1", pocket="Release")],
        }
    )
    assert _evidence(_mir_own(), reader, view) is None
    # gone from the excuse: evidence
    view.facts["hello"] = package_facts(
        "hello",
        new_version="2.0-1",
        component_mismatches=[
            ComponentMismatch(binary="hello", dependency="python3-fabric", architectures=["all"])
        ],
    )
    assert _evidence(_mir_own(), reader, view).status == "Fix Released"


def test_every_case_defines_its_fix_evidence_and_closing_checks_it():
    """A new case is incomplete until its module says what fixes its bugs."""
    from pmtriage import run

    for case in run.CASES:
        assert callable(getattr(case, "fix_evidence", None)), case.CASE
    assert {m.CASE for m in closing.CASE_MODULES} == {c.CASE for c in run.CASES}


def test_a_build_need_reads_the_newest_series_record():
    """tenacious waiting, an older series built: not built (newest series wins)."""
    own = _allowlist_own()
    reader = FakeReader(
        sources={"libplacebo": [spub("7.387.0-2", START)]},
        builds={
            ("libplacebo", "7.387.0-2"): [
                build("i386", "Dependency wait", series="tenacious"),
                build("i386", "Successfully built", series="stonking"),
            ]
        },
    )
    assert _evidence(own, reader) is None


def test_each_allowlist_bug_of_a_package_reads_its_own_condition():
    """harfbuzz needs glew and glfw3: the glew bug's task reads glew's
    condition, never glfw3's stored later (subject)."""
    asked = []

    def latest(source, case, start, subject):
        asked.append(subject)
        return None

    own = _allowlist_own()
    reader = FakeReader(sources={"libplacebo": [spub("7.387.0-2", START)]})
    closing.evidence(
        own,
        own.tasks[0],
        reader=reader,
        series="tenacious",
        view=closing.RunView(),
        statuses={},
        latest=latest,
    )
    assert asked == ["rust-dolby-vision/i386"]
