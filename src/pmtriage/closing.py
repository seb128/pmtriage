"""Closing pmtriage's own bugs (ticket 04; slice 17).

Each run, after the packages, every open task of every own bug is checked
for fix evidence, read from publication records and never from the
package leaving the excuses:

- for every case, the package's version (the one the task was filed or
  added for, or a later one) migrated: Fix Released; the filed version
  deleted from -proposed with nothing as new there: Invalid, citing the
  deletion record;
- then each case's own evidence (``CASE_EVIDENCE``);
- allowlist needed's dependency task (ticket 13): Fix Released once a
  version meeting the need built on the partial architecture; Invalid,
  "no longer needed", once every blocked task is closed and it never was.

Closing has no wait. A task pmtriage closed and a person reopened is never
closed again (the summary shows the evidence); a task a person closed, a
bug whose case tag was removed, and a MIR's own task are left alone. With
no evidence, the task stays open: ``still-holds`` while the case matches,
``condition-gone`` once it does not.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Set
from dataclasses import dataclass, field

from debian.debian_support import version_compare
from pydantic import BaseModel

from . import builds, texts
from .cases.allowlist_needed import AllowlistNeededCondition
from .cases.dropped_architecture import ROWS as DROPPED_ROWS
from .cases.dropped_architecture import DroppedArchitectureCondition
from .cases.ftbfs import FtbfsCondition
from .cases.leftover_binary import LeftoverCondition
from .cases.mir_requirement import MirRequirementCondition
from .cases.missing_from_ubuntu import MissingFromUbuntuCondition
from .facts import PackageFacts
from .lp_read import OPEN_STATUSES, LookupFailedError, Reader, SourcePublication
from .model import Answer, Outcome
from .proposals import CloseBugProposal
from .store import CloseOutcome, CloseStatus, OwnBugRow, OwnTaskRow, Store
from .writer import Writer

#: The name a failed read for fix evidence is counted under.
CLOSE_EVIDENCE_LOOKUP = "close-evidence"

#: The name an own bug whose read-back failed this run is counted under:
#: ``own_bugs.OWN_BUG_LOOKUP`` counts it already, so a close check records
#: it but the run does not count it twice.
OWN_BUG_UNREAD = "own-bug"

_ACTIVE = ("Pending", "Published")

_SOURCE_URL = "https://launchpad.net/ubuntu/+source/{}/{}"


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


@dataclass
class RunView:
    """What this run found about the packages it evaluated."""

    #: The facts of each package evaluated, by source.
    facts: dict[str, PackageFacts] = field(default_factory=dict)
    #: Each case's results, by (source, case).
    results: dict[tuple[str, str], list[Result]] = field(default_factory=dict)

    def add(self, source: str, case: str, result: Result) -> None:
        self.results.setdefault((source, case), []).append(result)


def _newer(version: str, than: str) -> bool:
    """``version`` is ``than`` or later."""
    return version_compare(version, than) >= 0


def _date(when: datetime.datetime) -> str:
    return when.strftime("%Y-%m-%d")


def _migrated(reader: Reader, series: str, package: str, version: str) -> Evidence | None:
    """The version, or a later one, published in the release pocket."""
    pubs = [
        p
        for p in reader.release_source_publications(package)
        if p.series == series and _newer(p.version, version)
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
            date=_date(first.created),
            filed_version=version,
        ),
    )


def _proposed(reader: Reader, series: str, package: str) -> list[SourcePublication]:
    return [p for p in reader.proposed_source_publications(package) if p.series == series]


def _deleted(reader: Reader, series: str, package: str, version: str) -> Evidence | None:
    """The version deleted from -proposed, with no version as new active
    there: being superseded is the same blockage (ticket 04)."""
    pubs = _proposed(reader, series, package)
    deleted = [p for p in pubs if p.version == version and p.status == "Deleted"]
    if not deleted or any(p.status in _ACTIVE and _newer(p.version, version) for p in pubs):
        return None
    last = max(deleted, key=lambda p: p.ended or p.created)
    removal = f'Removal comment: "{last.removal_comment}".' if last.removal_comment else ""
    return Evidence(
        "Invalid",
        texts.render(
            "close_deleted",
            source=package,
            version=version,
            series=series,
            who=f"~{last.removed_by}" if last.removed_by else "an archive admin",
            date=_date(last.ended) if last.ended else "an unknown date",
            removal=removal,
        ).replace(" \n", "\n"),
    )


def _fixed(fact: str, *links: str) -> Evidence:
    return Evidence("Fix Released", texts.render("close_fixed", fact=fact, links="\n".join(links)))


def _newest_active(reader: Reader, series: str, package: str, version: str) -> str | None:
    """The newest version in -proposed, if it is ``version`` or later."""
    versions = [
        p.version
        for p in _proposed(reader, series, package)
        if p.status in _ACTIVE and _newer(p.version, version)
    ]
    if not versions:
        return None
    return max(versions, key=_VersionKey)


class _VersionKey:
    def __init__(self, version: str) -> None:
        self.version = version

    def __lt__(self, other: _VersionKey) -> bool:
        return version_compare(self.version, other.version) < 0


@dataclass(frozen=True)
class _Context:
    reader: Reader
    series: str
    view: RunView
    own: OwnBugRow
    task: OwnTaskRow


def _ftbfs(c: _Context) -> Evidence | None:
    """A version at least the filed one built on every architecture failing
    in the latest run that matched: this run's, else the filed one's."""
    current = [
        r.condition
        for r in c.view.results.get((c.task.package, c.own.key.case), [])
        if isinstance(r.condition, FtbfsCondition)
    ]
    condition = current[0] if current else c.own.condition
    if not isinstance(condition, FtbfsCondition) or c.task.version is None:
        return None
    archs = condition.architectures()
    version = _newest_active(c.reader, c.series, c.task.package, c.task.version)
    if version is None or not archs:
        return None
    chosen = builds.selected(c.reader.source_builds(c.task.package, version, archs))
    if not all(a in chosen and chosen[a].state == builds.SUCCESS_STATE for a in archs):
        return None
    return _fixed(
        f"{c.task.package} {version} built successfully on {', '.join(archs)}, "
        "the architectures it failed to build on.",
        _SOURCE_URL.format(c.task.package, version),
    )


def _leftover(c: _Context) -> Evidence | None:
    condition = c.own.condition
    if not isinstance(condition, LeftoverCondition):
        return None
    for lo in condition.leftovers:
        pubs = c.reader.proposed_binary_publications(c.series, lo.binary)
        if any(
            p.source == c.task.package
            and p.binary_version == lo.binary_version
            and p.architecture in lo.architectures
            for p in pubs
        ):
            return None
    gone = ", ".join(f"{lo.binary} {lo.binary_version}" for lo in condition.leftovers)
    return _fixed(
        f"The leftover binaries are no longer published in {c.series}-proposed: {gone}.",
        _SOURCE_URL.format(c.task.package, condition.new_version),
    )


def _dropped(c: _Context) -> Evidence | None:
    condition = c.own.condition
    if not isinstance(condition, DroppedArchitectureCondition):
        return None
    for d in condition.dropped:
        for b in d.binaries:
            pubs = c.reader.series_binary_publications(c.series, b.binary)
            if any(
                p.architecture == d.architecture
                and p.binary_version == b.version
                and p.pocket in b.pockets
                for p in pubs
            ):
                return None
    gone = "; ".join(
        f"{d.architecture}: " + ", ".join(f"{b.binary} {b.version}" for b in d.binaries)
        for d in condition.dropped
    )
    return _fixed(
        f"The binaries left on the dropped architectures are no longer published in "
        f"{c.series}: {gone}.",
        _SOURCE_URL.format(c.task.package, condition.new_version),
    )


def _missing(c: _Context) -> Evidence | None:
    condition = c.own.condition
    if not isinstance(condition, MissingFromUbuntuCondition):
        return None
    for u in condition.unmet:
        found = c.reader.archive_index(u.architecture).resolve(u.relation)
        if not found or any(r.where not in ("release", "proposed") for r in found):
            return None
    met = ", ".join(f"{u.relation} on {u.architecture}" for u in condition.unmet)
    return _fixed(
        f"What {c.task.package} needs is now in {c.series} or {c.series}-proposed: {met}.",
        _SOURCE_URL.format(c.task.package, condition.new_version),
    )


#: MIR results with no subject that say the package needs no MIR.
_NO_MIR = (("not-matched", None), ("report-only", "source-in-main"))


def _mir(c: _Context) -> Evidence | None:
    """The package's excuse, still there, no longer lists the dependency
    (ticket 04): this run read it and no result of the case names it."""
    condition = c.own.condition
    facts = c.view.facts.get(c.task.package)
    if not isinstance(condition, MirRequirementCondition) or facts is None:
        return None
    dependency = condition.dependency_source
    for r in c.view.results.get((c.task.package, c.own.key.case), []):
        if r.subject == dependency or (r.subject is None and (r.outcome, r.reason) not in _NO_MIR):
            return None
    return _fixed(
        f"The excuse of {c.task.package} {facts.new_version} no longer lists a dependency "
        f"on {dependency} in universe.",
        f"https://ubuntu-archive-team.ubuntu.com/proposed-migration/update_excuses.html#{c.task.package}",
    )


#: Each case's own fix evidence, for the task of the package it is about.
CASE_EVIDENCE: dict[str, Callable[[_Context], Evidence | None]] = {
    "ftbfs": _ftbfs,
    "leftover-binary": _leftover,
    "dropped-architecture": _dropped,
    "missing-from-ubuntu": _missing,
    "mir-requirement": _mir,
}

#: Cases whose own evidence holds for a joined package's task too (the
#: excuse of the package itself is read); the others' evidence is about
#: the filing package only.
_PER_PACKAGE = {"mir-requirement"}


def _closed(status: str | None) -> bool:
    return status is not None and status not in OPEN_STATUSES


def _dependency(
    c: _Context, statuses: dict[str, str | None], closing: Set[str]
) -> Evidence | None:
    """Allowlist needed's dependency task (ticket 13)."""
    condition = c.own.condition
    if not isinstance(condition, AllowlistNeededCondition):
        return None
    candidate = next((x for x in condition.candidates if x.source == c.task.package), None)
    if candidate is None:
        return None
    arch = condition.architecture
    pubs = c.reader.release_source_publications(c.task.package) + _proposed(
        c.reader, c.series, c.task.package
    )
    versions = sorted(
        {
            p.version
            for p in pubs
            if p.series == c.series
            and p.status in _ACTIVE
            and _newer(p.version, candidate.version)
        },
        key=_VersionKey,
        reverse=True,
    )
    for version in versions:
        chosen = builds.selected(c.reader.source_builds(c.task.package, version, [arch]))
        if arch in chosen and chosen[arch].state == builds.SUCCESS_STATE:
            return _fixed(
                f"{c.task.package} {version} built successfully on {arch}.",
                _SOURCE_URL.format(c.task.package, version),
            )
    blocked = [t for t in c.own.tasks if t.blockage_start is not None]
    if blocked and all(
        t.closed_at is not None or t.package in closing or _closed(statuses.get(t.package))
        for t in blocked
    ):
        return Evidence(
            "Invalid",
            texts.render(
                "close_not_needed",
                dependency=c.task.package,
                architecture=arch,
                blocked=", ".join(t.package for t in blocked),
            ),
        )
    return None


def evidence(
    own: OwnBugRow,
    task: OwnTaskRow,
    *,
    reader: Reader,
    series: str,
    view: RunView,
    statuses: dict[str, str | None],
    closing: Set[str] = frozenset(),
) -> Evidence | None:
    """The fix evidence for one open task, or None. ``statuses``: the bug's
    tasks as read this run; ``closing``: the packages whose task this run
    closes (or would). Raises ``LookupFailedError``."""
    c = _Context(reader, series, view, own, task)
    if task.blockage_start is None:
        if own.key.case == "allowlist-needed":
            return _dependency(c, statuses, closing)
        return None  # a MIR's own task: the MIR team's to close
    if task.version is None:
        return None
    found = _migrated(reader, series, task.package, task.version) or _deleted(
        reader, series, task.package, task.version
    )
    if found is not None:
        return found
    if task.package != own.key.source and own.key.case not in _PER_PACKAGE:
        return None
    check = CASE_EVIDENCE.get(own.key.case)
    return None if check is None else check(c)


def _holds(own: OwnBugRow, task: OwnTaskRow, view: RunView, open_blocked: bool) -> bool:
    """Whether the case still matches what the task is for, this run."""
    if task.blockage_start is None:
        return open_blocked
    subject = own.key.shared or own.key.declined
    for r in view.results.get((task.package, own.key.case), []):
        if r.outcome == "not-matched":
            continue
        if subject is None or r.subject is None or r.subject in (subject, f"declined {subject}"):
            return True
    return False


def policy_row(own: OwnBugRow) -> str:
    """The policy row a close of ``own`` is decided by: the case's, or for
    dropped architecture its variant's (build plan, decision 1)."""
    condition = own.condition
    if isinstance(condition, DroppedArchitectureCondition) and condition.dropped:
        return DROPPED_ROWS[condition.dropped[0].variant]
    return own.key.case


def check(
    *,
    store: Store,
    reader: Reader,
    writer: Writer,
    run_id: int,
    series: str,
    view: RunView,
    packages: list[str] | None,
    now: Callable[[], datetime.datetime],
) -> int:
    """Check every open task of every own bug, close what has evidence as
    the policy allows, record each check; return the closes written.
    ``packages``: a partial run checks only the bugs with a task on them."""
    written = 0
    for own in store.own_bugs():
        if own.management_ended:
            continue  # listed with the read-back; pmtriage writes nothing more
        if packages and not any(t.package in packages for t in own.tasks):
            continue
        seen = store.last_read(own.id)
        if seen is None or seen.run_id != run_id:
            # The read-back failed this run: nothing is known of the bug.
            for task in own.tasks:
                if task.closed_at is None:
                    _record(
                        store, run_id, task, "lookup-failed", None, None, [OWN_BUG_UNREAD], now
                    )
            continue
        statuses = seen.tasks
        closing: set[str] = set()
        # Blocked tasks first: the dependency's task depends on them.
        for task in sorted(own.tasks, key=lambda t: t.blockage_start is None):
            status = statuses.get(task.package)
            if status is None or _closed(status):
                continue  # gone, or closed (by a person, or by pmtriage)
            if task.closed_at is not None and not task.human_reopened:
                continue  # read back before observe set the flag: not expected
            try:
                found = evidence(
                    own,
                    task,
                    reader=reader,
                    series=series,
                    view=view,
                    statuses=statuses,
                    closing=closing,
                )
            except LookupFailedError:
                _record(
                    store, run_id, task, "lookup-failed", None, None, [CLOSE_EVIDENCE_LOOKUP], now
                )
                continue
            if found is None:
                if task.blockage_start is None and own.key.case != "allowlist-needed":
                    continue  # a MIR's own task: never pmtriage's to close
                open_blocked = any(
                    t.blockage_start is not None
                    and t.package not in closing
                    and not _closed(statuses.get(t.package))
                    for t in own.tasks
                )
                holds = _holds(own, task, view, open_blocked)
                _record(
                    store,
                    run_id,
                    task,
                    "still-holds" if holds else "condition-gone",
                    None,
                    None,
                    [],
                    now,
                )
                continue
            if task.human_reopened:
                # Never closed again; the evidence is listed (ticket 04).
                _record(store, run_id, task, "report-only", "human-reopened", found, [], now)
                continue
            proposal = CloseBugProposal(
                bug=own.bug,
                target=f"ubuntu/+source/{task.package}",
                status=found.status,
                comment=found.comment,
            )
            decision = writer.close_bug(policy_row(own), proposal, run_id=run_id)
            outcome: CloseOutcome = "report-only"
            if decision.outcome == "closed" or decision.outcome == "would-close":
                outcome = decision.outcome
                closing.add(task.package)
                written += decision.outcome == "closed"
            elif decision.outcome == "lookup-failed":
                outcome = "lookup-failed"
            answered: Answer | None = None
            if decision.response is not None:
                answered = "yes" if decision.response.assessment == "right" else "no"
            _record(
                store,
                run_id,
                task,
                outcome,
                decision.reason,
                found,
                [decision.failed_lookup] if decision.failed_lookup else [],
                now,
                answered=answered,
            )
    return written


def _record(
    store: Store,
    run_id: int,
    task: OwnTaskRow,
    outcome: CloseOutcome,
    reason: str | None,
    found: Evidence | None,
    failed: list[str],
    now: Callable[[], datetime.datetime],
    *,
    answered: Answer | None = None,
) -> None:
    store.add_close_evaluation(
        run_id,
        task.id,
        outcome=outcome,
        reason=reason,
        status=found.status if found else None,
        comment=found.comment if found else None,
        failed_lookups=failed,
        created_at=now(),
        answered=answered,
    )
