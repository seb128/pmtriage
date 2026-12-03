"""Bug text for a package that needs something not in Ubuntu: the values
for ``missing_from_ubuntu.title.txt`` and ``missing_from_ubuntu.body.txt``.
Each need is quoted as britney or Launchpad gave it, with the relations
nothing in Ubuntu meets."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..facts import PackageFacts
from ..lp_read import Upload
from . import render
from .ftbfs import upload_line

if TYPE_CHECKING:
    from ..cases.missing_from_ubuntu import MissingFromUbuntuCondition, Unmet

#: Relations named in a title before "and N more".
_TITLE_RELATIONS = 2


def _relations(unmet: list[Unmet]) -> list[str]:
    return list(dict.fromkeys(u.relation for u in unmet))


def title(facts: PackageFacts, condition: MissingFromUbuntuCondition) -> str:
    relations = _relations(condition.unmet)
    missing = ", ".join(relations[:_TITLE_RELATIONS])
    if len(relations) > _TITLE_RELATIONS:
        missing += f" and {len(relations) - _TITLE_RELATIONS} more"
    return render(
        "missing_from_ubuntu.title",
        source=facts.source,
        version=facts.new_version,
        missing=missing,
    ).strip()


def _need(unmet: list[Unmet]) -> str:
    """One need (a binary's Depends, or the build-dependencies) on the
    architectures where the same relations are unmet."""
    first = unmet[0]
    arches = ", ".join(dict.fromkeys(u.architecture for u in unmet))
    what = first.binary if first.path == "runtime" else "Build-dependencies"
    lines = [f"{what}, on {arches}:"]
    if first.path == "runtime":
        lines += [f"  > {q}" for q in dict.fromkeys(u.quoted for u in unmet)]
        lines.append(f"  Depends: {first.depends}")
    else:
        lines.append(f"  > Dependency wait: {first.quoted}")
    lines.append(f"  Not in Ubuntu: {', '.join(_relations(unmet))}")
    return "\n".join(lines)


def body(
    facts: PackageFacts, series: str, condition: MissingFromUbuntuCondition, upload: Upload
) -> str:
    # Grouped by what is needed and unmet, so that one Depends unmet on
    # every architecture is written once.
    by_arch: dict[tuple[str, str], list[Unmet]] = {}
    for u in condition.unmet:
        by_arch.setdefault((u.architecture, u.binary or ""), []).append(u)
    groups: dict[tuple[str, str | None, str, tuple[str, ...]], list[Unmet]] = {}
    for (_, _), items in by_arch.items():
        first = items[0]
        key = (
            first.path,
            first.binary,
            first.depends or first.quoted,
            tuple(_relations(items)),
        )
        groups.setdefault(key, []).extend(items)
    return render(
        "missing_from_ubuntu.body",
        source=facts.source,
        version=facts.new_version,
        series=series,
        needs="\n\n".join(_need(items) for items in groups.values()),
        upload=upload_line(upload),
    )


def blocker(condition: MissingFromUbuntuCondition) -> str:
    """The line the package's other bugs name it by."""
    relations = ", ".join(dict.fromkeys(u.relation for u in condition.unmet))
    return render("missing_from_ubuntu.blocker", relations=relations).strip()


def waiting_blocker(relations: list[str]) -> str:
    """What it needs is in -proposed, britney's own items included."""
    return render("missing_from_ubuntu.blocker_waiting", relations=", ".join(relations)).strip()


def present_blocker(series: str) -> str:
    return render("missing_from_ubuntu.blocker_present", series=series).strip()


def not_built_blockers(on: dict[str, list[str]]) -> list[str]:
    """What it needs on each architecture that is built on another only."""
    return [
        render(
            "missing_from_ubuntu.blocker_not_built",
            architecture=architecture,
            relations=", ".join(relations),
        ).strip()
        for architecture, relations in on.items()
    ]
