"""Case ``allowlist-needed`` (slice 13b; ticket 13).

On a partial architecture *P* (``i386``), the candidate needs a relation
unmet there but met on another architecture, whose source has no *P*
build record and whose ``Architecture:`` field allows *P*, and the
blocked package is on *P*: the bug asks to add the dependency's source to
the allowlist, or to stop needing it there.
"""

import pytest

from pmtriage import builds
from pmtriage.cases import HeldKey, allowlist_needed
from pmtriage.facts import from_excuse
from pmtriage.lp_read import BugTask

from .fakes import FakeArchive, FakeReader, build, deb_stanza, make_bug, source_stanza

SOURCE, OLD, NEW = "sqlite3", "3.53.0-1", "3.54.1-2"


def excuse(lines=(), reasons=("missingbuild",), missing=("i386",), age=5.0):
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
    return from_excuse(entry)


#: sqlite3's release version, built on i386.
SQLITE_I386 = deb_stanza("libsqlite3-0", OLD, Source=SOURCE, Architecture="i386")
TCL_DEV = deb_stanza(
    "tcl9.1-dev", "9.1.0-1", Source="tcl9.1", Architecture="amd64", Depends="libc6"
)
TCL_SOURCE = source_stanza("tcl9.1", "9.1.0-1", ["tcl9.1-dev", "libtcl9.1"])


def reader_for(dependencies="tcl9.1-dev", builds_of=None, archive=None):
    """sqlite3's candidate waits on ``dependencies`` on i386."""
    records = {(SOURCE, NEW): [build("i386", "Dependency wait", dependencies=dependencies)]}
    records.update(builds_of or {})
    return FakeReader(builds=records, archive=archive)


def default_archive(**changes):
    indexes = {
        "amd64": {"release": [TCL_DEV, deb_stanza("libc6", "2.42-1", Architecture="amd64")]},
        "i386": {"release": [SQLITE_I386, deb_stanza("libc6", "2.42-1", Architecture="i386")]},
    }
    indexes.update(changes.pop("indexes", {}))
    return FakeArchive(indexes, release_sources=changes.pop("release_sources", [TCL_SOURCE]))


def evaluate(facts, reader, held=(), records=None):
    """``held``: the shared keys pmtriage's record holds an open own bug
    for; ``records``: shared key -> ``HeldKey``, for any other answer."""
    answers = {k: HeldKey("open", None) for k in held} | (records or {})
    found = builds.gather(facts, reader, save_log=lambda data: "log")
    facts = facts.model_copy(update={"builds": found})
    return allowlist_needed.evaluate(
        facts,
        reader,
        series="tenacious",
        read_log=lambda name: b"",
        shared_key_held=answers.get,
    )


def test_a_build_dependency_whose_source_has_no_i386_build_record_needs_the_allowlist():
    reader = reader_for(archive=default_archive())
    [result] = evaluate(excuse(), reader)
    assert (result.case, result.status) == ("allowlist-needed", "matched")
    assert result.condition.dependency_source == "tcl9.1"
    assert result.condition.architecture == "i386"
    assert result.proposal.title == "tcl9.1 is not built on i386, needed by sqlite3"
    assert result.proposal.target == "ubuntu/+source/sqlite3"
    assert [t.target for t in result.proposal.other_tasks] == ["ubuntu/+source/tcl9.1"]
    assert result.proposal.tags == ["tenacious", "update-excuse", "allowlist-needed"]
    assert result.proposal.assignee is None
    assert "ubuntu-archive" in result.proposal.subscribers


def test_a_dependency_with_a_failed_i386_build_is_report_only():
    reader = reader_for(
        builds_of={("tcl9.1", "9.1.0-1"): [build("i386", "Failed to build")]},
        archive=default_archive(),
    )
    [result] = evaluate(excuse(), reader)
    assert result.status == "dependency-build-failed"
    assert "tcl9.1" in result.detail
    assert result.blocker == "needs, on i386, tcl9.1-dev; build failed there: tcl9.1"
    assert result.proposal is None


def test_a_dependency_building_on_i386_is_recognised_and_files_nothing():
    reader = reader_for(
        builds_of={("tcl9.1", "9.1.0-1"): [build("i386", "Needs building")]},
        archive=default_archive(),
    )
    [result] = evaluate(excuse(), reader)
    assert result.status == "dependency-building"
    assert result.proposal is None


def test_a_dependency_built_but_not_yet_published_on_i386_files_nothing():
    reader = reader_for(
        builds_of={("tcl9.1", "9.1.0-1"): [build("i386", "Successfully built")]},
        archive=default_archive(),
    )
    [result] = evaluate(excuse(), reader)
    assert result.status == "dependency-built-not-published"


def test_a_dependency_in_dependency_wait_is_followed_to_the_source_with_no_build_record():
    archive = default_archive(
        indexes={
            "amd64": {
                "release": [
                    TCL_DEV,
                    deb_stanza(
                        "libtommath-dev", "1.3-1", Source="libtommath", Architecture="amd64"
                    ),
                ]
            }
        },
        release_sources=[TCL_SOURCE, source_stanza("libtommath", "1.3-1", ["libtommath-dev"])],
    )
    reader = reader_for(
        builds_of={
            ("tcl9.1", "9.1.0-1"): [
                build("i386", "Dependency wait", dependencies="libtommath-dev")
            ]
        },
        archive=archive,
    )
    [result] = evaluate(excuse(), reader)
    assert result.status == "matched"
    assert result.condition.dependency_source == "libtommath"
    assert result.condition.needs[0].relation == "tcl9.1-dev"
    assert result.condition.needs[0].chain == ["libtommath-dev"]
    assert result.proposal.title == "libtommath is not built on i386, needed by sqlite3"
    assert "tcl9.1-dev, whose build waits on libtommath-dev" in result.proposal.body
    assert [t.target for t in result.proposal.other_tasks] == ["ubuntu/+source/libtommath"]


def test_a_dependency_whose_architecture_field_excludes_i386_is_report_only():
    restricted = source_stanza("tcl9.1", "9.1.0-1", ["tcl9.1-dev"], architecture="amd64 arm64")
    reader = reader_for(archive=default_archive(release_sources=[restricted]))
    [result] = evaluate(excuse(), reader)
    assert result.status == "dependency-architecture-excludes"
    assert "tcl9.1" in result.detail


def test_a_package_list_entry_restricting_the_needed_binary_to_amd64_is_report_only():
    listed = source_stanza(
        "tcl9.1",
        "9.1.0-1",
        ["tcl9.1-dev", "libtcl9.1"],
        Package_List=(
            "\n tcl9.1-dev deb libdevel optional arch=amd64\n libtcl9.1 deb libs optional arch=any"
        ),
    )
    reader = reader_for(archive=default_archive(release_sources=[listed]))
    [result] = evaluate(excuse(), reader)
    assert result.status == "dependency-architecture-excludes"


SQLITE_TCL_I386 = deb_stanza(
    "libsqlite3-tcl", NEW, Source=SOURCE, Architecture="i386", Depends="libc6, libtcl9.1"
)
LIBTCL = deb_stanza("libtcl9.1", "9.1.0-1", Source="tcl9.1", Architecture="amd64")
UNSAT = "libsqlite3-tcl/i386 has unsatisfiable dependency"


def runtime_archive(release_i386):
    return default_archive(
        indexes={
            "amd64": {"release": [TCL_DEV, LIBTCL]},
            "i386": {
                "release": [*release_i386, deb_stanza("libc6", "2.42-1", Architecture="i386")],
                "proposed": [SQLITE_TCL_I386],
            },
        }
    )


def test_a_runtime_dependency_on_a_binary_not_built_on_i386_needs_the_allowlist():
    reader = FakeReader(archive=runtime_archive([SQLITE_I386]))
    [result] = evaluate(excuse([UNSAT], reasons=["depends"], missing=()), reader)
    assert result.status == "matched"
    [need] = result.condition.needs
    assert (need.path, need.binary, need.relation) == ("runtime", "libsqlite3-tcl", "libtcl9.1")
    assert result.condition.chosen().binaries == ["libtcl9.1"]
    assert UNSAT in result.proposal.body


def test_a_blocked_package_with_no_i386_binaries_in_release_or_build_record_is_report_only():
    reader = FakeReader(archive=runtime_archive([]))
    [result] = evaluate(excuse([UNSAT], reasons=["depends"], missing=()), reader)
    assert result.status == "not-on-architecture"


def test_an_architecture_all_binary_alone_does_not_put_the_blocked_package_on_i386():
    doc = deb_stanza("sqlite3-doc", OLD, Source=SOURCE, Architecture="all")
    reader = FakeReader(archive=runtime_archive([doc]))
    [result] = evaluate(excuse([UNSAT], reasons=["depends"], missing=()), reader)
    assert result.status == "not-on-architecture"


def test_a_new_package_with_an_i386_build_record_is_on_i386():
    archive = default_archive(
        indexes={"i386": {"release": [deb_stanza("libc6", "2.42-1", Architecture="i386")]}}
    )
    reader = reader_for(archive=archive)
    facts = excuse().model_copy(update={"old_version": None})
    [result] = evaluate(facts, reader)
    assert result.status == "matched"


def candidate(name, binary, closure_size, prefix):
    """A source on amd64 whose closure is ``closure_size`` sources."""
    deps = [f"{prefix}{i}-dev" for i in range(closure_size)]
    stanzas = [deb_stanza(binary, "1", Source=name, Architecture="amd64")]
    stanzas += [
        deb_stanza(d, "1", Source=d.removesuffix("-dev"), Architecture="amd64") for d in deps
    ]
    sources = [source_stanza(name, "1", [binary], Build_Depends=", ".join(deps) or "debhelper")]
    return stanzas, sources


def alternatives_archive(*candidates):
    binaries = [s for stanzas, _ in candidates for s in stanzas]
    sources = [s for _, srcs in candidates for s in srcs]
    return default_archive(indexes={"amd64": {"release": binaries}}, release_sources=sources)


def test_alternatives_pick_the_source_with_the_smallest_closure():
    archive = alternatives_archive(
        candidate("tcl9.1", "tcl9.1-dev", 2, "a"), candidate("tcl9.0", "tcl9.0-dev", 1, "b")
    )
    reader = reader_for("tcl9.1-dev | tcl9.0-dev", archive=archive)
    [result] = evaluate(excuse(), reader)
    assert result.condition.dependency_source == "tcl9.0"
    assert [(c.source, len(c.closure)) for c in result.condition.candidates] == [
        ("tcl9.1", 2),
        ("tcl9.0", 1),
    ]
    assert "tcl9.1 (2)" in result.proposal.body


def test_alternatives_with_equal_closures_pick_the_first_listed():
    archive = alternatives_archive(
        candidate("tcl9.1", "tcl9.1-dev", 1, "a"), candidate("tcl9.0", "tcl9.0-dev", 1, "b")
    )
    reader = reader_for("tcl9.1-dev | tcl9.0-dev", archive=archive)
    [result] = evaluate(excuse(), reader)
    assert result.condition.dependency_source == "tcl9.1"


def test_closures_are_compared_before_the_cut_at_50():
    archive = alternatives_archive(
        candidate("tcl9.1", "tcl9.1-dev", 52, "a"), candidate("tcl9.0", "tcl9.0-dev", 51, "b")
    )
    reader = reader_for("tcl9.1-dev | tcl9.0-dev", archive=archive)
    [result] = evaluate(excuse(), reader)
    assert result.condition.dependency_source == "tcl9.0"


def test_a_closure_above_50_is_cut_with_a_note():
    archive = alternatives_archive(candidate("tcl9.1", "tcl9.1-dev", 55, "a"))
    reader = reader_for(archive=archive)
    [result] = evaluate(excuse(), reader)
    body = result.proposal.body
    assert "also needs 55 other sources (the first 50; the list is cut)" in body
    listed = sorted(f"a{i}" for i in range(55))
    assert listed[49] in body
    assert f"{listed[50]}," not in body and not body.rstrip().endswith(listed[54])


def test_a_relation_met_only_on_another_architecture_than_amd64_is_found():
    archive = default_archive(
        indexes={
            "amd64": {"release": [deb_stanza("libc6", "2.42-1", Architecture="amd64")]},
            "arm64": {"release": [TCL_DEV.replace("amd64", "arm64")]},
        }
    )
    reader = reader_for(archive=archive)
    [result] = evaluate(excuse(), reader)
    assert result.condition.dependency_source == "tcl9.1"


def test_tests_3_and_4_read_the_newest_version_meeting_the_relation_from_either_pocket():
    newer = deb_stanza("tcl9.1-dev", "9.1.0-2", Source="tcl9.1", Architecture="amd64")
    archive = default_archive(
        indexes={"amd64": {"release": [TCL_DEV], "proposed": [newer]}},
        release_sources=[TCL_SOURCE],
    )
    archive.indexes["amd64"]["sources"] = [source_stanza("tcl9.1", "9.1.0-2", ["tcl9.1-dev"])]
    reader = reader_for(
        builds_of={("tcl9.1", "9.1.0-1"): [build("i386", "Failed to build")]},
        archive=archive,
    )
    [result] = evaluate(excuse(), reader)
    assert result.status == "matched"
    assert result.condition.chosen().version == "9.1.0-2"


def test_a_full_architecture_is_never_matched():
    archive = default_archive(
        indexes={"arm64": {"release": [TCL_DEV.replace("amd64", "arm64")]}, "amd64": {}}
    )
    reader = FakeReader(
        builds={(SOURCE, NEW): [build("amd64", "Dependency wait", dependencies="tcl9.1-dev")]},
        archive=archive,
    )
    [result] = evaluate(excuse(missing=("amd64",)), reader)
    assert result.status == "not-matched"


def test_needs_on_two_sources_give_two_results_each_with_its_bug():
    glew = deb_stanza("libglew-dev", "2.2-1", Source="glew", Architecture="amd64")
    glfw = deb_stanza("libglfw3-dev", "3.4-1", Source="glfw3", Architecture="amd64")
    archive = default_archive(
        indexes={"amd64": {"release": [glew, glfw]}},
        release_sources=[
            source_stanza("glew", "2.2-1", ["libglew-dev"]),
            source_stanza("glfw3", "3.4-1", ["libglfw3-dev"]),
        ],
    )
    reader = reader_for("libglew-dev, libglfw3-dev", archive=archive)
    results = evaluate(excuse(), reader)
    assert [(r.status, r.condition.dependency_source) for r in results] == [
        ("matched", "glew"),
        ("matched", "glfw3"),
    ]
    assert results[0].condition.shared_key() == "glew/i386"


def test_the_uploader_is_subscribed_author_and_sponsor_and_nobody_for_a_sync():
    from pmtriage.lp_read import Upload

    reader = reader_for(archive=default_archive())
    reader.uploads[(SOURCE, NEW)] = Upload(kind="upload", author="alice", sponsor="bob")
    [result] = evaluate(excuse(), reader)
    assert result.proposal.subscribers == ["ubuntu-archive", "alice", "bob"]
    assert result.proposal.assignee is None

    [synced] = evaluate(excuse(), reader_for(archive=default_archive()))
    assert synced.proposal.subscribers == ["ubuntu-archive"]


def test_the_proposal_gives_both_remedies_and_the_closure():
    [result] = evaluate(excuse(), reader_for(archive=default_archive()))
    body = result.proposal.body
    assert "add tcl9.1 to the i386 allowlist" in body
    assert "make sqlite3 stop needing it on i386" in body
    assert "Enabling tcl9.1 on i386 needs no other source." in body
    assert '"tcl9.1-dev"' in body


def with_bugs(*bugs):
    reader = reader_for(archive=default_archive())
    reader.bugs = {b.id: b for b in bugs}
    return reader


def test_an_unrelated_open_bug_on_the_dependency_does_not_cover():
    reader = with_bugs(make_bug(700, "tcl9.1", title="tclsh crashes on startup"))
    [result] = evaluate(excuse(), reader)
    assert result.status == "matched"
    assert result.proposal is not None


def test_a_request_to_add_the_dependency_to_the_i386_allowlist_covers():
    reader = with_bugs(make_bug(701, "tcl9.1", title="Please add tcl9.1 to the i386 allowlist"))
    [result] = evaluate(excuse(), reader)
    assert result.status == "matched"
    assert result.proposal is None
    update = result.update
    assert update.bug == 701
    assert update.add_task.target == "ubuntu/+source/sqlite3"
    assert update.open_task == "ubuntu/+source/tcl9.1"
    assert "sqlite3" in update.comment
    assert result.join.shared_key == "tcl9.1/i386"


def test_the_search_on_the_dependency_failing_is_a_failed_lookup():
    reader = reader_for(archive=default_archive())
    reader.failing.add("search:tcl9.1")
    [result] = evaluate(excuse(), reader)
    assert result.status == "lookup-failed"
    assert result.failed_lookups == ["allowlist-search"]


def declined_request(bug_id=702, blocked_task=None):
    bug = make_bug(bug_id, "tcl9.1", title="Please enable tcl9.1 on i386", status="Won't Fix")
    if blocked_task is not None:
        task = BugTask(target="sqlite3 (Ubuntu)", package=SOURCE, series=None, status=blocked_task)
        bug = bug.model_copy(update={"tasks": [*bug.tasks, task]})
    return bug


def test_a_declined_request_gives_a_should_stop_using_bug_on_the_blocked_package():
    from pmtriage.lp_read import Upload

    reader = with_bugs(declined_request())
    reader.uploads[(SOURCE, NEW)] = Upload(kind="upload", author="alice", sponsor=None)
    [result] = evaluate(excuse(), reader)
    assert result.status == "matched"
    assert result.condition.declined_key() == "tcl9.1/i386"
    assert result.condition.shared_key() is None
    assert result.condition.declined_bug == 702
    proposal = result.proposal
    assert proposal.title == "sqlite3 should stop using tcl9.1 on i386"
    assert proposal.target == "ubuntu/+source/sqlite3"
    assert proposal.other_tasks == []
    assert proposal.subscribers == ["alice"]
    assert proposal.tags == ["tenacious", "update-excuse", "allowlist-needed"]
    assert "LP: #702" in proposal.body
    assert '"tcl9.1-dev"' in proposal.body
    assert result.join is None and result.update is None


def test_a_blocked_package_holding_a_task_on_a_declined_request_gets_nothing_new():
    reader = with_bugs(declined_request(blocked_task="New"))
    [result] = evaluate(excuse(), reader)
    assert (result.status, result.bug) == ("declined", 702)
    assert result.proposal is None


def test_an_unrelated_wont_fix_bug_on_the_dependency_is_not_declined():
    reader = with_bugs(make_bug(703, "tcl9.1", title="tclsh crashes on i386", status="Won't Fix"))
    [result] = evaluate(excuse(), reader)
    assert result.proposal.title == "tcl9.1 is not built on i386, needed by sqlite3"


def test_a_candidate_with_an_own_bug_is_chosen_even_with_a_larger_closure():
    archive = alternatives_archive(
        candidate("tcl9.1", "tcl9.1-dev", 2, "a"), candidate("tcl9.0", "tcl9.0-dev", 1, "b")
    )
    reader = reader_for("tcl9.1-dev | tcl9.0-dev", archive=archive)
    [result] = evaluate(excuse(), reader, held={"tcl9.1/i386"})
    assert result.condition.dependency_source == "tcl9.1"
    assert result.join.shared_key == "tcl9.1/i386"


def test_an_own_bug_whose_target_is_not_a_candidate_is_not_joined():
    archive = alternatives_archive(
        candidate("tcl9.1", "tcl9.1-dev", 2, "a"), candidate("tcl9.0", "tcl9.0-dev", 1, "b")
    )
    reader = reader_for("tcl9.1-dev | tcl9.0-dev", archive=archive)
    # The own bug for tcl8.6 had tcl9.1 among its candidates: an overlap,
    # not its target.
    [result] = evaluate(excuse(), reader, held={"tcl8.6/i386"})
    assert result.condition.dependency_source == "tcl9.0"


def test_an_alternative_already_building_on_i386_files_nothing():
    archive = alternatives_archive(
        candidate("tcl9.1", "tcl9.1-dev", 0, "a"), candidate("tcl9.0", "tcl9.0-dev", 0, "b")
    )
    reader = reader_for(
        "tcl9.1-dev | tcl9.0-dev",
        builds_of={("tcl9.0", "1"): [build("i386", "Currently building")]},
        archive=archive,
    )
    [result] = evaluate(excuse(), reader)
    assert result.status == "dependency-building"


def test_a_binary_of_the_blocked_package_itself_is_not_an_allowlist_request():
    own = deb_stanza("libsqlite3-dev", NEW, Source=SOURCE, Architecture="amd64")
    archive = default_archive(indexes={"amd64": {"proposed": [own]}})
    reader = reader_for("libsqlite3-dev", archive=archive)
    [result] = evaluate(excuse(), reader)
    assert result.status == "not-matched"


def test_a_dependency_in_proposed_with_no_i386_build_record_is_not_met_there():
    """Design journal #27: mypy waits on i386 for python3-ast-serialize,
    whose source in -proposed built everywhere but i386, where it has no
    build record (ticket 13, amendment point 6)."""
    binary = deb_stanza(
        "python3-ast-serialize",
        "0.13.1-1build1",
        Source="python-ast-serialize",
        Architecture="amd64",
    )
    stanza = source_stanza("python-ast-serialize", "0.13.1-1build1", ["python3-ast-serialize"])
    archive = default_archive(
        indexes={
            "amd64": {"proposed": [binary], "sources": [stanza]},
            "i386": {"release": [SQLITE_I386], "sources": [stanza]},
        },
        release_sources=[],
    )
    reader = reader_for("python3-ast-serialize (>= 0.13.0)", archive=archive)
    [result] = evaluate(excuse(), reader)
    assert result.status == "matched"
    assert result.condition.dependency_source == "python-ast-serialize"


def test_two_needs_on_one_source_give_one_result_with_both_binaries_and_closure():
    libtcl = deb_stanza(
        "libtcl9.1", "9.1.0-1", Source="tcl9.1", Architecture="amd64", Depends="libtommath1"
    )
    archive = default_archive(
        indexes={
            "amd64": {
                "release": [
                    TCL_DEV,
                    libtcl,
                    deb_stanza("libtommath1", "1.3-1", Source="libtommath", Architecture="amd64"),
                ]
            },
            "i386": {
                "release": [SQLITE_I386, deb_stanza("libc6", "2.42-1", Architecture="i386")],
                "proposed": [SQLITE_TCL_I386],
            },
        }
    )
    reader = reader_for(archive=archive)
    [result] = evaluate(excuse([UNSAT], reasons=["missingbuild", "depends"]), reader)
    assert [n.relation for n in result.condition.needs] == ["libtcl9.1", "tcl9.1-dev"]
    chosen = result.condition.chosen()
    assert chosen.binaries == ["libtcl9.1", "tcl9.1-dev"]
    assert chosen.closure == ["libtommath"]


def test_binaries_the_source_does_not_build_on_i386_are_left_out_of_the_closure():
    listed = source_stanza(
        "tcl9.1",
        "9.1.0-1",
        ["tcl9.1-dev", "tcl9.1-big"],
        Package_List=(
            "\n tcl9.1-dev deb libdevel optional arch=any"
            "\n tcl9.1-big deb libs optional arch=amd64"
        ),
    )
    archive = default_archive(
        indexes={
            "amd64": {
                "release": [
                    deb_stanza(
                        "tcl9.1-dev",
                        "9.1.0-1",
                        Source="tcl9.1",
                        Architecture="amd64",
                        Provides="tcl-dev",
                    ),
                    deb_stanza(
                        "tcl9.1-big",
                        "9.1.0-1",
                        Source="tcl9.1",
                        Architecture="amd64",
                        Provides="tcl-dev",
                        Depends="libbig1",
                    ),
                    deb_stanza("libbig1", "1", Source="big", Architecture="amd64"),
                ]
            }
        },
        release_sources=[listed],
    )
    reader = reader_for("tcl-dev", archive=archive)
    [result] = evaluate(excuse(), reader)
    chosen = result.condition.chosen()
    assert chosen.binaries == ["tcl9.1-dev"]
    assert chosen.closure == []


def test_on_equal_closures_the_first_listed_wins_whatever_its_architecture():
    archive = default_archive(
        indexes={
            "amd64": {
                "release": [deb_stanza("libbeta-dev", "1", Source="beta", Architecture="amd64")]
            },
            "arm64": {
                "release": [deb_stanza("libalpha-dev", "1", Source="alpha", Architecture="arm64")]
            },
        },
        release_sources=[
            source_stanza("alpha", "1", ["libalpha-dev"]),
            source_stanza("beta", "1", ["libbeta-dev"]),
        ],
    )
    reader = reader_for("libalpha-dev | libbeta-dev", archive=archive)
    [result] = evaluate(excuse(), reader)
    assert result.condition.dependency_source == "alpha"
    assert [c.source for c in result.condition.candidates] == ["alpha", "beta"]


def waiting_on_two(builds_of=None):
    """tcl9.1's i386 build waits on both libtommath-dev and libzz-dev."""
    archive = default_archive(
        indexes={
            "amd64": {
                "release": [
                    TCL_DEV,
                    deb_stanza(
                        "libtommath-dev", "1.3-1", Source="libtommath", Architecture="amd64"
                    ),
                    deb_stanza("libzz-dev", "1", Source="libzz", Architecture="amd64"),
                ]
            }
        },
        release_sources=[
            TCL_SOURCE,
            source_stanza("libtommath", "1.3-1", ["libtommath-dev"]),
            source_stanza("libzz", "1", ["libzz-dev"]),
        ],
    )
    records = {
        ("tcl9.1", "9.1.0-1"): [
            build("i386", "Dependency wait", dependencies="libtommath-dev, libzz-dev")
        ]
    }
    records.update(builds_of or {})
    return reader_for(builds_of=records, archive=archive)


def test_a_wait_on_two_relations_needs_both_sources_enabled():
    results = evaluate(excuse(), waiting_on_two())
    assert [(r.status, r.condition.dependency_source) for r in results] == [
        ("matched", "libtommath"),
        ("matched", "libzz"),
    ]
    assert [n.chain for r in results for n in r.condition.needs] == [
        ["libtommath-dev"],
        ["libzz-dev"],
    ]


def test_one_of_two_waited_relations_building_still_files_for_the_other():
    reader = waiting_on_two({("libtommath", "1.3-1"): [build("i386", "Needs building")]})
    [result] = evaluate(excuse(), reader)
    assert (result.status, result.condition.dependency_source) == ("matched", "libzz")


def test_a_relation_any_met_only_by_a_multi_arch_no_binary_is_left_to_missing_from_ubuntu():
    dev = deb_stanza(
        "tcl9.1-dev", "9.1.0-1", Source="tcl9.1", Architecture="amd64", Multi_Arch="no"
    )
    reader = reader_for(
        "tcl9.1-dev:any", archive=default_archive(indexes={"amd64": {"release": [dev]}})
    )
    [result] = evaluate(excuse(), reader)
    assert result.status == "not-matched"


def test_a_relation_qualified_with_the_partial_architecture_is_not_met_elsewhere():
    reader = reader_for("tcl9.1-dev:i386", archive=default_archive())
    [result] = evaluate(excuse(), reader)
    assert result.status == "not-matched"


def test_a_task_on_a_later_covering_request_is_found():
    first = make_bug(701, "tcl9.1", title="Please add tcl9.1 to the i386 allowlist")
    later = make_bug(705, "tcl9.1", title="tcl9.1: enable on i386")
    task = BugTask(target="sqlite3 (Ubuntu)", package=SOURCE, series=None, status="New")
    later = later.model_copy(update={"tasks": [*later.tasks, task]})
    [result] = evaluate(excuse(), with_bugs(first, later))
    assert (result.status, result.bug) == ("covered", 705)
    assert result.blocker == "needs tcl9.1 on i386, where it is not built"


def test_a_task_on_a_later_declined_request_gets_nothing_new():
    first = declined_request(702)
    later = declined_request(706, blocked_task="New")
    [result] = evaluate(excuse(), with_bugs(first, later))
    assert (result.status, result.bug) == ("declined", 706)


def test_alternatives_a_waiting_build_has_are_kept_in_the_candidates():
    reader = waiting_on_two()
    reader.builds[("tcl9.1", "9.1.0-1")] = [
        build("i386", "Dependency wait", dependencies="libtommath-dev | libzz-dev")
    ]
    [result] = evaluate(excuse(), reader)
    assert result.condition.dependency_source == "libtommath"
    assert [c.source for c in result.condition.candidates] == ["libtommath", "libzz"]


def test_a_waiting_build_needing_two_binaries_of_one_source_counts_it_once():
    """The wait on liba-dev and liba-extra-dev costs one source, as
    enabling libx does: a tie, so the first listed wins."""
    amd64 = [
        deb_stanza("libw-dev", "1", Source="libw", Architecture="amd64"),
        deb_stanza("libx-dev", "1", Source="libx", Architecture="amd64"),
        deb_stanza("liba-dev", "1", Source="liba", Architecture="amd64"),
        deb_stanza("liba-extra-dev", "1", Source="liba", Architecture="amd64"),
    ]
    sources = [
        source_stanza("libw", "1", ["libw-dev"]),
        source_stanza("libx", "1", ["libx-dev"]),
        source_stanza("liba", "1", ["liba-dev", "liba-extra-dev"]),
    ]
    archive = default_archive(indexes={"amd64": {"release": amd64}}, release_sources=sources)
    wait = build("i386", "Dependency wait", dependencies="liba-dev, liba-extra-dev")
    reader = reader_for("libw-dev | libx-dev", builds_of={("libw", "1"): [wait]}, archive=archive)
    [result] = evaluate(excuse(), reader)
    assert result.condition.dependency_source == "liba"


def test_needs_on_two_versions_of_one_source_are_not_mixed():
    libtcl_old = deb_stanza("libtcl9.1", "9.1.0-1", Source="tcl9.1", Architecture="amd64")
    dev_new = deb_stanza("tcl9.1-dev", "9.2.0-1", Source="tcl9.1", Architecture="amd64")
    sqlite_tcl = deb_stanza(
        "libsqlite3-tcl",
        NEW,
        Source=SOURCE,
        Architecture="i386",
        Depends="libc6, libtcl9.1 (<< 9.2)",
    )
    archive = default_archive(
        indexes={
            "amd64": {
                "release": [TCL_DEV, libtcl_old],
                "proposed": [dev_new],
                "sources": [source_stanza("tcl9.1", "9.2.0-1", ["tcl9.1-dev", "libtcl9.1"])],
            },
            "i386": {
                "release": [SQLITE_I386, deb_stanza("libc6", "2.42-1", Architecture="i386")],
                "proposed": [sqlite_tcl],
            },
        }
    )
    reader = reader_for("tcl9.1-dev (>= 9.2)", archive=archive)
    [result] = evaluate(excuse([UNSAT], reasons=["missingbuild", "depends"]), reader)
    chosen = result.condition.chosen()
    assert (chosen.version, chosen.binaries) in [
        ("9.1.0-1", ["libtcl9.1"]),
        ("9.2.0-1", ["tcl9.1-dev"]),
    ]


def test_a_human_declined_request_steers_the_choice_to_another_alternative():
    archive = alternatives_archive(
        candidate("tcl9.1", "tcl9.1-dev", 0, "a"), candidate("tcl9.0", "tcl9.0-dev", 0, "b")
    )
    reader = reader_for("tcl9.1-dev | tcl9.0-dev", archive=archive)
    reader.bugs = {702: declined_request()}
    [result] = evaluate(excuse(), reader)
    assert result.proposal.title == "tcl9.0 is not built on i386, needed by sqlite3"


def test_an_open_task_on_a_later_request_wins_over_a_closed_one_on_an_earlier():
    def asking(number, status):
        b = make_bug(number, "tcl9.1", title="Please add tcl9.1 to the i386 allowlist")
        task = BugTask(target="sqlite3 (Ubuntu)", package=SOURCE, series=None, status=status)
        return b.model_copy(update={"tasks": [*b.tasks, task]})

    [result] = evaluate(excuse(), with_bugs(asking(701, "Fix Released"), asking(705, "New")))
    assert (result.status, result.bug) == ("covered", 705)


def test_an_open_own_bug_wins_over_a_persons_decline_in_the_search():
    """pmtriage's record first (ticket 04): its open bug is joined, even
    when its search shows a person's Won't Fix request."""
    reader = with_bugs(declined_request())
    records = {"tcl9.1/i386": HeldKey("open", 900, frozenset({"tcl9.1", "expect"}))}
    [result] = evaluate(excuse(), reader, records=records)
    assert result.status == "matched"
    assert result.condition.shared_key() == "tcl9.1/i386"
    assert result.join is not None


def test_an_open_own_bug_is_joined_over_an_alternative_a_person_declined():
    archive = alternatives_archive(
        candidate("tcl9.1", "tcl9.1-dev", 0, "a"), candidate("tcl9.0", "tcl9.0-dev", 0, "b")
    )
    reader = reader_for("tcl9.1-dev | tcl9.0-dev", archive=archive)
    reader.bugs = {702: declined_request()}
    records = {"tcl9.1/i386": HeldKey("open", 900, frozenset({"tcl9.1"}))}
    [result] = evaluate(excuse(), reader, records=records)
    assert result.condition.dependency_source == "tcl9.1"
    assert result.condition.shared_key() == "tcl9.1/i386"


def test_a_declined_own_bug_the_search_misses_still_asks_to_stop_using():
    reader = reader_for(archive=default_archive())
    # Read for the package's task only, not found by the search.
    reader.bugs = {900: make_bug(900, "tcl9.1", title="retitled by a person", status="Won't Fix")}
    records = {"tcl9.1/i386": HeldKey("declined", 900, frozenset({"tcl9.1", "expect"}))}
    [result] = evaluate(excuse(), reader, records=records)
    assert result.proposal.title == "sqlite3 should stop using tcl9.1 on i386"
    assert result.condition.declined_bug == 900


def test_a_package_on_a_declined_own_bug_gets_nothing_new_whatever_the_search():
    reader = reader_for(archive=default_archive())
    records = {"tcl9.1/i386": HeldKey("declined", 900, frozenset({"tcl9.1", SOURCE}))}
    [result] = evaluate(excuse(), reader, records=records)
    assert (result.status, result.bug) == ("declined", 900)


def test_outer_alternatives_are_kept_when_the_chosen_one_goes_through_a_wait():
    archive = alternatives_archive(
        candidate("tcl9.1", "tcl9.1-dev", 0, "a"),
        candidate("tcl9.0", "tcl9.0-dev", 0, "b"),
        candidate("libtommath", "libtommath-dev", 0, "c"),
    )
    wait = build("i386", "Dependency wait", dependencies="libtommath-dev")
    reader = reader_for(
        "tcl9.1-dev | tcl9.0-dev", builds_of={("tcl9.1", "1"): [wait]}, archive=archive
    )
    [result] = evaluate(excuse(), reader)
    assert result.condition.dependency_source == "libtommath"
    assert {c.source for c in result.condition.candidates} == {"libtommath", "tcl9.0"}


def test_the_chosen_candidate_is_kept_over_another_version_reached_through_a_wait():
    """libcc 2 is chosen directly (no closure); the wait of libw reaches
    libcc 1, which needs libextra: the record keeps libcc 2."""
    amd64 = {
        "release": [
            deb_stanza("libw-dev", "1", Source="libw", Architecture="amd64"),
            deb_stanza("libcc-dev", "1", Source="libcc", Architecture="amd64"),
            deb_stanza("libextra-dev", "1", Source="libextra", Architecture="amd64"),
        ],
        "proposed": [deb_stanza("libcc2-dev", "2", Source="libcc", Architecture="amd64")],
        "sources": [source_stanza("libcc", "2", ["libcc2-dev"])],
    }
    sources = [
        source_stanza("libw", "1", ["libw-dev"]),
        source_stanza("libcc", "1", ["libcc-dev"], Build_Depends="libextra-dev"),
        source_stanza("libextra", "1", ["libextra-dev"]),
    ]
    archive = default_archive(indexes={"amd64": amd64}, release_sources=sources)
    wait = build("i386", "Dependency wait", dependencies="libcc-dev")
    reader = reader_for(
        "libw-dev | libcc2-dev", builds_of={("libw", "1"): [wait]}, archive=archive
    )
    [result] = evaluate(excuse(), reader)
    chosen = result.condition.chosen()
    assert (chosen.version, chosen.binaries, chosen.closure) == ("2", ["libcc2-dev"], [])


def _waits_on_libtommath(libtommath_state):
    archive = default_archive(
        indexes={
            "amd64": {
                "release": [
                    TCL_DEV,
                    deb_stanza(
                        "libtommath-dev", "1.3-1", Source="libtommath", Architecture="amd64"
                    ),
                ]
            }
        },
        release_sources=[TCL_SOURCE, source_stanza("libtommath", "1.3-1", ["libtommath-dev"])],
    )
    return reader_for(
        builds_of={
            ("tcl9.1", "9.1.0-1"): [
                build("i386", "Dependency wait", dependencies="libtommath-dev")
            ],
            ("libtommath", "1.3-1"): [build("i386", libtommath_state)],
        },
        archive=archive,
    )


@pytest.mark.parametrize(
    ("state", "said"),
    [
        ("Failed to build", "build failed there: libtommath"),
        ("Successfully built", "built there, not yet published: libtommath"),
        ("Needs building", "building there: libtommath"),
    ],
)
def test_a_state_found_down_the_chain_is_named_on_its_own_source(state, said):
    # Kimi's and GPT's second review: not on tcl9.1-dev, the need.
    [result] = evaluate(excuse(), _waits_on_libtommath(state))
    assert result.blocker == f"needs, on i386, tcl9.1-dev; {said}"


def test_no_candidate_says_none_was_confirmed_not_that_nothing_builds():
    # GPT's second review: the search stopped; that is all it shows.
    reader = reader_for(
        builds_of={
            ("tcl9.1", "9.1.0-1"): [build("i386", "Dependency wait", dependencies="libgone-dev")]
        },
        archive=default_archive(),
    )
    [result] = evaluate(excuse(), reader)
    assert result.status == "no-candidate"
    assert result.blocker == "needs, on i386, tcl9.1-dev; no source to enable there was confirmed"
