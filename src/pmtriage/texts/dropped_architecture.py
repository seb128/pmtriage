"""Bug text for a dropped architecture: the values for
``dropped_architecture.title.txt`` and ``dropped_architecture.body.txt``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..facts import PackageFacts
from ..revdeps import ReverseDependencies
from . import render

if TYPE_CHECKING:
    from ..cases.dropped_architecture import DroppedArchitectureCondition


def title(facts: PackageFacts, condition: DroppedArchitectureCondition) -> str:
    return render(
        "dropped_architecture.title",
        source=facts.source,
        version=facts.new_version,
        architectures=", ".join(condition.architectures()),
    ).strip()


def _suite(series: str, pocket: str) -> str:
    return series if pocket == "Release" else f"{series}-{pocket.lower()}"


def _indented(lines: list[str]) -> str:
    return "\n".join(f"  {line}" for line in lines)


def body(
    facts: PackageFacts,
    series: str,
    condition: DroppedArchitectureCondition,
    others: dict[str, str],
    reverse: list[ReverseDependencies],
    hard: list[str],
) -> str:
    stale = [
        f"{d.architecture}: {b.binary} {b.version} in "
        + ", ".join(_suite(series, p) for p in b.pockets)
        for d in condition.dropped
        for b in d.binaries
    ]
    binaries = dict.fromkeys(b.binary for d in condition.dropped for b in d.binaries)
    note = (
        "\nNote: these packages have a hard Depends or Build-Depends on the binaries\n"
        f"and need updating or removing first: {', '.join(hard)}\n"
        if hard
        else ""
    )
    dropped = set(condition.architectures())
    lines = [
        f"missing build on {m.architecture}: {', '.join(m.binaries)} (from {m.from_version})"
        for m in facts.missing_build_on or []
        if m.architecture in dropped
    ]
    return render(
        "dropped_architecture.body",
        source=facts.source,
        version=facts.new_version,
        series=series,
        architectures=", ".join(condition.architectures()),
        stale=_indented(stale),
        evidence=_indented([f"{d.architecture}: {d.evidence}" for d in condition.dropped]),
        binaries=" ".join(binaries),
        others=_indented([f"{a}: {s}" for a, s in sorted(others.items())] or ["none"]),
        reverse_depends="\n\n".join(
            _indented([f"$ {r.command}", *r.output.splitlines()]) for r in reverse
        ),
        note=note,
        excuse_lines=_indented(lines),
    )


def blocker(condition: DroppedArchitectureCondition) -> str:
    """The line the package's other bugs name it by."""
    architectures = ", ".join(condition.architectures())
    return render("dropped_architecture.blocker", architectures=architectures).strip()
