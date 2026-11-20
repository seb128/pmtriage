"""Build facts through the pipeline, the store and the summary (slice 8)."""

from pmtriage import summary
from pmtriage.store import Store

from .fakes import build, live_like_reader
from .test_pipeline import _run

ECLIB_ARCHES = ["amd64", "amd64v3", "arm64", "ppc64el", "s390x"]


def _reader(failing=()):
    """The fixture's sources: eclib failing where its release version failed
    too, kas building, pcaff (new) built and unpublished, brial cruft only."""
    reader = live_like_reader()
    reader.builds = {
        ("eclib", "20260707-4"): [build(a, "Failed to build") for a in ECLIB_ARCHES]
        + [build("riscv64", "Successfully built")],
        ("eclib", "20250122-2"): [
            build(a, "Failed to build", series="questing") for a in ECLIB_ARCHES
        ],
        ("kas", "5.5-1"): [build("amd64", "Currently building")],
        ("pcaff", "0.2.2-1"): [build("amd64", "Successfully built")],
        ("brial", "1.2.15-1"): [build("amd64", "Successfully built")],
    }
    reader.failing = set(failing)
    return reader


def _groups(result):
    return {g: [line.source for line in lines] for g, lines in result.build_groups.items()}


def test_sources_with_a_build_reason_are_grouped_by_their_build_facts(tmp_path):
    reader = _reader()
    store, run_id = _run(tmp_path, reader)
    result = summary.load(store, run_id)
    assert _groups(result) == {
        "already failing in release": ["eclib"],
        "pending or running": ["kas"],
        "unpublished or in NEW": ["pcaff"],
    }
    # Sources without a build reason are not read.
    read = {c[1] for c in reader.calls if c[0] == "builds"}
    assert read == {"eclib", "kas", "pcaff", "brial"}
    # The cruft-only source keeps its case, unaffected.
    outcomes = {(c.source, c.case): c.outcome for c in result.cases}
    assert outcomes[("brial", "leftover-binary")] == "would-file"


def test_the_summary_text_lists_each_group_with_its_architectures(tmp_path):
    store, run_id = _run(tmp_path, _reader())
    text = summary.render(summary.load(store, run_id))
    assert "Build states of 3 sources with missing builds:" in text
    assert "  pending or running: 1" in text
    assert "    kas 5.5-1: amd64 pending" in text
    assert (
        "    eclib 20260707-4: " + ", ".join(f"{a} failing-in-release" for a in ECLIB_ARCHES)
        in text
    )


def test_a_failed_build_read_is_stored_counted_and_leaves_the_case_alone(tmp_path):
    store, run_id = _run(tmp_path, _reader(failing={"builds:eclib/20260707-4"}))
    store = Store.open(str(tmp_path / "state"))
    result = summary.load(store, run_id)
    assert _groups(result)["lookup failed"] == ["eclib"]
    assert result.failed_lookups["candidate-builds"] == 1
    assert "    eclib 20260707-4: read failed (candidate-builds)" in summary.render(result)
    outcomes = {(c.source, c.case): c.outcome for c in result.cases}
    assert outcomes[("eclib", "leftover-binary")] == "would-file"


def test_requested_packages_not_in_proposed_are_listed_after_reopening(tmp_path):
    store, run_id = _run(tmp_path, _reader(), packages=["kas", "no-such-source"])
    store = Store.open(str(tmp_path / "state"))
    result = summary.load(store, run_id)
    assert result.partial
    assert result.packages_requested == ["kas", "no-such-source"]
    assert result.not_in_proposed == ["no-such-source"]
    assert _groups(result) == {"pending or running": ["kas"]}
    assert "not in proposed: no-such-source" in summary.render(result)


class _CrashingReader(type(live_like_reader())):
    """Dies on reading kas's builds, as a run stopped by a crash would."""

    def source_builds(self, source, version, architectures=None):
        if source == "kas":
            raise RuntimeError("the process died")
        return super().source_builds(source, version, architectures)


def test_a_run_that_did_not_finish_does_not_call_unreached_sources_absent(tmp_path):
    reader = _reader()
    reader.__class__ = _CrashingReader
    packages = ["eclib", "kas", "no-such-source"]
    try:
        _run(tmp_path, reader, packages=packages)
    except RuntimeError:
        pass
    store = Store.open(str(tmp_path / "state"))
    result = summary.load(store)
    assert result.finished_at is None
    assert [c.source for c in result.cases] == ["eclib"]
    assert result.not_in_proposed == []
    assert result.not_reached == ["kas", "no-such-source"]
    text = summary.render(result)
    assert "not in proposed" not in text
    assert "not reached (run did not finish): kas no-such-source" in text
