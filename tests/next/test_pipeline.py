import datetime
import os

from pmtriage import policy, run, summary
from pmtriage.store import Store
from pmtriage.writer import Writer

from .conftest import FIXTURES, ROOT
from .fakes import FakeReader, FilingWriter, RecordingWriter, live_like_reader

EXCUSES = os.path.join(FIXTURES, "excuses_cruft.yaml")
NOW = datetime.datetime(2026, 11, 17, 20, 0, tzinfo=datetime.timezone.utc)


def _run(
    tmp_path, reader, policy_path=os.path.join(ROOT, "policy.toml"), packages=None, writer=None
):
    store = Store.open(str(tmp_path / "state"))
    run_id = run.run_pipeline(
        store=store,
        policy=policy.load(policy_path),
        reader=reader,
        writer=writer or Writer(mode="dry-run"),
        excuses_path=EXCUSES,
        packages=packages,
        now=lambda: NOW,
    )
    return store, run_id


def test_dry_run_records_every_package_and_would_files_the_two_cruft_sources(tmp_path):
    writer = RecordingWriter(Writer(mode="dry-run"))
    store, run_id = _run(tmp_path, live_like_reader(), writer=writer)
    result = summary.load(store, run_id)

    assert sorted(writer.calls) == [
        ("leftover-binary", "ubuntu/+source/brial", "would-file"),
        ("leftover-binary", "ubuntu/+source/eclib", "would-file"),
    ]

    assert result.packages_evaluated == 6
    assert result.launchpad_writes == 0
    assert result.devel_series == "tenacious"
    assert result.excuses_generated == datetime.datetime(2026, 11, 17, 19, 11, 3, 34413)
    outcomes = {(c.source, c.case): (c.outcome, c.reason) for c in result.cases}
    assert outcomes == {
        ("eclib", "leftover-binary"): ("would-file", "dry-run"),
        ("brial", "leftover-binary"): ("would-file", "dry-run"),
        ("kas", "leftover-binary"): ("not-matched", None),
        ("pcaff", "leftover-binary"): ("not-matched", None),
        ("debos", "leftover-binary"): ("not-matched", None),
        ("golang-github-containers-toolbox", "leftover-binary"): ("not-matched", None),
    }
    brial = next(c for c in result.cases if c.source == "brial")
    assert brial.proposal.target == "ubuntu/+source/brial"
    assert brial.proposal.subscribers == ["ubuntu-archive"]


def test_launchpad_writes_counts_the_filed_decisions(tmp_path):
    store, run_id = _run(tmp_path, live_like_reader(), writer=FilingWriter())
    assert summary.load(store, run_id).launchpad_writes == 2


def test_summary_text_lists_each_would_file_with_its_full_proposal(tmp_path):
    store, run_id = _run(tmp_path, live_like_reader())
    text = summary.render(summary.load(store, run_id))

    assert "6 packages evaluated" in text
    assert "0 Launchpad writes" in text
    section = text.split("leftover-binary", 1)[1]
    assert "would-file (dry-run, new): eclib" in section
    assert "would-file (dry-run, new): brial" in section
    assert "target: ubuntu/+source/eclib" in section
    assert "tags: tenacious update-excuse nbs leftover-binary" in section
    assert "subscribers: ubuntu-archive" in section
    assert "python3-brial 1.2.12-2: amd64, amd64v3, arm64, riscv64" in section


def test_summary_reads_the_latest_run_back_from_a_reopened_store(tmp_path):
    _run(tmp_path, live_like_reader())
    store, second = _run(tmp_path, live_like_reader())
    reopened = Store.open(str(tmp_path / "state"))
    assert summary.load(reopened).run_id == second
    assert summary.render(summary.load(reopened)) == summary.render(summary.load(store, second))


def test_failed_lookup_is_recorded_and_nothing_proposed(tmp_path):
    reader = live_like_reader()
    reader.failing = {"libec14"}
    store, run_id = _run(tmp_path, reader)
    eclib = next(c for c in summary.load(store, run_id).cases if c.source == "eclib")
    assert (eclib.outcome, eclib.proposal) == ("lookup-failed", None)
    assert "libec14" in eclib.detail


def test_case_without_a_policy_row_is_report_only(tmp_path):
    path = tmp_path / "policy.toml"
    path.write_text("schema-version = 1\n[cases]\n")
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=str(path))
    brial = next(c for c in summary.load(store, run_id).cases if c.source == "brial")
    assert (brial.outcome, brial.reason) == ("report-only", "no-policy-row")
    assert brial.proposal is not None


def test_case_still_within_its_wait_is_report_only(tmp_path):
    path = tmp_path / "policy.toml"
    path.write_text(
        'schema-version = 1\n[cases.leftover-binary]\nscope = "all"\nwait = "10d"\n'
        'file = { mode = "dry-run", cap = 10 }\n'
    )
    store, run_id = _run(tmp_path, live_like_reader(), policy_path=str(path))
    outcomes = {c.source: (c.outcome, c.reason) for c in summary.load(store, run_id).cases}
    assert outcomes["brial"] == ("report-only", "waiting")  # 9.6 days old
    assert outcomes["eclib"] == ("would-file", "dry-run")  # 15.1 days old


def test_package_filter_evaluates_only_the_named_sources_and_is_partial(tmp_path):
    store, run_id = _run(tmp_path, live_like_reader(), packages=["brial"])
    result = summary.load(store, run_id)
    assert result.packages_evaluated == 1
    assert result.partial


def test_devel_series_lookup_failure_stops_before_any_case(tmp_path):
    class Broken(FakeReader):
        def devel_series(self):
            from pmtriage.lp_read import LookupFailedError

            raise LookupFailedError("down")

    import pytest

    with pytest.raises(run.RunError):
        _run(tmp_path, Broken())


def test_second_run_marks_would_files_still_pending_and_adds_no_snapshots(tmp_path):
    store, first = _run(tmp_path, live_like_reader())
    _, second = _run(tmp_path, live_like_reader())
    one, two = summary.load(store, first), summary.load(store, second)

    assert one.new_snapshots > 0
    assert two.new_snapshots == 0
    assert {c.source: c.pending for c in one.cases if c.outcome == "would-file"} == {
        "eclib": "new",
        "brial": "new",
    }
    assert {c.source: c.pending for c in two.cases if c.outcome == "would-file"} == {
        "eclib": "still pending",
        "brial": "still pending",
    }
    text = summary.render(two)
    assert "0 new snapshots" in text
    assert "would-file (dry-run, still pending): eclib" in text
    assert "leftover-binary: 2 matched; would-file 0 new, 2 still pending" in text


def test_a_would_file_after_a_run_where_it_was_report_only_is_new(tmp_path):
    path = tmp_path / "policy.toml"
    path.write_text("schema-version = 1\n[cases]\n")
    store, _ = _run(tmp_path, live_like_reader(), policy_path=str(path))
    _, second = _run(tmp_path, live_like_reader())
    pending = {c.source: c.pending for c in summary.load(store, second).cases}
    assert pending["eclib"] == "new"
    assert pending["kas"] is None


def test_identical_facts_are_stored_once_and_a_changed_package_adds_one(tmp_path):
    store, _ = _run(tmp_path, live_like_reader())
    before = store.snapshot_count()
    reader = live_like_reader()
    reader.publications["libec14"] = reader.publications["libec14"][:-1]
    _, second = _run(tmp_path, reader)
    # eclib's condition and proposal change (one architecture fewer); its facts do not.
    assert store.snapshot_count() == before + 2
    assert summary.load(store, second).new_snapshots == 2
