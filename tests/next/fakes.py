"""Hand-written fakes for the Launchpad reader."""

from pmtriage.lp_read import BinaryPublication, LookupFailedError


def pub(arch, source, version, binary_version=None):
    return BinaryPublication(
        architecture=arch,
        source=source,
        source_version=version,
        binary_version=binary_version or version,
    )


class FakeReader:
    """Answers from a dict ``{binary: [BinaryPublication, ...]}``; a binary
    listed in ``failing`` raises ``LookupFailedError``."""

    def __init__(self, publications=None, failing=(), series="tenacious"):
        self.publications = publications or {}
        self.failing = set(failing)
        self.series = series
        self.calls = []

    def devel_series(self):
        return self.series

    def proposed_binary_publications(self, series, binary):
        self.calls.append((series, binary))
        if binary in self.failing:
            raise LookupFailedError(f"timeout reading {binary}")
        return list(self.publications.get(binary, []))


ARCHES_BRIAL = ["amd64", "amd64v3", "arm64", "riscv64"]
ARCHES_ECLIB = ["amd64", "amd64v3", "arm64", "ppc64el", "riscv64", "s390x"]


def live_like_reader():
    """What Launchpad returned for the fixture's two cruft sources on 2026-11-17."""
    return FakeReader(
        {
            "python3-brial": [pub(a, "brial", "1.2.12-2") for a in ARCHES_BRIAL],
            "libec14": [pub(a, "eclib", "20250627-1") for a in ARCHES_ECLIB],
        }
    )


class RecordingWriter:
    """Wraps a real writer and records every ``file_bug`` call with the
    decision it returned, so a test can see what the pipeline asked for."""

    def __init__(self, inner):
        self.inner = inner
        self.mode = inner.mode
        self.calls = []

    def file_bug(self, case, proposal, rule):
        decision = self.inner.file_bug(case, proposal, rule)
        self.calls.append((case, proposal.target, decision.outcome))
        return decision


class FilingWriter:
    """Answers ``filed`` to every call, as a real write would; writes nothing."""

    mode = "dry-run"

    def file_bug(self, case, proposal, rule):
        from pmtriage.writer import WriteDecision

        return WriteDecision(outcome="filed", reason=None)
