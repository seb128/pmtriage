"""The real reader's build records, against a stand-in for launchpadlib (slice 8)."""

import datetime
from types import SimpleNamespace

import pytest

from pmtriage.builds import BuildRecord
from pmtriage.lp_read import LaunchpadReader, LookupFailedError

UTC = datetime.timezone.utc
API = "https://api.launchpad.net/devel"


def lp_build(build_id, arch, state, log=True, dependencies=""):
    return SimpleNamespace(
        self_link=f"{API}/ubuntu/+source/hello/1.0-2/+build/{build_id}",
        arch_tag=arch,
        buildstate=state,
        build_log_url=f"https://launchpad.net/~/+build/{build_id}/log.txt.gz" if log else None,
        dependencies=dependencies,
    )


class LpPublication:
    def __init__(self, series, builds, *, fail=None, calls=None):
        self.distro_series_link = f"{API}/ubuntu/{series}"
        self.builds = builds
        self.fail = fail
        self.calls = calls if calls is not None else []
        self.series = series

    def getBuilds(self):  # noqa: N802 - launchpadlib's name
        self.calls.append(self.series)
        if self.fail:
            error, self.fail = self.fail[0], self.fail[1:]
            raise error
        return list(self.builds)


class Archive:
    def __init__(self, publications):
        self.publications = publications
        self.calls = []

    def getPublishedSources(self, **kwargs):  # noqa: N802
        self.calls.append(kwargs)
        return list(self.publications)


def series(name, released):
    return SimpleNamespace(name=name, datereleased=released)


SERIES = [
    series("questing", datetime.datetime(2025, 10, 9, tzinfo=UTC)),
    series("tenacious", None),
    series("stonking", datetime.datetime(2026, 10, 15, tzinfo=UTC)),
    series("resolute", datetime.datetime(2026, 4, 23, tzinfo=UTC)),
]


class Ubuntu:
    """Counts how often the archive object is fetched."""

    def __init__(self, archive):
        self._archive = archive
        self.archive_reads = 0
        self.series = SERIES
        self.current_series = SimpleNamespace(name="tenacious")

    @property
    def main_archive(self):
        self.archive_reads += 1
        return self._archive


def reader_for(publications):
    archive = Archive(publications)
    ubuntu = Ubuntu(archive)
    lp = SimpleNamespace(distributions={"ubuntu": ubuntu})
    return LaunchpadReader(connect=lambda: lp, sleep=lambda s: None), archive, ubuntu


def record(arch, series, state, build_id):
    return BuildRecord(
        architecture=arch,
        series=series,
        state=state,
        build_log_url=f"https://launchpad.net/~/+build/{build_id}/log.txt.gz",
        dependencies=None,
    )


def test_reads_every_publication_of_the_version_newest_series_first():
    # Given oldest series first: the order of the API changes nothing. The
    # acl shape: one architecture rebuilt in the new series, the others from
    # the old one; armhf exists only in the older series.
    calls = []
    reader, archive, _ = reader_for(
        [
            LpPublication(
                "stonking",
                [
                    lp_build(2, "amd64v3", "Failed to build"),
                    lp_build(3, "amd64", "Successfully built"),
                ],
                calls=calls,
            ),
            LpPublication("resolute", [lp_build(4, "armhf", "Successfully built")], calls=calls),
            LpPublication(
                "tenacious", [lp_build(1, "amd64v3", "Successfully built")], calls=calls
            ),
        ]
    )
    records = reader.source_builds("hello", "1.0-2")
    assert records == [
        record("amd64v3", "tenacious", "Successfully built", 1),
        record("amd64", "stonking", "Successfully built", 3),
        record("amd64v3", "stonking", "Failed to build", 2),
        record("armhf", "resolute", "Successfully built", 4),
    ]
    assert sorted(calls) == ["resolute", "stonking", "tenacious"]
    assert archive.calls == [{"source_name": "hello", "version": "1.0-2", "exact_match": True}]


def test_a_build_shared_by_two_publications_is_read_once():
    # The same version in -proposed and the release pocket of one series.
    shared = [lp_build(1, "amd64", "Successfully built")]
    reader, _, _ = reader_for(
        [LpPublication("tenacious", shared), LpPublication("tenacious", shared)]
    )
    assert reader.source_builds("hello", "1.0-2") == [
        record("amd64", "tenacious", "Successfully built", 1)
    ]


def test_a_dependency_wait_keeps_its_dependencies_and_a_missing_log_is_none():
    reader, _, _ = reader_for(
        [
            LpPublication(
                "tenacious",
                [
                    lp_build(
                        1,
                        "armhf",
                        "Dependency wait",
                        log=False,
                        dependencies="architecture-is-64-bit",
                    ),
                    lp_build(2, "amd64", "Failed to build", log=False),
                ],
            )
        ]
    )
    records = reader.source_builds("hello", "1.0-2")
    assert [(r.architecture, r.build_log_url, r.dependencies) for r in records] == [
        ("amd64", None, None),
        ("armhf", None, "architecture-is-64-bit"),
    ]


def test_with_architectures_reading_stops_once_each_has_a_record():
    calls = []
    reader, _, _ = reader_for(
        [
            LpPublication("questing", [lp_build(5, "armhf", "Failed to build")], calls=calls),
            LpPublication("stonking", [lp_build(4, "riscv64", "Failed to build")], calls=calls),
            LpPublication("tenacious", [lp_build(3, "armhf", "Failed to build")], calls=calls),
        ]
    )
    records = reader.source_builds("hello", "1.0-1", ["armhf", "riscv64"])
    # tenacious leaves riscv64 without a record, so stonking is read; then
    # both have one, and questing is never read.
    assert calls == ["tenacious", "stonking"]
    assert [(r.architecture, r.series) for r in records] == [
        ("armhf", "tenacious"),
        ("riscv64", "stonking"),
    ]


def test_a_failure_before_the_early_stop_fails_the_whole_read():
    reader, _, _ = reader_for(
        [
            LpPublication("tenacious", [lp_build(3, "armhf", "Failed to build")]),
            LpPublication("stonking", [], fail=[KeyError("entries")]),
        ]
    )
    with pytest.raises(LookupFailedError, match="builds of hello 1.0-1"):
        reader.source_builds("hello", "1.0-1", ["armhf", "riscv64"])


def test_a_transient_failure_on_a_later_publication_retries_the_whole_read():
    calls = []
    reader, _, _ = reader_for(
        [
            LpPublication("tenacious", [lp_build(1, "amd64", "Successfully built")], calls=calls),
            LpPublication(
                "stonking",
                [lp_build(2, "armhf", "Successfully built")],
                fail=[TimeoutError("slow")],
                calls=calls,
            ),
        ]
    )
    records = reader.source_builds("hello", "1.0-2")
    assert [r.architecture for r in records] == ["amd64", "armhf"]
    assert calls == ["tenacious", "stonking", "tenacious", "stonking"]


def test_the_archive_object_is_fetched_once_for_many_reads():
    reader, _, ubuntu = reader_for([])
    reader.source_builds("hello", "1.0-2")
    reader.source_builds("hello", "1.0-1")
    reader.proposed_source_publications("hello")
    assert ubuntu.archive_reads == 1


def test_counts_every_http_request_the_client_makes():
    # Counted at launchpadlib's transport, so a page read or a retry made
    # by the client counts too (the slice 8 measurement).
    sent = []

    class Connection:
        def request(self, url, **kwargs):
            sent.append(url)
            return "response", b""

    lp = SimpleNamespace(
        _browser=SimpleNamespace(_connection=Connection()),
        distributions={"ubuntu": Ubuntu(Archive([]))},
    )
    reader = LaunchpadReader(connect=lambda: lp)
    assert reader.http_requests == 0
    reader.devel_series()
    lp._browser._connection.request("https://api.launchpad.net/devel/a", method="GET")
    lp._browser._connection.request("https://api.launchpad.net/devel/b", method="GET")
    assert reader.http_requests == 2
    assert sent == ["https://api.launchpad.net/devel/a", "https://api.launchpad.net/devel/b"]
