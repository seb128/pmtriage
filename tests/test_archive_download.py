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
    with pytest.raises(ArchiveLookupFailedError) as again:
        a.index("armhf")
    assert again.value.architecture == "armhf"  # named on the case rows
    assert len(opener.urls) == tried
    assert a.index("amd64") is not None


def test_a_truncated_index_is_downloaded_again():
    url = "http://archive.ubuntu.com/ubuntu/dists/tenacious/main/binary-amd64/Packages.xz"
    whole = lzma.compress(PACKAGES)
    served = []

    def opener(u, timeout):
        served.append(u)
        cut = u == url and served.count(u) == 1
        return io.BytesIO(whole[: len(whole) // 2] if cut else whole)

    a = Archive("tenacious", urlopen=opener, sleep=lambda s: None)
    assert [r.where for r in a.index("amd64").resolve("libfoo1")] == ["release"]
    assert served.count(url) == 2


def test_an_index_that_does_not_parse_is_a_failed_lookup_kept_for_the_run():
    served = []

    def opener(u, timeout):
        served.append(u)
        return io.BytesIO(lzma.compress(b"Package: libfoo1\nArchitecture: amd64\n"))

    a = Archive("tenacious", urlopen=opener, sleep=lambda s: None)
    with pytest.raises(ArchiveLookupFailedError, match="amd64"):
        a.index("amd64")
    tried = len(served)
    with pytest.raises(ArchiveLookupFailedError):
        a.index("amd64")
    assert len(served) == tried


def test_the_sources_of_both_pockets_are_read_once_for_the_run():
    opener = Opener()
    a = archive(opener)
    first = a.sources()
    assert a.sources() is first
    release = [
        f"http://archive.ubuntu.com/ubuntu/dists/tenacious/{c}/source/Sources.xz"
        for c in COMPONENTS
    ]
    proposed = [u.replace("tenacious/", "tenacious-proposed/") for u in release]
    assert sorted(opener.urls) == sorted(release + proposed)


def test_a_failed_sources_download_is_a_failed_lookup_every_time():
    url = "http://archive.ubuntu.com/ubuntu/dists/tenacious/universe/source/Sources.xz"
    a = archive(Opener(fail={url}))
    for _ in range(2):
        with pytest.raises(ArchiveLookupFailedError) as failed:
            a.sources()
        assert failed.value.architecture == "sources"
    # Counted once on the run, as a failed index is.
    assert a.failed() == ["sources"]
