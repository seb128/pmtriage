"""Case ``ftbfs``: the candidate fails to build in its own source (ticket 01).

- *regression*: "Failed to build" at sbuild's ``build`` stage on an
  architecture where the release version did not fail;
- *new package* (no release version): built on no architecture, nothing
  pending, and one or more such failures. An excuse with no old version
  whose "missing build on" lines name an older version's binaries still in
  the release is a regression, not a new package: britney waits for them.

A failure at ``install-deps`` is not this case (ticket 02), nor one already
present with the release version, a builder fault, or a pending build.

Each failing architecture's log goes to the failure-extraction point
(slice 11): a found answer puts its label and lines in the body, an unsure
one leaves the log link only, and ``builder-failure`` takes the
architecture out of the filing; with none left, nothing is filed.
"""

from __future__ import annotations

from typing import Literal

from .. import buildlog, builds, tags
from ..builds import (
    BUILDING_STATES,
    SUCCESS_STATE,
    BuildFacts,
    BuildRecord,
    BuildsReadFailed,
    failing_in_release,
)
from ..facts import PackageFacts
from ..fix_evidence import SOURCE_URL, Evidence, FixContext, fixed, newest_active
from ..lp_read import LookupFailedError, Reader, Upload
from ..model import Model
from ..points import failure_extraction
from ..points.failure_extraction import BUILDER_FAILURE, Extraction, FailureExtractionInput
from ..proposals import FileBugProposal
from ..teams import TeamMapping
from ..texts import ftbfs as text
from . import Condition, ReadLog, RuleResult, SharedKeyHeld, described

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


def _extract(
    facts: PackageFacts, failed: FailedArchitecture, read_log: ReadLog
) -> Extraction | None:
    """The failure-extraction answer for one architecture; None without a
    stored log (a payload from before the logs were kept)."""
    if failed.log is None:
        return None
    log = buildlog.text(read_log(failed.log)).decode("utf-8", "replace")
    inp = FailureExtractionInput(
        source=facts.source,
        version=facts.new_version,
        architecture=failed.architecture,
        log=failed.log,
        stage=failure_extraction.failing_stage(log),
    )
    return failure_extraction.extract(inp, log)


def _is_builder_failure(extraction: Extraction | None) -> bool:
    return extraction is not None and extraction.effective.label == BUILDER_FAILURE


def evaluate(
    facts: PackageFacts,
    reader: Reader,
    *,
    series: str,
    read_log: ReadLog,
    team_mapping: TeamMapping | None = None,
    shared_key_held: SharedKeyHeld | None = None,
) -> list[RuleResult]:
    """One result: the case decides the package as a whole."""
    result = _evaluate(facts, reader, series=series, read_log=read_log, team_mapping=team_mapping)
    return described([result], FtbfsCondition, text.blocker)


def _evaluate(
    facts: PackageFacts,
    reader: Reader,
    *,
    series: str,
    read_log: ReadLog,
    team_mapping: TeamMapping | None = None,
) -> RuleResult:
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
        # A missing-build line names an older version's binaries still in
        # the release on its architecture, which britney waits for: a
        # failure there regresses, whatever the excuse's header says (dxvk,
        # journal #32). A failure where no line is, nothing old is left to
        # wait for (ticket 09): the new-package rule decides it, built or
        # pending somewhere, it migrates without it; still building, it may
        # yet. Decided before any log is read: no match needs no extraction.
        left = {m.architecture for m in facts.missing_build_on or []}
        states = {r.state for r in _counting(builds)}
        unblocked = SUCCESS_STATE in states or bool(states & BUILDING_STATES)
        failed = [f for f in failed if f.architecture in left or not unblocked]
        if not failed:
            return RuleResult(case=CASE, status="not-matched")
        if not left:
            # Never "a new package" beside binaries left in the release.
            kind = "new-package"
    found = {f.architecture: _extract(facts, f, read_log) for f in failed}
    extractions = [e for e in found.values() if e is not None]
    builder_failures = sorted(a for a, e in found.items() if _is_builder_failure(e))
    failed = [f for f in failed if f.architecture not in builder_failures]
    if not failed:
        return RuleResult(
            case=CASE,
            status="builder-failure",
            detail=f"builder failure on {', '.join(builder_failures)}: a retry may fix it",
            extractions=extractions,
            blocker=text.builder_blocker(builder_failures),
        )
    condition = FtbfsCondition(new_version=facts.new_version, kind=kind, failed=failed)
    try:
        upload = reader.upload(facts.source, facts.new_version)
    except LookupFailedError as exc:
        return RuleResult(
            case=CASE,
            status="lookup-failed",
            detail=str(exc),
            failed_lookups=["upload"],
            extractions=extractions,
        )
    already = failing_in_release(builds)
    every = set(condition.architectures()) | set(already) >= {
        r.architecture for r in _counting(builds)
    }
    assignee, subscribers = assignment(upload)
    proposal = FileBugProposal(
        target=f"ubuntu/+source/{facts.source}",
        title=text.title(facts, condition, every),
        body=text.body(facts, series, condition, already, upload, found, builder_failures),
        tags=tags.for_case(CASE, series),
        subscribers=subscribers,
        assignee=assignee,
    )
    return RuleResult(
        case=CASE,
        status="matched",
        detail=f"{kind}: {', '.join(condition.architectures())}; {who(assignee, subscribers)}; "
        + _extracted(condition, found),
        condition=condition,
        proposal=proposal,
        extractions=extractions,
        # The builder failures still block: the package's other bugs name
        # them with the match (its own says so in its body).
        blocker="; ".join(
            [text.blocker(condition)]
            + ([text.builder_blocker(builder_failures)] if builder_failures else [])
        ),
    )


def _extracted(condition: FtbfsCondition, found: dict[str, Extraction | None]) -> str:
    """What failure extraction gave each architecture filed for."""
    said = []
    for a in condition.architectures():
        extraction = found.get(a)
        label = extraction.effective.label if extraction else None
        said.append(f"{a} {label or 'log links only'}")
    return ", ".join(said)


def assignment(upload: Upload) -> tuple[str | None, list[str]]:
    """Ticket 01: the author is assigned and a sponsor subscribed; an
    automatic sync is nobody's. A sync by hand is the developer's, as an
    upload is (Sebastien, 2026-11-20)."""
    if upload.kind == "auto-sync":
        return None, []
    return upload.author, [upload.sponsor] if upload.sponsor else []


def who(assignee: str | None, subscribers: list[str]) -> str:
    if assignee is None:
        return "unassigned (automatic sync)"
    sponsor = f", subscribe {', '.join(subscribers)}" if subscribers else ""
    return f"assign {assignee}{sponsor}"


def fix_evidence(c: FixContext) -> Evidence | None:
    """A version at least the filed one built on every architecture failing
    in the latest run that matched, in the task's blockage: this run's
    match, else the latest stored, else the filed condition. A lookup
    failure this run raises: no close on a set it could not read."""
    this_run = c.view.results.get((c.task.package, c.own.key.case), [])
    if any(r.outcome == "lookup-failed" for r in this_run):
        # This run could not say which architectures fail: no close on a
        # stale set (ticket 04, lookup failure).
        raise LookupFailedError(f"{c.task.package}: ftbfs lookup failed this run")
    current = [r.condition for r in this_run if isinstance(r.condition, FtbfsCondition)]
    condition = current[0] if current else c.latest_condition() or c.own.condition
    if not isinstance(condition, FtbfsCondition) or c.task.version is None:
        return None
    archs = condition.architectures()
    version = newest_active(c.reader, c.series, c.task.package, c.task.version)
    if version is None or not archs:
        return None
    chosen = builds.selected(c.reader.source_builds(c.task.package, version, archs))
    if not all(a in chosen and chosen[a].state == builds.SUCCESS_STATE for a in archs):
        return None
    return fixed(
        f"{c.task.package} {version} built successfully on {', '.join(archs)}, "
        "the architectures it failed to build on.",
        SOURCE_URL.format(c.task.package, version),
    )
