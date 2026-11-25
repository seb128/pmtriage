"""Case ``allowlist-needed`` (slice 13b; ticket 13).

On a partial architecture *P* (``i386``), the candidate needs a relation
unmet there but met on another architecture, whose source has no *P*
build record and whose ``Architecture:`` field allows *P*, and the
blocked package is on *P*: the bug asks to add the dependency's source to
the allowlist, or to stop needing it there.
"""

from pmtriage import builds
from pmtriage.cases import allowlist_needed
from pmtriage.facts import from_excuse

from .fakes import FakeArchive, FakeReader, build, deb_stanza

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


def source_stanza(name, version, binaries, architecture="any", **fields):
    """One ``Sources`` stanza; ``Build_Depends`` names ``Build-Depends``."""
    lines = [
        f"Package: {name}",
        f"Version: {version}",
        f"Binary: {', '.join(binaries)}",
        f"Architecture: {architecture}",
    ]
    lines += [f"{k.replace('_', '-')}: {v}" for k, v in fields.items()]
    return "\n".join(lines) + "\n"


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


def evaluate(facts, reader):
    found = builds.gather(facts, reader, save_log=lambda data: "log")
    facts = facts.model_copy(update={"builds": found})
    return allowlist_needed.evaluate(
        facts, reader, series="tenacious", read_log=lambda name: b""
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
