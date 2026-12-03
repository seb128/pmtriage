"""Case ``dropped-architecture``: the new source no longer builds on an
architecture that still carries binaries of the previous version.

Two variants (ticket 01), one case; each has its own policy row
(decision 1):

- *virtual*: the build waits only on ``architecture-is-*`` packages;
- *narrowed*: no build record on the architecture across all publications
  of the version (ticket 09), and the ``.dsc`` Architecture field covers it
  in the release version but not in the candidate.

The stale binaries are named by the excuse's "missing build on" lines and
confirmed, with their pockets, by Launchpad's publication records.
"""

from __future__ import annotations

import re
from functools import cmp_to_key
from typing import Literal

from debian.debian_support import version_compare

from .. import tags
from ..archive import matches_wildcard
from ..builds import DEPENDENCY_WAIT_STATE, BuildFacts, BuildsReadFailed
from ..facts import PackageFacts
from ..fix_evidence import RELEASE, SOURCE_URL, Evidence, FixContext, fixed
from ..lp_read import BinaryPublication, LookupFailedError, Reader
from ..model import Model
from ..proposals import FileBugProposal
from ..revdeps import ReverseDependencies
from ..teams import TeamMapping
from ..texts import dropped_architecture as text
from . import Condition, ReadLog, RuleResult, SharedKeyHeld, described

CASE = "dropped-architecture"
REASON = "missingbuild"
Variant = Literal["virtual", "narrowed"]
ROWS: dict[Variant, str] = {
    "virtual": "dropped-architecture-virtual",
    "narrowed": "dropped-architecture-narrowed",
}


class StaleBinary(Model):
    """A binary of an older version still published on a dropped architecture."""

    binary: str
    version: str
    pockets: list[str]


class DroppedArchitecture(Model):
    architecture: str
    variant: Variant
    #: What shows the architecture was dropped: the dependency wait, or the
    #: two Architecture fields.
    evidence: str
    binaries: list[StaleBinary]


class DroppedArchitectureCondition(Condition):
    """The filing condition: the architectures dropped, and what is left on them."""

    dropped: list[DroppedArchitecture]

    def architectures(self) -> list[str]:
        return sorted(d.architecture for d in self.dropped)

    def variant(self) -> Variant:
        """The bug's variant, and so its policy row: narrowed if any
        architecture is, since it then rests on the unproven narrowed rule."""
        return "narrowed" if any(d.variant == "narrowed" for d in self.dropped) else "virtual"


#: Version constraints, architecture and profile qualifiers in a dependency.
_QUALIFIERS_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]|<[^>]*>")


def _only_architecture_is(dependencies: str | None) -> bool:
    """True if every unmet build-dependency is an ``architecture-is-*``
    package: a deliberate restriction, not something that will land.
    Launchpad separates them by commas; any separator is read, so that a
    real package never hides behind the first name."""
    if not dependencies:
        return False
    names = re.split(r"[\s,|]+", _QUALIFIERS_RE.sub(" ", dependencies).strip())
    return bool(names) and all(n.startswith("architecture-is-") for n in names)


def _covers(field: str, architecture: str) -> bool:
    """True if an Architecture field builds on ``architecture``; ``all``
    builds no architecture-specific binary, so it covers none."""
    return any(matches_wildcard(architecture, w) for w in field.split())


def _narrowed(architecture: str, release: str, candidate: str) -> bool:
    return _covers(release, architecture) and not _covers(candidate, architecture)


def _candidate_record_dependencies(builds: BuildFacts, architecture: str) -> str | None:
    """The unmet dependencies of the record that counts on ``architecture``:
    the first, newest series first."""
    for r in builds.candidate:
        if r.architecture == architecture:
            return r.dependencies if r.state == DEPENDENCY_WAIT_STATE else None
    return None


def _stale(
    facts: PackageFacts, architecture: str, name: str, pubs: list[BinaryPublication]
) -> list[StaleBinary]:
    """The published versions of binary ``name`` on ``architecture`` from
    a version of the source older than the candidate: one from the
    candidate or newer (an ``Architecture: all`` binary, which Launchpad
    publishes on every architecture, or an upload since britney ran) is
    never one to remove."""
    pockets: dict[str, set[str]] = {}
    for p in pubs:
        if (
            p.source == facts.source
            and p.architecture == architecture
            and version_compare(p.source_version, facts.new_version) < 0
        ):
            pockets.setdefault(p.binary_version, set()).add(p.pocket)
    return [
        StaleBinary(binary=name, version=v, pockets=sorted(pockets[v]))
        for v in sorted(pockets, key=cmp_to_key(version_compare))
    ]


def _hard(facts: PackageFacts, reverse: list[ReverseDependencies]) -> list[str]:
    """The hard reverse dependencies outside the source itself: its own
    binaries (runtime) and itself (build) are removed together."""
    own = {facts.source} | {b for m in facts.missing_build_on or [] for b in m.binaries}
    return sorted({name for r in reverse for name in r.hard} - own)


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
    return described([result], DroppedArchitectureCondition, text.blocker)


def _evaluate(
    facts: PackageFacts,
    reader: Reader,
    *,
    series: str,
    read_log: ReadLog | None = None,
    team_mapping: TeamMapping | None = None,
) -> RuleResult:
    """``read_log`` is unused: this case reads no build log."""
    # Old binaries left without a build: no-binaries (a new source) has none.
    if REASON not in facts.reasons:
        return RuleResult(case=CASE, status="not-matched")
    builds = facts.builds
    if isinstance(builds, BuildsReadFailed):
        # Counted once, on the package's build facts.
        return RuleResult(
            case=CASE, status="lookup-failed", detail=f"{builds.failed_lookup} not read"
        )
    if builds is None:
        raise AssertionError(f"{facts.source}: missingbuild without build facts")
    found: dict[str, tuple[Variant, str]] = {}
    for m in builds.missing:
        if m.state == "dependency-wait":
            deps = _candidate_record_dependencies(builds, m.architecture)
            if _only_architecture_is(deps):
                found[m.architecture] = ("virtual", f"dependency wait on {deps}")
    no_record = [m.architecture for m in builds.missing if m.state == "no-record"]
    if no_record and facts.old_version is not None:
        try:
            fields = (
                reader.architecture_field(facts.source, facts.old_version),
                reader.architecture_field(facts.source, facts.new_version),
            )
        except LookupFailedError as exc:
            return RuleResult(
                case=CASE, status="lookup-failed", detail=str(exc), failed_lookups=["dsc"]
            )
        for architecture in no_record:
            if _narrowed(architecture, *fields):
                found[architecture] = (
                    "narrowed",
                    f'no build record; Architecture "{fields[0]}" in {facts.old_version}, '
                    f'"{fields[1]}" in {facts.new_version}',
                )
    if not found:
        return RuleResult(case=CASE, status="not-matched")

    # Every version group left on an architecture names binaries there.
    names: dict[str, list[str]] = {}
    for line in facts.missing_build_on or []:
        for binary in line.binaries:
            if binary not in names.setdefault(line.architecture, []):
                names[line.architecture].append(binary)
    publications: dict[str, list[BinaryPublication]] = {}
    failures = []
    for name in dict.fromkeys(n for a in found for n in names.get(a, [])):
        try:
            publications[name] = reader.series_binary_publications(series, name)
        except LookupFailedError as exc:
            failures.append(f"{name}: {exc}")
    if failures:
        return RuleResult(
            case=CASE,
            status="lookup-failed",
            detail="; ".join(failures),
            failed_lookups=["binary-publications"] * len(failures),
        )

    dropped = [
        DroppedArchitecture(
            architecture=architecture,
            variant=variant,
            evidence=evidence,
            binaries=[
                b
                for name in names.get(architecture, [])
                for b in _stale(facts, architecture, name, publications[name])
            ],
        )
        for architecture, (variant, evidence) in sorted(found.items())
    ]
    unnamed = [d.architecture for d in dropped if not names.get(d.architecture)]
    gone = [
        f"{name} on {d.architecture}"
        for d in dropped
        for name in names.get(d.architecture, [])
        if name not in {b.binary for b in d.binaries}
    ]
    if unnamed or gone:
        reasons = [f"no missing-build line for {a}" for a in unnamed]
        reasons += [f"not published in {series}: {', '.join(gone)}"] if gone else []
        return RuleResult(case=CASE, status="not-confirmed", detail="; ".join(reasons))

    condition = DroppedArchitectureCondition(new_version=facts.new_version, dropped=dropped)
    try:
        reverse = [
            reader.reverse_dependencies(facts.source, series, architecture=a)
            for a in condition.architectures()
        ]
        reverse.append(reader.reverse_dependencies(facts.source, series, build=True))
    except LookupFailedError as exc:
        return RuleResult(
            case=CASE, status="lookup-failed", detail=str(exc), failed_lookups=["reverse-depends"]
        )

    # Both variants on one package: one bug, under the stricter row.
    variant = condition.variant()
    others = {
        r.architecture: r.state
        for r in reversed(builds.candidate)  # the newest series' record wins
        if r.architecture not in condition.architectures()
    }
    proposal = FileBugProposal(
        target=f"ubuntu/+source/{facts.source}",
        title=text.title(facts, condition),
        body=text.body(facts, series, condition, others, reverse, _hard(facts, reverse)),
        tags=tags.for_case(CASE, series),
        subscribers=["ubuntu-archive"],
    )
    return RuleResult(
        case=CASE,
        policy_row=ROWS[variant],
        status="matched",
        detail="; ".join(
            f"{v}: {', '.join(d.architecture for d in dropped if d.variant == v)}"
            for v in sorted({d.variant for d in dropped}, reverse=True)
        ),
        condition=condition,
        proposal=proposal,
    )


def fix_evidence(c: FixContext) -> Evidence | None:
    condition = c.own.condition
    if not isinstance(condition, DroppedArchitectureCondition):
        return None
    # The release pocket only (ticket 04): a copy left in -proposed is
    # leftover binary's case, with its own bug.
    stale = [(d, b) for d in condition.dropped for b in d.binaries if RELEASE in b.pockets]
    if not stale:
        return None
    for d, b in stale:
        pubs = c.reader.series_binary_publications(c.series, b.binary)
        if any(
            p.architecture == d.architecture
            and p.binary_version == b.version
            and p.pocket == RELEASE
            for p in pubs
        ):
            return None
    gone = "; ".join(f"{d.architecture}: {b.binary} {b.version}" for d, b in stale)
    return fixed(
        f"The binaries left on the dropped architectures are no longer in the "
        f"{c.series} release pocket: {gone}.",
        SOURCE_URL.format(c.task.package, condition.new_version),
    )
