"""Bug text for a leftover binary in -proposed: the values for
``leftover_binary.title.txt`` and ``leftover_binary.body.txt``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..facts import PackageFacts
from . import render

if TYPE_CHECKING:
    from ..cases.leftover_binary import Leftover, LeftoverCondition


def title(facts: PackageFacts, binaries: list[str]) -> str:
    return render(
        "leftover_binary.title",
        source=facts.source,
        version=facts.new_version,
        binaries=", ".join(binaries),
    ).strip()


def _versions(lo: Leftover) -> str:
    if lo.binary_version == lo.source_version:
        return lo.binary_version
    return f"{lo.binary_version} (source {lo.source_version})"


def body(facts: PackageFacts, series: str, leftovers: list[Leftover]) -> str:
    published = "\n".join(
        f"  {lo.binary} {_versions(lo)}: {', '.join(lo.architectures)}" for lo in leftovers
    )
    lines = "\n".join(
        f"  old binaries left on {o.architecture}: {', '.join(o.binaries)} (from {o.from_version})"
        for o in facts.old_binaries_left
    )
    return render(
        "leftover_binary.body",
        source=facts.source,
        version=facts.new_version,
        series=series,
        published=published,
        excuse_lines=lines,
    )


def blocker(condition: LeftoverCondition) -> str:
    """The line the package's other bugs name it by."""
    binaries = ", ".join(dict.fromkeys(lo.binary for lo in condition.leftovers))
    return render("leftover_binary.blocker", binaries=binaries).strip()
