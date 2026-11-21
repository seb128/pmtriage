"""Case ``missing-from-ubuntu``: the package needs something that exists in
neither the release pocket nor -proposed (ticket 01).

Two paths, both facts (ticket 02):

- *runtime*: an "<binary>/<arch> has unsatisfiable dependency" excuse
  line. Britney does not name the dependency, so the binary's own
  Pre-Depends and Depends are read from the -proposed index of that
  architecture;
- *build*: a dependency wait on an architecture britney reports missing,
  with Launchpad's text of the unmet build-dependencies.

Each relation is resolved by "is it in Ubuntu" (``archive``), Provides and
versions included. ``architecture-is-*`` names are dropped architecture's
(slice 9). Nothing is filed when every relation is met: in -proposed
(``waiting-in-proposed``, to migrate together or still building) or in the
release pocket (``dependency-present``, a dependency itself not
installable).
"""

from __future__ import annotations

from typing import Literal

from .. import tags
from ..archive import ArchiveLookupFailedError, Resolution
from ..builds import DEPENDENCY_WAIT_STATE, BuildFacts, BuildsReadFailed
from ..facts import PackageFacts
from ..lp_read import LookupFailedError, Reader
from ..model import Model
from ..proposals import FileBugProposal
from ..texts import missing_from_ubuntu as text
from . import Archive, Condition, ReadLog, RuleResult
from .ftbfs import assignment, who

CASE = "missing-from-ubuntu"


class Unmet(Model):
    """One relation nothing in Ubuntu meets, on one architecture."""

    architecture: str
    path: Literal["runtime", "build"]
    #: The binary whose Depends it is (runtime); None for a build-dependency.
    binary: str | None
    #: The clause nothing meets, alternatives included.
    relation: str
    #: What shows the need: the excuse line, or the dependency-wait text.
    quoted: str
    #: The binary's Pre-Depends and Depends (runtime only).
    depends: str | None = None


class MissingFromUbuntuCondition(Condition):
    """The filing condition: the relations nothing in Ubuntu meets."""

    new_version: str
    unmet: list[Unmet]

    def architectures(self) -> list[str]:
        return sorted({u.architecture for u in self.unmet})


class _Need(Model):
    """One set of relations to resolve on one architecture."""

    architecture: str
    path: Literal["runtime", "build"]
    binary: str | None
    quoted: str
    relations: str


def _dependency_waits(builds: BuildFacts) -> list[tuple[str, str]]:
    """(architecture, unmet build-dependencies) of each missing
    architecture in a dependency wait, from the record that counts there
    (the first, newest series first)."""
    waits = []
    missing = {m.architecture for m in builds.missing if m.state == "dependency-wait"}
    seen: set[str] = set()
    for r in builds.candidate:
        if r.architecture in seen:
            continue
        seen.add(r.architecture)
        if r.architecture in missing and r.state == DEPENDENCY_WAIT_STATE and r.dependencies:
            waits.append((r.architecture, r.dependencies))
    return sorted(waits)


def evaluate(
    facts: PackageFacts,
    reader: Reader,
    *,
    series: str,
    read_log: ReadLog | None = None,
    archive: Archive,
) -> RuleResult:
    """``read_log`` is unused: this case reads no build log."""
    builds = facts.builds
    if isinstance(builds, BuildsReadFailed):
        # Counted once, on the package's build facts.
        return RuleResult(
            case=CASE, status="lookup-failed", detail=f"{builds.failed_lookup} not read"
        )
    lines = facts.unsatisfiable or []
    waits = _dependency_waits(builds) if builds is not None else []
    if not lines and not waits:
        return RuleResult(case=CASE, status="not-matched")

    needs: list[_Need] = []
    unknown: list[str] = []
    try:
        for u in lines:
            depends = archive.index(u.architecture).depends(
                u.binary, facts.source, facts.new_version
            )
            if depends is None:
                unknown.append(f"{u.binary}/{u.architecture}")
                continue
            needs.append(
                _Need(
                    architecture=u.architecture,
                    path="runtime",
                    binary=u.binary,
                    quoted=f"{u.binary}/{u.architecture} has unsatisfiable dependency",
                    relations=depends,
                )
            )
        needs += [
            _Need(architecture=a, path="build", binary=None, quoted=deps, relations=deps)
            for a, deps in waits
        ]
        resolved = [(n, archive.index(n.architecture).resolve(n.relations)) for n in needs]
    except ArchiveLookupFailedError as exc:
        return RuleResult(
            case=CASE, status="lookup-failed", detail=str(exc), failed_lookups=["archive-index"]
        )

    unmet = [
        Unmet(
            architecture=n.architecture,
            path=n.path,
            binary=n.binary,
            relation=r.relation,
            quoted=n.quoted,
            depends=n.relations if n.path == "runtime" else None,
        )
        for n, found in resolved
        for r in found
        if r.where == "missing"
    ]
    if not unmet:
        return _nothing_to_file(resolved, unknown)

    condition = MissingFromUbuntuCondition(new_version=facts.new_version, unmet=unmet)
    try:
        upload = reader.upload(facts.source, facts.new_version)
    except LookupFailedError as exc:
        return RuleResult(
            case=CASE, status="lookup-failed", detail=str(exc), failed_lookups=["upload"]
        )
    assignee, subscribers = assignment(upload)
    proposal = FileBugProposal(
        target=f"ubuntu/+source/{facts.source}",
        title=text.title(facts, condition),
        body=text.body(facts, series, condition, upload),
        tags=tags.for_case(CASE, series),
        subscribers=subscribers,
        assignee=assignee,
    )
    return RuleResult(
        case=CASE,
        status="matched",
        detail=f"not in Ubuntu: {_said(condition)}; {who(assignee, subscribers)}",
        condition=condition,
        proposal=proposal,
    )


def _said(condition: MissingFromUbuntuCondition) -> str:
    """Each unmet relation once, with its architectures."""
    on: dict[str, list[str]] = {}
    for u in condition.unmet:
        arches = on.setdefault(u.relation, [])
        if u.architecture not in arches:
            arches.append(u.architecture)
    return ", ".join(f"{rel} ({', '.join(arches)})" for rel, arches in on.items())


def _nothing_to_file(
    resolved: list[tuple[_Need, list[Resolution]]], unknown: list[str]
) -> RuleResult:
    if unknown:
        return RuleResult(
            case=CASE,
            status="not-confirmed",
            detail=f"not published in -proposed: {', '.join(unknown)}",
        )
    waiting = {
        r.relation
        for _, found in resolved
        for r in found
        if r.where in ("proposed", "proposed-source")
    }
    if waiting:
        return RuleResult(
            case=CASE,
            status="waiting-in-proposed",
            detail=f"waiting on {', '.join(sorted(waiting))} in -proposed",
        )
    if any(found for _, found in resolved):
        return RuleResult(
            case=CASE,
            status="dependency-present",
            detail="every dependency is in the release pocket; one is not installable",
        )
    # Only architecture-is-* names: dropped architecture's.
    return RuleResult(case=CASE, status="not-matched")
