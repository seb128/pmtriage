import os

from pmtriage import excuses
from pmtriage.cases import leftover_binary
from pmtriage.facts import OldBinariesLeft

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
    assert [(lo.binary, lo.source_version, lo.architectures) for lo in leftovers] == [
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


def test_newer_upload_publishing_the_binary_means_the_excuse_is_stale():
    """Review of slice 1: the excuse names 1.2.15-1, but 1.2.16-1 has since
    built python3-brial on arm64; nothing may be proposed for removal."""
    reader = FakeReader(
        {"python3-brial": [pub("amd64", "brial", "1.2.12-2"), pub("arm64", "brial", "1.2.16-1")]}
    )
    result = _evaluate("brial", reader)
    assert result.status == "not-confirmed"
    assert result.proposal is None
    assert "1.2.16-1" in result.detail


def test_versions_and_architectures_come_from_the_publications():
    reader = FakeReader(
        {
            "python3-brial": [
                pub("amd64", "brial", "1.2.12-2"),
                pub("arm64", "brial", "1.2.12-2"),
                pub("riscv64", "brial", "1.2.10-1"),
                pub("amd64", "other-source", "9.9-1"),
            ]
        }
    )
    result = _evaluate("brial", reader)
    assert result.status == "matched"
    leftovers = result.condition.leftovers
    assert [(lo.binary, lo.source_version, lo.architectures) for lo in leftovers] == [
        ("python3-brial", "1.2.10-1", ["riscv64"]),
        ("python3-brial", "1.2.12-2", ["amd64", "arm64"]),
    ]
    assert "python3-brial 1.2.10-1: riscv64" in result.proposal.body
    assert "python3-brial 1.2.12-2: amd64, arm64" in result.proposal.body


def test_a_failed_read_is_reported_even_after_a_binary_found_gone():
    """Every leftover binary is read; one failed read makes the case
    lookup-failed, whatever the other reads said."""
    facts = FACTS["brial"].model_copy(
        update={
            "old_binaries_left": [
                OldBinariesLeft(
                    architecture="amd64",
                    binaries=["python3-brial", "libbrial3"],
                    from_version="1.2.12-2",
                )
            ]
        }
    )
    reader = FakeReader({}, failing={"libbrial3"})
    result = leftover_binary.evaluate(facts, reader, series="tenacious")
    assert [binary for _, binary in reader.calls] == ["python3-brial", "libbrial3"]
    assert result.status == "lookup-failed"
    assert "libbrial3" in result.detail


def test_source_and_binary_versions_are_kept_apart():
    """Britney's "(from V)" is the source version; the archive admin removes
    the binary version. They differ for a binary-only rebuild."""
    reader = FakeReader(
        {
            "python3-brial": [
                pub("amd64", "brial", "1.2.12-2", binary_version="1.2.12-2+b1"),
                pub("arm64", "brial", "1.2.12-2"),
            ]
        }
    )
    result = _evaluate("brial", reader)
    assert result.status == "matched"
    leftovers = result.condition.leftovers
    assert [
        (lo.binary, lo.source_version, lo.binary_version, lo.architectures) for lo in leftovers
    ] == [
        ("python3-brial", "1.2.12-2", "1.2.12-2", ["arm64"]),
        ("python3-brial", "1.2.12-2", "1.2.12-2+b1", ["amd64"]),
    ]
    assert "python3-brial 1.2.12-2+b1 (source 1.2.12-2): amd64" in result.proposal.body
    assert "python3-brial 1.2.12-2: arm64" in result.proposal.body


def test_each_failed_publication_read_is_counted():
    from pmtriage.cases import leftover_binary
    from pmtriage.facts import OldBinariesLeft, PackageFacts

    from .fakes import FakeReader

    facts = PackageFacts(
        source="eclib",
        old_version="1",
        new_version="2",
        reasons=["cruft"],
        current_age=1.0,
        old_binaries_left=[
            OldBinariesLeft(architecture="amd64", binaries=["a", "b", "c"], from_version="1")
        ],
        old_binaries={},
        missing_builds=[],
        missing_build_on=[],
        linked_bugs=[],
    )
    result = leftover_binary.evaluate(facts, FakeReader(failing={"a", "c"}), series="tenacious")
    assert result.failed_lookups == ["binary-publications", "binary-publications"]


def test_a_rule_result_refuses_a_policy_row_for_another_case():
    import pytest
    from pydantic import ValidationError

    from pmtriage.cases import RuleResult

    ok = RuleResult(
        case="dropped-architecture", policy_row="dropped-architecture-virtual", status="matched"
    )
    assert ok.row == "dropped-architecture-virtual"
    assert RuleResult(case="leftover-binary", status="matched").row == "leftover-binary"
    with pytest.raises(ValidationError):
        RuleResult(case="leftover-binary", policy_row="ftbfs", status="matched")
