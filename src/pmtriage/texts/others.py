"""The other blockers a bug names (backlog, journal #31): when another case
matched the same package, whatever its outcome, or the case set excuse
lines aside, the body says its remedy is one of the blockers and names the
others, without asking for them.

Each case renders its own lines from its templates while it evaluates
(``RuleResult.blocker`` and ``set_aside``); this module only gathers them
for one result's bug. The paragraph around them is ``others.txt``.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..cases import NOT_A_BLOCKER, RuleResult
from . import render


def _lines(result: RuleResult, *, own: bool) -> list[str]:
    """What blocks, by ``result``: its own line (not on its own bug, nor
    for a status that blocks nothing) and what it set aside, confirmed
    whatever its own status, each tagged with its case."""
    said = []
    if not own and result.status not in NOT_A_BLOCKER:
        if result.blocker is not None:
            said.append(result.blocker)
        elif not result.set_aside:
            said.append(render("others.unnamed", case=result.case).strip())
    said += result.set_aside
    return [f"{s} ({result.case})" for s in said]


def blockers(result: RuleResult, results: Sequence[RuleResult]) -> list[str]:
    """The other blockers of ``result``'s package, from every result of
    the package (``result`` among them), each once, in their order."""
    found: dict[str, None] = {}
    for r in results:
        for line in _lines(r, own=r is result):
            found.setdefault(line, None)
    return list(found)


def paragraph(source: str, version: str, lines: list[str]) -> str:
    return render(
        "others", source=source, version=version, blockers="\n".join(f"- {s}" for s in lines)
    )
