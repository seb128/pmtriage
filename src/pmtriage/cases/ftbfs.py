"""Case ``ftbfs``: the candidate fails to build in its own source (ticket 01).

- *regression*: "Failed to build" at sbuild's ``build`` stage on an
  architecture where the release version did not fail;
- *new package* (no release version): built on no architecture, nothing
  pending, and one or more such failures.

A failure at ``install-deps`` is not this case (ticket 02), nor one already
present with the release version, a builder fault, or a pending build.
"""

from __future__ import annotations

from typing import Literal

from .. import tags
from ..builds import (
    BUILDING_STATES,
    SUCCESS_STATE,
    BuildFacts,
    BuildRecord,
    BuildsReadFailed,
    failing_in_release,
)
from ..facts import PackageFacts
from ..lp_read import LookupFailedError, Reader, Upload
from ..model import Model
from ..proposals import FileBugProposal
from ..texts import ftbfs as text
from . import Condition, RuleResult

CASE = "ftbfs"
REASONS = frozenset({"missingbuild", "no-binaries"})
#: The sbuild stage where a failure is the package's own (ticket 02).
BUILD_STAGE = "build"


class FailedArchitecture(Model):
    architecture: str
    build_log_url: str
    #: The log's SHA-256 name in the store.
    log: str | None


class FtbfsCondition(Condition):
    """The filing condition: the architectures that fail in the package's own build."""

    new_version: str
    kind: Literal["regression", "new-package"]
    failed: list[FailedArchitecture]

    def architectures(self) -> list[str]:
        return sorted(f.architecture for f in self.failed)


def _counting(builds: BuildFacts) -> list[BuildRecord]:
    """The record that counts on each architecture: the newest series'."""
    chosen: dict[str, BuildRecord] = {}
    for r in builds.candidate:
        chosen.setdefault(r.architecture, r)
    return [chosen[a] for a in sorted(chosen)]


def _log_urls(builds: BuildFacts) -> dict[str, str]:
    return {r.architecture: r.build_log_url for r in _counting(builds) if r.build_log_url}


def evaluate(facts: PackageFacts, reader: Reader, *, series: str) -> RuleResult:
    if not REASONS & set(facts.reasons):
        return RuleResult(case=CASE, status="not-matched")
    builds = facts.builds
    if isinstance(builds, BuildsReadFailed):
        # Counted once, on the package's build facts.
        return RuleResult(
            case=CASE, status="lookup-failed", detail=f"{builds.failed_lookup} not read"
        )
    if builds is None:
        raise AssertionError(f"{facts.source}: a build reason without build facts")
    urls = _log_urls(builds)
    failed = [
        FailedArchitecture(
            architecture=m.architecture, build_log_url=urls[m.architecture], log=m.log
        )
        for m in sorted(builds.missing, key=lambda m: m.architecture)
        if m.state == "failed" and m.fail_stage == BUILD_STAGE
    ]
    if not failed:
        return RuleResult(case=CASE, status="not-matched")
    kind: Literal["regression", "new-package"] = "regression"
    if facts.old_version is None:
        # Built somewhere, a new package migrates without the failing
        # architectures; still building, it may yet.
        kind = "new-package"
        states = {r.state for r in _counting(builds)}
        if SUCCESS_STATE in states or states & BUILDING_STATES:
            return RuleResult(case=CASE, status="not-matched")
    condition = FtbfsCondition(new_version=facts.new_version, kind=kind, failed=failed)
    try:
        upload = reader.upload(facts.source, facts.new_version)
    except LookupFailedError as exc:
        return RuleResult(
            case=CASE, status="lookup-failed", detail=str(exc), failed_lookups=["upload"]
        )
    already = failing_in_release(builds)
    every = set(condition.architectures()) | set(already) >= {
        r.architecture for r in _counting(builds)
    }
    assignee, subscribers = _assignment(upload)
    proposal = FileBugProposal(
        target=f"ubuntu/+source/{facts.source}",
        title=text.title(facts, condition, every),
        body=text.body(facts, series, condition, already, upload),
        tags=tags.for_case(CASE, series),
        subscribers=subscribers,
        assignee=assignee,
    )
    return RuleResult(
        case=CASE,
        status="matched",
        detail=f"{kind}: {', '.join(condition.architectures())}; {_who(assignee, subscribers)}",
        condition=condition,
        proposal=proposal,
    )


def _assignment(upload: Upload) -> tuple[str | None, list[str]]:
    """Ticket 01: the author is assigned and a sponsor subscribed; an
    automatic sync is nobody's. A sync by hand is the developer's, as an
    upload is (Sebastien, 2026-11-20)."""
    if upload.kind == "auto-sync":
        return None, []
    return upload.author, [upload.sponsor] if upload.sponsor else []


def _who(assignee: str | None, subscribers: list[str]) -> str:
    if assignee is None:
        return "unassigned (automatic sync)"
    sponsor = f", subscribe {', '.join(subscribers)}" if subscribers else ""
    return f"assign {assignee}{sponsor}"
