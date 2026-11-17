"""The real Launchpad reader, against a hand-written stand-in for launchpadlib."""

from types import SimpleNamespace

import pytest

from pmtriage.lp_read import BinaryPublication, LaunchpadReader, LookupFailedError

ARCH_LINK = "https://api.launchpad.net/devel/ubuntu/{series}/{arch}"


def lp_pub(series, arch, source="eclib", version="20250627-1", binary_version=None):
    return SimpleNamespace(
        distro_arch_series_link=ARCH_LINK.format(series=series, arch=arch),
        source_package_name=source,
        source_package_version=version,
        binary_package_version=binary_version or version,
    )


class FakeArchive:
    def __init__(self, publications=None, error=None):
        self.publications = publications or []
        self.error = error
        self.calls = []

    def getPublishedBinaries(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return list(self.publications)


def fake_launchpad(archive=None, series="tenacious"):
    ubuntu = SimpleNamespace(
        main_archive=archive or FakeArchive(),
        current_series=SimpleNamespace(name=series),
    )
    return SimpleNamespace(distributions={"ubuntu": ubuntu})


def test_keeps_only_publications_of_the_requested_series():
    archive = FakeArchive(
        [
            lp_pub("tenacious", "amd64"),
            lp_pub("stonking", "amd64", version="20230101-1"),
            lp_pub("tenacious", "riscv64"),
        ]
    )
    reader = LaunchpadReader(connect=lambda: fake_launchpad(archive))

    pubs = reader.proposed_binary_publications("tenacious", "libec14")

    assert pubs == [
        BinaryPublication(
            architecture=arch,
            source="eclib",
            source_version="20250627-1",
            binary_version="20250627-1",
        )
        for arch in ("amd64", "riscv64")
    ]
    assert archive.calls == [
        {
            "binary_name": "libec14",
            "exact_match": True,
            "pocket": "Proposed",
            "status": "Published",
        }
    ]


def test_a_failed_publication_read_is_a_lookup_failure_naming_the_binary():
    archive = FakeArchive(error=TimeoutError("read timed out"))
    reader = LaunchpadReader(connect=lambda: fake_launchpad(archive))

    with pytest.raises(LookupFailedError, match="libec14"):
        reader.proposed_binary_publications("tenacious", "libec14")


def test_reads_the_development_series():
    reader = LaunchpadReader(connect=lambda: fake_launchpad(series="tenacious"))
    assert reader.devel_series() == "tenacious"


def test_a_failed_series_read_is_a_lookup_failure():
    broken = SimpleNamespace(distributions={})  # KeyError on "ubuntu"
    reader = LaunchpadReader(connect=lambda: broken)

    with pytest.raises(LookupFailedError, match="development series"):
        reader.devel_series()


def test_a_failed_connection_is_a_lookup_failure():
    def refuse():
        raise ConnectionRefusedError("no route to host")

    reader = LaunchpadReader(connect=refuse)

    with pytest.raises(LookupFailedError, match="could not connect"):
        reader.proposed_binary_publications("tenacious", "libec14")


def test_connects_once_and_reuses_the_client():
    connections = []

    def connect():
        connections.append(1)
        return fake_launchpad()

    reader = LaunchpadReader(connect=connect)
    reader.devel_series()
    reader.proposed_binary_publications("tenacious", "libec14")

    assert len(connections) == 1
