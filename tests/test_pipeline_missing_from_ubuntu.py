"""Missing from Ubuntu through the pipeline (slice 12): the team scope, the
3-day wait, the summary's "waiting on another package in -proposed" group,
and a failed index download."""

import datetime
import os

from pmtriage import run, summary, teams
from pmtriage.lp_read import Upload

from .conftest import FIXTURES
from .fakes import FakeArchive, FakeReader, build, deb_stanza, spub
from .test_pipeline import NOW, _writer

EXCUSES = os.path.join(FIXTURES, "excuses_missing_from_ubuntu.yaml")
UPLOADED = datetime.datetime(2026, 11, 10, tzinfo=datetime.timezone.utc)
MAPPING = teams.TeamMapping(
    teams={
        "debcrafters-packages": ["csaf", "mypy", "young", "jpeg-xl"],
        "desktop-packages": ["othertool"],
    }
)
ARCHIVE = {
    "amd64": {
        "release": [
            deb_stanza("libc6", "2.42-1"),
            deb_stanza("libfoo-dev", "1.0-1"),
            deb_stanza("libgoogle-perftools-dev", "2.16-1"),
        ],
        "proposed": [
            deb_stanza("csaf-tools", "3.6.0+dfsg-1", Source="csaf", Depends="csaf-oasis-schemas"),
            deb_stanza("othertool", "1.1-1", Depends="libc6, csaf-oasis-schemas"),
        ],
    },
    "i386": {"proposed": [deb_stanza("python3-ast-serialize", "0.13.0-1")]},
}


def _reader(archive):
    return FakeReader(
        archive=archive,
        sources={
            s: [spub(v, UPLOADED)]
            for s, v in (
                ("csaf", "3.6.0+dfsg-1"),
                ("mypy", "2.4.1-1"),
                ("young", "1.1-1"),
                ("jpeg-xl", "0.13.0-1ubuntu1"),
            )
        },
        builds={
            ("mypy", "2.4.1-1"): [
                build("i386", "Dependency wait", dependencies="python3-ast-serialize (>= 0.13.0)")
            ],
            ("jpeg-xl", "0.13.0-1ubuntu1"): [
                build("i386", "Dependency wait", dependencies="libgoogle-perftools-dev")
            ],
            ("young", "1.1-1"): [
                build("amd64", "Dependency wait", dependencies="libfoo-dev (>= 2)")
            ],
        },
        uploads={("csaf", "3.6.0+dfsg-1"): Upload(kind="upload", author="jbicha", sponsor=None)},
    )


def _run(tmp_path, archive=None):
    writer = _writer(tmp_path, mapping=MAPPING)
    archive = archive or FakeArchive(ARCHIVE)
    run_id = run.run_pipeline(
        store=writer.store,
        reader=_reader(archive),
        writer=writer,
        excuses_path=EXCUSES,
        now=lambda: NOW,
    )
    return writer.store, run_id


def _cases(store, run_id):
    return {
        c.source: c for c in summary.load(store, run_id).cases if c.case == "missing-from-ubuntu"
    }


def test_matches_would_file_wait_or_are_out_of_scope_and_waiting_files_nothing(tmp_path):
    store, run_id = _run(tmp_path)
    cases = _cases(store, run_id)
    assert {s: (c.outcome, c.reason) for s, c in cases.items()} == {
        "csaf": ("would-file", "dry-run"),
        "mypy": ("report-only", "waiting-in-proposed"),
        "young": ("report-only", "waiting"),  # current-age 2.9, the wait is 3d
        "othertool": ("report-only", "out-of-scope"),
        # Allowlist needed's (ticket 13, amendment point 8).
        "jpeg-xl": ("not-matched", None),
    }
    csaf = cases["csaf"]
    assert csaf.proposal.assignee == "jbicha"
    assert "csaf-oasis-schemas" in csaf.detail
    assert "libfoo-dev (>= 2)" in cases["young"].detail


def test_the_summary_groups_the_packages_waiting_on_another_package_in_proposed(tmp_path):
    store, run_id = _run(tmp_path)
    text = summary.render(summary.load(store, run_id))
    assert "waiting on another package in -proposed: 1" in text
    assert (
        "    mypy 2.4.1-1: i386 dependency-wait; "
        "waiting on python3-ast-serialize (>= 0.13.0) in -proposed"
    ) in text
    assert "not in Ubuntu: csaf-oasis-schemas (amd64)" in text


def test_a_dependency_wait_the_case_resolves_is_in_one_place_only(tmp_path):
    """Backlog, slice 12's review: mypy's dependency wait was also "not yet
    classified" among the build groups."""
    store, run_id = _run(tmp_path)
    [mypy] = [s for s in summary.load(store, run_id).sources if s.source == "mypy"]
    assert (mypy.placement.place, mypy.placement.group) == (
        "recognised",
        "waiting on another package in -proposed",
    )


def test_a_dependency_not_built_on_i386_is_no_longer_listed_as_not_built_there(tmp_path):
    """Ticket 13: allowlist needed sorts them (slice 13b)."""
    store, run_id = _run(tmp_path)
    text = summary.render(summary.load(store, run_id))
    assert "dependency not built on the architecture" not in text
    rows = [c for c in summary.load(store, run_id).cases if c.source == "jpeg-xl"]
    assert {c.case for c in rows if c.outcome != "not-matched"} == {"allowlist-needed"}


def test_a_failed_index_download_is_lookup_failed(tmp_path):
    store, run_id = _run(tmp_path, FakeArchive(ARCHIVE, failing={"amd64"}))
    cases = _cases(store, run_id)
    assert cases["csaf"].outcome == "lookup-failed"
    assert cases["csaf"].failed_lookups == ["archive-index:amd64"]
    assert cases["mypy"].reason == "waiting-in-proposed"  # i386 was read
    # One failed read of amd64, three packages needing it: counted once.
    assert summary.load(store, run_id).failed_lookups["archive-index"] == 1


def test_a_run_that_crashed_counts_each_failed_architecture_from_its_case_rows(tmp_path):
    """A crash leaves the run row with no count of its own (neither finished
    nor interrupted): the case rows name the architecture, so two failed
    architectures count two, not one."""
    writer = _writer(tmp_path, mapping=MAPPING)
    store = writer.store

    def crash(*args, **kwargs):
        raise RuntimeError("crashed before the run row was finished")

    store.finish_run = crash
    archive = FakeArchive(ARCHIVE, failing={"amd64", "i386"})
    try:
        run.run_pipeline(
            store=store,
            reader=_reader(archive),
            writer=writer,
            excuses_path=EXCUSES,
            now=lambda: NOW,
        )
    except RuntimeError:
        pass
    run_id = store.latest_run_id()
    assert store.run(run_id).finished_at is None
    assert store.run(run_id).failed_lookups == []
    names = {n for c in summary.load(store, run_id).cases for n in c.failed_lookups}
    assert {"archive-index:amd64", "archive-index:i386"} <= names
    assert summary.load(store, run_id).failed_lookups["archive-index"] == 2
