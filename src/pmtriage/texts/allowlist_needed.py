"""Bug text for allowlist needed: the values for
``allowlist_needed.title.txt`` and ``allowlist_needed.body.txt``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..facts import PackageFacts
from . import render

if TYPE_CHECKING:
    from ..cases.allowlist_needed import AllowlistNeededCondition, Need

#: The closure names listed at most; the count is always given (ticket 13).
CLOSURE_LIMIT = 50


def title(facts: PackageFacts, condition: AllowlistNeededCondition) -> str:
    return render(
        "allowlist_needed.title",
        dependency=condition.dependency_source,
        architecture=condition.architecture,
        blocked=facts.source,
    ).strip()


def _line(need: Need) -> str:
    what = f"{need.binary} depends on" if need.binary else "the build needs"
    via = "".join(f", whose build waits on {s}" for s in need.chain)
    return f'- {what} {need.relation}{via}: "{need.quoted}"'


def closure_text(dependency: str, architecture: str, names: list[str]) -> str:
    if not names:
        return f"Enabling {dependency} on {architecture} needs no other source."
    shown = ", ".join(names[:CLOSURE_LIMIT])
    cut = f" (the first {CLOSURE_LIMIT}; the list is cut)" if len(names) > CLOSURE_LIMIT else ""
    return (
        f"Enabling {dependency} on {architecture} also needs {len(names)} other "
        f"sources{cut}: {shown}"
    )


def body(facts: PackageFacts, series: str, condition: AllowlistNeededCondition) -> str:
    chosen = condition.chosen()
    others = [c for c in condition.candidates if c.source != chosen.source]
    other_text = ""
    if others:
        listed = ", ".join(f"{c.source} ({len(c.closure)})" for c in others)
        other_text = f"\n\nOther sources that would do, with their closure counts: {listed}"
    return render(
        "allowlist_needed.body",
        source=facts.source,
        version=facts.new_version,
        series=series,
        dependency=condition.dependency_source,
        architecture=condition.architecture,
        lines="\n".join(_line(n) for n in condition.needs),
        closure=closure_text(chosen.source, condition.architecture, chosen.closure),
        others=other_text,
    )


def comment(facts: PackageFacts, series: str, condition: AllowlistNeededCondition) -> str:
    needs = "; ".join(_line(n).removeprefix("- ") for n in condition.needs)
    return render(
        "allowlist_needed.comment",
        source=facts.source,
        version=facts.new_version,
        series=series,
        dependency=condition.dependency_source,
        architecture=condition.architecture,
        needs=needs,
    ).strip()


def stop_title(facts: PackageFacts, condition: AllowlistNeededCondition) -> str:
    return render(
        "allowlist_needed.stop_title",
        blocked=facts.source,
        dependency=condition.dependency_source,
        architecture=condition.architecture,
    ).strip()


def stop_body(facts: PackageFacts, series: str, condition: AllowlistNeededCondition) -> str:
    assert condition.declined_bug is not None
    return render(
        "allowlist_needed.stop_body",
        source=facts.source,
        version=facts.new_version,
        series=series,
        dependency=condition.dependency_source,
        architecture=condition.architecture,
        lines="\n".join(_line(n) for n in condition.needs),
        bug=str(condition.declined_bug),
        count=str(len(condition.chosen().closure)),
    )


def blocker(condition: AllowlistNeededCondition) -> str:
    """The line the package's other bugs name it by."""
    return render(
        "allowlist_needed.blocker",
        dependency=condition.dependency_source,
        architecture=condition.architecture,
    ).strip()


def unmet_blocker(
    status: str, architecture: str, relations: list[str], sources: list[str]
) -> str:
    """Needs no candidate can meet yet, by the report-only status they
    share, which is about ``sources``, maybe down a dependency wait."""
    name = status.removeprefix("dependency-").replace("-", "_")
    values = {"architecture": architecture, "needs": ", ".join(dict.fromkeys(relations))}
    if name != "no_candidate":
        values["sources"] = ", ".join(dict.fromkeys(sources))
    return render(f"allowlist_needed.blocker_{name}", **values).strip()
