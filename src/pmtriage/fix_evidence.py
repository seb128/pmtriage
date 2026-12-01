"""What fix evidence is made of (ticket 04; slice 17): the shared pieces
every case's ``fix_evidence`` uses, and the evidence common to all cases
(migration, deletion). Each case module checks its own fact; ``closing``
runs the checks.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from debian.debian_support import version_compare
from pydantic import BaseModel

from . import builds, texts
from .lp_read import OPEN_STATUSES, Reader, SourcePublication
from .model import Outcome

if TYPE_CHECKING:
    from .archive import ArchiveIndex
    from .facts import PackageFacts
    from .store import CloseStatus, OwnBugRow, OwnTaskRow

ACTIVE = ("Pending", "Published")

#: Release-pocket statuses that are no migration: a Pending publication
#: is not there yet, a Deleted one was never kept.
NOT_MIGRATED = ("Pending", "Deleted")

SOURCE_URL = "https://launchpad.net/ubuntu/+source/{}/{}"

RELEASE = "Release"


@dataclass(frozen=True)
class Evidence:
    status: CloseStatus
    comment: str


@dataclass(frozen=True)
class Result:
    """One case result of this run, as closing reads it."""

    outcome: Outcome
    reason: str | None
    subject: str | None
    condition: BaseModel | None
    #: The bug the decision named: for an own bug's key, the own bug.
    bug: int | None = None
    #: The blockage start the result was decided in, if known.
    blockage_start: datetime.datetime | None = None


@dataclass
class RunView:
    """What this run found about the packages it evaluated."""

    #: The facts of each package evaluated, by source.
    facts: dict[str, PackageFacts] = field(default_factory=dict)
    #: Each case's results, by (source, case).
    results: dict[tuple[str, str], list[Result]] = field(default_factory=dict)

    def add(self, source: str, case: str, result: Result) -> None:
        self.results.setdefault((source, case), []).append(result)


def newer(version: str, than: str) -> bool:
    """``version`` is ``than`` or later."""
    return version_compare(version, than) >= 0


def date(when: datetime.datetime) -> str:
    return when.strftime("%Y-%m-%d")


def migrated(reader: Reader, series: str, package: str, version: str) -> Evidence | None:
    """The version, or a later one, published in the release pocket: a
    Pending publication is not there yet, a Deleted one was never kept."""
    pubs = [
        p
        for p in reader.release_source_publications(package)
        if p.series == series and p.status not in NOT_MIGRATED and newer(p.version, version)
    ]
    if not pubs:
        return None
    first = min(pubs, key=lambda p: p.created)
    return Evidence(
        "Fix Released",
        texts.render(
            "close_migrated",
            source=package,
            version=first.version,
            series=series,
            date=date(first.created),
            filed_version=version,
        ),
    )


def proposed(reader: Reader, series: str, package: str) -> list[SourcePublication]:
    return [p for p in reader.proposed_source_publications(package) if p.series == series]


def deleted(reader: Reader, series: str, package: str, version: str) -> Evidence | None:
    """The blockage's newest upload (the version filed for or a later one)
    deleted from -proposed, with no version as new active there: being
    superseded is the same blockage (ticket 04)."""
    pubs = proposed(reader, series, package)
    if any(p.status in ACTIVE and newer(p.version, version) for p in pubs):
        return None
    deleted = [p for p in pubs if p.status == "Deleted" and newer(p.version, version)]
    if not deleted:
        return None
    newest = max((p.version for p in deleted), key=VersionKey)
    last = max((p for p in deleted if p.version == newest), key=lambda p: p.ended or p.created)
    version = newest
    removal = f'Removal comment: "{last.removal_comment}".' if last.removal_comment else ""
    return Evidence(
        "Invalid",
        texts.render(
            "close_deleted",
            source=package,
            version=version,
            series=series,
            who=f"~{last.removed_by}" if last.removed_by else "an archive admin",
            date=date(last.ended) if last.ended else "an unknown date",
            removal=removal,
        ).replace(" \n", "\n"),
    )


def fixed(fact: str, *links: str) -> Evidence:
    return Evidence("Fix Released", texts.render("close_fixed", fact=fact, links="\n".join(links)))


def newest_active(reader: Reader, series: str, package: str, version: str) -> str | None:
    """The newest version in -proposed, if it is ``version`` or later."""
    versions = [
        p.version
        for p in proposed(reader, series, package)
        if p.status in ACTIVE and newer(p.version, version)
    ]
    if not versions:
        return None
    return max(versions, key=VersionKey)


class VersionKey:
    def __init__(self, version: str) -> None:
        self.version = version

    def __lt__(self, other: VersionKey) -> bool:
        return version_compare(self.version, other.version) < 0


#: The latest stored filing condition of (source, case, blockage start),
#: in any run: ``Store.latest_condition``.
LatestCondition = Callable[[str, str, datetime.datetime, str | None], BaseModel | None]


def no_latest(
    source: str, case: str, start: datetime.datetime, subject: str | None
) -> BaseModel | None:
    return None


@dataclass(frozen=True)
class FixContext:
    reader: Reader
    series: str
    view: RunView
    own: OwnBugRow
    task: OwnTaskRow
    latest: LatestCondition = no_latest

    def latest_condition(self) -> BaseModel | None:
        """The task's package's latest stored condition in its blockage."""
        start = self.task.blockage_start
        if start is None:
            return None
        key = self.own.key
        return self.latest(self.task.package, key.case, start, key.stored_subject)


def closed(status: str | None) -> bool:
    """A task status read back that is closed."""
    return status is not None and status not in OPEN_STATUSES


#: Where a met relation is: built, in either pocket of the series.
MET = ("release", "proposed")


def met(index: ArchiveIndex, relation: str) -> bool:
    """Every clause of ``relation`` met in the index, built."""
    found = index.resolve(relation)
    return bool(found) and all(r.where in MET for r in found)


def built_on(reader: Reader, source: str, version: str, architecture: str) -> bool:
    """The build that counts on ``architecture`` (the newest series'
    record) succeeded."""
    chosen = builds.selected(reader.source_builds(source, version, [architecture]))
    record = chosen.get(architecture)
    return record is not None and record.state == builds.SUCCESS_STATE


def ever_built_on(reader: Reader, source: str, version: str, architecture: str) -> bool:
    """Any build record of the version on ``architecture`` succeeded, in any
    series: a success behind a later failure was still a build."""
    return any(
        r.architecture == architecture and r.state == builds.SUCCESS_STATE
        for r in reader.source_builds(source, version)
    )


def binary_sources(reader: Reader, series: str, binary: str) -> set[str]:
    """The sources publishing ``binary`` in ``series``."""
    return {p.source for p in reader.series_binary_publications(series, binary)}
