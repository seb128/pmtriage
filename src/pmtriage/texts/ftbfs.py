"""Bug text for an FTBFS: the values for ``ftbfs.title.txt`` and
``ftbfs.body.txt``. Under each log link, a found failure-extraction answer
gives its label and quotes its lines, each cut to a readable length; an
unsure one leaves the link only (ticket 02)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..builds import SUCCESS_STATE, BuildFacts, release_states
from ..facts import PackageFacts
from ..lp_read import Upload
from ..points.failure_extraction import quoted
from . import render

if TYPE_CHECKING:
    from ..cases.ftbfs import FailedArchitecture, FtbfsCondition
    from ..points.failure_extraction import Extraction


def title(facts: PackageFacts, condition: FtbfsCondition, every_architecture: bool) -> str:
    """Architectures are named only when the failure is specific to some."""
    on = "" if every_architecture else f" on {', '.join(condition.architectures())}"
    return render("ftbfs.title", source=facts.source, version=facts.new_version, on=on).strip()


def upload_line(upload: Upload) -> str:
    if upload.kind == "auto-sync":
        return "Synced from Debian automatically."
    sponsor = f", sponsored by {upload.sponsor}" if upload.sponsor else ""
    if upload.kind == "sync":
        return f"Synced from Debian by {upload.author}{sponsor}."
    return f"Uploaded by {upload.author}{sponsor}."


def _evidence(old: str, state: str | None) -> str:
    if state == SUCCESS_STATE:
        return f"built with {old}"
    if state is None:
        return f"no build record of {old} found"
    return f"Launchpad records the build of {old} as {state}"


def _regression(facts: PackageFacts, condition: FtbfsCondition) -> str:
    """Only what Launchpad records for the release version is said: a
    regression is a failure where it is not recorded as failing."""
    old = facts.old_version
    if old is None:
        return _left_in_release(facts, condition)
    assert isinstance(facts.builds, BuildFacts)
    states = release_states(facts.builds)
    by_evidence: dict[str, list[str]] = {}
    for a in condition.architectures():
        by_evidence.setdefault(_evidence(old, states.get(a)), []).append(a)
    if list(by_evidence) == [f"built with {old}"]:
        return f"Regressing architectures (built with {old}, fail now): " + (
            ", ".join(condition.architectures()) + "."
        )
    lines = [f"  {', '.join(arches)}: {said}" for said, arches in by_evidence.items()]
    return (
        f"Failing now where the release version {old} is not recorded as failing:\n"
        + "\n".join(lines)
    )


def _left_in_release(facts: PackageFacts, condition: FtbfsCondition) -> str:
    """No release version in the excuse: its "missing build on" lines are
    the evidence, naming the version whose binaries are still in the
    release on each architecture (dxvk, journal #32). A failure where no
    line is gets no such claim (Kimi's second review)."""
    lines = facts.missing_build_on or []
    failing = condition.architectures()
    by_version: dict[str, list[str]] = {}
    for m in lines:
        if m.architecture in failing:
            arches = by_version.setdefault(m.from_version, [])
            if m.architecture not in arches:
                arches.append(m.architecture)
    named = {a for arches in by_version.values() for a in arches}
    without = ", ".join(a for a in failing if a not in named)
    if not by_version:
        return render(
            "ftbfs.failing_beside_old",
            architectures=without,
            versions=", ".join(sorted({m.from_version for m in lines})),
            left=", ".join(sorted({m.architecture for m in lines})),
        ).strip()
    if len(by_version) == 1:
        [(version, arches)] = by_version.items()
        said = render(
            "ftbfs.left_in_release", version=version, architectures=", ".join(sorted(arches))
        ).strip()
    else:
        groups = [f"  {v}: {', '.join(sorted(a))}" for v, a in sorted(by_version.items())]
        said = render("ftbfs.left_in_release_several", versions="\n".join(groups)).rstrip()
    if without:
        said += "\n" + render("ftbfs.failing_without_old", architectures=without).strip()
    return said


def _log(failed: FailedArchitecture, extraction: Extraction | None) -> str:
    lines = [f"  {failed.architecture}: {failed.build_log_url}"]
    answer = extraction.effective if extraction else None
    if answer is not None and answer.outcome == "found":
        lines.append(f"    {answer.label}:")
        lines += [f"    > {quoted(line)}" for line in answer.excerpt]
    return "\n".join(lines)


def body(
    facts: PackageFacts,
    series: str,
    condition: FtbfsCondition,
    already_failing: list[str],
    upload: Upload,
    extractions: dict[str, Extraction | None],
    builder_failures: list[str],
) -> str:
    architectures = ", ".join(condition.architectures())
    if condition.kind == "regression":
        failure = _regression(facts, condition)
    else:
        failure = f"A new package, built on no architecture; failing on: {architectures}."
    context = (
        f"\nAlready failing with the release version: {', '.join(already_failing)}.\n"
        if already_failing
        else ""
    )
    if builder_failures:
        context += (
            f"\nFailed on {', '.join(builder_failures)} too, for a builder reason; "
            "a retry may fix it.\n"
        )
    return render(
        "ftbfs.body",
        source=facts.source,
        version=facts.new_version,
        series=series,
        failure=failure,
        logs="\n".join(_log(f, extractions.get(f.architecture)) for f in condition.failed),
        context=context,
        upload=upload_line(upload),
    )


def blocker(condition: FtbfsCondition) -> str:
    """The line the package's other bugs name it by."""
    architectures = ", ".join(condition.architectures())
    return render("ftbfs.blocker", architectures=architectures).strip()


def builder_blocker(architectures: list[str]) -> str:
    """A builder failure everywhere the case would file for."""
    return render("ftbfs.blocker_builder", architectures=", ".join(architectures)).strip()
