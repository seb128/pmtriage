"""Case ``allowlist-needed``: on a partial architecture, the candidate needs
a dependency another architecture has, whose source is not built there
(ticket 13; slice 13b).

On partial architecture *P*, all of:

1. the candidate needs a relation unmet on *P*: a binary's Depends (an
   unsatisfiable-dependency excuse line) or a build-dependency (the
   dependency-wait text of its *P* build record);
2. the relation is met on another architecture of the series, in the
   release pocket or -proposed;
3. the dependency's source, at its newest version meeting the relation,
   has no *P* build record;
4. that version builds the needed binary on *P* (its ``Package-List``
   entry, else its ``Architecture:`` field);
5. the blocked package is on *P*: its release version has
   architecture-specific *P* binaries, or its candidate a *P* build record.

Several candidate sources (alternatives, providers of a virtual package):
the one with the smallest closure, the first listed on a tie. One result
per dependency source to enable, each with its own bug.
"""

from __future__ import annotations

import re
from collections.abc import Set
from dataclasses import dataclass, field, replace
from functools import cmp_to_key
from typing import Callable, Literal

from debian.debian_support import version_compare

from .. import tags, texts
from ..archive import (
    PARTIAL_ARCHITECTURES,
    ArchiveIndex,
    ArchiveLookupFailedError,
    BuiltHere,
    Provider,
    SourceIndex,
    _relations,
    closure,
)
from ..builds import (
    BUILDING_STATES,
    DEPENDENCY_WAIT_STATE,
    SUCCESS_STATE,
    BuildsReadFailed,
)
from ..facts import PackageFacts
from ..fix_evidence import (
    MET,
    SOURCE_URL,
    Evidence,
    FixContext,
    built_on,
    closed,
    ever_built_on,
    fixed,
    met,
    newer,
    newest_active,
    proposed,
)
from ..lp_read import OPEN_STATUSES, WONT_FIX, Bug, LookupFailedError, Reader, Upload
from ..model import Model
from ..proposals import FileBugProposal, TaskProposal, UpdateOtherProposal, UpdateOwnProposal
from ..teams import TeamMapping
from ..texts import allowlist_needed as text
from . import NOT_A_BLOCKER, Condition, HeldKey, ReadLog, RuleResult, SharedKeyHeld, described
from .missing_from_ubuntu import archive_index_lookup, built_here, dependency_waits

CASE = "allowlist-needed"

#: The reason when a request already has the package's open task.
COVERED_REASON = "allowlist-request"

#: The team that settles allowlist requests, subscribed to the bug.
ARCHIVE_TEAM = "ubuntu-archive"

#: The architecture whose binaries' runtime dependencies the closure
#: reads (ticket 13, amendment point 5).
CLOSURE_ARCHITECTURE = "amd64"

#: Failed reads, by lookup name.
DEPENDENCY_BUILDS_LOOKUP = "dependency-builds"
SERIES_ARCHITECTURES_LOOKUP = "series-architectures"
UPLOAD_LOOKUP = "upload"
CANDIDATE_BUILDS_LOOKUP = "candidate-builds"
#: The search for requests on the dependency's source, and the read of one.
SEARCH_LOOKUP = "allowlist-search"

#: How far a dependency wait is followed before giving up.
MAX_CHAIN = 5


class Need(Model):
    """One relation the candidate needs on the partial architecture."""

    path: Literal["runtime", "build"]
    #: The binary whose Depends it is (runtime); None for a build-dependency.
    binary: str | None
    relation: str
    #: What shows the need: the excuse line, or the dependency-wait text.
    quoted: str
    #: The sources whose builds wait, in order, between the relation and
    #: the dependency to enable (ticket 13, decision 12); empty when the
    #: relation's own source is the one.
    chain: list[str] = []


class CandidateSource(Model):
    """A source whose enabling on the partial architecture would meet a need."""

    source: str
    version: str
    #: The binaries of it that meet the needs.
    binaries: list[str]
    #: The other sources enabling it would also need, sorted.
    closure: list[str]


class AllowlistNeededCondition(Condition):
    """The filing condition: the needs one dependency source would meet."""

    architecture: str
    dependency_source: str
    needs: list[Need]
    #: Every usable candidate source, the chosen one included.
    candidates: list[CandidateSource]
    #: The request a person declined (its dependency task Won't Fix): the
    #: bug is then the blocked package's own, asking it to stop using the
    #: dependency (ticket 13, decision 11).
    declined_bug: int | None = None

    def architectures(self) -> list[str]:
        return [self.architecture]

    def _subject(self) -> str:
        return f"{self.dependency_source}/{self.architecture}"

    def shared_key(self) -> str | None:
        """One bug per (dependency source, architecture) (ticket 13)."""
        return None if self.declined_bug is not None else self._subject()

    def declined_key(self) -> str | None:
        """After a decline, one bug per (blocked package, dependency
        source, architecture)."""
        return self._subject() if self.declined_bug is not None else None

    def chosen(self) -> CandidateSource:
        return next(c for c in self.candidates if c.source == self.dependency_source)


@dataclass(frozen=True)
class _Outcome:
    """What one candidate source gives for one need. A candidate whose
    build waits (status ``waits``) has one part per relation it waits on,
    each that relation and its candidates' outcomes: all must be met."""

    status: str
    detail: str
    candidate: CandidateSource | None = None
    chain: list[str] = field(default_factory=list)
    parts: list[tuple[str, list[_Outcome]]] = field(default_factory=list)
    #: The source the status is about, maybe down the chain; "" if none.
    about: str = ""


@dataclass(frozen=True)
class _Pick:
    """A usable outcome to enable, with the usable candidates that each
    alone would meet the relation it was chosen for, in order (None until
    that relation is settled)."""

    outcome: _Outcome
    alternatives: list[CandidateSource] | None = None

    @property
    def candidate(self) -> CandidateSource:
        return _candidate(self.outcome)


@dataclass(frozen=True)
class _Choice:
    """What a need, or one relation a build waits on, settles to: the
    sources to enable (``usable``), else the reason nothing is filed."""

    status: str
    detail: str = ""
    #: The usable outcomes to enable, one per relation waited on.
    picks: list[_Pick] = field(default_factory=list)
    #: The source a status other than ``usable`` is about; "" if none.
    about: str = ""

    def cost(self) -> int:
        """The sources enabling it takes, each counted once: the picks'
        and their closures'."""
        return len({s for p in self.picks for s in (p.candidate.source, *p.candidate.closure)})


@dataclass(frozen=True)
class _Held:
    """What is known of a candidate's request on the architecture:
    ``joined``, pmtriage's record holds an open own bug for it;
    ``declined``, its request was declined, on an own bug or a person's
    (read only when another alternative could take its place)."""

    joined: Callable[[CandidateSource], bool]
    declined: Callable[[CandidateSource], bool]


#: The states that file nothing because the dependency is on its way.
_ON_ITS_WAY = ("dependency-building", "dependency-built-not-published")


def evaluate(
    facts: PackageFacts,
    reader: Reader,
    *,
    series: str,
    read_log: ReadLog | None = None,
    team_mapping: TeamMapping | None = None,
    shared_key_held: SharedKeyHeld | None = None,
) -> list[RuleResult]:
    """One result per dependency source to enable, in source order; one
    result when the package as a whole decides. ``read_log`` and
    ``team_mapping`` are unused: nothing is assigned. ``shared_key_held``
    says which candidate already has pmtriage's own bug."""
    try:
        results = _evaluate(facts, reader, series, shared_key_held or (lambda key: None))
        return described(results, AllowlistNeededCondition, text.blocker)
    except ArchiveLookupFailedError as exc:
        return [_lookup_failed(exc, archive_index_lookup(exc))]


def _needs(facts: PackageFacts, reader: Reader, architecture: str, series: str) -> list[Need]:
    """The relations the candidate needs on ``architecture`` that nothing
    there meets: a source in -proposed not built there counts only with a
    build record there."""
    index = reader.archive_index(architecture)
    here = built_here(reader, architecture, series)
    found: list[tuple[str, str | None, str, str]] = []
    for u in facts.unsatisfiable or []:
        if u.architecture != architecture:
            continue
        depends = index.depends(u.binary, facts.source, facts.new_version)
        if depends is not None:
            quoted = f"{u.binary}/{u.architecture} has unsatisfiable dependency"
            found.append(("runtime", u.binary, quoted, depends))
    builds = facts.builds
    if builds is not None and not isinstance(builds, BuildsReadFailed):
        found += [("build", None, d, d) for a, d in dependency_waits(builds) if a == architecture]
    return [
        Need(path=path, binary=binary, relation=r.relation, quoted=quoted)  # type: ignore[arg-type]
        for path, binary, quoted, relations in found
        for r in index.resolve(relations, here)
        if r.where == "missing"
    ]


def _evaluate(
    facts: PackageFacts, reader: Reader, series: str, held: SharedKeyHeld
) -> list[RuleResult]:
    if isinstance(facts.builds, BuildsReadFailed):
        return [
            RuleResult(
                case=CASE,
                status="lookup-failed",
                detail=f"{facts.builds.failed_lookup} not read",
            )
        ]
    results: list[RuleResult] = []
    for architecture in sorted(PARTIAL_ARCHITECTURES):
        try:
            needs = _needs(facts, reader, architecture, series)
        except ArchiveLookupFailedError:
            raise
        except LookupFailedError as exc:
            return [_lookup_failed(exc, DEPENDENCY_BUILDS_LOOKUP)]
        if needs:
            results += _on(facts, reader, series, architecture, needs, held)
    return results or [RuleResult(case=CASE, status="not-matched")]


def _on_partial(facts: PackageFacts, reader: Reader, architecture: str) -> bool:
    """Test 5 (ticket 13, decision 13): the release version has
    architecture-specific binaries on ``architecture``, or the candidate a
    build record there; ``Architecture: all`` binaries are on every
    architecture."""
    if reader.archive_index(architecture).has_specific_binaries(facts.source):
        return True
    builds = facts.builds
    if builds is not None and not isinstance(builds, BuildsReadFailed):
        records = builds.candidate
    else:
        records = reader.source_builds(facts.source, facts.new_version, [architecture])
    return any(r.architecture == architecture for r in records)


def _other_architectures(reader: Reader, architecture: str) -> list[str]:
    """Every other architecture of the series, the closure's first."""
    others = set(reader.series_architectures()) - {architecture}
    return sorted(others, key=lambda a: (a != CLOSURE_ARCHITECTURE, a))


def _candidates(reader: Reader, relation: str, others: list[str]) -> list[CandidateSource]:
    """The sources whose binaries meet ``relation`` on another
    architecture, in the order of the relation's alternatives, each at its
    newest version meeting it (ticket 13, amendment point 2). No closure
    yet."""
    by_source: dict[str, list[Provider]] = {}
    # Alternatives first, so the first listed comes first on a tie,
    # whatever architecture holds it.
    for alternative in relation.split("|"):
        for a in others:
            for p in reader.archive_index(a).providers(alternative.strip()):
                by_source.setdefault(p.source, []).append(p)
    result = []
    for source, providers in by_source.items():
        newest = max((p.source_version for p in providers), key=cmp_to_key(version_compare))
        binaries = sorted({p.binary for p in providers if p.source_version == newest})
        result.append(
            CandidateSource(source=source, version=newest, binaries=binaries, closure=[])
        )
    return result


def _on(
    facts: PackageFacts,
    reader: Reader,
    series: str,
    architecture: str,
    needs: list[Need],
    held: SharedKeyHeld,
) -> list[RuleResult]:
    try:
        others = _other_architectures(reader, architecture)
    except LookupFailedError as exc:
        return [_lookup_failed(exc, SERIES_ARCHITECTURES_LOOKUP)]
    # The package's own binaries not built there are its own build's
    # business, not an allowlist request.
    elsewhere = [
        (n, [c for c in _candidates(reader, n.relation, others) if c.source != facts.source])
        for n in needs
    ]
    elsewhere = [(n, found) for n, found in elsewhere if found]
    if not elsewhere:
        # In no index of any architecture: missing from Ubuntu's.
        return [RuleResult(case=CASE, status="not-matched")]
    try:
        on_partial = _on_partial(facts, reader, architecture)
    except LookupFailedError as exc:
        return [_lookup_failed(exc, CANDIDATE_BUILDS_LOOKUP)]
    if not on_partial:
        return [
            RuleResult(
                case=CASE,
                status="not-on-architecture",
                detail=f"{facts.source} has no {architecture} binaries or build record",
            )
        ]
    reads = _Reads(
        reader=reader,
        architecture=architecture,
        others=others,
        sources=reader.source_index(),
        partial=reader.archive_index(architecture),
        other=reader.archive_index(CLOSURE_ARCHITECTURE),
        built_here=built_here(reader, architecture, series),
    )
    try:
        decided = [(n, _decide(reads, found, [])) for n, found in elsewhere]
    except LookupFailedError as exc:
        return [_lookup_failed(exc, DEPENDENCY_BUILDS_LOOKUP)]

    matched: dict[str, tuple[list[Need], dict[str, CandidateSource]]] = {}
    #: The candidates more than one need reaches, their closure to redo.
    merged: set[str] = set()
    #: The sources a need's pick put in place.
    picked: set[str] = set()
    #: status -> the needs no candidate can meet, each with its choice.
    unmatched: dict[str, list[tuple[Need, _Choice]]] = {}
    searched: dict[str, tuple[list[Bug], list[Bug]]] = {}

    def requests(target: str) -> tuple[list[Bug], list[Bug]]:
        """The covering and the declined requests on ``target``, searched once."""
        if target not in searched:
            searched[target] = _requests(reader, target, architecture)
        return searched[target]

    def record(source: str) -> HeldKey | None:
        return held(f"{source}/{architecture}")

    def refused(c: CandidateSource) -> bool:
        """The record first: its own bug decides; else the search."""
        found = record(c.source)
        if found is not None:
            return found.state == "declined"
        covering, declining = requests(c.source)
        return not covering and bool(declining)

    def joined(c: CandidateSource) -> bool:
        found = record(c.source)
        return found is not None and found.state == "open"

    judged = _Held(joined=joined, declined=refused)
    try:
        choices = [(need, _settle(need.relation, outcomes, judged)) for need, outcomes in decided]
    except LookupFailedError as exc:
        return [_lookup_failed(exc, SEARCH_LOOKUP)]
    for need, choice in choices:
        if choice.status != "usable":
            unmatched.setdefault(choice.status, []).append((need, choice))
            continue
        for pick in choice.picks:
            target = pick.candidate.source
            group = matched.setdefault(target, ([], {}))
            group[0].append(need.model_copy(update={"chain": pick.outcome.chain}))
            for c in [*(pick.alternatives or []), pick.candidate]:
                kept = group[1].get(c.source)
                if kept is None:
                    group[1][c.source] = c
                # The chosen version wins over another one listed only as
                # an alternative; between two needs' picks the first stays.
                elif c is pick.candidate and c.version != kept.version and c.source not in picked:
                    group[1][c.source] = c
                # Two versions are not mixed.
                elif c.version == kept.version and not set(c.binaries) <= set(kept.binaries):
                    group[1][c.source] = kept.model_copy(
                        update={"binaries": sorted({*kept.binaries, *c.binaries})}
                    )
                    merged.add(c.source)
            picked.add(target)

    results = [
        RuleResult(
            case=CASE,
            status=status,  # type: ignore[arg-type]
            detail="; ".join(c.detail for _, c in unmet),
            blocker=None
            if status in NOT_A_BLOCKER
            else text.unmet_blocker(
                status,
                architecture,
                [n.relation for n, _ in unmet],
                [c.about for _, c in unmet if c.about],
            ),
        )
        for status, unmet in sorted(unmatched.items())
    ]
    if not matched:
        return results
    try:
        upload = reader.upload(facts.source, facts.new_version)
    except LookupFailedError as exc:
        return [_lookup_failed(exc, UPLOAD_LOOKUP)]
    return [
        _match(
            facts,
            reader,
            requests,
            record(target),
            series,
            architecture,
            target,
            group_needs,
            [_with_closure(reads, c) if c.source in merged else c for c in candidates.values()],
            upload,
        )
        for target, (group_needs, candidates) in sorted(matched.items())
    ] + results


def _with_closure(reads: _Reads, c: CandidateSource) -> CandidateSource:
    """``c`` with the closure of all its binaries."""
    found = closure(
        c.source,
        c.version,
        c.binaries,
        architecture=reads.architecture,
        partial=reads.partial,
        other=reads.other,
        sources=reads.sources,
    )
    return c.model_copy(update={"closure": found})


def _settle(relation: str, outcomes: list[_Outcome], held: _Held) -> _Choice:
    """What ``relation``'s candidates settle to. One on its way meets it by
    itself: nothing to file, whatever the others. Among the usable ones, a
    candidate whose own bug a person declined gives way to any other; a
    candidate with an open own bug is joined whatever its closure, so that a
    changed count never files a second bug; only its target counts, not an
    overlap of candidates (ticket 13, amendment 1); else the smallest
    closure, the first listed on a tie. No usable one: a single
    candidate gives its own reason."""
    choices = [_one(o, held) for o in outcomes]
    on_its_way = [c for c in choices if c.status in _ON_ITS_WAY]
    if on_its_way:
        return on_its_way[0]
    usable = [c for c in choices if c.status == "usable"]
    if not usable:
        if len(choices) == 1:
            return replace(choices[0], detail=f"{relation}: {choices[0].detail}")
        reasons = "; ".join(c.detail for c in choices)
        return _Choice("no-candidate", f"{relation}: no source can be enabled ({reasons})")
    if len(usable) > 1:
        usable = [
            c for c in usable if not any(held.declined(p.candidate) for p in c.picks)
        ] or usable
    joined = [c for c in usable if any(held.joined(p.candidate) for p in c.picks)]
    chosen = joined[0] if joined else min(usable, key=_Choice.cost)
    # A pick settled further down keeps the alternatives found there, and
    # gains this level's.
    alone = [c.picks[0].candidate for c in usable if len(c.picks) == 1]
    picks = [
        replace(p, alternatives=_unique([*(p.alternatives or []), *alone])) for p in chosen.picks
    ]
    return replace(chosen, picks=picks)


def _unique(candidates: list[CandidateSource]) -> list[CandidateSource]:
    """The first of each source, in order."""
    kept: dict[str, CandidateSource] = {}
    for c in candidates:
        kept.setdefault(c.source, c)
    return list(kept.values())


def _one(outcome: _Outcome, held: _Held) -> _Choice:
    """One candidate's outcome as a choice: a build that waits needs every
    relation it waits on met; one on its way leaves the others to file."""
    if outcome.status == "usable":
        return _Choice("usable", picks=[_Pick(outcome)])
    if outcome.status != "waits":
        return _Choice(outcome.status, outcome.detail, about=outcome.about)
    parts = [_settle(relation, found, held) for relation, found in outcome.parts]
    blocked = [p for p in parts if p.status not in ("usable", *_ON_ITS_WAY)]
    if blocked:
        return blocked[0]
    picks = [pick for p in parts if p.status == "usable" for pick in p.picks]
    return _Choice("usable", picks=picks) if picks else parts[0]


def _candidate(outcome: _Outcome) -> CandidateSource:
    assert outcome.candidate is not None
    return outcome.candidate


@dataclass(frozen=True)
class _Reads:
    """What deciding a candidate reads, for one partial architecture."""

    reader: Reader
    architecture: str
    #: The series' other architectures, amd64 first.
    others: list[str]
    sources: SourceIndex
    partial: ArchiveIndex
    #: amd64's index, the closure's runtime dependencies.
    other: ArchiveIndex
    #: Whether a source in -proposed will build on the architecture.
    built_here: BuiltHere | None


def _decide(reads: _Reads, candidates: list[CandidateSource], chain: list[str]) -> list[_Outcome]:
    """Tests 3 and 4 on each candidate source; a dependency wait on the
    partial architecture is followed (ticket 13, decision 12)."""
    architecture = reads.architecture
    outcomes = []
    for c in candidates:
        on = f"{c.source} {c.version}"
        stanza = reads.sources.get(c.source, c.version)
        if stanza is None:
            outcomes.append(
                _Outcome(
                    "not-confirmed",
                    f"{on} not in the Sources indexes",
                    chain=chain,
                    about=c.source,
                )
            )
            continue
        built = [b for b in c.binaries if stanza.allows(architecture, b)]
        if not built:
            outcomes.append(
                _Outcome(
                    "dependency-architecture-excludes",
                    f"{on} does not build {', '.join(c.binaries)} on {architecture}",
                    chain=chain,
                    about=c.source,
                )
            )
            continue
        records = [
            r
            for r in reads.reader.source_builds(c.source, c.version, [architecture])
            if r.architecture == architecture
        ]
        if records and records[0].state == DEPENDENCY_WAIT_STATE:
            outcomes += _follow(reads, c, records[0].dependencies or "", chain)
            continue
        if records:
            outcomes.append(_recorded(c, records[0].state, architecture, chain))
            continue
        # Only the binaries it builds there count, for the closure too.
        usable = _with_closure(reads, c.model_copy(update={"binaries": built}))
        outcomes.append(_Outcome("usable", "", usable, chain))
    return outcomes


def _follow(
    reads: _Reads, waiting: CandidateSource, dependencies: str, chain: list[str]
) -> list[_Outcome]:
    """The candidates of what ``waiting``'s build waits on, decided in
    turn, up to ``MAX_CHAIN`` steps."""
    on = f"{waiting.source} {waiting.version} on {reads.architecture}"
    unmet = [
        r.relation
        for r in reads.partial.resolve(dependencies, reads.built_here)
        if r.where == "missing"
    ]
    if not unmet:
        # What it waits on is there, or in -proposed: it builds next.
        return [
            _Outcome(
                "dependency-building",
                f"dependency waiting to build: {on}",
                chain=chain,
                about=waiting.source,
            )
        ]
    if len(chain) >= MAX_CHAIN:
        return [_Outcome("no-candidate", f"{on}: dependency waits too deep", chain=chain)]
    parts = []
    for relation in unmet:
        found = _candidates(reads.reader, relation, reads.others)
        if not found:
            missing = f"{on} waits on {relation}, not in Ubuntu"
            parts.append((relation, [_Outcome("no-candidate", missing, chain=chain)]))
            continue
        parts.append((relation, _decide(reads, found, [*chain, relation])))
    return [_Outcome("waits", f"{on} waits", chain=chain, parts=parts)]


def _recorded(c: CandidateSource, state: str, architecture: str, chain: list[str]) -> _Outcome:
    """A candidate with a build record on the partial architecture
    (ticket 13, decision 12)."""
    on = f"{c.source} {c.version} on {architecture}"
    if state in BUILDING_STATES:
        return _Outcome(
            "dependency-building", f"dependency building: {on}", chain=chain, about=c.source
        )
    if state == SUCCESS_STATE:
        return _Outcome(
            "dependency-built-not-published",
            f"dependency built, not yet published: {on}",
            chain=chain,
            about=c.source,
        )
    return _Outcome("dependency-build-failed", f"{on}: {state}", chain=chain, about=c.source)


def _uploaders(upload: Upload) -> list[str]:
    """The uploader, subscribed: author and sponsor; nobody for an
    automatic sync (ticket 13)."""
    if upload.kind == "auto-sync":
        return []
    return [p for p in (upload.author, upload.sponsor) if p]


#: Decision 14: a bug on the dependency's source asks for the same thing
#: when its title or description names the architecture and one of these.
REQUEST_WORDS = ("allowlist", "whitelist", "seed", "enable", "build on")


def requests_enabling(bug: Bug, architecture: str) -> bool:
    """Ticket 13, decision 14: never unsure, no age rule."""
    words = f"{bug.title}\n{bug.description}".casefold()
    named = re.search(rf"(?<![\w-]){re.escape(architecture)}(?![\w-])", words)
    return bool(named) and any(w in words for w in REQUEST_WORDS)


def _task_status(bug: Bug, package: str) -> str | None:
    found = [t.status for t in bug.tasks if t.package == package and t.series is None]
    return found[0] if found else None


def _requests(reader: Reader, target: str, architecture: str) -> tuple[list[Bug], list[Bug]]:
    """The covering and the declined requests on ``target``, lowest number
    first (decisions 11 and 14)."""
    hits = reader.search_bugs(target, statuses=[*OPEN_STATUSES, WONT_FIX])
    bugs = sorted((reader.bug(h.id) for h in hits), key=lambda b: b.id)
    asking = [b for b in bugs if requests_enabling(b, architecture)]
    covering = [b for b in asking if _task_status(b, target) in OPEN_STATUSES]
    declined = [b for b in asking if _task_status(b, target) == WONT_FIX]
    return covering, declined


def _match(
    facts: PackageFacts,
    reader: Reader,
    requests: Callable[[str], tuple[list[Bug], list[Bug]]],
    record: HeldKey | None,
    series: str,
    architecture: str,
    target: str,
    needs: list[Need],
    candidates: list[CandidateSource],
    upload: Upload,
) -> RuleResult:
    condition = AllowlistNeededCondition(
        new_version=facts.new_version,
        architecture=architecture,
        dependency_source=target,
        needs=needs,
        candidates=candidates,
    )
    count = len(condition.chosen().closure)
    detail = f"{target} not built on {architecture}; closure {count}"
    own_task = TaskProposal(target=f"ubuntu/+source/{facts.source}")
    subscribers = _uploaders(upload)
    comment = text.comment(facts, series, condition)
    join = UpdateOwnProposal(
        shared_key=f"{target}/{architecture}",
        add_task=own_task,
        subscribers=subscribers,
        comment=comment,
        open_task=f"ubuntu/+source/{target}",
    )
    proposal = FileBugProposal(
        target=own_task.target,
        title=text.title(facts, condition),
        body=text.body(facts, series, condition),
        tags=tags.for_case(CASE, series),
        subscribers=[ARCHIVE_TEAM, *subscribers],
        other_tasks=[TaskProposal(target=f"ubuntu/+source/{target}")],
    )
    filed = RuleResult(
        case=CASE,
        status="matched",
        detail=detail,
        condition=condition,
        proposal=proposal,
        join=join,
    )
    # pmtriage's own bug for the key decides, whatever the search shows
    # (ticket 04): open, it is joined (by the pipeline's record check);
    # declined, the package is asked to stop using the dependency.
    if record is not None and record.state == "open":
        return filed
    if record is not None and record.bug is not None:
        # The record knows the tasks pmtriage added; a person may have
        # added the package's since, so the bug itself is read.
        on_it = facts.source in record.packages
        if not on_it:
            try:
                on_it = _task_status(reader.bug(record.bug), facts.source) is not None
            except LookupFailedError as exc:
                return _lookup_failed(exc, SEARCH_LOOKUP)
        return _declined(facts, series, condition, record.bug, on_it, subscribers)
    try:
        covering, declined = requests(target)
    except LookupFailedError as exc:
        return _lookup_failed(exc, SEARCH_LOOKUP)
    if not covering and declined:
        # The one the package is already on, else the first.
        on = [b for b in declined if _task_status(b, facts.source) is not None]
        bug = (on or declined)[0]
        return _declined(facts, series, condition, bug.id, bool(on), subscribers)
    if covering:
        # The one with the package's open task, else any task, else the first.
        open_ = [b for b in covering if _task_status(b, facts.source) in OPEN_STATUSES]
        on = [b for b in covering if _task_status(b, facts.source) is not None]
        bug = (open_ or on or covering)[0]
        status = _task_status(bug, facts.source)
        if status in OPEN_STATUSES:
            return RuleResult(
                case=CASE,
                status="covered",
                bug=bug.id,
                detail=detail,
                blocker=text.blocker(condition),
            )
        if status is not None:
            return RuleResult(
                case=CASE,
                status="task-closed",
                detail=f"bug {bug.id}: the task on {facts.source} is {status}",
                bug=bug.id,
                blocker=text.blocker(condition),
            )
        wanted = [series, tags.UPDATE_EXCUSE]
        update = UpdateOtherProposal(
            bug=bug.id,
            add_task=own_task,
            subscribers=subscribers,
            add_tags=[t for t in wanted if t not in bug.tags],
            comment=comment,
            open_task=f"ubuntu/+source/{target}",
        )
        return RuleResult(
            case=CASE,
            status="matched",
            detail=f"{detail}; request {bug.id}",
            condition=condition,
            update=update,
            join=join,
            bug=bug.id,
        )
    return filed


def _declined(
    facts: PackageFacts,
    series: str,
    condition: AllowlistNeededCondition,
    bug: int,
    on_it: bool,
    subscribers: list[str],
) -> RuleResult:
    """A declined request: a package already on it gets nothing new and
    nothing is posted there; another gets its own bug asking it to stop
    using the dependency, ~ubuntu-archive not subscribed (decision 11)."""
    if on_it:
        return RuleResult(
            case=CASE,
            status="declined",
            detail=f"enabling {condition.dependency_source} was declined in bug {bug}",
            bug=bug,
            blocker=text.blocker(condition),
        )
    declined = condition.model_copy(update={"declined_bug": bug})
    proposal = FileBugProposal(
        target=f"ubuntu/+source/{facts.source}",
        title=text.stop_title(facts, declined),
        body=text.stop_body(facts, series, declined),
        tags=tags.for_case(CASE, series),
        subscribers=subscribers,
    )
    return RuleResult(
        case=CASE,
        status="matched",
        detail=f"enabling {condition.dependency_source} declined in bug {bug}",
        condition=declined,
        proposal=proposal,
        bug=bug,
    )


def _lookup_failed(exc: LookupFailedError, name: str) -> RuleResult:
    return RuleResult(case=CASE, status="lookup-failed", detail=str(exc), failed_lookups=[name])


def fix_evidence(c: FixContext) -> Evidence | None:
    """A blocked package's task on an allowlist bug (ticket 13): its
    blockage cleared, whichever remedy was taken, from build and archive
    records, never the excuses. A build need: a version at least the one
    the task is for built on the partial architecture (the newest series'
    record). A runtime need: the relation now met there, or the newest
    upload's binary there no longer depending on it. Every need of the
    package's latest condition for this bug's dependency."""
    condition = c.latest_condition() or c.own.condition
    if not isinstance(condition, AllowlistNeededCondition) or c.task.version is None:
        return None
    arch = condition.architecture
    version = newest_active(c.reader, c.series, c.task.package, c.task.version)
    if version is None or not condition.needs:
        return None
    facts: list[str] = []
    for need in condition.needs:
        if need.path == "build":
            if not built_on(c.reader, c.task.package, version, arch):
                return None
            facts.append(f"{c.task.package} {version} built successfully on {arch}")
            continue
        index = c.reader.archive_index(arch)
        if met(index, need.relation):
            facts.append(f"{need.relation} is now in {c.series} on {arch}")
            continue
        depends = (
            index.binary_depends(need.binary, c.task.package, version) if need.binary else None
        )
        if depends is None or version == c.task.version or _names(need.relation) & _names(depends):
            return None
        facts.append(f"{need.binary} {version} on {arch} no longer depends on {need.relation}")
    return fixed("; ".join(dict.fromkeys(facts)) + ".", SOURCE_URL.format(c.task.package, version))


def _names(relations: str) -> set[str]:
    """The package names a relation field names, alternatives included."""
    return {alt["name"] for clause in _relations(relations) for alt in clause}


def _met_by(index: ArchiveIndex, need: Need, candidate: CandidateSource) -> bool:
    """The need met on the partial architecture by the dependency's own
    binary, from a version at least the candidate's: another source
    meeting it says nothing of this one. Through a chain, the relation
    recorded is the blocked package's, not the dependency's: its own
    binaries there are the evidence."""
    wanted = candidate.binaries if need.chain else [need.relation]
    return all(
        any(
            p.source == candidate.source
            and p.where in MET
            and newer(p.source_version, candidate.version)
            for p in index.providers(relation)
        )
        for relation in wanted
    )


def dependency_fix_evidence(
    c: FixContext, statuses: dict[str, str | None], closing: Set[str]
) -> Evidence | None:
    """Allowlist needed's dependency task (ticket 13): Fix Released once
    its own binaries meet every need on the partial architecture; Invalid,
    no longer needed, once every blocked task is closed and no version at
    least the candidate's ever built there."""
    condition = c.own.condition
    if not isinstance(condition, AllowlistNeededCondition):
        return None
    candidate = next((x for x in condition.candidates if x.source == c.task.package), None)
    if candidate is None:
        return None
    arch = condition.architecture
    index = c.reader.archive_index(arch)
    if condition.needs and all(_met_by(index, n, candidate) for n in condition.needs):
        met_now = ", ".join(dict.fromkeys(n.relation for n in condition.needs))
        return fixed(
            f"What the blocked packages need from {c.task.package} is now built on {arch} "
            f"in {c.series}: {met_now}.",
            SOURCE_URL.format(c.task.package, candidate.version),
        )
    blocked = [t for t in c.own.tasks if t.blockage_start is not None]
    if not blocked or not all(
        t.package in closing or closed(statuses.get(t.package)) for t in blocked
    ):
        return None
    pubs = c.reader.release_source_publications(c.task.package) + proposed(
        c.reader, c.series, c.task.package
    )
    for version in {
        p.version for p in pubs if p.series == c.series and newer(p.version, candidate.version)
    }:
        if ever_built_on(c.reader, c.task.package, version, arch):
            return None  # built, its binary gone since: a person's to judge
    return Evidence(
        "Invalid",
        texts.render(
            "close_not_needed",
            dependency=c.task.package,
            architecture=arch,
            blocked=", ".join(t.package for t in blocked),
        ),
    )
