"""Case ``missing-from-ubuntu``: the package needs something that exists in
neither the release pocket nor -proposed (ticket 01).

Two paths, both facts (ticket 02):

- *runtime*: an "<binary>/<arch> has unsatisfiable dependency" excuse
  line. Britney does not name the dependency, so the binary's own
  Pre-Depends and Depends are read from the -proposed index of that
  architecture;
- *build*: a dependency wait on an architecture britney reports missing,
  with Launchpad's text of the unmet build-dependencies.

Each relation is resolved by "is it in Ubuntu" (``Reader.archive_index``),
Provides, versions and Multi-Arch included. ``architecture-is-*`` names are dropped architecture's
(slice 9). Nothing is filed when every relation is met: in -proposed
(``waiting-in-proposed``, to migrate together or still building) or in the
release pocket (``dependency-present``, a dependency itself not
installable).
"""

from __future__ import annotations

from typing import Literal

from .. import tags
from ..archive import Resolution
from ..builds import DEPENDENCY_WAIT_STATE, BuildFacts, BuildsReadFailed, selected
from ..facts import PackageFacts
from ..lp_read import LookupFailedError, Reader
from ..model import Model
from ..proposals import FileBugProposal
from ..texts import missing_from_ubuntu as text
from . import Condition, ReadLog, RuleResult
from .ftbfs import assignment, who

#: The failed lookup of an architecture's archive indexes (``summary``).
ARCHIVE_INDEX_LOOKUP = "archive-index"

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
    architecture in a dependency wait, from the record that counts there."""
    missing = {m.architecture for m in builds.missing if m.state == "dependency-wait"}
    return sorted(
        (a, r.dependencies)
        for a, r in selected(builds.candidate).items()
        if a in missing and r.state == DEPENDENCY_WAIT_STATE and r.dependencies
    )


def evaluate(
    facts: PackageFacts, reader: Reader, *, series: str, read_log: ReadLog | None = None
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
    # ``blocked-by`` only: ``migrate-after`` is an order, and the sources
    # carrying it alone were blocked by their autopkgtests (run 40).
    items = sorted(set(facts.blocked_by or []))
    if not lines and not waits and not items:
        return RuleResult(case=CASE, status="not-matched")

    needs: list[_Need] = []
    #: What could not be judged: a binary not in -proposed, a relation on
    #: another architecture.
    unconfirmed: list[str] = []
    try:
        for u in lines:
            depends = reader.archive_index(u.architecture).depends(
                u.binary, facts.source, facts.new_version
            )
            if depends is None:
                unconfirmed.append(f"{u.binary}/{u.architecture} not in -proposed")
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
        resolved = [(n, reader.archive_index(n.architecture).resolve(n.relations)) for n in needs]
    except LookupFailedError as exc:
        # Counted once per architecture, on the run (summary.RUN_LOOKUPS).
        return RuleResult(
            case=CASE,
            status="lookup-failed",
            detail=str(exc),
            failed_lookups=[ARCHIVE_INDEX_LOOKUP],
        )
    unconfirmed = [
        f"{r.relation} ({n.architecture})"
        for n, found in resolved
        for r in found
        if r.where == "unresolved"
    ] + unconfirmed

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
        return _nothing_to_file(resolved, unconfirmed, items)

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
    detail = f"not in Ubuntu: {_unmet_by_relation(condition)}; {who(assignee, subscribers)}"
    if unconfirmed:
        # Filed on what is confirmed; the rest is named (review of slice 12).
        detail += f"; not confirmed: {', '.join(unconfirmed)}"
    return RuleResult(
        case=CASE, status="matched", detail=detail, condition=condition, proposal=proposal
    )


def _unmet_by_relation(condition: MissingFromUbuntuCondition) -> str:
    """Each unmet relation once, with the architectures it is unmet on."""
    on: dict[str, list[str]] = {}
    for u in condition.unmet:
        arches = on.setdefault(u.relation, [])
        if u.architecture not in arches:
            arches.append(u.architecture)
    return ", ".join(f"{rel} ({', '.join(arches)})" for rel, arches in on.items())


def _nothing_to_file(
    resolved: list[tuple[_Need, list[Resolution]]], unconfirmed: list[str], items: list[str]
) -> RuleResult:
    """Every relation judged is met. Britney's own items (``blocked-by``)
    are in -proposed by definition."""
    if unconfirmed:
        return RuleResult(
            case=CASE, status="not-confirmed", detail=f"not confirmed: {', '.join(unconfirmed)}"
        )
    waiting = sorted(
        {
            r.relation
            for _, found in resolved
            for r in found
            if r.where in ("proposed", "proposed-source")
        }
        | set(items)
    )
    if waiting:
        return RuleResult(
            case=CASE,
            status="waiting-in-proposed",
            detail=f"waiting on {', '.join(waiting)} in -proposed",
        )
    if any(found for _, found in resolved):
        return RuleResult(
            case=CASE,
            status="dependency-present",
            detail="every dependency is in the release pocket; one is not installable",
        )
    # Only architecture-is-* names: dropped architecture's.
    return RuleResult(case=CASE, status="not-matched")
