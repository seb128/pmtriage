"""Is it in Ubuntu: the archive index of one architecture (slice 12).

Built from the ``Packages`` indexes of the release and -proposed pockets
and the ``Sources`` index of -proposed; each clause of a relation is
resolved to where it can be met, release first.
"""

import pytest

from pmtriage.archive import ArchiveIndex

from .fakes import deb_stanza


def packages(*stanzas):
    return "\n".join(stanzas).encode()


def stanza(name, version, **fields):
    return deb_stanza(name, version, **{"Architecture": "amd64", **fields})


def index(release=(), proposed=(), proposed_sources=(), architecture="amd64"):
    return ArchiveIndex.parse(
        architecture,
        release=[packages(*release)],
        proposed=[packages(*proposed)],
        proposed_sources=[packages(*proposed_sources)],
    )


def where(idx, relations):
    return [(r.relation, r.where) for r in idx.resolve(relations)]


def test_a_name_in_the_release_pocket_is_there_and_an_unknown_one_is_missing():
    idx = index(release=[stanza("libfoo1", "1.0-1")])
    assert where(idx, "libfoo1, libbar1") == [("libfoo1", "release"), ("libbar1", "missing")]


def test_a_version_nothing_meets_is_missing():
    idx = index(release=[stanza("gradle", "4.4.1-20")])
    assert where(idx, "gradle (>= 4.10.3), gradle (>= 4.4)") == [
        ("gradle (>= 4.10.3)", "missing"),
        ("gradle (>= 4.4)", "release"),
    ]


def test_a_dependency_met_only_through_provides_is_not_missing():
    idx = index(
        release=[
            stanza("mawk", "1.3.4-1", Provides="awk"),
            stanza("libjpeg-turbo8-dev", "2.1.5-1", Provides="libjpeg-dev (= 8c)"),
        ]
    )
    assert where(idx, "awk, libjpeg-dev (>= 8), libjpeg-dev (>= 9)") == [
        ("awk", "release"),
        ("libjpeg-dev (>= 8)", "release"),
        ("libjpeg-dev (>= 9)", "missing"),
    ]


def test_an_unversioned_provides_never_meets_a_versioned_dependency():
    idx = index(release=[stanza("mawk", "1.3.4-1", Provides="awk")])
    assert where(idx, "awk (>= 1)") == [("awk (>= 1)", "missing")]


def source(name, version, binaries, *, architecture="any", package_list=None):
    """A ``Sources`` stanza; ``architecture=None`` leaves the field out."""
    lines = [f"Package: {name}", f"Version: {version}", f"Binary: {binaries}"]
    if architecture:
        lines.append(f"Architecture: {architecture}")
    if package_list:
        lines += ["Package-List:", *(f" {entry}" for entry in package_list)]
    return "\n".join(lines) + "\n"


def test_present_only_in_proposed_is_waiting_not_missing():
    idx = index(
        release=[stanza("python3-pysam", "0.22-1")],
        proposed=[stanza("python3-pysam", "0.23-1"), stanza("python3-ocp", "7.8-1")],
    )
    assert where(idx, "python3-pysam (>= 0.23), python3-ocp, python3-pysam") == [
        ("python3-pysam (>= 0.23)", "proposed"),
        ("python3-ocp", "proposed"),
        ("python3-pysam", "release"),
    ]


def test_a_binary_of_a_proposed_source_not_yet_built_is_waiting_not_missing():
    idx = index(proposed_sources=[source("gradle", "4.10.3-1", "gradle, libgradle-core-java")])
    assert where(idx, "gradle (>= 4.10.3), libgradle-core-java, gradle (>= 5)") == [
        ("gradle (>= 4.10.3)", "proposed-source"),
        ("libgradle-core-java", "proposed-source"),
        ("gradle (>= 5)", "missing"),
    ]


def test_a_clause_is_met_where_its_best_alternative_is():
    idx = index(release=[stanza("b", "1")], proposed=[stanza("a", "1")])
    assert where(idx, "a | b, a | c, c | d") == [
        ("a | b", "release"),
        ("a | c", "proposed"),
        ("c | d", "missing"),
    ]


def test_architecture_is_names_are_left_to_dropped_architecture():
    """Slice 9's case: a virtual package only some architectures provide."""
    idx = index(release=[stanza("flang-22", "22-1")])
    assert where(idx, "architecture-is-64-bit, flang-22, libeckit-dev") == [
        ("flang-22", "release"),
        ("libeckit-dev", "missing"),
    ]


def test_any_is_met_only_by_a_package_that_allows_it():
    """deb-control(5): ``foo:any`` needs ``Multi-Arch: allowed``."""
    idx = index(
        release=[
            stanza("python3", "3.14-1", Multi_Arch="allowed"),
            stanza("mypy", "2.3-1", Multi_Arch="no"),
            stanza("perl", "5.40-1", Multi_Arch="allowed", Provides="perlapi-5.40"),
            stanza("gawk", "5.3-1", Provides="awk"),
        ]
    )
    assert where(idx, "python3:any (>= 3.12), mypy:any, perlapi-5.40:any, awk:any") == [
        ("python3:any (>= 3.12)", "release"),
        ("mypy:any", "missing"),
        ("perlapi-5.40:any", "release"),
        ("awk:any", "missing"),
    ]


def test_native_is_met_by_the_package_of_this_architecture():
    idx = index(release=[stanza("mypy", "2.3-1", Multi_Arch="no")])
    assert where(idx, "mypy:native") == [("mypy:native", "release")]


def test_another_architecture_named_explicitly_is_unresolved():
    """Its index is another architecture's: never judged from this one."""
    idx = index(release=[stanza("libfoo1", "1")])
    assert where(idx, "libfoo1:i386, libbar1:armhf | libfoo1") == [
        ("libfoo1:i386", "unresolved"),
        ("libbar1:armhf | libfoo1", "release"),
    ]


def test_the_legacy_operators_are_not_strict():
    """dpkg still reads ``<`` as ``<=`` and ``>`` as ``>=``."""
    idx = index(release=[stanza("foo", "1.0")])
    assert where(idx, "foo (> 1.0), foo (< 1.0), foo (> 1.1)") == [
        ("foo (> 1.0)", "release"),
        ("foo (< 1.0)", "release"),
        ("foo (> 1.1)", "missing"),
    ]


def test_a_proposed_source_counts_only_for_the_architectures_its_binary_builds_on():
    sources = [
        source(
            "gradle",
            "4.10.3-1",
            "gradle",
            architecture="all",
            package_list=["gradle deb java optional arch=all"],
        ),
        source(
            "libfoo",
            "2-1",
            "libfoo2, foo-tools",
            package_list=[
                "libfoo2 deb libs optional arch=any",
                "foo-tools deb utils optional arch=amd64,arm64",
            ],
        ),
        source("narrow", "1-1", "narrow-bin", architecture="any-amd64"),
        source("unknown", "1-1", "unknown-bin", architecture=None),
    ]
    relations = "gradle, libfoo2, foo-tools, narrow-bin, unknown-bin"
    assert where(index(proposed_sources=sources, architecture="amd64"), relations) == [
        ("gradle", "proposed-source"),
        ("libfoo2", "proposed-source"),
        ("foo-tools", "proposed-source"),
        ("narrow-bin", "proposed-source"),
        ("unknown-bin", "missing"),
    ]
    assert where(index(proposed_sources=sources, architecture="s390x"), relations) == [
        ("gradle", "proposed-source"),
        ("libfoo2", "proposed-source"),
        ("foo-tools", "missing"),
        ("narrow-bin", "missing"),
        ("unknown-bin", "missing"),
    ]


def test_the_depends_of_a_candidate_binary_are_read_from_proposed():
    idx = index(
        release=[stanza("csaf-tools", "3.5-1", Source="golang-github-gocsaf-csaf", Depends="old")],
        proposed=[
            stanza(
                "csaf-tools",
                "3.6.0+dfsg-1",
                Source="golang-github-gocsaf-csaf",
                Pre_Depends="dpkg (>= 1.22)",
                Depends="libc6 (>= 2.34), golang-csaf-data",
            ),
            stanza("libfoo1", "2-1build1", Source="foo (2-1)", Depends="libc6"),
        ],
    )
    assert idx.depends("csaf-tools", "golang-github-gocsaf-csaf", "3.6.0+dfsg-1") == (
        "dpkg (>= 1.22), libc6 (>= 2.34), golang-csaf-data"
    )
    assert idx.depends("libfoo1", "foo", "2-1") == "libc6"
    assert idx.depends("csaf-tools", "golang-github-gocsaf-csaf", "3.5-1") is None
    assert idx.depends("nothere", "foo", "2-1") is None


def test_a_qualifier_naming_this_architecture_is_judged_here():
    idx = index(release=[stanza("libc6", "2.42-1")], architecture="amd64v3")
    assert where(idx, "libc6:amd64v3 (>= 2.42), libc6:amd64 (>= 2.43)") == [
        ("libc6:amd64v3 (>= 2.42)", "release"),
        ("libc6:amd64 (>= 2.43)", "missing"),
    ]


def test_native_is_not_met_by_a_foreign_package():
    """deb-src-control(5): a ``:native`` provider is not ``Multi-Arch: foreign``."""
    idx = index(release=[stanza("dpkg", "1.22-1", Multi_Arch="foreign")])
    assert where(idx, "dpkg:native, dpkg") == [("dpkg:native", "missing"), ("dpkg", "release")]


def test_a_binary_already_built_in_proposed_is_judged_as_built():
    """Not also as an unbuilt binary of its source, whose Multi-Arch is unknown."""
    idx = index(
        proposed=[stanza("mypy", "2.4-1", Multi_Arch="no")],
        proposed_sources=[source("mypy", "2.4-1", "mypy")],
    )
    assert where(idx, "mypy:any") == [("mypy:any", "missing")]


def test_a_sources_stanza_without_package_does_not_parse():
    with pytest.raises(KeyError):
        index(proposed_sources=["Version: 1-1\nBinary: foo\nArchitecture: any\n"])
