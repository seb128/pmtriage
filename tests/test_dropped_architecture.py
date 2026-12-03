"""Case ``dropped-architecture`` (slice 9; tickets 01, 09; decision 1)."""

import os

import pytest
import yaml

from pmtriage import builds
from pmtriage.cases import dropped_architecture
from pmtriage.facts import from_excuse
from pmtriage.revdeps import ReverseDependencies

from .fakes import FakeReader, build, keep_log, pub

OLD, NEW = "1.16.14+ds-1", "2.0.3+ds-1"
ARCH_ONLY = "architecture-is-little-endian"


def excuse(missing=("s390x",), source="liferea", old=OLD, new=NEW, binaries=None):
    lines = [
        f"missing build on {a}: {', '.join(binaries or [source])} (from {old})" for a in missing
    ]
    return from_excuse(
        {
            "source": source,
            "old-version": old,
            "new-version": new,
            "reason": ["missingbuild"],
            "excuses": lines,
            "missing-builds": {"on-architectures": list(missing)},
        }
    )


def evaluate(facts, reader):
    """Gather the build facts as the pipeline does, then run the rule."""
    found = builds.gather(facts, reader, save_log=keep_log)
    facts = facts.model_copy(update={"builds": found})
    [result] = dropped_architecture.evaluate(facts, reader, series="tenacious")
    return result


def virtual_reader(**kwargs):
    return FakeReader(
        publications={"liferea": [pub("s390x", "liferea", OLD, pocket="Release")]},
        builds={
            ("liferea", NEW): [
                build("amd64", "Successfully built", version=NEW),
                build("s390x", "Dependency wait", version=NEW, dependencies=ARCH_ONLY),
            ]
        },
        **kwargs,
    )


def test_a_dependency_wait_on_architecture_is_only_is_the_virtual_variant():
    result = evaluate(excuse(), virtual_reader())

    assert result.case == "dropped-architecture"
    assert result.status == "matched"
    assert result.row == "dropped-architecture-virtual"
    [dropped] = result.condition.dropped
    assert dropped.architecture == "s390x"
    assert dropped.variant == "virtual"
    assert [(b.binary, b.version, b.pockets) for b in dropped.binaries] == [
        ("liferea", OLD, ["Release"])
    ]
    assert result.condition.architectures() == ["s390x"]


def test_a_dependency_wait_mixing_a_real_package_does_not_match_and_reads_nothing():
    reader = FakeReader(
        builds={
            ("liferea", NEW): [
                build(
                    "s390x",
                    "Dependency wait",
                    version=NEW,
                    dependencies=f"{ARCH_ONLY}, libfoo-dev",
                )
            ]
        }
    )
    result = evaluate(excuse(), reader)

    assert result.status == "not-matched"
    assert not [c for c in reader.calls if c[0] != "builds"]


def test_a_failed_binary_read_is_lookup_failed_and_proposes_nothing():
    result = evaluate(excuse(), virtual_reader(failing=["liferea"]))

    assert result.status == "lookup-failed"
    assert result.failed_lookups == ["binary-publications"]
    assert result.proposal is None and result.condition is None


def test_stale_binaries_no_longer_published_are_not_confirmed():
    # An archive admin removed them since britney wrote the excuse.
    reader = virtual_reader()
    reader.publications = {"liferea": [pub("amd64", "liferea", NEW, pocket="Proposed")]}
    result = evaluate(excuse(), reader)

    assert result.status == "not-confirmed"
    assert "liferea" in result.detail and "s390x" in result.detail
    assert result.proposal is None


def test_a_binary_published_from_the_candidate_is_never_stale():
    # The candidate's Architecture: all binary of the same name, which
    # Launchpad publishes on every architecture, is not one to remove.
    reader = virtual_reader()
    reader.publications = {
        "liferea": [
            pub("s390x", "liferea", OLD, pocket="Release"),
            pub("s390x", "liferea", NEW, pocket="Proposed"),
        ]
    }
    result = evaluate(excuse(), reader)

    assert result.status == "matched"
    [dropped] = result.condition.dropped
    assert [(b.binary, b.version) for b in dropped.binaries] == [("liferea", OLD)]
    assert f"s390x: liferea {OLD} in tenacious\n" in result.proposal.body
    assert f"s390x: liferea {NEW}" not in result.proposal.body


def test_a_binary_published_only_from_the_candidate_or_newer_is_not_confirmed():
    reader = virtual_reader()
    reader.publications = {"liferea": [pub("s390x", "liferea", "2.0.4-1", pocket="Proposed")]}
    result = evaluate(excuse(), reader)

    assert result.status == "not-confirmed"
    assert "liferea on s390x" in result.detail


def test_every_version_group_on_an_architecture_names_stale_binaries():
    older = "1.14-1"
    facts = from_excuse(
        {
            "source": "liferea",
            "old-version": OLD,
            "new-version": NEW,
            "reason": ["missingbuild"],
            "excuses": [
                f"missing build on s390x: liferea (from {OLD}); liferea-data (from {older})"
            ],
            "missing-builds": {"on-architectures": ["s390x"]},
        }
    )
    reader = virtual_reader()
    reader.publications["liferea-data"] = [pub("s390x", "liferea", older, pocket="Release")]
    result = evaluate(facts, reader)

    assert result.status == "matched"
    [dropped] = result.condition.dropped
    assert [(b.binary, b.version) for b in dropped.binaries] == [
        ("liferea", OLD),
        ("liferea-data", older),
    ]
    assert "Please remove these NBS binaries: liferea liferea-data\n" in result.proposal.body


QRTR_OLD, QRTR_NEW = "1.1-2ubuntu2", "1.2-1ubuntu1"
QRTR_DROPPED = ["ppc64el", "riscv64", "s390x"]


def qrtr_reader(candidate_field="amd64 armhf arm64", **kwargs):
    """qrtr as the live probe found it on 2026-11-20: Architecture ``any``
    in release, three architectures in the candidate, no record elsewhere."""
    return FakeReader(
        publications={
            "qrtr-tools": [pub(a, "qrtr", QRTR_OLD, pocket="Release") for a in QRTR_DROPPED]
        },
        builds={
            ("qrtr", QRTR_NEW): [
                build(a, "Successfully built", version=QRTR_NEW)
                for a in ("amd64", "amd64v3", "arm64", "armhf")
            ]
        },
        architecture_fields={("qrtr", QRTR_OLD): "any", ("qrtr", QRTR_NEW): candidate_field},
        **kwargs,
    )


def qrtr_excuse(missing=QRTR_DROPPED):
    return excuse(
        source="qrtr", old=QRTR_OLD, new=QRTR_NEW, missing=missing, binaries=["qrtr-tools"]
    )


def test_no_record_and_a_narrowed_architecture_field_is_the_narrowed_variant():
    result = evaluate(qrtr_excuse(), qrtr_reader())

    assert result.status == "matched"
    assert result.row == "dropped-architecture-narrowed"
    assert [(d.architecture, d.variant) for d in result.condition.dropped] == [
        (a, "narrowed") for a in QRTR_DROPPED
    ]
    evidence = result.condition.dropped[0].evidence
    assert "any" in evidence and "amd64 armhf arm64" in evidence


def test_no_record_with_the_architecture_still_in_the_field_does_not_match():
    result = evaluate(qrtr_excuse(), qrtr_reader(candidate_field="linux-any"))
    assert result.status == "not-matched"


def test_amd64v3_counts_as_amd64_in_the_architecture_field():
    # dpkg does not know amd64v3; Launchpad builds it wherever amd64 builds.
    reader = qrtr_reader(candidate_field="any-amd64 arm64")
    reader.builds[("qrtr", QRTR_NEW)] = [build("arm64", "Successfully built", version=QRTR_NEW)]
    result = evaluate(qrtr_excuse(missing=["amd64v3"]), reader)
    assert result.status == "not-matched"


def test_a_build_of_the_version_in_another_series_is_not_no_build_record():
    reader = qrtr_reader()
    reader.builds[("qrtr", QRTR_NEW)].append(
        build("s390x", "Successfully built", series="stonking", version=QRTR_NEW)
    )
    result = evaluate(qrtr_excuse(), reader)

    assert [d.architecture for d in result.condition.dropped] == ["ppc64el", "riscv64"]


def test_a_failed_architecture_field_read_is_lookup_failed():
    result = evaluate(qrtr_excuse(), qrtr_reader(failing=[f"dsc:qrtr/{QRTR_NEW}"]))
    assert result.status == "lookup-failed"
    assert result.failed_lookups == ["dsc"]


def test_both_variants_on_one_package_are_one_result_under_the_narrowed_row():
    reader = qrtr_reader()
    reader.builds[("qrtr", QRTR_NEW)].append(
        build("s390x", "Dependency wait", version=QRTR_NEW, dependencies=ARCH_ONLY)
    )
    result = evaluate(qrtr_excuse(), reader)

    assert result.status == "matched"
    assert result.row == "dropped-architecture-narrowed"
    assert [(d.architecture, d.variant) for d in result.condition.dropped] == [
        ("ppc64el", "narrowed"),
        ("riscv64", "narrowed"),
        ("s390x", "virtual"),
    ]


def test_the_proposal_reports_the_stale_binaries_the_evidence_and_the_other_architectures():
    result = evaluate(excuse(), virtual_reader())

    assert result.detail == "virtual: s390x"
    proposal = result.proposal
    assert proposal.target == "ubuntu/+source/liferea"
    assert proposal.tags == ["tenacious", "update-excuse", "nbs", "dropped-architecture"]
    assert proposal.subscribers == ["ubuntu-archive"]
    assert proposal.title == "liferea 2.0.3+ds-1: remove NBS binaries on s390x"
    body = proposal.body
    assert "  s390x: liferea 1.16.14+ds-1 in tenacious" in body
    assert "  s390x: dependency wait on architecture-is-little-endian" in body
    assert "  amd64: Successfully built" in body
    assert "missing build on s390x: liferea (from 1.16.14+ds-1)" in body
    assert "$ reverse-depends -r tenacious -a s390x src:liferea" in body
    assert "$ reverse-depends -r tenacious -b src:liferea" in body
    assert "hard" not in body


def test_hard_reverse_dependencies_add_a_note():
    hard = ReverseDependencies(
        command="reverse-depends -r tenacious -a s390x src:liferea",
        output="Reverse-Depends\n===============\n* liferea-plugins",
        hard=["liferea-plugins"],
        soft=[],
    )
    reader = virtual_reader(reverse_dependencies={("liferea", "s390x"): hard})
    body = evaluate(excuse(), reader).proposal.body

    assert "* liferea-plugins" in body
    assert "hard" in body and "liferea-plugins" in body.split("* liferea-plugins")[-1]


def test_a_failed_reverse_dependency_lookup_is_lookup_failed():
    result = evaluate(excuse(), virtual_reader(failing=["revdeps:liferea"]))

    assert result.status == "lookup-failed"
    assert result.failed_lookups == ["reverse-depends"]
    assert result.proposal is None


def _dep_wait_reader(dependencies, others=()):
    reader = virtual_reader()
    reader.builds[("liferea", NEW)] = [
        build("s390x", "Dependency wait", version=NEW, dependencies=dependencies),
        *others,
    ]
    return reader


def test_several_architecture_is_packages_match_however_they_are_separated():
    # Copied from the old tests/test_builds.py, which separated them by a space.
    for deps in (
        "architecture-is-64-bit architecture-is-little-endian",
        "architecture-is-64-bit, architecture-is-little-endian",
    ):
        assert evaluate(excuse(), _dep_wait_reader(deps)).status == "matched", deps


def test_a_real_package_mixed_in_by_a_space_does_not_match():
    reader = _dep_wait_reader(f"{ARCH_ONLY} libfoo-dev (>= 1.2)")
    assert evaluate(excuse(), reader).status == "not-matched"


def test_a_dependency_wait_without_its_dependencies_does_not_match():
    assert evaluate(excuse(), _dep_wait_reader(None)).status == "not-matched"


def test_another_architecture_waiting_on_a_real_package_is_reported_not_blocking():
    # Ticket 01: the case applies whatever the state of the other architectures.
    other = build("amd64", "Dependency wait", version=NEW, dependencies="libfoo-dev")
    result = evaluate(excuse(), _dep_wait_reader(ARCH_ONLY, [other]))

    assert result.status == "matched"
    assert result.condition.architectures() == ["s390x"]
    assert "  amd64: Dependency wait" in result.proposal.body


def test_the_verilator_corpus_snapshot_gives_the_expected_proposal():
    """``corpus/verilator_5.048-1`` (old sub-verdict ``arch-restriction-nbs``),
    its build snapshot as copied in slice 8."""
    from .test_build_corpus import CORPUS, _record

    with open(os.path.join(CORPUS, "verilator_5.048-1.yaml")) as f:
        snap = yaml.safe_load(f)
    old, new = snap["current-version"], snap["candidate-version"]
    reader = FakeReader(
        publications={"verilator": [pub("armhf", "verilator", old, pocket="Release")]},
        builds={("verilator", new): [_record(r) for r in snap["candidate-builds"]]},
    )
    facts = excuse(source="verilator", old=old, new=new, missing=["armhf"])
    result = evaluate(facts, reader)

    assert (result.status, result.row) == ("matched", "dropped-architecture-virtual")
    assert result.proposal.title == "verilator 5.048-1: remove NBS binaries on armhf"
    body = result.proposal.body
    assert "  armhf: verilator 5.032-1 in tenacious" in body
    assert "  armhf: dependency wait on architecture-is-64-bit" in body
    assert "Please remove these NBS binaries: verilator\n" in body
    for arch in ("amd64", "amd64v3", "arm64", "ppc64el", "riscv64", "s390x"):
        assert f"  {arch}: Successfully built" in body
    assert "missing build on armhf: verilator (from 5.032-1)" in body


def test_the_source_depending_on_its_own_binaries_adds_no_note():
    # liferea, live on 2026-11-20: it build-depends on its own liferea-data,
    # and a -dev package depends on its library; both go together.
    build_rdeps = ReverseDependencies(
        command="reverse-depends -r tenacious -b src:liferea",
        output="Reverse-Build-Depends\n=====================\n* liferea  (for liferea-data)",
        hard=["liferea"],
        soft=[],
    )
    runtime = ReverseDependencies(
        command="reverse-depends -r tenacious -a s390x src:liferea",
        output="Reverse-Depends\n===============\n* libliferea-dev  (for libliferea0)",
        hard=["libliferea-dev"],
        soft=[],
    )
    reader = virtual_reader(
        reverse_dependencies={("liferea", "build"): build_rdeps, ("liferea", "s390x"): runtime}
    )
    reader.publications = {
        name: [pub("s390x", "liferea", OLD, pocket="Release")]
        for name in ("liferea", "libliferea0", "libliferea-dev")
    }
    facts = excuse(binaries=["liferea", "libliferea0", "libliferea-dev"])
    body = evaluate(facts, reader).proposal.body

    assert "* liferea  (for liferea-data)" in body  # the output stays verbatim
    assert "Note:" not in body


def test_a_failed_build_read_is_lookup_failed_never_not_matched():
    # The read is counted once, on the package's build facts.
    result = evaluate(excuse(), virtual_reader(failing=[f"builds:liferea/{NEW}"]))
    assert result.status == "lookup-failed"
    assert result.failed_lookups == []
    assert "candidate-builds" in result.detail


@pytest.mark.parametrize("reasons", [["autopkgtest"], ["no-binaries"], ["cruft"]])
def test_only_missingbuild_can_match_and_nothing_else_is_read(reasons):
    # no-binaries is a source new to the release pocket: no old binaries to remove.
    facts = excuse().model_copy(update={"reasons": reasons})
    reader = virtual_reader()
    assert evaluate(facts, reader).status == "not-matched"
    # Build records are the pipeline's read, before any case.
    assert [c for c in reader.calls if c[0] != "builds"] == []
