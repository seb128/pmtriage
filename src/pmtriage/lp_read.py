"""Every Launchpad read pmtriage makes, through one anonymous client.

Nothing here can write: the client is created with ``login_anonymously``.
A failed read raises ``LookupFailedError``; it is never turned into "found
nothing". Every read goes through ``retrying_read``.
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
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

from .model import Model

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

T = TypeVar("T")

_TARGET_RE = re.compile(r"^(?P<pkg>\S+)\s*\((?P<context>[^)]+)\)\s*$")
_TASK_TITLE_RE = re.compile(r'^Bug #\d+ in [^:]*: "(?P<title>.*)"$', re.DOTALL)


class LookupFailedError(RuntimeError):
    """A Launchpad read failed."""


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
    """One published binary package in -proposed on one architecture."""

    architecture: str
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

    def proposed_source_publications(self, source: str) -> list[SourcePublication]:
        """Every publication of ``source`` in -proposed, in every series,
        whatever its status."""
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
    ) -> list[BugHit]:
        """Open bugs on ``ubuntu/+source/<source>`` matching every filter,
        newest first; only the first ``limit`` if given."""
        ...


#: httplib2's errors (launchpadlib's HTTP client) that a later attempt can
#: fix; its others (bad URI, proxy, auth options) cannot.
_HTTPLIB2_TRANSIENT = ("ServerNotFoundError", "FailedToDecompressContent")


#: Network failures Linux reports as a plain ``OSError``.
_NETWORK_ERRNOS = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, errno.ETIMEDOUT}


def _transient(exc: BaseException) -> bool:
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
            if not _transient(exc):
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


def _aware(value: Any) -> datetime.datetime:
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
            return _aware(value)
    return None


def _hit(task: Any) -> BugHit:
    title = str(task.title)
    m = _TASK_TITLE_RE.match(title)
    return BugHit(
        id=int(_link_id(task.bug_link)),
        title=m.group("title") if m else title,
        created=_aware(task.date_created),
    )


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
    ) -> None:
        cache = cache_dir or os.path.join(
            os.path.expanduser("~"), ".cache", "pmtriage", "launchpadlib"
        )
        self._connect = connect or (lambda: _anonymous_client(cache))
        self._sleep = sleep
        self._lp: Any = None
        self._released: dict[str, datetime.datetime | None] | None = None

    def _client(self) -> Any:
        """The client, connecting on first use. Connecting reads the service
        root over the network, so it is retried like any read."""
        if self._lp is None:
            self._lp = retrying_read(
                self._connect, what="Launchpad (could not connect)", sleep=self._sleep
            )
        return self._lp

    def _read(self, action: Callable[[], T], what: str) -> T:
        # The client is created outside the read's own retries, so a failed
        # connection is retried once, not once per attempt of the read.
        self._client()
        return retrying_read(action, what=what, sleep=self._sleep)

    def _ubuntu(self) -> Any:
        return self._client().distributions["ubuntu"]

    def devel_series(self) -> str:
        return self._read(
            lambda: str(self._ubuntu().current_series.name), "the development series"
        )

    def proposed_binary_publications(self, series: str, binary: str) -> list[BinaryPublication]:
        marker = f"/ubuntu/{series}/"

        def read() -> list[BinaryPublication]:
            pubs = self._ubuntu().main_archive.getPublishedBinaries(
                binary_name=binary, exact_match=True, pocket="Proposed", status="Published"
            )
            result = []
            for p in entries(pubs):
                link = str(p.distro_arch_series_link)
                if marker not in link:
                    continue
                result.append(
                    BinaryPublication(
                        architecture=link.rstrip("/").rsplit("/", 1)[-1],
                        source=str(p.source_package_name),
                        source_version=str(p.source_package_version),
                        binary_version=str(p.binary_package_version),
                    )
                )
            return result

        return self._read(read, f"publications of {binary}")

    def proposed_source_publications(self, source: str) -> list[SourcePublication]:
        def read() -> list[SourcePublication]:
            pubs = self._ubuntu().main_archive.getPublishedSources(
                source_name=source, exact_match=True, pocket="Proposed"
            )
            return [
                SourcePublication(
                    series=_link_id(p.distro_series_link),
                    version=str(p.source_package_version),
                    status=str(p.status),
                    created=_aware(p.date_created),
                    ended=_ended(p),
                )
                for p in entries(pubs)
            ]

        return self._read(read, f"source publications of {source}")

    def series_release_dates(self) -> dict[str, datetime.datetime | None]:
        """Read once per reader: release dates do not change within a run."""
        if self._released is None:

            def read() -> dict[str, datetime.datetime | None]:
                return {
                    str(s.name): None if s.datereleased is None else _aware(s.datereleased)
                    for s in entries(self._ubuntu().series)
                }

            self._released = self._read(read, "the series release dates")
        return self._released

    def bug(self, bug_id: int) -> Bug:
        def read() -> Bug:
            b = self._client().bugs[bug_id]
            return Bug(
                id=int(b.id),
                title=str(b.title),
                description=str(b.description or ""),
                tags=[str(t) for t in b.tags],
                created=_aware(b.date_created),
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
    ) -> list[BugHit]:
        filters: dict[str, Any] = {"status": OPEN_STATUSES, "order_by": "-datecreated"}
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


def _describe(filters: dict[str, Any]) -> str:
    shown = [f"{k}={v}" for k, v in filters.items() if k in ("tags", "search_text")]
    if "created_since" in filters:
        shown.append(f"since {filters['created_since'].date()}")
    return ", ".join(shown) or "open"
