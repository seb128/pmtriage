import os

from pmtriage import excuses
from pmtriage.cases import leftover_binary

from .conftest import FIXTURES
from .fakes import ARCHES_ECLIB, FakeReader, live_like_reader, pub

FACTS = {f.source: f for f in excuses.parse(os.path.join(FIXTURES, "excuses_cruft.yaml")).packages}


def _evaluate(source, reader):
    return leftover_binary.evaluate(FACTS[source], reader, series="tenacious")


def test_missing_build_alone_is_not_a_match_and_reads_nothing():
    reader = live_like_reader()
    result = _evaluate("kas", reader)
    assert result.status == "not-matched"
    assert result.proposal is None
    assert reader.calls == []


def test_confirmed_leftover_gives_a_proposal_with_launchpad_architectures():
    reader = live_like_reader()
    result = _evaluate("eclib", reader)
    assert reader.calls == [("tenacious", "libec14")]
    assert result.status == "matched"
    # The excuse names riscv64 only; the architectures come from Launchpad.
    leftovers = result.condition.leftovers
    assert [(lo.binary, lo.from_version, lo.architectures) for lo in leftovers] == [
        ("libec14", "20250627-1", ARCHES_ECLIB)
    ]
    proposal = result.proposal
    assert proposal.target == "ubuntu/+source/eclib"
    assert proposal.tags == ["tenacious", "update-excuse", "nbs", "leftover-binary"]
    assert proposal.subscribers == ["ubuntu-archive"]
    assert "libec14" in proposal.title and "20260707-4" in proposal.title
    assert "tenacious-proposed" in proposal.body
    assert "libec14 20250627-1: amd64, amd64v3, arm64, ppc64el, riscv64, s390x" in proposal.body
    assert "old binaries left on riscv64: libec14 (from 20250627-1)" in proposal.body


def test_newest_upload_still_building_the_binary_is_not_confirmed():
    reader = FakeReader(
        {"python3-brial": [pub("amd64", "brial", "1.2.12-2"), pub("arm64", "brial", "1.2.15-1")]}
    )
    result = _evaluate("brial", reader)
    assert result.status == "not-confirmed"
    assert result.proposal is None
    assert "1.2.15-1" in result.detail


def test_leftover_no_longer_published_is_not_confirmed():
    result = _evaluate("brial", FakeReader({}))
    assert result.status == "not-confirmed"
    assert result.proposal is None


def test_failed_lookup_is_lookup_failed_never_not_found():
    result = _evaluate("brial", FakeReader(failing={"python3-brial"}))
    assert result.status == "lookup-failed"
    assert result.proposal is None
    assert "python3-brial" in result.detail
