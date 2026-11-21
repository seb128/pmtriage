"""Is it in Ubuntu: the archive index of one architecture (slice 12).

Built from the ``Packages`` indexes of the release and -proposed pockets
and the ``Sources`` index of -proposed; each clause of a relation is
resolved to where it can be met, release first.
"""

from pmtriage.archive import ArchiveIndex


def packages(*stanzas):
    return "\n".join(stanzas).encode()


def stanza(name, version, **fields):
    lines = [f"Package: {name}", f"Version: {version}", "Architecture: amd64"]
    lines += [f"{k.replace('_', '-')}: {v}" for k, v in fields.items()]
    return "\n".join(lines) + "\n"


def index(release=(), proposed=(), proposed_sources=()):
    return ArchiveIndex.parse(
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


def source(name, version, binaries):
    return f"Package: {name}\nVersion: {version}\nBinary: {binaries}\n"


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


def test_an_architecture_qualifier_does_not_change_the_name():
    idx = index(release=[stanza("python3", "3.14-1")])
    assert where(idx, "python3:any (>= 3.12)") == [("python3:any (>= 3.12)", "release")]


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
