"""Case ``leftover-binary``: -proposed holds a binary the newest upload no longer builds.

Rule (ticket 01): the excuse carries the ``cruft`` reason, and Launchpad
confirms the newest upload did not build that binary. The same read gives
the architectures where it is still published.
"""

from __future__ import annotations

from typing import Literal

from .. import tags
from ..facts import Model, PackageFacts
from ..lp_read import LookupFailedError, Reader
from ..proposals import FileBugProposal
from ..texts import leftover_binary as text

CASE = "leftover-binary"
REASON = "cruft"


class Leftover(Model):
    binary: str
    from_version: str
    architectures: list[str]


class LeftoverCondition(Model):
    """The filing condition: what was left over when the bug was proposed."""

    new_version: str
    leftovers: list[Leftover]


class RuleResult(Model):
    case: str
    status: Literal["not-matched", "matched", "not-confirmed", "lookup-failed"]
    detail: str | None = None
    condition: LeftoverCondition | None = None
    proposal: FileBugProposal | None = None


def _leftover_binaries(facts: PackageFacts) -> list[tuple[str, str]]:
    seen: dict[str, str] = {}
    for line in facts.old_binaries_left:
        for binary in line.binaries:
            seen.setdefault(binary, line.from_version)
    return list(seen.items())


def evaluate(facts: PackageFacts, reader: Reader, *, series: str) -> RuleResult:
    if REASON not in facts.reasons:
        return RuleResult(case=CASE, status="not-matched")
    binaries = _leftover_binaries(facts)
    if not binaries:
        return RuleResult(
            case=CASE, status="not-confirmed", detail="cruft reason without a leftover line"
        )
    leftovers = []
    for binary, from_version in binaries:
        try:
            pubs = reader.proposed_binary_publications(series, binary)
        except LookupFailedError as exc:
            return RuleResult(case=CASE, status="lookup-failed", detail=f"{binary}: {exc}")
        ours = [p for p in pubs if p.source == facts.source]
        rebuilt = sorted({p.architecture for p in ours if p.source_version == facts.new_version})
        if rebuilt:
            return RuleResult(
                case=CASE,
                status="not-confirmed",
                detail=f"{binary} is published from {facts.new_version} on {', '.join(rebuilt)}",
            )
        arches = sorted({p.architecture for p in ours})
        if not arches:
            return RuleResult(
                case=CASE,
                status="not-confirmed",
                detail=f"{binary} is no longer published in {series}-proposed",
            )
        leftovers.append(Leftover(binary=binary, from_version=from_version, architectures=arches))

    condition = LeftoverCondition(new_version=facts.new_version, leftovers=leftovers)
    names = [lo.binary for lo in leftovers]
    proposal = FileBugProposal(
        target=f"ubuntu/+source/{facts.source}",
        title=text.title(facts, names),
        body=text.body(
            facts, series, [(lo.binary, lo.from_version, lo.architectures) for lo in leftovers]
        ),
        tags=tags.for_case(CASE, series),
        subscribers=["ubuntu-archive"],
    )
    return RuleResult(case=CASE, status="matched", condition=condition, proposal=proposal)
