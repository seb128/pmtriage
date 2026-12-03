"""Case ``leftover-binary``: -proposed holds a binary the newest upload no longer builds.

Rule (ticket 01): the excuse carries the ``cruft`` reason, and Launchpad
confirms the newest upload did not build that binary. The same read gives
the architectures where it is still published.
"""

from __future__ import annotations

from functools import cmp_to_key

from debian.debian_support import version_compare

from .. import tags
from ..facts import PackageFacts
from ..fix_evidence import SOURCE_URL, Evidence, FixContext, fixed
from ..lp_read import BinaryPublication, LookupFailedError, Reader
from ..model import Model
from ..proposals import FileBugProposal
from ..teams import TeamMapping
from ..texts import leftover_binary as text
from . import Condition, ReadLog, RuleResult, SharedKeyHeld, described

CASE = "leftover-binary"
REASON = "cruft"


class Leftover(Model):
    """One leftover binary version and where it is still published.

    ``source_version`` is the upload that built it, as britney's "(from V)"
    gives it; ``binary_version`` is what an archive admin removes. They differ
    only for a binary-only rebuild.
    """

    binary: str
    source_version: str
    binary_version: str
    architectures: list[str]


class LeftoverCondition(Condition):
    """The filing condition: what was left over when the bug was proposed."""

    leftovers: list[Leftover]

    def architectures(self) -> list[str]:
        return sorted({a for lo in self.leftovers for a in lo.architectures})


def _leftover_binaries(facts: PackageFacts) -> list[str]:
    seen: dict[str, None] = {}
    for line in facts.old_binaries_left:
        for binary in line.binaries:
            seen.setdefault(binary)
    return list(seen)


def _leftovers_of(
    binary: str, pubs: list[BinaryPublication], facts: PackageFacts, series: str
) -> list[Leftover] | str:
    """The leftovers of one binary, or why it is not confirmed."""
    ours = [p for p in pubs if p.source == facts.source]
    current = [p for p in ours if version_compare(p.source_version, facts.new_version) >= 0]
    if current:
        found = ", ".join(sorted(f"{p.source_version} on {p.architecture}" for p in current))
        return f"{binary} is published from {found} (candidate {facts.new_version})"
    if not ours:
        return f"{binary} is no longer published in {series}-proposed"
    by_version: dict[tuple[str, str], set[str]] = {}
    for p in ours:
        by_version.setdefault((p.source_version, p.binary_version), set()).add(p.architecture)
    return [
        Leftover(
            binary=binary,
            source_version=source_version,
            binary_version=binary_version,
            architectures=sorted(by_version[(source_version, binary_version)]),
        )
        for source_version, binary_version in sorted(by_version, key=cmp_to_key(_compare))
    ]


def _compare(a: tuple[str, str], b: tuple[str, str]) -> int:
    """Order (source version, binary version) pairs, oldest first."""
    return version_compare(a[0], b[0]) or version_compare(a[1], b[1])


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
    return described([result], LeftoverCondition, text.blocker)


def _evaluate(
    facts: PackageFacts,
    reader: Reader,
    *,
    series: str,
    read_log: ReadLog | None = None,
    team_mapping: TeamMapping | None = None,
) -> RuleResult:
    """Read every leftover binary, then decide: any failed read makes the case
    lookup-failed; any binary published from the candidate or a newer version,
    or no longer published, makes it not-confirmed. ``read_log`` is unused:
    this case reads no build log."""
    if REASON not in facts.reasons:
        return RuleResult(case=CASE, status="not-matched")
    binaries = _leftover_binaries(facts)
    if not binaries:
        return RuleResult(
            case=CASE, status="not-confirmed", detail="cruft reason without a leftover line"
        )
    publications: dict[str, list[BinaryPublication]] = {}
    failures = []
    for binary in binaries:
        try:
            publications[binary] = reader.proposed_binary_publications(series, binary)
        except LookupFailedError as exc:
            failures.append(f"{binary}: {exc}")
    if failures:
        return RuleResult(
            case=CASE,
            status="lookup-failed",
            detail="; ".join(failures),
            failed_lookups=["binary-publications"] * len(failures),
        )

    leftovers: list[Leftover] = []
    unconfirmed = []
    for binary in binaries:
        found = _leftovers_of(binary, publications[binary], facts, series)
        if isinstance(found, str):
            unconfirmed.append(found)
        else:
            leftovers += found
    if unconfirmed:
        return RuleResult(case=CASE, status="not-confirmed", detail="; ".join(unconfirmed))

    condition = LeftoverCondition(new_version=facts.new_version, leftovers=leftovers)
    names = list(dict.fromkeys(lo.binary for lo in leftovers))
    proposal = FileBugProposal(
        target=f"ubuntu/+source/{facts.source}",
        title=text.title(facts, names),
        body=text.body(facts, series, leftovers),
        tags=tags.for_case(CASE, series),
        subscribers=["ubuntu-archive"],
    )
    return RuleResult(case=CASE, status="matched", condition=condition, proposal=proposal)


def fix_evidence(c: FixContext) -> Evidence | None:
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
    return fixed(
        f"The leftover binaries are no longer published in {c.series}-proposed: {gone}.",
        SOURCE_URL.format(c.task.package, condition.new_version),
    )
