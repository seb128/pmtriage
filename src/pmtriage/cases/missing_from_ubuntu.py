"""Case ``missing-from-ubuntu``: the package needs something that exists in
neither the release pocket nor -proposed, on any architecture of the
series (tickets 01, 13).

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
installable). On a partial architecture, a source in -proposed not yet
built there is building only with a build record there.

A relation missing on a partial architecture and met by a built binary
of another is allowlist needed's (slice 13b): not matched here. Another
missing on its architecture but in an index of another is not built there
(``dependency-not-built``, report-only: a restriction or a failed build on
a full architecture, or a source in -proposed built nowhere yet); missing
from Ubuntu files only for what no index holds.
"""

from __future__ import annotations

from typing import Literal

from .. import tags
from ..archive import PARTIAL_ARCHITECTURES, ArchiveLookupFailedError, BuiltHere, Resolution
from ..builds import DEPENDENCY_WAIT_STATE, BuildFacts, BuildsReadFailed, selected
from ..facts import PackageFacts
from ..fix_evidence import SOURCE_URL, Evidence, FixContext, fixed, met
from ..lp_read import LookupFailedError, Reader
from ..model import Model
from ..proposals import FileBugProposal
from ..teams import TeamMapping
from ..texts import missing_from_ubuntu as text
from . import Condition, ReadLog, RuleResult, SharedKeyHeld, described
from .ftbfs import assignment, who

#: The failed lookup of an architecture's archive indexes (``summary``).
ARCHIVE_INDEX_LOOKUP = "archive-index"


def archive_index_lookup(exc: ArchiveLookupFailedError) -> str:
    """The failed lookup a case row records: ``archive-index:<arch>``, so a
    run that never recorded its own count (a crash) still counts each
    architecture once (``summary``)."""
    if exc.architecture is None:
        return ARCHIVE_INDEX_LOOKUP
    return f"{ARCHIVE_INDEX_LOOKUP}:{exc.architecture}"


def is_archive_index_lookup(name: str) -> bool:
    return name == ARCHIVE_INDEX_LOOKUP or name.startswith(f"{ARCHIVE_INDEX_LOOKUP}:")


#: A dependency's build records, on a partial architecture (ticket 13).
DEPENDENCY_BUILDS_LOOKUP = "dependency-builds"
#: The series' architectures, for "built on another architecture".
SERIES_ARCHITECTURES_LOOKUP = "series-architectures"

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


def dependency_waits(builds: BuildFacts) -> list[tuple[str, str]]:
    """(architecture, unmet build-dependencies) of each missing
    architecture in a dependency wait, from the record that counts there."""
    missing = {m.architecture for m in builds.missing if m.state == "dependency-wait"}
    return sorted(
        (a, r.dependencies)
        for a, r in selected(builds.candidate).items()
        if a in missing and r.state == DEPENDENCY_WAIT_STATE and r.dependencies
    )


def evaluate(
    facts: PackageFacts,
    reader: Reader,
    *,
    series: str,
    read_log: ReadLog | None = None,
    team_mapping: TeamMapping | None = None,
    shared_key_held: SharedKeyHeld | None = None,
) -> list[RuleResult]:
    """One result: the case decides the package as a whole."""
    result = _evaluate(facts, reader, series=series, read_log=read_log, team_mapping=team_mapping)
    return described([result], MissingFromUbuntuCondition, text.blocker)


def _evaluate(
    facts: PackageFacts,
    reader: Reader,
    *,
    series: str,
    read_log: ReadLog | None = None,
    team_mapping: TeamMapping | None = None,
) -> RuleResult:
    """``read_log`` is unused: this case reads no build log."""
    builds = facts.builds
    if isinstance(builds, BuildsReadFailed):
        # Counted once, on the package's build facts.
        return RuleResult(
            case=CASE, status="lookup-failed", detail=f"{builds.failed_lookup} not read"
        )
    lines = facts.unsatisfiable or []
    waits = dependency_waits(builds) if builds is not None else []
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
        resolved = [
            (
                n,
                reader.archive_index(n.architecture).resolve(
                    n.relations, built_here(reader, n.architecture, series)
                ),
            )
            for n in needs
        ]
    except LookupFailedError as exc:
        return _lookup_failed(exc, DEPENDENCY_BUILDS_LOOKUP)
    unconfirmed = [
        f"{r.relation} ({n.architecture})"
        for n, found in resolved
        for r in found
        if r.where == "unresolved"
    ] + unconfirmed

    missing = [(n, r.relation) for n, found in resolved for r in found if r.where == "missing"]
    try:
        elsewhere = _built_elsewhere(reader, missing)
        handed = _allowlist_needed(reader, elsewhere, facts.source)
    except LookupFailedError as exc:
        return _lookup_failed(exc, SERIES_ARCHITECTURES_LOOKUP)
    unmet = [
        Unmet(
            architecture=n.architecture,
            path=n.path,
            binary=n.binary,
            relation=relation,
            quoted=n.quoted,
            depends=n.relations if n.path == "runtime" else None,
        )
        for n, relation in missing
        if (n.architecture, relation) not in elsewhere
    ]
    not_built_on = _not_built_on(elsewhere - handed)
    not_built = _not_built(not_built_on)
    # Still blocking whatever this case decides (journal #31): what is
    # built on another architecture only, and what waits in -proposed.
    waiting = _waiting(resolved, items)
    aside = text.not_built_blockers(not_built_on)
    if waiting:
        aside.append(text.waiting_blocker(waiting))
    if not unmet:
        if not_built:
            return RuleResult(
                case=CASE, status="dependency-not-built", detail=not_built, set_aside=aside
            )
        if handed:
            # Allowlist needed's, whatever the other relations (ticket 13,
            # amendment point 8); a wait is still named on its bug.
            return RuleResult(case=CASE, status="not-matched", set_aside=aside)
        return _nothing_to_file(resolved, unconfirmed, items, series)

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
    if not_built:
        detail += f"; {not_built}"
    if unconfirmed:
        # Filed on what is confirmed; the rest is named (review of slice 12).
        detail += f"; not confirmed: {', '.join(unconfirmed)}"
    return RuleResult(
        case=CASE,
        status="matched",
        detail=detail,
        condition=condition,
        proposal=proposal,
        set_aside=aside,
    )


def built_here(reader: Reader, architecture: str, series: str) -> BuiltHere | None:
    """On a partial architecture, a source in -proposed not yet built there
    is about to build only if it has a build record there, in ``series``
    (ticket 13, amendment point 6); elsewhere its Architecture field says
    so."""
    if architecture not in PARTIAL_ARCHITECTURES:
        return None

    def recorded(source: str, version: str) -> bool:
        records = reader.source_builds(source, version, [architecture])
        return any(r.architecture == architecture and r.series == series for r in records)

    return recorded


def _lookup_failed(exc: LookupFailedError, other: str) -> RuleResult:
    """A failed archive index is counted once per architecture, on the run
    (``summary.RUN_LOOKUPS``); ``other`` names any other failed read."""
    name = archive_index_lookup(exc) if isinstance(exc, ArchiveLookupFailedError) else other
    return RuleResult(case=CASE, status="lookup-failed", detail=str(exc), failed_lookups=[name])


def _built_elsewhere(reader: Reader, missing: list[tuple[_Need, str]]) -> set[tuple[str, str]]:
    """(architecture, relation) of each relation missing on its
    architecture that some index of the series holds (ticket 13): not
    missing from Ubuntu, not built there. Every architecture is loaded
    for the check, its own included without the build-record check: a
    source in -proposed that will not build there is still in Ubuntu."""
    if not missing:
        return set()
    architectures = sorted(
        set(reader.series_architectures()) | {n.architecture for n, _ in missing}
    )
    return {
        (n.architecture, relation)
        for n, relation in missing
        if any(
            r.where in ("release", "proposed", "proposed-source")
            for a in architectures
            for r in reader.archive_index(a).resolve(relation)
        )
    }


def _allowlist_needed(
    reader: Reader, elsewhere: set[tuple[str, str]], source: str
) -> set[tuple[str, str]]:
    """The relations of ``elsewhere`` allowlist needed handles: missing on
    a partial architecture and met by a built binary of another one, in
    the release pocket or -proposed (ticket 13, test 2), not of ``source``
    itself: its own binaries are its own build's business."""
    partial = [(a, r) for a, r in elsewhere if a in PARTIAL_ARCHITECTURES]
    if not partial:
        return set()
    others = reader.series_architectures()
    return {
        (a, relation)
        for a, relation in partial
        if any(
            p.source != source
            for o in others
            if o != a
            for p in reader.archive_index(o).providers(relation)
        )
    }


def _not_built_on(elsewhere: set[tuple[str, str]]) -> dict[str, list[str]]:
    """The relations built on another architecture only, by architecture."""
    on: dict[str, list[str]] = {}
    for architecture, relation in sorted(elsewhere):
        on.setdefault(architecture, []).append(relation)
    return on


def _not_built(on: dict[str, list[str]]) -> str | None:
    """ "dependency not built on <arch>: <relations>", per architecture."""
    if not on:
        return None
    return "; ".join(
        f"dependency not built on {a}: {', '.join(relations)}" for a, relations in on.items()
    )


def _unmet_by_relation(condition: MissingFromUbuntuCondition) -> str:
    """Each unmet relation once, with the architectures it is unmet on."""
    on: dict[str, list[str]] = {}
    for u in condition.unmet:
        arches = on.setdefault(u.relation, [])
        if u.architecture not in arches:
            arches.append(u.architecture)
    return ", ".join(f"{rel} ({', '.join(arches)})" for rel, arches in on.items())


def _waiting(resolved: list[tuple[_Need, list[Resolution]]], items: list[str]) -> list[str]:
    """What it needs that is in -proposed, britney's own items included."""
    return sorted(
        {
            r.relation
            for _, found in resolved
            for r in found
            if r.where in ("proposed", "proposed-source")
        }
        | set(items)
    )


def _nothing_to_file(
    resolved: list[tuple[_Need, list[Resolution]]],
    unconfirmed: list[str],
    items: list[str],
    series: str,
) -> RuleResult:
    """Every relation judged is met. Britney's own items (``blocked-by``)
    are in -proposed by definition."""
    if unconfirmed:
        return RuleResult(
            case=CASE, status="not-confirmed", detail=f"not confirmed: {', '.join(unconfirmed)}"
        )
    waiting = _waiting(resolved, items)
    if waiting:
        return RuleResult(
            case=CASE,
            status="waiting-in-proposed",
            detail=f"waiting on {', '.join(waiting)} in -proposed",
            blocker=text.waiting_blocker(waiting),
        )
    if any(found for _, found in resolved):
        return RuleResult(
            case=CASE,
            status="dependency-present",
            detail="every dependency is in the release pocket; one is not installable",
            blocker=text.present_blocker(series),
        )
    # Only architecture-is-* names: dropped architecture's.
    return RuleResult(case=CASE, status="not-matched")


def fix_evidence(c: FixContext) -> Evidence | None:
    """Every relation nothing met is now met in the index (ticket 04)."""
    condition = c.own.condition
    if not isinstance(condition, MissingFromUbuntuCondition):
        return None
    if not all(met(c.reader.archive_index(u.architecture), u.relation) for u in condition.unmet):
        return None
    now_met = ", ".join(f"{u.relation} on {u.architecture}" for u in condition.unmet)
    return fixed(
        f"What {c.task.package} needs is now in {c.series} or {c.series}-proposed: {now_met}.",
        SOURCE_URL.format(c.task.package, condition.new_version),
    )
