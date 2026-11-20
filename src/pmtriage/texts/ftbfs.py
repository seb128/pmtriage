"""Bug text for an FTBFS: the values for ``ftbfs.title.txt`` and
``ftbfs.body.txt``. This slice's body has log links only, as an unsure
failure extraction would (build plan, slice 10)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..facts import PackageFacts
from ..lp_read import Upload
from . import render

if TYPE_CHECKING:
    from ..cases.ftbfs import FtbfsCondition


def title(facts: PackageFacts, condition: FtbfsCondition, every_architecture: bool) -> str:
    """Architectures are named only when the failure is specific to some."""
    on = "" if every_architecture else f" on {', '.join(condition.architectures())}"
    return render("ftbfs.title", source=facts.source, version=facts.new_version, on=on).strip()


def _upload(upload: Upload) -> str:
    if upload.kind == "auto-sync":
        return "Synced from Debian automatically."
    sponsor = f", sponsored by {upload.sponsor}" if upload.sponsor else ""
    if upload.kind == "sync":
        return f"Synced from Debian by {upload.author}{sponsor}."
    return f"Uploaded by {upload.author}{sponsor}."


def body(
    facts: PackageFacts,
    series: str,
    condition: FtbfsCondition,
    already_failing: list[str],
    upload: Upload,
) -> str:
    architectures = ", ".join(condition.architectures())
    if condition.kind == "regression":
        failure = (
            f"Regressing architectures (built with {facts.old_version}, fail now): "
            f"{architectures}."
        )
    else:
        failure = f"A new package, built on no architecture; failing on: {architectures}."
    context = (
        f"\nAlready failing with the release version: {', '.join(already_failing)}.\n"
        if already_failing
        else ""
    )
    return render(
        "ftbfs.body",
        source=facts.source,
        version=facts.new_version,
        series=series,
        failure=failure,
        logs="\n".join(f"  {f.architecture}: {f.build_log_url}" for f in condition.failed),
        context=context,
        upload=_upload(upload),
    )
