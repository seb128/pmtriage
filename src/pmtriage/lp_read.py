"""Every Launchpad read pmtriage makes, through one anonymous client, and
the one read that is not Launchpad's: ``reverse-depends``, run by
``revdeps`` and reached through the ``Reader`` so the cases keep one
reader.

Nothing here can write: the client is created with ``login_anonymously``.
A failed read raises ``LookupFailedError``; it is never turned into "found
nothing". Every Launchpad read goes through ``retrying_read``.
"""

from __future__ import annotations

import datetime
import errno
import http.client
import os
import re
import socket
import ssl
import time
import urllib.request
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeVar

from debian.deb822 import Dsc

from . import buildlog, fetch
from .builds import BuildRecord
from .model import Model

if TYPE_CHECKING:
    from .archive import Archive, ArchiveIndex, SourceIndex
    from .debian import DebianRead
    from .progress import LaunchpadPace
    from .revdeps import ReverseDependencies

APP_NAME = "pmtriage"
SERVICE_ROOT = "production"
TIMEOUT_S = 60
ATTEMPTS = 3
DELAY_S = 5.0

#: Bug task statuses that count as open (ticket 04): everything except
#: Fix Released, Won't Fix, Invalid, Expired (and Does Not Exist, which
#: Launchpad does not search for).
OPEN_STATUSES = [
    "New",
    "Incomplete",
    "Opinion",
    "Confirmed",
    "Triaged",
    "In Progress",
    "Fix Committed",
]

#: The closed status that declines a request (ticket 13, decision 11).
WONT_FIX = "Won't Fix"

T = TypeVar("T")

_TARGET_RE = re.compile(r"^(?P<pkg>\S+)\s*\((?P<context>[^)]+)\)\s*$")
_TASK_TITLE_RE = re.compile(r'^Bug #\d+ in [^:]*: "(?P<title>.*)"$', re.DOTALL)


class LookupFailedError(RuntimeError):
    """An outside read failed: Launchpad, or another service the reader
    goes through (``reverse-depends``, the archive indexes)."""


class IncompleteReadError(RuntimeError):
    """A collection yielded fewer entries than the size it reports: a page
    came back without its entries. Retried like a network failure."""


def entries(collection: Any, limit: int | None = None) -> list[Any]:
    """Every entry of a launchpadlib collection (the first ``limit``), checked
    against the collection's reported size, so a page that lost its entries
    is a failure and never reads as "found nothing"."""
    size = len(collection)
    if size == 0:
        return []  # no second request for an empty result
    try:
        items = list(collection[:limit] if limit is not None else collection)
    except KeyError as exc:  # lazr's slice path on a page without entries
        raise IncompleteReadError(f"incomplete read: page without {exc}") from exc
    expected = size if limit is None else min(limit, size)
    if len(items) != expected:
        raise IncompleteReadError(f"incomplete read: {len(items)} of {expected} entries")
    return items


class BinaryPublication(Model):
    """One published binary package on one architecture, in one pocket
    (``Release``, ``Proposed``, ...)."""

    architecture: str
    pocket: str
    source: str
    source_version: str
    binary_version: str


class SourcePublication(Model):
    """One publication of a source in -proposed, in any series and status.

    ``ended`` is when it stopped being active (superseded, deleted, or
    removed when its version migrated); None while Pending or Published,
    and None too when Launchpad gives no date for an inactive one.
    """

    series: str
    version: str
    status: str
    created: datetime.datetime
    ended: datetime.datetime | None
    #: For a Deleted publication: who deleted it and why (slice 17's
    #: Invalid comment); None otherwise, or when Launchpad gives none.
    removed_by: str | None = None
    removal_comment: str | None = None


#: The Launchpad account that copies packages from Debian (the auto-sync).
AUTO_SYNC_CREATOR = "katie"


class Upload(Model):
    """Who brought a version into Ubuntu, read from its earliest publication.

    ``upload``: signed by ``sponsor`` when that is not the author (the
    Changed-By); ``sync``: copied from Debian by a developer, the
    ``author``, or for ``author`` by ``sponsor``; ``auto-sync``: copied by
    the auto-sync, nobody's."""

    kind: Literal["upload", "sync", "auto-sync"]
    author: str | None
    sponsor: str | None


class BugTask(Model):
    """One task of a bug. ``package`` is set only for an Ubuntu task,
    ``series`` only for an Ubuntu series task."""

    target: str
    package: str | None
    series: str | None
    status: str

    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES


class Bug(Model):
    """A Launchpad bug, as the bug-coverage point reads it."""

    id: int
    title: str
    description: str
    tags: list[str]
    created: datetime.datetime
    tasks: list[BugTask]


class BugHit(Model):
    """One bug a search returned, without reading the bug itself."""

    id: int
    title: str
    created: datetime.datetime


class Reader(Protocol):
    def devel_series(self) -> str: ...

    def proposed_binary_publications(self, series: str, binary: str) -> list[BinaryPublication]:
        """Published binaries named ``binary`` in ``<series>-proposed``."""
        ...

    def series_binary_publications(self, series: str, binary: str) -> list[BinaryPublication]:
        """Published binaries named ``binary`` in every pocket of ``series``."""
        ...

    def proposed_source_publications(self, source: str) -> list[SourcePublication]:
        """Every publication of ``source`` in -proposed, in every series,
        whatever its status."""
        ...

    def release_source_publications(self, source: str) -> list[SourcePublication]:
        """Every publication of ``source`` in the release pocket, in every
        series, whatever its status: a migration is one (slice 17)."""
        ...

    def source_components(self, series: str, source: str) -> dict[str, str]:
        """The component of ``source``'s published version in each pocket of
        ``series`` (``Release``, ``Proposed``, ...)."""
        ...

    def source_builds(
        self, source: str, version: str, architectures: list[str] | None = None
    ) -> list[BuildRecord]:
        """The build records of ``source`` ``version`` across every publication
        of it, newest series first. With ``architectures``, publications are
        read only until each of them has a record."""
        ...

    def architecture_field(self, source: str, version: str) -> str:
        """The Architecture field of the ``.dsc`` of ``source`` ``version``."""
        ...

    def build_log(self, url: str) -> bytes:
        """The build log at ``url``, as downloaded."""
        ...

    def upload(self, source: str, version: str) -> Upload:
        """Who uploaded or synced ``source`` ``version``."""
        ...

    def reverse_dependencies(
        self, source: str, series: str, *, architecture: str | None = None, build: bool = False
    ) -> ReverseDependencies:
        """Who depends on ``source``'s binaries in ``series``, from
        ``reverse-depends`` (not Launchpad): at run time on ``architecture``,
        or with ``build`` at build time."""
        ...

    def debian_statuses(self, sources: list[str]) -> DebianRead:
        """The Debian status of each of ``sources``, from Debian's madison
        and tracker (not Launchpad); a failed read is ``unknown``, and
        listed once per failed request."""
        ...

    def archive_index(self, architecture: str) -> ArchiveIndex:
        """What the devel series' release and -proposed pockets hold on
        ``architecture``, from the archive's indexes (not Launchpad), read
        once per run; a failed read raises ``ArchiveLookupFailedError``
        every time."""
        ...

    def failed_archive_indexes(self) -> list[str]:
        """The architectures whose archive indexes could not be read, and
        ``sources`` for the ``Sources`` indexes."""
        ...

    def source_index(self) -> SourceIndex:
        """The devel series' ``Sources`` indexes of both pockets, read once
        per run; a failed read raises ``ArchiveLookupFailedError``."""
        ...

    def series_architectures(self) -> list[str]:
        """The enabled architectures of the devel series, sorted."""
        ...

    def series_release_dates(self) -> dict[str, datetime.datetime | None]:
        """Every Ubuntu series by name, with its release date (None while
        in development)."""
        ...

    def bug(self, bug_id: int) -> Bug: ...

    def search_bugs(
        self,
        source: str,
        *,
        tags: list[str] | None = None,
        search_text: str | None = None,
        created_since: datetime.datetime | None = None,
        limit: int | None = None,
        statuses: list[str] | None = None,
    ) -> list[BugHit]:
        """Open bugs on ``ubuntu/+source/<source>`` (or with a task in
        ``statuses``) matching every filter, newest first; only the first
        ``limit`` if given."""
        ...


#: httplib2's errors (launchpadlib's HTTP client) that a later attempt can
#: fix; its others (bad URI, proxy, auth options) cannot.
_HTTPLIB2_TRANSIENT = ("ServerNotFoundError", "FailedToDecompressContent")


#: Network failures Linux reports as a plain ``OSError``.
_NETWORK_ERRNOS = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, errno.ETIMEDOUT}


def transient(exc: BaseException) -> bool:
    """Worth another attempt: a network failure, a short read, HTTP 500, 504
    or 429. Not 502 or 503: lazr.restfulclient already retries those six
    times itself. Not a 4xx, a missing key, a bad value, or a local error
    (permissions, disk full), which will not fix themselves within a run."""
    if isinstance(exc, IncompleteReadError):
        return True
    if type(exc).__module__.startswith("httplib2"):
        return type(exc).__name__ in _HTTPLIB2_TRANSIENT
    status = getattr(getattr(exc, "response", None), "status", None)
    if isinstance(status, int):
        return status in (500, 504, 429)
    if isinstance(exc, ssl.SSLCertVerificationError):
        return False
    if type(exc) is OSError and exc.errno in _NETWORK_ERRNOS:
        return True
    return isinstance(
        exc,
        (
            TimeoutError,
            ConnectionError,
            socket.gaierror,
            ssl.SSLError,
            http.client.HTTPException,
            EOFError,
        ),
    )


def retrying_read(
    action: Callable[[], T],
    *,
    what: str,
    attempts: int = ATTEMPTS,
    delay_s: float = DELAY_S,
    sleep: Callable[[float], object] = time.sleep,
) -> T:
    """The one retry helper for Launchpad reads: call ``action`` until it
    succeeds or fails for good, then raise ``LookupFailedError`` naming ``what``.
    ``action`` must read everything it needs: launchpadlib collections are lazy."""
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except LookupFailedError:
            raise
        except Exception as exc:
            if not transient(exc):
                raise LookupFailedError(f"could not read {what}: {exc}") from exc
            if attempt == attempts:
                raise LookupFailedError(
                    f"could not read {what} after {attempts} attempts: {exc}"
                ) from exc
            sleep(delay_s * 2 ** (attempt - 1))
    raise AssertionError("unreachable")


def _anonymous_client(cache_dir: str) -> Any:
    from launchpadlib.launchpad import Launchpad

    os.makedirs(cache_dir, exist_ok=True)
    return Launchpad.login_anonymously(
        APP_NAME, SERVICE_ROOT, cache_dir, version="devel", timeout=TIMEOUT_S
    )


def _link_id(link: Any) -> str:
    return str(link).rstrip("/").rsplit("/", 1)[-1]


def parse_target(target: str) -> tuple[str | None, str | None]:
    """``(package, series)`` of a task target: ``<pkg> (Ubuntu <Series>)``
    is a series task, ``<pkg> (Ubuntu)`` an Ubuntu task; ``<pkg> (Debian)``
    and an upstream ``<project>`` are neither."""
    m = _TARGET_RE.match(target)
    if not m:
        return None, None
    context = m.group("context").split()
    if not context or context[0] != "Ubuntu" or len(context) > 2:
        return None, None
    return m.group("pkg"), context[1].lower() if len(context) == 2 else None


def _task(task: Any) -> BugTask:
    """A task whose status or target cannot be read fails the read: an
    unknown status must never pass for a closed one."""
    if not task.status or not task.bug_target_name:
        raise ValueError(f"bug task without a status or target: {task.bug_target_name!r}")
    target = str(task.bug_target_name)
    package, series = parse_target(target)
    return BugTask(target=target, package=package, series=series, status=str(task.status))


def aware(value: Any) -> datetime.datetime:
    """A Launchpad date in UTC, with the standard UTC tzinfo (launchpadlib's
    own tzinfo class would change the stored text and its hash)."""
    if not isinstance(value, datetime.datetime):
        raise ValueError(f"not a date: {value!r}")
    if value.tzinfo is None:
        return value.replace(tzinfo=datetime.timezone.utc)
    return value.astimezone(datetime.timezone.utc)


_ACTIVE = ("Pending", "Published")


def _ended(pub: Any) -> datetime.datetime | None:
    """When a publication stopped being active. Launchpad sets
    ``date_superseded`` on superseded and deleted publications alike; the
    later dates stand in if it is missing. None if no date is given: the
    end is unknown, and never invented."""
    if str(pub.status) in _ACTIVE:
        return None
    for value in (pub.date_superseded, pub.date_removed, pub.scheduled_deletion_date):
        if value is not None:
            return aware(value)
    return None


def _text(value: Any) -> str | None:
    return None if value is None or str(value).strip() == "" else str(value).strip()


def _person(link: Any) -> str | None:
    return None if link is None else _link_id(link).removeprefix("~")


def _upload(pub: Any) -> Upload:
    signer = _person(pub.package_signer_link)
    if signer is not None:
        author = _person(pub.package_creator_link) or signer
        return Upload(kind="upload", author=author, sponsor=None if author == signer else signer)
    creator = _person(pub.creator_link)
    # No creator either: nobody to assign, as for the auto-sync.
    if creator is None or creator == AUTO_SYNC_CREATOR:
        return Upload(kind="auto-sync", author=None, sponsor=None)
    sponsored = _person(pub.sponsor_link)
    if sponsored is not None and sponsored != creator:
        return Upload(kind="sync", author=sponsored, sponsor=creator)
    return Upload(kind="sync", author=creator, sponsor=None)


def _hit(task: Any) -> BugHit:
    title = str(task.title)
    m = _TASK_TITLE_RE.match(title)
    return BugHit(
        id=int(_link_id(task.bug_link)),
        title=m.group("title") if m else title,
        created=aware(task.date_created),
    )


#: Seconds to wait for a file (a ``.dsc``, a build log) from the librarian.
DOWNLOAD_TIMEOUT_S = 60


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_S) as response:
        data: bytes = response.read()
    return data


class LaunchpadReader:
    """The real reader: anonymous launchpadlib, created on first use.

    ``connect`` returns the client; tests pass a stand-in for launchpadlib,
    and ``sleep`` a stand-in for the wait between attempts.
    """

    def __init__(
        self,
        cache_dir: str | None = None,
        connect: Callable[[], Any] | None = None,
        sleep: Callable[[float], object] = time.sleep,
        download: Callable[[str], bytes] | None = None,
        pace: LaunchpadPace | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        cache = cache_dir or os.path.join(
            os.path.expanduser("~"), ".cache", "pmtriage", "launchpadlib"
        )
        self._connect = connect or (lambda: _anonymous_client(cache))
        self._sleep = self._counted_sleep
        self._wait = sleep
        self._download = download or _download
        #: Told each read's time and whether it was retried (journal #39).
        self._pace = pace
        self._clock = clock
        self._retries = 0
        self._watching = False
        self._lp: Any = None
        #: HTTP requests the client made after connecting, counted at its
        #: transport. Connecting (the service root and WADL on a cold cache,
        #: and any failed attempt) is not counted: the transport only exists
        #: once the client does.
        self.http_requests = 0
        self._distribution: Any = None
        self._archive: Any = None
        self._released: dict[str, datetime.datetime | None] | None = None
        self._indexes: Archive | None = None
        self._architectures: list[str] | None = None

    def _client(self) -> Any:
        """The client, connecting on first use. Connecting reads the service
        root over the network, so it is retried like any read."""
        if self._lp is None:
            self._lp = retrying_read(
                self._connect, what="Launchpad (could not connect)", sleep=self._sleep
            )
            self._count_requests(self._lp)
        return self._lp

    def _count_requests(self, lp: Any) -> None:
        """Wrap the client's HTTP transport to count what it sends. A client
        without one (a test stand-in) is left alone."""
        connection = getattr(getattr(lp, "_browser", None), "_connection", None)
        if connection is None:
            return
        send = connection.request

        def counted(*args: Any, **kwargs: Any) -> Any:
            self.http_requests += 1
            return send(*args, **kwargs)

        connection.request = counted

    def _counted_sleep(self, seconds: float) -> None:
        """Every retry of a Launchpad read waits first: counting the waits
        counts the retries. Archive indexes and Debian wait uncounted."""
        self._retries += 1
        self._wait(seconds)

    def _watched(self, call: Callable[[], T]) -> T:
        """``call``, one read with its retries, timed for ``pace``; a read
        made inside another is part of it, not a read of its own. A read
        that fails for good counts; one cut by Ctrl-C does not, so stopping
        prints no notice about a read never finished."""
        if self._pace is None or self._watching:
            return call()
        self._watching = True
        retries = self._retries
        started = self._clock()
        try:
            result = call()
        except Exception:
            self._pace.read(self._clock() - started, retried=self._retries > retries)
            raise
        finally:
            self._watching = False
        self._pace.read(self._clock() - started, retried=self._retries > retries)
        return result

    def _read(self, action: Callable[[], T], what: str) -> T:
        def read() -> T:
            # The client is created outside the read's own retries, so a failed
            # connection is retried once, not once per attempt of the read.
            self._client()
            return retrying_read(action, what=what, sleep=self._sleep)

        return self._watched(read)

    def _ubuntu(self) -> Any:
        """The ``ubuntu`` distribution object, kept once fetched: each
        fetch is a request."""
        if self._distribution is None:
            self._distribution = self._client().distributions["ubuntu"]
        return self._distribution

    def _main_archive(self) -> Any:
        """The primary archive object, kept once fetched (slice 8: at the
        scale of all of -proposed, a request saved per read counts)."""
        if self._archive is None:
            self._archive = self._ubuntu().main_archive
        return self._archive

    def devel_series(self) -> str:
        return self._read(
            lambda: str(self._ubuntu().current_series.name), "the development series"
        )

    def _archive_indexes(self) -> Archive:
        from .archive import Archive

        if self._indexes is None:
            self._indexes = Archive(self.devel_series(), sleep=self._wait)
        return self._indexes

    def archive_index(self, architecture: str) -> ArchiveIndex:
        return self._archive_indexes().index(architecture)

    def failed_archive_indexes(self) -> list[str]:
        return self._indexes.failed() if self._indexes is not None else []

    def source_index(self) -> SourceIndex:
        return self._archive_indexes().sources()

    def proposed_binary_publications(self, series: str, binary: str) -> list[BinaryPublication]:
        return self._binary_publications(series, binary, pocket="Proposed")

    def series_binary_publications(self, series: str, binary: str) -> list[BinaryPublication]:
        return self._binary_publications(series, binary, pocket=None)

    def _binary_publications(
        self, series: str, binary: str, *, pocket: str | None
    ) -> list[BinaryPublication]:
        marker = f"/ubuntu/{series}/"
        filters: dict[str, Any] = {"binary_name": binary, "exact_match": True}
        if pocket is not None:
            filters["pocket"] = pocket
        filters["status"] = "Published"

        def read() -> list[BinaryPublication]:
            pubs = self._main_archive().getPublishedBinaries(**filters)
            result = []
            for p in entries(pubs):
                link = str(p.distro_arch_series_link)
                if marker not in link:
                    continue
                result.append(
                    BinaryPublication(
                        architecture=link.rstrip("/").rsplit("/", 1)[-1],
                        pocket=str(p.pocket),
                        source=str(p.source_package_name),
                        source_version=str(p.source_package_version),
                        binary_version=str(p.binary_package_version),
                    )
                )
            return result

        where = f"{series}-proposed" if pocket == "Proposed" else series
        return self._read(read, f"publications of {binary} in {where}")

    def proposed_source_publications(self, source: str) -> list[SourcePublication]:
        return self._source_publications(source, "Proposed")

    def release_source_publications(self, source: str) -> list[SourcePublication]:
        return self._source_publications(source, "Release")

    def _source_publications(self, source: str, pocket: str) -> list[SourcePublication]:
        def read() -> list[SourcePublication]:
            pubs = self._main_archive().getPublishedSources(
                source_name=source, exact_match=True, pocket=pocket
            )
            return [
                SourcePublication(
                    series=_link_id(p.distro_series_link),
                    version=str(p.source_package_version),
                    status=str(p.status),
                    created=aware(p.date_created),
                    ended=_ended(p),
                    removed_by=_person(getattr(p, "removed_by_link", None)),
                    removal_comment=_text(getattr(p, "removal_comment", None)),
                )
                for p in entries(pubs)
            ]

        where = "-proposed" if pocket == "Proposed" else "the release pocket"
        what = f"source publications of {source}"
        return self._read(read, what if pocket == "Proposed" else f"{what} in {where}")

    def source_components(self, series: str, source: str) -> dict[str, str]:
        def read() -> dict[str, str]:
            pubs = self._main_archive().getPublishedSources(
                source_name=source,
                exact_match=True,
                distro_series=self._ubuntu().getSeries(name_or_version=series),
                status="Published",
            )
            return {str(p.pocket): str(p.component_name) for p in entries(pubs)}

        return self._read(read, f"the component of {source} in {series}")

    def source_builds(
        self, source: str, version: str, architectures: list[str] | None = None
    ) -> list[BuildRecord]:
        """Every publication of the version, in any series, pocket or status,
        read newest series first; each build once. With ``architectures``,
        reading stops once each of them has a record. Any failed read fails
        the whole: nothing partial is returned."""
        rank = _series_rank(self.series_release_dates())

        def read() -> list[BuildRecord]:
            pubs = entries(
                self._main_archive().getPublishedSources(
                    source_name=source, version=version, exact_match=True
                )
            )
            pubs.sort(key=lambda p: rank(_link_id(p.distro_series_link)))
            seen: set[str] = set()
            records: list[BuildRecord] = []
            for p in pubs:
                if architectures is not None and set(architectures) <= {
                    r.architecture for r in records
                }:
                    break
                series = _link_id(p.distro_series_link)
                found = []
                for b in entries(p.getBuilds()):
                    if str(b.self_link) in seen:
                        continue
                    seen.add(str(b.self_link))
                    found.append(
                        BuildRecord(
                            architecture=str(b.arch_tag),
                            series=series,
                            state=str(b.buildstate),
                            build_log_url=str(b.build_log_url) if b.build_log_url else None,
                            dependencies=str(b.dependencies) if b.dependencies else None,
                        )
                    )
                records += sorted(found, key=lambda r: r.architecture)
            return records

        return self._read(read, f"builds of {source} {version}")

    def architecture_field(self, source: str, version: str) -> str:
        """Read from the ``.dsc`` of any publication of the version: every
        publication of one version shares its source files."""

        def read() -> str:
            pubs = entries(
                self._main_archive().getPublishedSources(
                    source_name=source, version=version, exact_match=True
                ),
                limit=1,
            )
            if not pubs:
                raise LookupFailedError(f"no publication of {source} {version}")
            urls = [str(u) for u in pubs[0].sourceFileUrls() if str(u).endswith(".dsc")]
            if len(urls) != 1:
                raise LookupFailedError(f"{len(urls)} .dsc files for {source} {version}")
            dsc = fetch.retrying(lambda: self._download(urls[0]), what=urls[0], sleep=self._sleep)
            field = Dsc(dsc).get("Architecture")
            if not field:
                raise LookupFailedError(f"no Architecture field in {urls[0]}")
            return str(field)

        # A failed download is a FetchError, which the read turns into a
        # LookupFailedError without retrying it again.
        return self._read(read, f"the Architecture field of {source} {version}")

    def build_log(self, url: str) -> bytes:
        """Downloaded with a timeout and the shared retries. Checked whole
        inside the retried action, so a log cut short is fetched again."""

        def download() -> bytes:
            data = self._download(url)
            buildlog.text(data)
            return data

        try:
            return self._watched(lambda: fetch.retrying(download, what=url, sleep=self._sleep))
        except fetch.FetchError as exc:
            raise LookupFailedError(str(exc)) from exc

    def upload(self, source: str, version: str) -> Upload:
        """From the earliest publication of the version: a later one is a
        copy (a series opening) that names whoever copied it."""

        def read() -> Upload:
            pubs = entries(
                self._main_archive().getPublishedSources(
                    source_name=source, version=version, exact_match=True
                )
            )
            if not pubs:
                raise LookupFailedError(f"no publication of {source} {version}")
            first = min(pubs, key=lambda p: aware(p.date_created))
            return _upload(first)

        return self._read(read, f"the upload of {source} {version}")

    def reverse_dependencies(
        self, source: str, series: str, *, architecture: str | None = None, build: bool = False
    ) -> ReverseDependencies:
        from . import revdeps

        return revdeps.query(source, series, architecture=architecture, build=build)

    def debian_statuses(self, sources: list[str]) -> DebianRead:
        from . import debian

        return debian.statuses(sources, sleep=self._wait)

    def series_release_dates(self) -> dict[str, datetime.datetime | None]:
        """Read once per reader: release dates do not change within a run."""
        if self._released is None:

            def read() -> dict[str, datetime.datetime | None]:
                return {
                    str(s.name): None if s.datereleased is None else aware(s.datereleased)
                    for s in entries(self._ubuntu().series)
                }

            self._released = self._read(read, "the series release dates")
        return self._released

    def series_architectures(self) -> list[str]:
        """Read once per reader, as the release dates."""
        if self._architectures is None:

            def read() -> list[str]:
                return sorted(
                    str(a.architecture_tag)
                    for a in entries(self._ubuntu().current_series.architectures)
                    if a.enabled
                )

            self._architectures = self._read(read, "the series architectures")
        return self._architectures

    def bug(self, bug_id: int) -> Bug:
        def read() -> Bug:
            b = self._client().bugs[bug_id]
            return Bug(
                id=int(b.id),
                title=str(b.title),
                description=str(b.description or ""),
                tags=[str(t) for t in b.tags],
                created=aware(b.date_created),
                tasks=[_task(t) for t in entries(b.bug_tasks)],
            )

        return self._read(read, f"bug {bug_id}")

    def search_bugs(
        self,
        source: str,
        *,
        tags: list[str] | None = None,
        search_text: str | None = None,
        created_since: datetime.datetime | None = None,
        limit: int | None = None,
        statuses: list[str] | None = None,
    ) -> list[BugHit]:
        filters: dict[str, Any] = {
            "status": statuses or OPEN_STATUSES,
            "order_by": "-datecreated",
        }
        if tags:
            filters.update(tags=tags, tags_combinator="All")
        if search_text is not None:
            filters["search_text"] = search_text
        if created_since is not None:
            filters["created_since"] = created_since

        def read() -> list[BugHit]:
            package = self._ubuntu().getSourcePackage(name=source)
            return [_hit(t) for t in entries(package.searchTasks(**filters), limit)]

        return self._read(read, f"bugs of {source} ({_describe(filters)})")


def _series_rank(
    released: dict[str, datetime.datetime | None],
) -> Callable[[str], tuple[int, float, str]]:
    """Newest series first: those in development, then released ones by
    release date, newest first; a series Launchpad did not list comes last."""

    def rank(name: str) -> tuple[int, float, str]:
        if name not in released:
            return (2, 0.0, name)
        date = released[name]
        if date is None:
            return (0, 0.0, name)
        return (1, -date.timestamp(), name)

    return rank


def _describe(filters: dict[str, Any]) -> str:
    shown = [f"{k}={v}" for k, v in filters.items() if k in ("tags", "search_text")]
    if "created_since" in filters:
        shown.append(f"since {filters['created_since'].date()}")
    return ", ".join(shown) or "open"
