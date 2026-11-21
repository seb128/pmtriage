"""The archive indexes, downloaded once per architecture per run (slice 12).

x86 architectures are on archive.ubuntu.com, the others on
ports.ubuntu.com; every component of the release and -proposed pockets is
read, and the -proposed ``Sources`` once for all architectures. A failed
index is a failed lookup, never "nothing there".
"""

import io
import lzma
import urllib.error

import pytest

from pmtriage.archive import Archive, ArchiveLookupFailedError

PACKAGES = b"Package: libfoo1\nVersion: 1.0-1\nArchitecture: amd64\n"


class Opener:
    """Serves ``PACKAGES`` for every index, xz-compressed; fails the URLs in ``fail``."""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.urls = []

    def __call__(self, url, timeout):
        self.urls.append(url)
        assert timeout > 0
        if url in self.fail:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return io.BytesIO(lzma.compress(PACKAGES))


def archive(opener):
    return Archive("tenacious", urlopen=opener, sleep=lambda s: None)


COMPONENTS = ["main", "restricted", "universe", "multiverse"]


def test_an_x86_index_is_read_from_the_archive_and_the_others_from_ports():
    opener = Opener()
    archive(opener).index("amd64")
    sources = [
        f"http://archive.ubuntu.com/ubuntu/dists/tenacious-proposed/{c}/source/Sources.xz"
        for c in COMPONENTS
    ]
    packages = [
        f"http://archive.ubuntu.com/ubuntu/dists/{pocket}/{c}/binary-amd64/Packages.xz"
        for pocket in ("tenacious", "tenacious-proposed")
        for c in COMPONENTS
    ]
    assert sorted(opener.urls) == sorted(sources + packages)

    opener = Opener()
    archive(opener).index("riscv64")
    assert {u for u in opener.urls if "binary-" in u} == {
        f"http://ports.ubuntu.com/ubuntu-ports/dists/{pocket}/{c}/binary-riscv64/Packages.xz"
        for pocket in ("tenacious", "tenacious-proposed")
        for c in COMPONENTS
    }


def test_an_index_is_downloaded_once_and_the_sources_once_for_all_architectures():
    opener = Opener()
    a = archive(opener)
    first = a.index("amd64")
    assert a.index("amd64") is first
    assert [r.where for r in first.resolve("libfoo1")] == ["release"]
    a.index("arm64")
    assert sum("Sources" in u for u in opener.urls) == len(COMPONENTS)
    assert len(opener.urls) == len(COMPONENTS) * 5


def test_a_failed_index_download_is_a_failed_lookup_and_is_not_retried_in_the_run():
    bad = "http://ports.ubuntu.com/ubuntu-ports/dists/tenacious/universe/binary-armhf/Packages.xz"
    opener = Opener(fail={bad})
    a = archive(opener)
    with pytest.raises(ArchiveLookupFailedError, match="binary-armhf"):
        a.index("armhf")
    tried = len(opener.urls)
    with pytest.raises(ArchiveLookupFailedError):
        a.index("armhf")
    assert len(opener.urls) == tried
    assert a.index("amd64") is not None
