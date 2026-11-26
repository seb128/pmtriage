"""The real reader's build logs and upload facts, against stand-ins for the
download and for launchpadlib (slice 10)."""

import gzip
import urllib.error
from types import SimpleNamespace

import pytest

from pmtriage.lp_read import LaunchpadReader, LookupFailedError

LOG_URL = (
    "https://launchpad.net/ubuntu/+source/fontpens/0.4.0-1/+build/33905326/+files/"
    "buildlog_ubuntu-tenacious-amd64.fontpens_0.4.0-1_BUILDING.txt.gz"
)
LOG = b"| Build |\nFail-Stage: build\n"


def log_reader(download):
    return LaunchpadReader(connect=lambda: None, sleep=lambda s: None, download=download)


def test_a_build_log_is_returned_as_downloaded():
    downloaded = []

    def download(url):
        downloaded.append(url)
        return gzip.compress(LOG)

    data = log_reader(download).build_log(LOG_URL)
    assert gzip.decompress(data) == LOG
    assert downloaded == [LOG_URL]


def test_a_log_cut_short_is_downloaded_again():
    answers = [gzip.compress(LOG)[:-6], gzip.compress(LOG)]
    data = log_reader(lambda url: answers.pop(0)).build_log(LOG_URL)
    assert gzip.decompress(data) == LOG


def test_a_corrupt_log_is_a_lookup_failure_without_another_download():
    data = bytearray(gzip.compress(bytes(range(256)) * 50))
    for i in range(10, len(data) - 8, 7):
        data[i] ^= 0x55
    downloaded = []

    def download(url):
        downloaded.append(url)
        return bytes(data)

    with pytest.raises(LookupFailedError, match="fontpens_0.4.0-1"):
        log_reader(download).build_log(LOG_URL)
    assert downloaded == [LOG_URL]


@pytest.mark.parametrize("empty", [b"", gzip.compress(b"")], ids=["no-bytes", "empty-gzip"])
def test_an_empty_log_is_downloaded_again(empty):
    answers = [empty, gzip.compress(LOG)]
    data = log_reader(lambda url: answers.pop(0)).build_log(LOG_URL)
    assert gzip.decompress(data) == LOG


def test_a_missing_log_is_a_lookup_failure():
    def download(url):
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)

    with pytest.raises(LookupFailedError, match="fontpens_0.4.0-1"):
        log_reader(download).build_log(LOG_URL)


# Upload facts (ticket 01's assignment), as the probe of 2026-11-20 found
# them on the earliest publication of each version.

PEOPLE = "https://api.launchpad.net/devel/~"


def spph(created, *, signer=None, changed_by=None, creator=None, sponsor=None):
    def link(name):
        return None if name is None else f"{PEOPLE}{name}"

    return SimpleNamespace(
        date_created=created,
        package_signer_link=link(signer),
        package_creator_link=link(changed_by),
        creator_link=link(creator),
        sponsor_link=link(sponsor),
    )


def upload_reader(publications):
    archive = SimpleNamespace(getPublishedSources=lambda **kw: list(publications))
    lp = SimpleNamespace(distributions={"ubuntu": SimpleNamespace(main_archive=archive)})
    return LaunchpadReader(connect=lambda: lp, sleep=lambda s: None)


def _at(day):
    import datetime

    return datetime.datetime(2026, 11, day, tzinfo=datetime.timezone.utc)


@pytest.mark.parametrize(
    ("publication", "expected"),
    [
        # koko 26.08.3-0ubuntu1: signed by its Changed-By.
        (spph(_at(2), signer="rikmills", changed_by="rikmills"), ("upload", "rikmills", None)),
        # util-linux 2.42.4-1ubuntu1: sponsored.
        (spph(_at(2), signer="nadzeya", changed_by="peb"), ("upload", "peb", "nadzeya")),
        # node-fbjs 3.0.5-3: copied from Debian by the auto-sync.
        (
            spph(
                _at(2),
                changed_by="pkg-javascript-devel-lists",
                creator="katie",
                sponsor="ubuntu-archive-robot",
            ),
            ("auto-sync", None, None),
        ),
        # fontpens 0.4.0-1: synced by hand.
        (spph(_at(2), changed_by="debian-fonts", creator="jbicha"), ("sync", "jbicha", None)),
        # A sponsored sync: the copy names the person sponsored.
        (
            spph(_at(2), changed_by="debian-fonts", creator="jbicha", sponsor="newcomer"),
            ("sync", "newcomer", "jbicha"),
        ),
        # A sync naming its own copier as the person sponsored: no sponsor.
        (
            spph(_at(2), changed_by="debian-fonts", creator="jbicha", sponsor="jbicha"),
            ("sync", "jbicha", None),
        ),
    ],
)
def test_the_upload_is_read_from_the_earliest_publication(publication, expected):
    # A later copy (a series opening) names whoever copied it, not the uploader.
    later = spph(_at(15), creator="ubuntu-archive-robot")
    found = upload_reader([later, publication]).upload("fontpens", "0.4.0-1")
    assert (found.kind, found.author, found.sponsor) == expected


def test_a_version_with_no_publication_is_a_lookup_failure():
    with pytest.raises(LookupFailedError, match="no publication of fontpens 0.4.0-1"):
        upload_reader([]).upload("fontpens", "0.4.0-1")
