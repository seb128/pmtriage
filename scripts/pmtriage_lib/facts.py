"""The base-facts builder: excuses entry -> normalized ``facts.yaml`` payload.

This is the highest-value deterministic seam in Phase 1. Given a parsed
``package-in-proposed`` excuses entry plus the development series name (resolved
from Launchpad), it produces a stable, human-pokeable dict that the orchestrator
classifies against the playbook. Optional bug rechecking enriches linked bugs
with their current Launchpad status.
"""

from __future__ import annotations

import datetime
import re
from typing import Any, Callable

from . import excuses
from .launchpad import BugSummary, bug_show as _default_bug_show

_TAG_RE = re.compile(r"<[^>]+>")
_COMPONENT_RE = re.compile(
    r"(\S+)/\S+ in \S+ cannot depend on (\S+) in (\S+)"
)
_UNSAT_RE = re.compile(r"^(\S+)/\S+ has unsatisfiable dependency")


def _strip_html(text: str) -> str:
    return _TAG_RE.sub("", text).strip()


def _unsatisfiable_binaries(excuse_lines: list[str]) -> list[str]:
    """Extract binary names that have unsatisfiable dependencies.

    Each ``"<binary>/<arch> has unsatisfiable dependency"`` line contributes
    one entry. Deduplicated: the same binary appears once per arch, we keep
    only the unique binary names.
    """
    seen: set[str] = set()
    result: list[str] = []
    for line in excuse_lines:
        m = _UNSAT_RE.match(line)
        if m:
            binary = m.group(1)
            if binary not in seen:
                seen.add(binary)
                result.append(binary)
    return result


def _strip_html(text: str) -> str:
    return _TAG_RE.sub("", text).strip()


def _component_mismatches(excuse_lines: list[str]) -> list[dict[str, str]]:
    """Extract component-mismatch entries from excuse text lines.

    Each ``"<binary>/<arch> in main cannot depend on <dep> in <component>"``
    line yields one entry. Deduplicated per ``(binary, dep)`` pair (the same
    dep appears once per arch in the excuses).
    """
    seen: set[tuple[str, str]] = set()
    result: list[dict[str, str]] = []
    for line in excuse_lines:
        m = _COMPONENT_RE.search(line)
        if m:
            binary, dep, dep_component = m.group(1), m.group(2), m.group(3)
            key = (binary, dep)
            if key not in seen:
                seen.add(key)
                result.append(
                    {"binary": binary, "dep": dep, "dep-component": dep_component}
                )
    return result


def _autopkgtest_summary(autopkgtest: dict[str, Any]) -> dict[str, Any]:
    """Summarize the per-trigger/arch autopkgtest results.

    ``autopkgtest`` maps ``"trigger/version"`` -> ``{arch: [RESULT, log, history, ...]}``.
    We count all results but only list genuine ``REGRESSION`` entries — the orchestrator
    only needs to act on those. ALWAYSFAIL, OLD_PASS, NEUTRAL etc. are pre-existing or
    non-blocking and would bloat facts.yaml for popular packages with many reverse-deps.
    The history URL (index 2) is captured alongside the log URL so the orchestrator
    can check for more recent runs without constructing the URL itself.
    """
    counts: dict[str, int] = {}
    regressions: list[dict[str, str]] = []
    for trigger, arches in sorted(autopkgtest.items()):
        if not isinstance(arches, dict):
            continue
        for arch, payload in sorted(arches.items()):
            result = None
            log = None
            history = None
            if isinstance(payload, list) and payload:
                result = str(payload[0])
                if len(payload) > 1 and payload[1]:
                    log = str(payload[1])
                if len(payload) > 2 and payload[2]:
                    history = str(payload[2])
            elif payload is not None:
                result = str(payload)
            if result is None:
                continue
            counts[result] = counts.get(result, 0) + 1
            if result.upper() == "REGRESSION":
                item = {"trigger": trigger, "arch": arch, "result": result}
                if log:
                    item["log"] = log
                if history:
                    item["history"] = history
                regressions.append(item)
    return {"counts": counts, "regressions": regressions}


def _linked_bugs(
    policy_info: dict[str, Any],
) -> list[dict[str, Any]]:
    """Extract bugs linked on the excuse (tagged ``update-excuse`` upstream)."""
    bugs: list[dict[str, Any]] = []
    seen: set[str] = set()

    update_excuse = policy_info.get("update-excuse")
    if isinstance(update_excuse, dict):
        for bug_id in update_excuse:
            sid = str(bug_id)
            if not sid.isdigit():
                continue  # skip non-bug keys like "verdict"
            if sid not in seen:
                seen.add(sid)
                bugs.append({"id": sid, "source": "update-excuse"})

    rc = policy_info.get("rc-bugs")
    if isinstance(rc, dict):
        for key in ("unique-source-bugs", "shared-bugs", "unique-target-bugs"):
            for bug_id in rc.get(key) or []:
                sid = str(bug_id)
                if sid not in seen:
                    seen.add(sid)
                    bugs.append({"id": sid, "source": f"rc-bugs/{key}"})
    return bugs


_DESCRIPTION_EXCERPT = 600


def _recheck_evidence(
    summary: BugSummary,
    *,
    candidate_version: str | None,
    devel_series: str | None,
    package: str | None = None,
) -> dict[str, Any]:
    """Build deterministic evidence for the agent to judge bug relevance.

    We gather the bug title + a description excerpt and cheap substring flags;
    the *decision* of whether the bug still covers the current blockers is left
    to the orchestrator (see ``playbook/bug-already-linked.md``). Bug status is
    omitted because the excuses report only links open bugs.
    """
    title = summary.title or ""
    description = summary.description or ""
    haystack = f"{title}\n{description}".lower()

    evidence: dict[str, Any] = {
        "title": summary.title,
        "mentions-candidate-version": bool(
            candidate_version and candidate_version.lower() in haystack
        ),
        "mentions-devel-series": bool(
            devel_series and devel_series.lower() in haystack
        ),
    }

    # Authoritative coverage signal: a bug *task* explicitly targeting the devel
    # series means the bug already tracks the current blockage, even when the
    # (older) description never names the series. This outranks the text flags.
    # Restrict to tasks for the package being triaged — a single bug can affect
    # several packages, and a series task on a *different* package does not cover
    # this one.
    series_tasks = summary.series_tasks or []
    if package:
        series_tasks = [
            t
            for t in series_tasks
            if (t.get("package") or "").lower() == package.lower()
        ]
    if series_tasks:
        evidence["series-tasks"] = series_tasks
    devel_task = next(
        (
            t
            for t in series_tasks
            if devel_series and (t.get("series") or "").lower() == devel_series.lower()
        ),
        None,
    )
    evidence["targets-devel-series"] = devel_task is not None
    if devel_task:
        evidence["devel-series-task"] = devel_task

    if description:
        excerpt = description.strip()
        if len(excerpt) > _DESCRIPTION_EXCERPT:
            excerpt = excerpt[:_DESCRIPTION_EXCERPT].rstrip() + "…"
        evidence["description-excerpt"] = excerpt
    return evidence


def build_facts(
    entry: dict[str, Any],
    *,
    devel_series: str,
    recheck_bugs: bool = False,
    bug_show: Callable[[str], BugSummary] = _default_bug_show,
    now: datetime.datetime | None = None,
) -> dict[str, Any]:
    """Build the normalized base-facts dict for one excuses entry.

    The blockage data is team-independent, so no team is part of the facts.
    """
    items = excuses.entry_dictitems(entry)
    policy_info = items.get("policy_info") or {}

    package = entry.get("package_in_proposed") or items.get("source")

    raw_excuses = items.get("excuses") or []
    excuse_lines = [_strip_html(line) for line in raw_excuses if line]

    facts: dict[str, Any] = {
        "package": package,
        "devel-series": devel_series,
        "current-version": items.get("old-version"),
        "candidate-version": items.get("new-version"),
        "is-candidate": bool(items.get("is-candidate")),
        "reasons": list(items.get("reason") or []),
        "verdict": items.get("migration-policy-verdict"),
        "excuses": excuse_lines,
    }

    missing = items.get("missing-builds")
    if missing:
        facts["missing-builds"] = {
            "on-architectures": list(missing.get("on-architectures") or []),
            "on-unimportant-architectures": list(
                missing.get("on-unimportant-architectures") or []
            ),
        }

    deps = items.get("dependencies")
    if deps:
        facts["dependencies"] = {
            "blocked-by": list(deps.get("blocked-by") or []),
            "migrate-after": list(deps.get("migrate-after") or []),
        }

    autopkgtest = policy_info.get("autopkgtest")
    if isinstance(autopkgtest, dict) and autopkgtest:
        facts["autopkgtest"] = _autopkgtest_summary(autopkgtest)

    mismatches = _component_mismatches(excuse_lines)
    if mismatches:
        facts["component-mismatches"] = mismatches

    unsat = _unsatisfiable_binaries(excuse_lines)
    if unsat:
        facts["unsatisfiable-binaries"] = unsat

    age = policy_info.get("age")
    if isinstance(age, dict) and age:
        facts["age"] = {
            "current-age": age.get("current-age"),
            "age-requirement": age.get("age-requirement"),
        }

    linked = _linked_bugs(policy_info)
    if recheck_bugs and linked:
        candidate_version = items.get("new-version")
        for bug in linked:
            try:
                summary = bug_show(bug["id"])
                bug["recheck"] = _recheck_evidence(
                    summary,
                    candidate_version=candidate_version,
                    devel_series=devel_series,
                    package=package,
                )
            except Exception as exc:  # surface, don't crash the run
                bug["recheck"] = {"error": str(exc)}
    if linked:
        facts["linked-bugs"] = linked
    facts["recheck-bugs"] = bool(recheck_bugs)

    moment = now or datetime.datetime.now(datetime.timezone.utc)
    facts["generated-at"] = moment.replace(microsecond=0).isoformat()
    return facts
