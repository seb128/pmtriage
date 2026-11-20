"""The real reader's ``.dsc`` Architecture field, against a stand-in for
launchpadlib and the librarian download (slice 9)."""

import urllib.error
from types import SimpleNamespace

import pytest

from pmtriage.lp_read import LaunchpadReader, LookupFailedError

LIBRARIAN = "https://launchpad.net/ubuntu/+archive/primary/+sourcefiles/qrtr/1.2-1ubuntu1"
DSC = f"{LIBRARIAN}/qrtr_1.2-1ubuntu1.dsc"
DSC_TEXT = b"""Format: 3.0 (quilt)
Source: qrtr
Binary: qrtr-tools, libqrtr-dev
Architecture: amd64 armhf arm64
Version: 1.2-1ubuntu1
"""


class Publication:
    def __init__(self, urls):
        self.urls = urls

    def sourceFileUrls(self):  # noqa: N802 - launchpadlib's name
        return list(self.urls)


class Archive:
    def __init__(self, publications):
        self.publications = publications
        self.calls = []

    def getPublishedSources(self, **kwargs):  # noqa: N802
        self.calls.append(kwargs)
        return list(self.publications)


def reader_for(publications, download):
    archive = Archive(publications)
    lp = SimpleNamespace(distributions={"ubuntu": SimpleNamespace(main_archive=archive)})
    reader = LaunchpadReader(connect=lambda: lp, sleep=lambda s: None, download=download)
    return reader, archive


def test_reads_the_architecture_field_of_the_versions_dsc():
    downloaded = []

    def download(url):
        downloaded.append(url)
        return DSC_TEXT

    urls = [f"{LIBRARIAN}/qrtr_1.2.orig.tar.gz", DSC, f"{LIBRARIAN}/qrtr_1.2-1ubuntu1.diff.gz"]
    reader, archive = reader_for([Publication(urls)], download)

    assert reader.architecture_field("qrtr", "1.2-1ubuntu1") == "amd64 armhf arm64"
    assert archive.calls == [
        {"source_name": "qrtr", "version": "1.2-1ubuntu1", "exact_match": True}
    ]
    assert downloaded == [DSC]


def test_a_failed_download_is_a_lookup_failure_after_its_retries():
    attempts = []

    def download(url):
        attempts.append(url)
        raise urllib.error.HTTPError(url, 503, "unavailable", {}, None)

    reader, _ = reader_for([Publication([DSC])], download)
    with pytest.raises(LookupFailedError, match="qrtr 1.2-1ubuntu1"):
        reader.architecture_field("qrtr", "1.2-1ubuntu1")
    assert len(attempts) == 3


@pytest.mark.parametrize(
    ("publications", "dsc"),
    [
        ([], DSC_TEXT),  # no publication of the version
        ([Publication([f"{LIBRARIAN}/qrtr_1.2.orig.tar.gz"])], DSC_TEXT),  # no .dsc
        ([Publication([DSC])], b"Source: qrtr\nVersion: 1.2-1ubuntu1\n"),  # no field
    ],
)
def test_no_field_to_read_is_a_lookup_failure_never_an_empty_field(publications, dsc):
    reader, _ = reader_for(publications, lambda url: dsc)
    with pytest.raises(LookupFailedError):
        reader.architecture_field("qrtr", "1.2-1ubuntu1")
