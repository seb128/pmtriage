"""The remaining recognised and report-only states through the pipeline,
and the summary's partition of every source (slice 14)."""

import glob
import os
from collections import Counter

import pytest

from pmtriage import excuses, summary
from pmtriage.debian import MADISON_LOOKUP, DebianStatus, UnstableRemoval

from .conftest import FIXTURES
from .fakes import FakeReader, FakeWriteLaunchpad, live_like_reader
from .test_pipeline import _run, _writer
from .test_pipeline_builds import _reader as _builds_reader

REMAINING = os.path.join(FIXTURES, "excuses_remaining_states.yaml")
EXCUSES = sorted(glob.glob(os.path.join(FIXTURES, "excuses_*.yaml")))
REMOVED = DebianStatus(
    status="removed-from-debian",
    suites=["stable"],
    unstable_removal=UnstableRemoval(
        date="2026-01-30",
        url="https://tracker.debian.org/news/1711600/removed-2459-12-from-unstable/",
        reason="ROM; Obsolete",
    ),
)


def _run_on(tmp_path, path, reader=None, writer=None):
    from pmtriage import run

    from .test_pipeline import NOW

    writer = writer or _writer(tmp_path)
    run_id = run.run_pipeline(
        store=writer.store,
        reader=reader or FakeReader(),
        writer=writer,
        excuses_path=path,
        now=lambda: NOW,
    )
    return summary.load(writer.store, run_id)


def _places(result):
    return {s.source: (s.placement.place, s.placement.group) for s in result.sources}


@pytest.mark.parametrize("path", EXCUSES, ids=os.path.basename)
def test_every_source_is_in_exactly_one_place_and_the_totals_add_up(tmp_path, path):
    result = _run_on(tmp_path, path)
    listed = [f.source for f in excuses.parse(path).packages]
    assert sorted(s.source for s in result.sources) == sorted(listed)
    assert result.packages_evaluated == len(listed)
    counted = Counter(s.placement.place for s in result.sources)
    line = summary.render(result).splitlines()
    totals = next(t for t in line if t.startswith("Sources: "))
    assert totals == (
        f"Sources: {len(listed)}: case outcomes {counted['case outcomes']}, "
        f"recognised {counted['recognised']}, report-only {counted['report-only']}, "
        f"nothing matched {counted['nothing matched']}"
    )
    assert sum(counted.values()) == len(listed)


def test_every_source_of_the_full_fixture_set_lands_somewhere(tmp_path):
    # Across every fixture, all four places are used.
    seen = set()
    for i, path in enumerate(EXCUSES):
        (tmp_path / str(i)).mkdir()
        seen |= {s.placement.place for s in _run_on(tmp_path / str(i), path).sources}
    assert seen == {"case outcomes", "recognised", "report-only", "nothing matched"}


def test_the_remaining_states_are_placed(tmp_path):
    result = _run_on(tmp_path, REMAINING)
    assert _places(result) == {
        "libdbd-mariadb-perl": ("recognised", "blocked by a release-team hint or freeze"),
        "sqitch": ("report-only", "autopkgtest regression"),
        "ocaml-charinfo-width": ("recognised", "valid candidate, nothing blocks it"),
        "audit": ("report-only", "autopkgtest regression"),
        "frobnicate-me": ("report-only", "unrecognised reason frobnicate"),
    }


def test_the_summary_lists_each_place_with_its_groups(tmp_path):
    text = summary.render(_run_on(tmp_path, REMAINING))
    assert "Sources: 5: case outcomes 0, recognised 2, report-only 3, nothing matched 0" in text
    recognised = text[text.index("Recognised, nothing to file: 2") :]
    assert (
        "  blocked by a release-team hint or freeze: 1\n"
        "    libdbd-mariadb-perl 1.22-1ubuntu3: block LP: #2165786"
    ) in recognised
    reported = text[text.index("Report-only: 3") :]
    assert "  autopkgtest regression: 2\n" in reported
    assert "    sqitch 1.6.1-2: block blocked by a release-team hint or freeze" in reported
    assert "  unrecognised reason frobnicate: 1\n    frobnicate-me 1.0-2\n" in reported


def test_only_blocked_sources_are_asked_of_debian(tmp_path):
    reader = FakeReader()
    _run_on(tmp_path, REMAINING, reader=reader)
    [asked] = [c for c in reader.calls if c[0] == "debian"]
    assert sorted(asked[1]) == ["audit", "frobnicate-me", "libdbd-mariadb-perl", "sqitch"]


def test_a_debian_removal_sets_the_proposals_aside_and_files_nothing(tmp_path):
    reader = _builds_reader()
    reader.debian = {"eclib": REMOVED}
    lp = FakeWriteLaunchpad()
    writer = _writer(tmp_path, mode="unattended", connect=lambda: lp)
    store, run_id = _run(tmp_path, reader, writer=writer)
    result = summary.load(store, run_id)
    eclib = {c.case: (c.outcome, c.reason) for c in result.cases if c.source == "eclib"}
    assert eclib["leftover-binary"] == ("report-only", "debian-removal")
    assert all(
        c.outcome == "not-matched" or c.reason == "debian-removal"
        for c in result.cases
        if c.source == "eclib"
    )
    # brial, which Debian did not remove, keeps its proposal.
    assert {c.case: c.outcome for c in result.cases if c.source == "brial"}[
        "leftover-binary"
    ] != "report-only"
    assert not [b for b in lp.bugs_created if "eclib" in b.title]
    [line] = [s for s in result.sources if s.source == "eclib"]
    assert (line.placement.place, line.placement.group) == (
        "report-only",
        "Debian removed the package (removed-from-debian)",
    )
    assert "set aside: leftover-binary" in line.detail
    assert REMOVED.unstable_removal.url in line.detail
    text = summary.render(result)
    assert "leftover-binary: 1 matched" in text  # brial only


def test_a_madison_failure_is_unknown_and_sets_nothing_aside(tmp_path):
    reader = live_like_reader()
    reader.builds = _builds_reader().builds
    reader.failing = {"debian:eclib"}
    store, run_id = _run(tmp_path, reader)
    result = summary.load(store, run_id)
    leftover = {c.source: c.outcome for c in result.cases if c.case == "leftover-binary"}
    assert leftover["eclib"] == "would-file"
    assert result.failed_lookups[MADISON_LOOKUP] == 1
    facts = [p.facts for p in store.package_evaluations(run_id) if p.source == "eclib"]
    assert facts[0].debian.status == "unknown"


def test_a_failed_build_read_alone_is_report_only_through_the_pipeline(tmp_path):
    # Kimi's second round: kas has no case outcome but the failed lookups.
    store, run_id = _run(tmp_path, _builds_reader(failing={"builds:kas/5.5-1"}))
    [kas] = [s for s in summary.load(store, run_id).sources if s.source == "kas"]
    assert (kas.placement.place, kas.placement.group) == (
        "report-only",
        "build records could not be read",
    )


def test_debian_failures_are_on_the_run_row_from_its_start(tmp_path):
    # So that a run that stops early keeps them (Kimi's second round).
    reader = live_like_reader()
    reader.failing = {"debian:eclib"}
    store, run_id = _run(tmp_path, reader)
    assert store.run(run_id).failed_lookups.count(MADISON_LOOKUP) == 1
