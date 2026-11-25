"""The closure of an allowlist request (ticket 13, amendment point 5).

The other sources that building a source on the partial architecture
would also need: its ``Build-Depends`` and ``Build-Depends-Arch`` with no
build profile active, and the Pre-Depends and Depends of the needed
binaries read from amd64, recursively, each clause resolved against the
partial architecture's indexes.
"""

from pmtriage.archive import closure

from .fakes import FakeArchive, deb_stanza


def source(name, version="1", binaries=None, **fields):
    lines = [
        f"Package: {name}",
        f"Version: {version}",
        f"Binary: {', '.join(binaries or [name])}",
        "Architecture: any",
    ]
    lines += [f"{k.replace('_', '-')}: {v}" for k, v in fields.items()]
    return "\n".join(lines) + "\n"


def amd64(name, source_name=None, **fields):
    return deb_stanza(name, "1", Source=source_name or name, Architecture="amd64", **fields)


def closure_of(sources, amd64_binaries, i386_binaries=(), name="tcl", binaries=("tcl-dev",)):
    archive = FakeArchive(
        {
            "amd64": {"release": list(amd64_binaries)},
            "i386": {"release": list(i386_binaries)},
        },
        release_sources=sources,
    )
    return closure(
        name,
        "1",
        list(binaries),
        architecture="i386",
        partial=archive.index("i386"),
        other=archive.index("amd64"),
        sources=archive.sources(),
    )


def test_runtime_and_build_dependencies_are_followed_recursively():
    sources = [
        source("tcl", binaries=["tcl-dev"], Build_Depends="libz-dev"),
        source("zlib", binaries=["libz-dev"], Build_Depends="debhelper"),
        source("libtommath", binaries=["libtommath1"]),
        source("debhelper"),
    ]
    binaries = [
        amd64("tcl-dev", "tcl", Depends="libtommath1"),
        amd64("libz-dev", "zlib"),
        amd64("libtommath1", "libtommath"),
        amd64("debhelper"),
    ]
    assert closure_of(sources, binaries) == ["debhelper", "libtommath", "zlib"]


def test_a_clause_met_on_i386_needs_nothing():
    sources = [source("tcl", binaries=["tcl-dev"], Build_Depends="libz-dev")]
    binaries = [amd64("tcl-dev", "tcl"), amd64("libz-dev", "zlib")]
    i386 = [deb_stanza("libz-dev", "1", Source="zlib", Architecture="i386")]
    assert closure_of(sources, binaries, i386) == []


def test_an_alternative_already_met_on_i386_skips_the_clause():
    sources = [source("tcl", binaries=["tcl-dev"], Build_Depends="libfoo-dev | libz-dev")]
    binaries = [amd64("tcl-dev", "tcl"), amd64("libfoo-dev", "foo"), amd64("libz-dev", "zlib")]
    i386 = [deb_stanza("libz-dev", "1", Source="zlib", Architecture="i386")]
    assert closure_of(sources, binaries, i386) == []


def test_build_depends_indep_is_ignored_and_build_depends_arch_kept():
    sources = [
        source(
            "tcl",
            binaries=["tcl-dev"],
            Build_Depends_Indep="sphinx",
            Build_Depends_Arch="libz-dev",
        )
    ]
    binaries = [amd64("tcl-dev", "tcl"), amd64("sphinx"), amd64("libz-dev", "zlib")]
    assert closure_of(sources, binaries) == ["zlib"]


def test_architecture_restrictions_are_read_for_i386():
    sources = [
        source(
            "tcl",
            binaries=["tcl-dev"],
            Build_Depends="libnot-dev [!i386], libonly-dev [i386], libother-dev [amd64 arm64]",
        )
    ]
    binaries = [
        amd64("tcl-dev", "tcl"),
        amd64("libnot-dev", "not"),
        amd64("libonly-dev", "only"),
        amd64("libother-dev", "other"),
    ]
    assert closure_of(sources, binaries) == ["only"]


def test_the_default_build_profile_keeps_not_nocheck_and_drops_the_others():
    sources = [
        source(
            "tcl",
            binaries=["tcl-dev"],
            Build_Depends=(
                "libcheck-dev <!nocheck>, libtest-dev <nocheck>, "
                "libcross-dev <cross>, libstage-dev <stage1>"
            ),
        )
    ]
    binaries = [
        amd64("tcl-dev", "tcl"),
        amd64("libcheck-dev", "check"),
        amd64("libtest-dev", "test"),
        amd64("libcross-dev", "cross"),
        amd64("libstage-dev", "stage"),
    ]
    assert closure_of(sources, binaries) == ["check"]


def test_pre_depends_are_read():
    sources = [source("tcl", binaries=["tcl-dev"])]
    binaries = [amd64("tcl-dev", "tcl", Pre_Depends="libpre1"), amd64("libpre1", "pre")]
    assert closure_of(sources, binaries) == ["pre"]


def test_a_dependency_cycle_ends():
    sources = [
        source("tcl", binaries=["tcl-dev"], Build_Depends="liba-dev"),
        source("a", binaries=["liba-dev"], Build_Depends="libb-dev"),
        source("b", binaries=["libb-dev"], Build_Depends="liba-dev, tcl-dev"),
    ]
    binaries = [amd64("tcl-dev", "tcl"), amd64("liba-dev", "a"), amd64("libb-dev", "b")]
    assert closure_of(sources, binaries) == ["a", "b"]


def test_only_the_needed_binaries_runtime_dependencies_are_read():
    sources = [source("tcl", binaries=["tcl-dev", "tcl-doc"])]
    binaries = [
        amd64("tcl-dev", "tcl"),
        amd64("tcl-doc", "tcl", Depends="libjs"),
        amd64("libjs", "js"),
    ]
    assert closure_of(sources, binaries) == []


def test_a_binary_of_the_same_source_has_its_runtime_dependencies_read():
    sources = [source("tcl", binaries=["tcl-dev", "libtcl"])]
    binaries = [
        amd64("tcl-dev", "tcl", Depends="libtcl"),
        amd64("libtcl", "tcl", Depends="libtommath1"),
        amd64("libtommath1", "libtommath"),
    ]
    assert closure_of(sources, binaries) == ["libtommath"]


def test_each_version_of_a_source_reached_is_read():
    sources = [
        source("tcl", binaries=["tcl-dev"], Build_Depends="cc-dev (>= 2), cc-dev"),
        source("cc", "1", binaries=["cc-dev"]),
    ]
    archive = FakeArchive(
        {
            "amd64": {
                "release": [
                    amd64("tcl-dev", "tcl"),
                    amd64("cc-dev", "cc"),
                    amd64("libnew-dev", "new"),
                ],
                "proposed": [
                    deb_stanza("cc-dev", "2", Source="cc", Architecture="amd64"),
                ],
                "sources": [source("cc", "2", binaries=["cc-dev"], Build_Depends="libnew-dev")],
            },
        },
        release_sources=sources,
    )
    found = closure(
        "tcl",
        "1",
        ["tcl-dev"],
        architecture="i386",
        partial=archive.index("i386"),
        other=archive.index("amd64"),
        sources=archive.sources(),
    )
    assert found == ["cc", "new"]
