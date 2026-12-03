"""The other blockers a bug names (backlog, journal #31): when another case
matched the same package, whatever its outcome, or the case set excuse
lines aside, the body says its remedy is one of the blockers and names the
others, without asking for them. Each is one short line, from the other
result's condition when it has one, else from its case alone; the
paragraph around them is ``others.txt``."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from . import render

if TYPE_CHECKING:
    from ..cases import RuleResult, SetAside
    from ..cases.allowlist_needed import AllowlistNeededCondition
    from ..cases.dropped_architecture import DroppedArchitectureCondition
    from ..cases.ftbfs import FtbfsCondition
    from ..cases.leftover_binary import LeftoverCondition
    from ..cases.mir_requirement import MirRequirementCondition
    from ..cases.missing_from_ubuntu import MissingFromUbuntuCondition

#: Statuses that say nothing blocks: the rule did not match, or could not tell.
_NOT_A_BLOCKER = frozenset({"not-matched", "lookup-failed", "not-confirmed"})

#: What each case says when the result has no condition to be precise with.
_GENERIC: dict[str, str] = {
    "leftover-binary": "binaries an earlier upload built, still published in -proposed",
    "dropped-architecture": "NBS binaries on an architecture where it no longer builds",
    "ftbfs": "fails to build",
    "missing-from-ubuntu": "needs something Ubuntu does not provide",
    "mir-requirement": "binaries in main depend on binaries in universe",
    "allowlist-needed": "needs a dependency not built on one of its architectures",
}


def _leftover(c: LeftoverCondition) -> str:
    binaries = ", ".join(dict.fromkeys(lo.binary for lo in c.leftovers))
    return f"{_GENERIC['leftover-binary']}: {binaries}"


def _dropped(c: DroppedArchitectureCondition) -> str:
    on = ", ".join(c.architectures())
    return f"NBS binaries still published on {on}, where it no longer builds"


def _ftbfs(c: FtbfsCondition) -> str:
    return f"fails to build on {', '.join(c.architectures())}"


def _missing(c: MissingFromUbuntuCondition) -> str:
    relations = ", ".join(dict.fromkeys(u.relation for u in c.unmet))
    return f"needs {relations}, which Ubuntu does not provide"


def _mir(c: MirRequirementCondition) -> str:
    deps = ", ".join(dict.fromkeys(n.dependency for n in c.needs))
    return f"binaries in main depend on {deps}, of {c.dependency_source} in universe"


def _allowlist(c: AllowlistNeededCondition) -> str:
    return (
        f"needs {c.dependency_source} on {c.architecture}, "
        "where it is not built"
    )


#: Each case's line, from its own condition class.
_FROM_CONDITION: dict[str, Callable[[Any], str]] = {
    "leftover-binary": _leftover,
    "dropped-architecture": _dropped,
    "ftbfs": _ftbfs,
    "missing-from-ubuntu": _missing,
    "mir-requirement": _mir,
    "allowlist-needed": _allowlist,
}


def _set_aside(aside: SetAside) -> str:
    return (
        f"binaries in main depend on {', '.join(aside.binaries)}, in universe "
        f"though their source {aside.source} is in main"
    )


def _lines(result: RuleResult, *, own: bool) -> list[str]:
    """What blocks, by ``result``: its condition (unless it is the bug's
    own) and the lines it set aside, each tagged with its case."""
    said = []
    if not own:
        if result.condition is not None:
            said.append(_FROM_CONDITION[result.case](result.condition))
        elif not result.set_aside:
            said.append(_GENERIC[result.case])
    said += [_set_aside(a) for a in result.set_aside]
    return [f"{s} ({result.case})" for s in said]


def blockers(result: RuleResult, results: Sequence[RuleResult]) -> list[str]:
    """The other blockers of ``result``'s package, from every result of
    the package (``result`` among them), each once, in their order."""
    found: dict[str, None] = {}
    for r in results:
        if r.status in _NOT_A_BLOCKER:
            continue
        for line in _lines(r, own=r is result):
            found.setdefault(line, None)
    return list(found)


def paragraph(source: str, version: str, lines: list[str]) -> str:
    return render(
        "others", source=source, version=version, blockers="\n".join(f"- {s}" for s in lines)
    )
