"""Case ``mir-requirement``: a binary of this package in main depends on a
binary in universe (tickets 01, 04, 05; slice 13).

Facts only (ticket 02): the excuse's "<binary>/<arch> in main cannot
depend on <dependency> in universe" lines, each universe binary's source
from its publications, and that source's component. A MIR reviews a
source, so there is one proposal per dependency source, whatever the
number of binaries and architectures.
"""

from __future__ import annotations

from .. import tags
from ..facts import ComponentMismatch, PackageFacts
from ..fix_evidence import Evidence, FixContext, binary_sources, fixed
from ..lp_read import OPEN_STATUSES, Bug, LookupFailedError, Reader
from ..proposals import FileBugProposal, TaskProposal, UpdateOtherProposal, UpdateOwnProposal
from ..teams import TeamMapping
from ..texts import mir_requirement as text
from . import Condition, ReadLog, RuleResult, SharedKeyHeld, described

CASE = "mir-requirement"

#: The team that reviews MIRs, subscribed so the bug shows on its reports.
MIR_TEAM = "ubuntu-mir"

#: The failed read of a universe binary's publications.
DEPENDENCY_SOURCE_LOOKUP = "dependency-source"
#: The failed read of a dependency source's component.
DEPENDENCY_COMPONENT_LOOKUP = "dependency-component"
#: The failed search for open bugs on the dependency's source.
MIR_SEARCH_LOOKUP = "mir-search"
#: The failed read of a bug the search found.
MIR_BUG_LOOKUP = "mir-bug"

#: The reason when a MIR bug already has the package's open task.
COVERED_REASON = "mir-bug"

#: How the MIR team titles its bugs, case ignored.
MIR_TITLE = "[mir]"


def is_mir_title(title: str) -> bool:
    return title.lstrip().casefold().startswith(MIR_TITLE)


class MirRequirementCondition(Condition):
    """The filing condition: the package's binaries in main that depend on
    binaries of one universe source."""

    dependency_source: str
    needs: list[ComponentMismatch]

    def architectures(self) -> list[str]:
        return sorted({a for n in self.needs for a in n.architectures})

    def shared_key(self) -> str:
        """One MIR bug per dependency source (ticket 01)."""
        return self.dependency_source


def evaluate(
    facts: PackageFacts,
    reader: Reader,
    *,
    series: str,
    read_log: ReadLog | None = None,
    team_mapping: TeamMapping | None = None,
    shared_key_held: SharedKeyHeld | None = None,
) -> list[RuleResult]:
    """One result per dependency source needing a MIR, in source order
    (slice 13a), each with its own bug; one result when the package as a
    whole decides (nothing needed, partial evidence, all in main, a failed
    read). ``read_log`` is unused: this case reads no build log."""
    decided = _sources(facts, reader, series=series)
    if isinstance(decided, RuleResult):
        return described([decided], MirRequirementCondition, text.blocker)
    by_source, notes, aside = decided
    results = [
        _for_source(
            facts, reader, series, team_mapping, dependency, dep_needs, notes, shared_key_held
        )
        for dependency, dep_needs in sorted(by_source.items())
    ]
    # The sources in main still block the package: each result's bugs name
    # them as other blockers (journal #31).
    results = [r.model_copy(update={"set_aside": aside}) for r in results]
    return described(results, MirRequirementCondition, text.blocker)


def _sources(
    facts: PackageFacts, reader: Reader, *, series: str
) -> RuleResult | tuple[dict[str, list[ComponentMismatch]], list[str], list[str]]:
    """The dependency sources needing a MIR, with notes and the sources
    in main set aside for every result, or what the package as a whole gets."""
    needs = facts.component_mismatches or []
    if not needs:
        return RuleResult(case=CASE, status="not-matched")
    by_source: dict[str, list[ComponentMismatch]] = {}
    #: Universe binaries whose source is not known for sure.
    unconfirmed: list[str] = []
    try:
        for need in needs:
            sources = sorted(binary_sources(reader, series, need.dependency))
            if len(sources) != 1:
                unconfirmed.append(_unresolved(need.dependency, sources))
                continue
            by_source.setdefault(sources[0], []).append(need)
    except LookupFailedError as exc:
        return _lookup_failed(exc, DEPENDENCY_SOURCE_LOOKUP)
    in_main: list[str] = []
    aside: list[str] = []
    try:
        for source in list(by_source):
            components = reader.source_components(series, source)
            # In main in either pocket: promoted already, its new version
            # perhaps not migrated; no MIR to ask for.
            if "main" in components.values():
                deps = dict.fromkeys(n.dependency for n in by_source.pop(source))
                in_main += [f"{d} ({source})" for d in deps]
                aside.append(text.in_main_blocker(source, list(deps)))
            elif not components:
                # No evidence it is in universe: never a write.
                by_source.pop(source)
                unconfirmed.append(f"{source} (no component)")
    except LookupFailedError as exc:
        return _lookup_failed(exc, DEPENDENCY_COMPONENT_LOOKUP)
    notes = []
    if in_main:
        notes.append(f"in main already: {', '.join(in_main)}")
    if unconfirmed:
        notes.append(f"not confirmed: {', '.join(unconfirmed)}")
    if unconfirmed:
        # Partial evidence never writes, and decides before anything else:
        # an unknown source may be one more needing a MIR, or one in main.
        wanted = [f"needs in main: {', '.join(sorted(by_source))}"] if by_source else []
        # What is confirmed in main still blocks: named on other bugs.
        return RuleResult(
            case=CASE,
            status="not-confirmed",
            detail="; ".join([*wanted, *notes]),
            set_aside=aside,
        )
    if not by_source:
        # A promotion by the archive admins, not a MIR (backlog).
        return RuleResult(
            case=CASE, status="source-in-main", detail="; ".join(notes), set_aside=aside
        )
    return by_source, notes, aside


def _for_source(
    facts: PackageFacts,
    reader: Reader,
    series: str,
    team_mapping: TeamMapping | None,
    dependency: str,
    dep_needs: list[ComponentMismatch],
    notes: list[str],
    shared_key_held: SharedKeyHeld | None = None,
) -> RuleResult:
    """The result for one dependency source: its MIR bugs, then a filing
    or an edit."""
    condition = MirRequirementCondition(
        new_version=facts.new_version, dependency_source=dependency, needs=dep_needs
    )
    try:
        hits = reader.search_bugs(dependency)
    except LookupFailedError as exc:
        return _lookup_failed(exc, MIR_SEARCH_LOOKUP)
    try:
        mir_bugs = sorted(
            (reader.bug(h.id) for h in hits if is_mir_title(h.title)), key=lambda b: b.id
        )
    except LookupFailedError as exc:
        return _lookup_failed(exc, MIR_BUG_LOOKUP)
    # A closed task on pmtriage's own MIR bug is its record's to judge (a
    # close of its own, a person's, or an earlier blockage's to reopen,
    # slice 18a), as when the search misses the bug.
    record = shared_key_held(condition.shared_key() or "") if shared_key_held else None
    own = record.bug if record is not None and record.state == "open" else None
    held = _existing(facts.source, mir_bugs, own)
    if held is not None:
        if held.status == "covered":
            # The condition goes with it: on pmtriage's own MIR bug, a new
            # version or architecture set is an update comment (journal #34).
            return held.model_copy(update={"condition": condition})
        return held.model_copy(update={"blocker": text.blocker(condition)})
    if team_mapping is None:
        # Counted once on the run, as the writer's failed read.
        return RuleResult(case=CASE, status="lookup-failed", detail="team mapping not read")
    owners = sorted(team_mapping.teams_of(facts.source))
    assignee = owners[0] if len(owners) == 1 else None
    subscribers = owners if len(owners) > 1 else []
    own_task = TaskProposal(target=f"ubuntu/+source/{facts.source}", assignee=assignee)
    # Joining pmtriage's own MIR bug for the dependency, if the record
    # holds one: what the pipeline proposes instead of either write.
    join = UpdateOwnProposal(
        shared_key=condition.shared_key(),
        add_task=own_task,
        subscribers=subscribers,
        comment=text.comment(facts, series, condition),
        open_task=f"ubuntu/+source/{dependency}",
    )
    if mir_bugs:
        # pmtriage's own bug among several: the one its record names.
        [bug] = [b for b in mir_bugs if b.id == own] or mir_bugs
        wanted = [series, tags.UPDATE_EXCUSE]
        update = UpdateOtherProposal(
            bug=bug.id,
            add_task=own_task,
            subscribers=subscribers,
            add_tags=[t for t in wanted if t not in bug.tags],
            comment=text.comment(facts, series, condition),
            open_task=f"ubuntu/+source/{dependency}",
        )
        return RuleResult(
            case=CASE,
            status="matched",
            detail="; ".join([f"needs {dependency} in main; MIR bug {bug.id}", *notes]),
            condition=condition,
            update=update,
            join=join,
            bug=bug.id,
        )
    proposal = FileBugProposal(
        target=own_task.target,
        title=text.title(condition),
        body=text.body(facts, series, condition),
        tags=tags.for_case(CASE, series),
        subscribers=[MIR_TEAM, *subscribers],
        assignee=assignee,
        other_tasks=[TaskProposal(target=f"ubuntu/+source/{dependency}", status="Incomplete")],
    )
    return RuleResult(
        case=CASE,
        status="matched",
        detail="; ".join([f"needs {dependency} in main", *notes]),
        condition=condition,
        proposal=proposal,
        join=join,
    )


def _unresolved(binary: str, sources: list[str]) -> str:
    if not sources:
        return f"{binary} (no publication)"
    return f"{binary} (built by {', '.join(sources)})"


def _lookup_failed(exc: LookupFailedError, name: str) -> RuleResult:
    return RuleResult(case=CASE, status="lookup-failed", detail=str(exc), failed_lookups=[name])


def _existing(source: str, mir_bugs: list[Bug], own: int | None = None) -> RuleResult | None:
    """What the open MIR bugs on the dependency decide, lowest number
    first: an open task on ``source`` covers, ``own`` (pmtriage's own bug
    for the dependency) before the others; else a closed one means a
    human decided (report-only), except when ``own`` has the package's
    task, whose record then decides; else several leave the bug to
    edit to a guess, unless ``own`` is one of them. None: no bug, or one to update."""

    def task_on(bug: Bug) -> str | None:
        found = [t.status for t in bug.tasks if t.package == source and t.series is None]
        return found[0] if found else None

    covering = [b for b in mir_bugs if (s := task_on(b)) is not None and s in OPEN_STATUSES]
    if covering:
        # pmtriage's own bug first: its update comment needs the result to
        # name it (journal #34).
        [bug] = [b for b in covering if b.id == own] or covering[:1]
        return RuleResult(case=CASE, status="covered", bug=bug.id)
    closed = [b for b in mir_bugs if task_on(b) is not None and b.id != own]
    if closed and not any(b.id == own and task_on(b) is not None for b in mir_bugs):
        return RuleResult(
            case=CASE,
            status="task-closed",
            detail=f"MIR bug {closed[0].id}: the task on {source} is {task_on(closed[0])}",
            bug=closed[0].id,
        )
    if len(mir_bugs) > 1 and all(b.id != own for b in mir_bugs):
        numbers = ", ".join(str(b.id) for b in mir_bugs)
        return RuleResult(case=CASE, status="several-mir-bugs", detail=f"MIR bugs {numbers}")
    return None


#: MIR results with no subject that say the package needs no MIR; not
#: ``source-in-main``, whose excuse still names a universe binary.
_NO_MIR = (("not-matched", None),)


def fix_evidence(c: FixContext) -> Evidence | None:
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
    # A line the case set aside (its source in main already, beside another
    # source's) still names the dependency: each universe binary left in
    # the excuse is mapped to its source, and one not mapped is no evidence.
    for need in facts.component_mismatches or []:
        sources = binary_sources(c.reader, c.series, need.dependency)
        if len(sources) != 1 or dependency in sources:
            return None
    return fixed(
        f"The excuse of {c.task.package} {facts.new_version} no longer lists a dependency "
        f"on {dependency} in universe.",
        f"https://ubuntu-archive-team.ubuntu.com/proposed-migration/update_excuses.html#{c.task.package}",
    )
