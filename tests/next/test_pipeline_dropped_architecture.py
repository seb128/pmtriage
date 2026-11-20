"""Dropped architecture through the pipeline (slice 9): both variants on
one package are one case evaluation, one own-bug key, one policy row."""

import datetime
import os

from pmtriage import run, summary

from .conftest import FIXTURES
from .fakes import FakeReader, RecordingWriter, build, pub, spub
from .test_pipeline import NOW, _writer

EXCUSES = os.path.join(FIXTURES, "excuses_dropped_architecture.yaml")
OLD, NEW = "1.1-2ubuntu2", "1.2-1ubuntu1"
UPLOADED = datetime.datetime(2026, 11, 11, tzinfo=datetime.timezone.utc)


class KeyRecordingWriter(RecordingWriter):
    def __init__(self, inner):
        super().__init__(inner)
        self.keys = []

    def _decide(self, row, proposal, filing, **kwargs):
        self.keys.append(filing.key)
        return super()._decide(row, proposal, filing, **kwargs)


def _reader():
    return FakeReader(
        publications={
            "qrtr-tools": [
                pub(a, "qrtr", OLD, pocket="Release") for a in ("ppc64el", "riscv64", "s390x")
            ]
        },
        sources={"qrtr": [spub(NEW, UPLOADED)]},
        builds={
            ("qrtr", NEW): [
                build("amd64", "Successfully built", version=NEW),
                build(
                    "s390x",
                    "Dependency wait",
                    version=NEW,
                    dependencies="architecture-is-little-endian",
                ),
            ]
        },
        architecture_fields={("qrtr", OLD): "any", ("qrtr", NEW): "amd64 armhf arm64 s390x"},
    )


def test_both_variants_are_one_case_evaluation_one_key_under_the_narrowed_row(tmp_path):
    writer = KeyRecordingWriter(_writer(tmp_path))
    run_id = run.run_pipeline(
        store=writer.store,
        reader=_reader(),
        writer=writer,
        excuses_path=EXCUSES,
        now=lambda: NOW,
    )

    assert writer.calls == [("dropped-architecture-narrowed", "ubuntu/+source/qrtr", "would-file")]
    [key] = writer.keys
    assert (key.source, key.case, key.blockage_start) == ("qrtr", "dropped-architecture", UPLOADED)
    result = summary.load(writer.store, run_id)
    dropped = [c for c in result.cases if c.case == "dropped-architecture"]
    assert len(dropped) == 1
    assert (dropped[0].outcome, dropped[0].reason) == ("would-file", "dry-run")
    assert dropped[0].detail == "virtual: s390x; narrowed: ppc64el, riscv64"
    text = summary.render(result)
    assert "dropped-architecture: 1 matched" in text
    assert "title: qrtr 1.2-1ubuntu1: remove NBS binaries on ppc64el, riscv64, s390x" in text
