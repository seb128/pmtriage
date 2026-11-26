"""The real Launchpad reader, against a hand-written stand-in for launchpadlib."""

import datetime
import errno
import ssl
from types import SimpleNamespace

import pytest

from pmtriage.lp_read import (
    BinaryPublication,
    Bug,
    BugHit,
    BugTask,
    IncompleteReadError,
    LaunchpadReader,
    LookupFailedError,
    entries,
    parse_target,
    retrying_read,
)

ARCH_LINK = "https://api.launchpad.net/devel/ubuntu/{series}/{arch}"


def lp_pub(
    series, arch, source="eclib", version="20250627-1", binary_version=None, pocket="Proposed"
):
    return SimpleNamespace(
        distro_arch_series_link=ARCH_LINK.format(series=series, arch=arch),
        pocket=pocket,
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
            pocket="Proposed",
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


def test_a_series_read_spans_every_pocket_and_keeps_each_pocket():
    archive = FakeArchive(
        [
            lp_pub("tenacious", "s390x", pocket="Release"),
            lp_pub("stonking", "s390x", pocket="Updates"),
            lp_pub("tenacious", "s390x", version="20260101-1", pocket="Proposed"),
        ]
    )
    reader = LaunchpadReader(connect=lambda: fake_launchpad(archive))

    pubs = reader.series_binary_publications("tenacious", "libec14")

    assert [(p.pocket, p.source_version) for p in pubs] == [
        ("Release", "20250627-1"),
        ("Proposed", "20260101-1"),
    ]
    assert archive.calls == [
        {"binary_name": "libec14", "exact_match": True, "status": "Published"}
    ]


def test_a_failed_publication_read_is_a_lookup_failure_naming_the_binary():
    archive = FakeArchive(error=TimeoutError("read timed out"))
    sleeps = []
    reader = LaunchpadReader(connect=lambda: fake_launchpad(archive), sleep=sleeps.append)

    with pytest.raises(LookupFailedError, match="libec14"):
        reader.proposed_binary_publications("tenacious", "libec14")
    assert len(archive.calls) == 3 and sleeps == [5.0, 10.0]


def test_reads_the_development_series():
    reader = LaunchpadReader(connect=lambda: fake_launchpad(series="tenacious"))
    assert reader.devel_series() == "tenacious"


def test_a_failed_series_read_is_a_lookup_failure():
    broken = SimpleNamespace(distributions={})  # KeyError on "ubuntu"
    reader = LaunchpadReader(connect=lambda: broken)

    with pytest.raises(LookupFailedError, match="development series"):
        reader.devel_series()


def test_a_transient_connection_failure_is_retried():
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) < 2:
            raise TimeoutError("The read operation timed out")
        return fake_launchpad()

    reader = LaunchpadReader(connect=flaky, sleep=lambda s: None)
    assert reader.devel_series() == "tenacious"
    assert len(attempts) == 2


def test_a_connection_failure_that_persists_is_a_lookup_failure():
    def refuse():
        raise ConnectionRefusedError("no route to host")

    reader = LaunchpadReader(connect=refuse, sleep=lambda s: None)

    with pytest.raises(LookupFailedError, match="could not connect.*after 3 attempts"):
        reader.proposed_binary_publications("tenacious", "libec14")


def test_a_permanent_connection_failure_is_not_retried():
    attempts = []

    def broken():
        attempts.append(1)
        raise PermissionError("cache directory not writable")

    reader = LaunchpadReader(connect=broken, sleep=lambda s: None)
    with pytest.raises(LookupFailedError, match="could not connect"):
        reader.devel_series()
    assert len(attempts) == 1


def test_connects_once_and_reuses_the_client():
    connections = []

    def connect():
        connections.append(1)
        return fake_launchpad()

    reader = LaunchpadReader(connect=connect)
    reader.devel_series()
    reader.proposed_binary_publications("tenacious", "libec14")

    assert len(connections) == 1


# Slice 3: source publications, bugs, bug search, retries


UTC = datetime.timezone.utc
WHEN = datetime.datetime(2026, 11, 2, 11, 12, tzinfo=UTC)


class FakeSourcePackage:
    def __init__(self, tasks, calls):
        self.tasks = tasks
        self.calls = calls

    def searchTasks(self, **kwargs):  # noqa: N802 - launchpadlib's name
        self.calls.append(kwargs)
        return list(self.tasks)


def full_launchpad(archive=None, tasks=(), bugs=None, calls=None):
    calls = [] if calls is None else calls
    ubuntu = SimpleNamespace(
        main_archive=archive or FakeArchive(),
        current_series=SimpleNamespace(name="tenacious"),
        getSeries=lambda name_or_version: f"series:{name_or_version}",
        getSourcePackage=lambda name: FakeSourcePackage(tasks, calls),
    )
    return SimpleNamespace(distributions={"ubuntu": ubuntu}, bugs=bugs or {})


def test_reads_every_proposed_publication_of_a_source_in_every_series():
    later = WHEN + datetime.timedelta(days=1)

    def lp_spub(series, version, status, superseded=None, removed=None, scheduled=None):
        return SimpleNamespace(
            distro_series_link=f"https://api.launchpad.net/devel/ubuntu/{series}",
            source_package_version=version,
            status=status,
            date_created=WHEN,
            date_superseded=superseded,
            date_removed=removed,
            scheduled_deletion_date=scheduled,
        )

    class Archive(FakeArchive):
        def getPublishedSources(self, **kwargs):  # noqa: N802
            self.calls.append(kwargs)
            return [
                lp_spub("tenacious", "1-3", "Published"),
                lp_spub("tenacious", "1-2", "Superseded", superseded=later),
                lp_spub("stonking", "1-2", "Deleted", removed=later),
                lp_spub("stonking", "1-1", "Deleted"),  # no end date given
            ]

    archive = Archive()
    reader = LaunchpadReader(connect=lambda: full_launchpad(archive))
    pubs = reader.proposed_source_publications("eclib")
    assert [(p.series, p.version, p.status, p.created, p.ended) for p in pubs] == [
        ("tenacious", "1-3", "Published", WHEN, None),
        ("tenacious", "1-2", "Superseded", WHEN, later),
        ("stonking", "1-2", "Deleted", WHEN, later),
        ("stonking", "1-1", "Deleted", WHEN, None),
    ]
    assert archive.calls == [{"source_name": "eclib", "exact_match": True, "pocket": "Proposed"}]


def test_reads_a_bug_with_its_series_tasks():
    lp_bug = SimpleNamespace(
        id=2170321,
        title="FTBFS",
        description=None,
        tags=["ftbfs", "update-excuse"],
        date_created=WHEN,
        bug_tasks=[
            SimpleNamespace(bug_target_name="madness (Ubuntu)", status="Confirmed"),
            SimpleNamespace(bug_target_name="madness (Ubuntu Tenacious)", status="New"),
            SimpleNamespace(bug_target_name="madness (Debian)", status="New"),
            SimpleNamespace(bug_target_name="madness", status="New"),
        ],
    )
    reader = LaunchpadReader(connect=lambda: full_launchpad(bugs={2170321: lp_bug}))
    assert reader.bug(2170321) == Bug(
        id=2170321,
        title="FTBFS",
        description="",
        tags=["ftbfs", "update-excuse"],
        created=WHEN,
        tasks=[
            BugTask(target="madness (Ubuntu)", package="madness", series=None, status="Confirmed"),
            BugTask(
                target="madness (Ubuntu Tenacious)",
                package="madness",
                series="tenacious",
                status="New",
            ),
            BugTask(target="madness (Debian)", package=None, series=None, status="New"),
            BugTask(target="madness", package=None, series=None, status="New"),
        ],
    )


def test_a_missing_bug_is_a_lookup_failure_and_not_retried():
    sleeps = []
    reader = LaunchpadReader(connect=lambda: full_launchpad(), sleep=sleeps.append)
    with pytest.raises(LookupFailedError, match="bug 1"):
        reader.bug(1)
    assert sleeps == []


def test_search_asks_for_open_bugs_newest_first_with_every_filter():
    task = SimpleNamespace(
        bug_link="https://api.launchpad.net/devel/bugs/2173908",
        title='Bug #2173908 in ldc (Ubuntu): "ldc: FTBFS on riscv64"',
        date_created=WHEN,
    )
    calls = []
    reader = LaunchpadReader(connect=lambda: full_launchpad(tasks=[task], calls=calls))
    hits = reader.search_bugs("ldc", tags=["ftbfs"], search_text="FTBFS", created_since=WHEN)
    assert hits == [BugHit(id=2173908, title="ldc: FTBFS on riscv64", created=WHEN)]
    assert calls == [
        {
            "status": [
                "New",
                "Incomplete",
                "Opinion",
                "Confirmed",
                "Triaged",
                "In Progress",
                "Fix Committed",
            ],
            "order_by": "-datecreated",
            "tags": ["ftbfs"],
            "tags_combinator": "All",
            "search_text": "FTBFS",
            "created_since": WHEN,
        }
    ]


def test_a_transient_failure_is_retried_then_succeeds():
    attempts, sleeps = [], []

    def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise TimeoutError("read timed out")
        return "ok"

    assert retrying_read(flaky, what="x", sleep=sleeps.append) == "ok"
    assert sleeps == [5.0, 10.0]


def test_a_transient_failure_that_persists_is_a_lookup_failure():
    def down():
        raise ConnectionResetError("reset")

    with pytest.raises(LookupFailedError, match="after 3 attempts"):
        retrying_read(down, what="x", sleep=lambda s: None)


def test_http_errors_retry_on_5xx_and_429_only():
    class HTTPError(Exception):
        def __init__(self, status):
            self.response = SimpleNamespace(status=status)

    # lazr.restfulclient already retries 502 and 503 six times itself.
    for status, tries in ((500, 3), (504, 3), (429, 3), (502, 1), (503, 1), (404, 1), (401, 1)):
        attempts = []

        def fail(status=status):
            attempts.append(1)
            raise HTTPError(status)

        with pytest.raises(LookupFailedError):
            retrying_read(fail, what="x", sleep=lambda s: None)
        assert len(attempts) == tries, status


class ShortCollection(list):
    """A collection whose page lost its entries: it reports more than it yields."""

    def __init__(self, items, size):
        super().__init__(items)
        self.size = size

    def __len__(self):
        return self.size

    def __iter__(self):
        return iter(list.__getitem__(self, slice(None)))

    def __getitem__(self, key):
        return ShortCollection(list.__getitem__(self, key), self.size)


def test_a_search_that_yields_fewer_entries_than_its_size_is_a_lookup_failure():
    calls = []
    lp = full_launchpad(calls=calls)
    lp.distributions["ubuntu"].getSourcePackage = lambda name: SimpleNamespace(
        searchTasks=lambda **kw: ShortCollection([], 3)
    )
    reader = LaunchpadReader(connect=lambda: lp, sleep=lambda s: None)
    with pytest.raises(LookupFailedError, match="incomplete"):
        reader.search_bugs("eclib", tags=["update-excuse"])


def test_a_short_bug_task_list_is_a_lookup_failure():
    lp_bug = SimpleNamespace(
        id=1,
        title="t",
        description="",
        tags=[],
        date_created=WHEN,
        bug_tasks=ShortCollection([], 1),
    )
    reader = LaunchpadReader(
        connect=lambda: full_launchpad(bugs={1: lp_bug}), sleep=lambda s: None
    )
    with pytest.raises(LookupFailedError, match="incomplete"):
        reader.bug(1)


def test_search_with_a_limit_reads_only_that_many():
    tasks = [
        SimpleNamespace(
            bug_link=f"https://api.launchpad.net/devel/bugs/{n}",
            title=f'Bug #{n} in ldc (Ubuntu): "t{n}"',
            date_created=WHEN,
        )
        for n in range(1, 8)
    ]
    reader = LaunchpadReader(connect=lambda: full_launchpad(tasks=tasks))
    assert [h.id for h in reader.search_bugs("ldc", created_since=WHEN, limit=5)] == [
        1,
        2,
        3,
        4,
        5,
    ]


def _httplib2_error(name, status=None):
    cls = type(name, (Exception,), {"__module__": "httplib2"})
    exc = cls("boom")
    if status is not None:
        exc.response = SimpleNamespace(status=status)
    return exc


@pytest.mark.parametrize(
    "exc, tries",
    [
        (PermissionError("read-only cache"), 1),
        (OSError(28, "No space left on device"), 1),
        (FileNotFoundError("cache"), 1),
        (TimeoutError("timed out"), 3),
        (ConnectionResetError("reset"), 3),
        (_httplib2_error("ServerNotFoundError"), 3),
        (_httplib2_error("FailedToDecompressContent", status=200), 3),
        (_httplib2_error("RelativeURIError"), 1),
        (_httplib2_error("ProxiesUnavailableError"), 1),
        (OSError(errno.ENETUNREACH, "Network is unreachable"), 3),
        (OSError(errno.EHOSTUNREACH, "No route to host"), 3),
        (OSError(errno.ENETDOWN, "Network is down"), 3),
        (ssl.SSLCertVerificationError("certificate verify failed"), 1),
        (ssl.SSLError("bad record mac"), 3),
    ],
)
def test_only_network_failures_are_retried(exc, tries):
    attempts = []

    def fail():
        attempts.append(1)
        raise exc

    with pytest.raises(LookupFailedError):
        retrying_read(fail, what="x", sleep=lambda s: None)
    assert len(attempts) == tries


def test_dates_are_read_as_utc_whatever_their_offset():
    plus2 = datetime.timezone(datetime.timedelta(hours=2))
    task = SimpleNamespace(
        bug_link="https://api.launchpad.net/devel/bugs/1",
        title='Bug #1 in ldc (Ubuntu): "t"',
        date_created=datetime.datetime(2026, 11, 2, 13, 12, tzinfo=plus2),
    )
    naive = SimpleNamespace(
        bug_link="https://api.launchpad.net/devel/bugs/2",
        title='Bug #2 in ldc (Ubuntu): "t"',
        date_created=datetime.datetime(2026, 11, 2, 11, 12),
    )
    reader = LaunchpadReader(connect=lambda: full_launchpad(tasks=[task, naive]))
    hits = reader.search_bugs("ldc")
    assert [h.created for h in hits] == [WHEN, WHEN]
    assert all(h.created.tzinfo is UTC for h in hits)


def test_reads_series_release_dates_once():
    reads = []
    series = [
        SimpleNamespace(name="tenacious", datereleased=None),
        SimpleNamespace(name="stonking", datereleased=WHEN),
    ]
    lp = full_launchpad()

    class Ubuntu(SimpleNamespace):
        @property
        def series(self):
            reads.append(1)
            return series

    lp.distributions["ubuntu"] = Ubuntu(**vars(lp.distributions["ubuntu"]))
    reader = LaunchpadReader(connect=lambda: lp)
    assert reader.series_release_dates() == {"tenacious": None, "stonking": WHEN}
    reader.series_release_dates()
    assert len(reads) == 1


def test_reads_the_enabled_series_architectures_once_sorted():
    reads = []
    architectures = [
        SimpleNamespace(architecture_tag=tag, enabled=enabled)
        for tag, enabled in (("i386", True), ("powerpc", False), ("amd64", True))
    ]
    lp = full_launchpad()

    class Ubuntu(SimpleNamespace):
        @property
        def current_series(self):
            reads.append(1)
            return SimpleNamespace(name="tenacious", architectures=architectures)

    lp.distributions["ubuntu"] = Ubuntu(**vars(lp.distributions["ubuntu"]))
    reader = LaunchpadReader(connect=lambda: lp)
    assert reader.series_architectures() == ["amd64", "i386"]
    reader.series_architectures()
    assert len(reads) == 1


def test_a_task_without_a_status_is_a_failed_read_not_a_closed_task():
    lp_bug = SimpleNamespace(
        id=42,
        title="t",
        description="",
        tags=[],
        date_created=WHEN,
        bug_tasks=[SimpleNamespace(bug_target_name="eclib (Ubuntu)", status=None)],
    )
    reader = LaunchpadReader(connect=lambda: full_launchpad(bugs={42: lp_bug}))
    with pytest.raises(LookupFailedError, match="bug 42"):
        reader.bug(42)


def test_an_empty_collection_is_not_read_page_by_page():
    class Empty(list):
        def __getitem__(self, key):
            raise AssertionError("an empty collection needs no slice")

    assert entries(Empty(), limit=5) == []


def test_a_page_without_entries_in_a_slice_is_a_short_read():
    class Broken(list):
        def __len__(self):
            return 2

        def __getitem__(self, key):
            raise KeyError("entries")

    with pytest.raises(IncompleteReadError):
        entries(Broken(), limit=5)


@pytest.mark.parametrize("target", ["pkg (   )", "pkg ()", "", "(Ubuntu)"])
def test_parse_target_never_raises(target):
    assert parse_target(target) == (None, None)


def test_reads_the_component_of_a_source_published_in_each_pocket_of_the_series():
    class Archive(FakeArchive):
        def getPublishedSources(self, **kwargs):  # noqa: N802
            self.calls.append(kwargs)
            return [
                SimpleNamespace(pocket="Release", component_name="main"),
                SimpleNamespace(pocket="Proposed", component_name="universe"),
            ]

    archive = Archive()
    reader = LaunchpadReader(connect=lambda: full_launchpad(archive))
    assert reader.source_components("tenacious", "dotnet10") == {
        "Release": "main",
        "Proposed": "universe",
    }
    assert archive.calls == [
        {
            "source_name": "dotnet10",
            "exact_match": True,
            "distro_series": "series:tenacious",
            "status": "Published",
        }
    ]


def test_a_failed_component_read_is_a_lookup_failure_naming_the_source():
    class Archive(FakeArchive):
        def getPublishedSources(self, **kwargs):  # noqa: N802
            raise ValueError("boom")

    reader = LaunchpadReader(connect=lambda: full_launchpad(Archive()))
    with pytest.raises(LookupFailedError, match="dotnet10"):
        reader.source_components("tenacious", "dotnet10")
