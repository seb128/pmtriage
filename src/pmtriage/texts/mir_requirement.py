"""Bug text for a new MIR requirement: the values for
``mir_requirement.title.txt``, ``mir_requirement.body.txt`` and, on an
existing MIR bug, ``mir_requirement.comment.txt``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..facts import PackageFacts
from . import render

if TYPE_CHECKING:
    from ..cases.mir_requirement import MirRequirementCondition


def _binaries(condition: MirRequirementCondition) -> str:
    return ", ".join(dict.fromkeys(n.dependency for n in condition.needs))


def title(condition: MirRequirementCondition) -> str:
    return render("mir_requirement.title", dependency=condition.dependency_source).strip()


def body(facts: PackageFacts, series: str, condition: MirRequirementCondition) -> str:
    # One line per (binary, dependency), not per architecture: python3-defaults'
    # six binaries on eight architectures were 48 near-identical lines.
    lines = [
        f"- {n.binary} depends on {n.dependency} ({', '.join(sorted(n.architectures))})"
        for n in condition.needs
    ]
    return render(
        "mir_requirement.body",
        source=facts.source,
        version=facts.new_version,
        series=series,
        dependency=condition.dependency_source,
        binaries=_binaries(condition),
        lines="\n".join(lines),
    )


def comment(facts: PackageFacts, series: str, condition: MirRequirementCondition) -> str:
    on: dict[str, list[str]] = {}
    for n in condition.needs:
        on.setdefault(n.binary, []).append(n.dependency)
    pairs = "; ".join(f"{b} depends on {', '.join(deps)}" for b, deps in on.items())
    return render(
        "mir_requirement.comment",
        source=facts.source,
        version=facts.new_version,
        series=series,
        dependency=condition.dependency_source,
        pairs=pairs,
    ).strip()


def blocker(condition: MirRequirementCondition) -> str:
    """The line the package's other bugs name it by."""
    binaries = ", ".join(dict.fromkeys(n.dependency for n in condition.needs))
    return render(
        "mir_requirement.blocker", binaries=binaries, dependency=condition.dependency_source
    ).strip()


def in_main_blocker(source: str, binaries: list[str]) -> str:
    """Binaries in universe whose source is in main: a promotion, not a MIR."""
    return render(
        "mir_requirement.blocker_in_main", source=source, binaries=", ".join(binaries)
    ).strip()
