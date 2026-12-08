"""Case ``missing-from-ubuntu`` (slice 12; tickets 01, 02).

The package needs, at runtime (an unsatisfiable-dependency excuse line,
read with the binary's own Depends) or to build (a dependency wait),
something in neither the release pocket nor -proposed. Waiting on a
package in -proposed, or on one the release pocket holds, files nothing.
"""

import pytest

from pmtriage import builds
from pmtriage.cases import missing_from_ubuntu
from pmtriage.facts import from_excuse
from pmtriage.lp_read import Upload

from .fakes import FakeArchive, FakeReader, build, deb_stanza

SOURCE, OLD, NEW = "golang-github-gocsaf-csaf", "3.5.0-1", "3.6.0+dfsg-1"
CSAF_TOOLS = deb_stanza(
    "csaf-tools", NEW, Source=SOURCE, Depends="libc6 (>= 2.34), csaf-oasis-schemas"
)


def excuse(lines=(), reasons=("depends",), missing=(), age=11.3, dependencies=None):
    entry = {
        "source": SOURCE,
        "old-version": OLD,
        "new-version": NEW,
        "reason": list(reasons),
        "excuses": list(lines),
        "policy_info": {"age": {"current-age": age}},
    }
    if missing:
        entry["missing-builds"] = {"on-architectures": list(missing)}
    if dependencies:
        entry["dependencies"] = dependencies
    return from_excuse(entry)


def unsat(arch="amd64", binary="csaf-tools"):
    return f"{binary}/{arch} has unsatisfiable dependency"


def evaluate(facts, reader=None, archive=None):
    reader = reader or FakeReader()
    if archive is not None:
        reader.archive = archive
    found = builds.gather(facts, reader, save_log=lambda data: "log")
    facts = facts.model_copy(update={"builds": found})
    [result] = missing_from_ubuntu.evaluate(
        facts, reader, series="tenacious", read_log=lambda name: b""
    )
    return result


def depwait(arch, dependencies):
    """A reader whose candidate waits on ``dependencies`` on ``arch``."""
    return FakeReader(
        builds={(SOURCE, NEW): [build(arch, "Dependency wait", dependencies=dependencies)]}
    )


def unmet(result):
    return [(u.architecture, u.path, u.binary, u.relation) for u in result.condition.unmet]


def test_a_runtime_dependency_in_neither_pocket_is_missing():
    archive = FakeArchive(
        {"amd64": {"release": [deb_stanza("libc6", "2.42-1")], "proposed": [CSAF_TOOLS]}}
    )
    result = evaluate(excuse([unsat()]), archive=archive)
    assert (result.case, result.status) == ("missing-from-ubuntu", "matched")
    assert unmet(result) == [("amd64", "runtime", "csaf-tools", "csaf-oasis-schemas")]
    assert result.condition.unmet[0].quoted == "csaf-tools/amd64 has unsatisfiable dependency"
    assert result.condition.architectures() == ["amd64"]
    assert result.proposal.target == f"ubuntu/+source/{SOURCE}"
    assert result.proposal.tags == ["tenacious", "update-excuse", "missing-from-ubuntu"]
    assert "csaf-oasis-schemas" in result.proposal.title
    assert "csaf-tools/amd64 has unsatisfiable dependency" in result.proposal.body
    assert "Depends: libc6 (>= 2.34), csaf-oasis-schemas" in result.proposal.body


def test_a_build_dependency_version_nothing_meets_is_missing():
    reader = depwait("armhf", "python3-numba (>= 0.60)")
    archive = FakeArchive({"armhf": {"release": [deb_stanza("python3-numba", "0.59-1")]}})
    result = evaluate(excuse(reasons=["missingbuild"], missing=["armhf"]), reader, archive)
    assert result.status == "matched"
    assert unmet(result) == [("armhf", "build", None, "python3-numba (>= 0.60)")]
    assert result.condition.unmet[0].quoted == "python3-numba (>= 0.60)"
    assert "python3-numba (>= 0.60)" in result.proposal.body
    assert "armhf" in result.proposal.body


def test_waiting_on_a_package_in_proposed_files_nothing():
    reader = depwait("amd64", "python3-ast-serialize (>= 0.13.0), libc6")
    archive = FakeArchive(
        {
            "amd64": {
                "release": [deb_stanza("libc6", "2.42-1")],
                "proposed": [deb_stanza("python3-ast-serialize", "0.13.0-1")],
            }
        }
    )
    result = evaluate(excuse(reasons=["missingbuild"], missing=["amd64"]), reader, archive)
    assert result.status == "waiting-in-proposed"
    assert "python3-ast-serialize (>= 0.13.0)" in result.detail
    # Named on the package's other bugs as what it is (journal #31).
    assert result.blocker == "waits for python3-ast-serialize (>= 0.13.0), still in -proposed"
    assert result.proposal is None


def test_a_binary_of_a_proposed_source_not_yet_built_is_waiting():
    reader = depwait("amd64", "gradle (>= 4.10.3)")
    archive = FakeArchive(
        {
            "amd64": {
                "sources": [
                    "Package: gradle\nVersion: 4.10.3-1\nBinary: gradle\nArchitecture: all\n"
                ]
            }
        }
    )
    result = evaluate(excuse(reasons=["missingbuild"], missing=["amd64"]), reader, archive)
    assert result.status == "waiting-in-proposed"


def test_every_dependency_in_the_release_pocket_files_nothing():
    """The dependency exists but is itself not installable: a deeper problem."""
    archive = FakeArchive(
        {
            "amd64": {
                "release": [deb_stanza("libc6", "2.42-1"), deb_stanza("csaf-oasis-schemas", "1")],
                "proposed": [CSAF_TOOLS],
            }
        }
    )
    result = evaluate(excuse([unsat()]), archive=archive)
    assert result.status == "dependency-present"
    assert result.blocker == "needs a dependency that is in tenacious but cannot be installed"
    assert result.proposal is None


def test_a_dependency_wait_on_architecture_is_only_is_left_to_dropped_architecture():
    archive = FakeArchive()
    result = evaluate(
        excuse(reasons=["missingbuild"], missing=["s390x"]),
        depwait("s390x", "architecture-is-little-endian"),
        archive,
    )
    assert result.status == "not-matched"


def test_architecture_is_beside_a_missing_name_still_matches_on_the_name():
    reader = depwait("armhf", "architecture-is-64-bit, libeckit-dev")
    result = evaluate(excuse(reasons=["missingbuild"], missing=["armhf"]), reader)
    assert unmet(result) == [("armhf", "build", None, "libeckit-dev")]


def test_a_failed_index_download_is_lookup_failed():
    archive = FakeArchive(failing={"amd64"})
    result = evaluate(excuse([unsat()]), archive=archive)
    assert result.status == "lookup-failed"
    assert result.failed_lookups == ["archive-index:amd64"]
    assert "binary-amd64" in result.detail


def test_a_package_with_no_dependency_problem_reads_no_index():
    archive = FakeArchive()
    assert evaluate(excuse(reasons=["autopkgtest"]), archive=archive).status == "not-matched"
    assert archive.calls == []


def test_an_unsatisfiable_binary_not_in_proposed_is_not_confirmed():
    """Published or removed since britney ran: its Depends are unknown."""
    archive = FakeArchive({"amd64": {"release": [deb_stanza("libc6", "2.42-1")]}})
    result = evaluate(excuse([unsat()]), archive=archive)
    assert result.status == "not-confirmed"
    assert "csaf-tools" in result.detail


def test_one_unmet_relation_on_several_architectures_is_one_entry_per_architecture():
    held = {"proposed": [CSAF_TOOLS]}
    archive = FakeArchive({"amd64": held, "arm64": held})
    result = evaluate(excuse([unsat("amd64"), unsat("arm64")]), archive=archive)
    assert [(a, rel) for a, _, _, rel in unmet(result)] == [
        ("amd64", "libc6 (>= 2.34)"),
        ("amd64", "csaf-oasis-schemas"),
        ("arm64", "libc6 (>= 2.34)"),
        ("arm64", "csaf-oasis-schemas"),
    ]
    assert result.condition.architectures() == ["amd64", "arm64"]


@pytest.mark.parametrize(
    "upload, assignee, subscribers",
    [
        (Upload(kind="upload", author="jbicha", sponsor=None), "jbicha", []),
        (Upload(kind="upload", author="newdev", sponsor="seb128"), "newdev", ["seb128"]),
        (Upload(kind="auto-sync", author=None, sponsor=None), None, []),
    ],
)
def test_assigned_as_for_ftbfs(upload, assignee, subscribers):
    reader = FakeReader(uploads={(SOURCE, NEW): upload})
    archive = FakeArchive({"amd64": {"proposed": [CSAF_TOOLS]}})
    result = evaluate(excuse([unsat()]), reader, archive)
    assert (result.proposal.assignee, result.proposal.subscribers) == (assignee, subscribers)


def test_a_failed_upload_read_is_lookup_failed():
    reader = FakeReader(failing={f"upload:{SOURCE}/{NEW}"})
    archive = FakeArchive({"amd64": {"proposed": [CSAF_TOOLS]}})
    result = evaluate(excuse([unsat()]), reader, archive)
    assert (result.status, result.failed_lookups) == ("lookup-failed", ["upload"])


def test_blocked_by_another_item_is_waiting_in_proposed_without_reading_an_index():
    """Britney's own items are in -proposed: they migrate together."""
    archive = FakeArchive()
    facts = excuse(dependencies={"blocked-by": ["shadow"], "migrate-after": ["perl"]})
    result = evaluate(facts, archive=archive)
    assert result.status == "waiting-in-proposed"
    assert result.detail == "waiting on shadow in -proposed"
    assert archive.calls == []


def test_migrate_after_alone_is_an_order_not_a_wait():
    """Run 40: 908 sources had only ``migrate-after: perl``, nearly all
    blocked by their autopkgtests, not by perl."""
    facts = excuse(reasons=["autopkgtest"], dependencies={"migrate-after": ["perl"]})
    assert evaluate(facts).status == "not-matched"


def test_a_missing_dependency_matches_even_when_also_blocked_by_another_item():
    archive = FakeArchive({"amd64": {"proposed": [CSAF_TOOLS]}})
    facts = excuse([unsat()], dependencies={"blocked-by": ["shadow"]})
    result = evaluate(facts, archive=archive)
    assert result.status == "matched"
    # Set aside, still blocking: named on its bug (journal #31).
    assert result.set_aside == ["waits for shadow, still in -proposed"]
    # This archive has no libc6 either.
    assert result.blocker == (
        "needs libc6 (>= 2.34), csaf-oasis-schemas, which Ubuntu does not provide"
    )


def test_a_relation_on_another_architecture_alone_is_not_confirmed():
    tools = deb_stanza("csaf-tools", NEW, Source=SOURCE, Depends="libc6, libfoo1:i386")
    archive = FakeArchive(
        {"amd64": {"release": [deb_stanza("libc6", "2.42-1")], "proposed": [tools]}}
    )
    result = evaluate(excuse([unsat()]), archive=archive)
    assert result.status == "not-confirmed"
    assert "libfoo1:i386" in result.detail


def test_a_match_names_what_it_could_not_confirm():
    tools = deb_stanza(
        "csaf-tools", NEW, Source=SOURCE, Depends="csaf-oasis-schemas, libfoo1:i386"
    )
    archive = FakeArchive({"amd64": {"proposed": [tools]}})
    result = evaluate(excuse([unsat(), unsat(binary="csaf-gone")]), archive=archive)
    assert result.status == "matched"
    assert unmet(result) == [("amd64", "runtime", "csaf-tools", "csaf-oasis-schemas")]
    assert "not confirmed: libfoo1:i386 (amd64), csaf-gone/amd64 not in -proposed" in result.detail


def test_a_build_dependency_built_only_on_another_architecture_is_left_to_allowlist_needed():
    """Ticket 13: jpeg-xl 0.13.0-1ubuntu1 waits on i386 for
    libgoogle-perftools-dev, built on amd64 only. Not missing from Ubuntu:
    allowlist needed's (amendment point 8)."""
    reader = depwait("i386", "libgoogle-perftools-dev")
    archive = FakeArchive(
        {"amd64": {"release": [deb_stanza("libgoogle-perftools-dev", "2.16-1")]}}
    )
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == "not-matched"
    assert result.proposal is None


def test_a_relation_only_the_blocked_package_itself_builds_elsewhere_is_not_handed_over():
    """Its own binary not built on i386 is its own build's business:
    allowlist needed leaves it, so it is reported here (slice 13b review)."""
    reader = depwait("i386", "csaf-data")
    archive = FakeArchive({"amd64": {"release": [deb_stanza("csaf-data", OLD, Source=SOURCE)]}})
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == "dependency-not-built"
    assert result.detail == "dependency not built on i386: csaf-data"


def test_a_relation_any_met_only_by_a_multi_arch_no_binary_is_not_handed_over():
    """``foo:any`` needs ``Multi-Arch: allowed`` elsewhere too: enabling a
    ``Multi-Arch: no`` foo would not meet it (slice 13b review)."""
    reader = depwait("i386", "python3-dev:any")
    archive = FakeArchive(
        {"amd64": {"release": [deb_stanza("python3-dev", "3.14-1", Multi_Arch="no")]}}
    )
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == "matched"


def test_a_need_mixing_an_allowlist_relation_with_one_in_proposed_is_not_matched():
    reader = depwait("i386", "libgoogle-perftools-dev, libbar-dev")
    archive = FakeArchive(
        {
            "amd64": {"release": [deb_stanza("libgoogle-perftools-dev", "2.16-1")]},
            "i386": {"proposed": [deb_stanza("libbar-dev", "1.0-1")]},
        }
    )
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == "not-matched"


def test_a_dependency_built_only_on_another_architecture_than_a_full_one_is_report_only():
    """Ticket 13: on a full architecture the shape is a restriction or a
    failed build, not an allowlist request (design journal #27)."""
    reader = depwait("armhf", "libgiac-dev")
    archive = FakeArchive({"amd64": {"release": [deb_stanza("libgiac-dev", "2.0-1")]}})
    result = evaluate(excuse(reasons=["missingbuild"], missing=["armhf"]), reader, archive)
    assert result.status == "dependency-not-built"
    assert result.detail == "dependency not built on armhf: libgiac-dev"
    assert result.set_aside == ["needs, on armhf, libgiac-dev, not built there"]


LIBFOO_SOURCE = "Package: libfoo\nVersion: 2.0-1\nBinary: libfoo-dev\nArchitecture: any\n"


@pytest.mark.parametrize(
    "records, status",
    [
        ([], "not-matched"),
        (
            [build("i386", "Needs building", source="libfoo", version="2.0-1")],
            "waiting-in-proposed",
        ),
    ],
)
def test_on_a_partial_architecture_an_unbuilt_proposed_source_waits_only_with_a_build_record(
    records, status
):
    """Ticket 13 (amendment, point 6): ``Architecture: any`` does not put a
    source on the i386 allowlist; without a build record there it will
    never build."""
    reader = FakeReader(
        builds={
            (SOURCE, NEW): [build("i386", "Dependency wait", dependencies="libfoo-dev")],
            ("libfoo", "2.0-1"): records,
        }
    )
    archive = FakeArchive(
        {
            "amd64": {"proposed": [deb_stanza("libfoo-dev", "2.0-1", Source="libfoo")]},
            "i386": {"sources": [LIBFOO_SOURCE]},
        }
    )
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == status


@pytest.mark.parametrize("architecture_field", ["any", "i386"])
def test_a_dependency_only_in_proposed_sources_without_an_i386_record_is_not_built_there(
    architecture_field,
):
    """Review of the follow-up: no binary of libfoo is published anywhere
    yet. Its source is in Ubuntu, so it is not missing; it will not build
    on i386, so it is not waiting either."""
    reader = depwait("i386", "libfoo-dev")
    source = LIBFOO_SOURCE.replace("Architecture: any", f"Architecture: {architecture_field}")
    archive = FakeArchive({a: {"sources": [source]} for a in ("amd64", "i386")})
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == "dependency-not-built"
    assert result.detail == "dependency not built on i386: libfoo-dev"


def test_another_architecture_does_not_meet_an_explicit_i386_qualifier():
    """An amd64 libfoo-dev is not libfoo-dev:i386: still missing from Ubuntu."""
    reader = depwait("i386", "libfoo-dev:i386")
    archive = FakeArchive({"amd64": {"release": [deb_stanza("libfoo-dev", "2.0-1")]}})
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == "matched"
    assert unmet(result) == [("i386", "build", None, "libfoo-dev:i386")]


@pytest.mark.parametrize(
    "source",
    [
        "Package: gradle\nVersion: 4.10.3-1\nBinary: gradle\nArchitecture: all\n",
        "Package: gradle\nVersion: 4.10.3-1\nBinary: gradle, libgradle-jni\n"
        "Architecture: any all\nPackage-List:\n gradle deb java optional arch=all\n"
        " libgradle-jni deb java optional arch=any\n",
    ],
    ids=["architecture-field", "package-list"],
)
def test_on_a_partial_architecture_an_arch_all_binary_waits_without_a_build_record(source):
    """Review of the follow-up: built once, on amd64, and published on
    every architecture."""
    reader = depwait("i386", "gradle (>= 4.10.3)")
    archive = FakeArchive({"i386": {"sources": [source]}})
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == "waiting-in-proposed"


def test_an_i386_build_record_of_an_older_series_does_not_count():
    """Review of the follow-up: the version's i386 build in stonking does
    not put it on tenacious's allowlist."""
    reader = FakeReader(
        builds={
            (SOURCE, NEW): [build("i386", "Dependency wait", dependencies="libfoo-dev")],
            ("libfoo", "2.0-1"): [
                build("i386", "Successfully built", series="stonking", source="libfoo")
            ],
        }
    )
    archive = FakeArchive({"i386": {"sources": [LIBFOO_SOURCE]}})
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == "dependency-not-built"


def test_a_version_that_cannot_meet_the_relation_reads_no_build_record():
    """Review of the follow-up: libfoo 2.0-1 cannot meet ``>= 3``, so its
    build records are not read, and a failed read cannot hide the match."""
    reader = depwait("i386", "libfoo-dev (>= 3)")
    reader.failing.add("builds:libfoo/2.0-1")
    archive = FakeArchive({"i386": {"sources": [LIBFOO_SOURCE]}})
    result = evaluate(excuse(reasons=["missingbuild"], missing=["i386"]), reader, archive)
    assert result.status == "matched"
    assert not [c for c in reader.calls if c[:2] == ("builds", "libfoo")]


def test_a_match_beside_a_dependency_not_built_names_it_set_aside():
    # Kimi's review: kept in the detail only, it never reached the body.
    reader = depwait("armhf", "libgiac-dev, csaf-oasis-schemas")
    archive = FakeArchive({"amd64": {"release": [deb_stanza("libgiac-dev", "2.0-1")]}})
    result = evaluate(excuse(reasons=["missingbuild"], missing=["armhf"]), reader, archive)
    assert result.status == "matched"
    assert result.set_aside == ["needs, on armhf, libgiac-dev, not built there"]


def test_a_dependency_not_built_keeps_a_wait_in_proposed_named():
    # GPT's second review: shadow's wait was dropped.
    reader = depwait("armhf", "libgiac-dev")
    archive = FakeArchive({"amd64": {"release": [deb_stanza("libgiac-dev", "2.0-1")]}})
    facts = excuse(reasons=["missingbuild"], missing=["armhf"])
    facts = facts.model_copy(update={"blocked_by": ["shadow"]})
    result = evaluate(facts, reader, archive)
    assert result.status == "dependency-not-built"
    assert result.set_aside == [
        "needs, on armhf, libgiac-dev, not built there",
        "waits for shadow, still in -proposed",
    ]


def test_a_need_handed_to_allowlist_needed_keeps_a_wait_in_proposed_named():
    # Kimi's second review: allowlist needed's bug names the wait.
    reader = depwait("i386", "libgoogle-perftools-dev")
    archive = FakeArchive(
        {"amd64": {"release": [deb_stanza("libgoogle-perftools-dev", "2.16-1")]}}
    )
    facts = excuse(reasons=["missingbuild"], missing=["i386"])
    facts = facts.model_copy(update={"blocked_by": ["shadow"]})
    result = evaluate(facts, reader, archive)
    assert result.status == "not-matched"
    assert result.set_aside == ["waits for shadow, still in -proposed"]
