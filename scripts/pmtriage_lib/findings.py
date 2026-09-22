"""Group raw blocker entries from ``facts.yaml`` into distinct *findings*.

A *finding* is one story with one fix, and it is what the orchestrator should
spend a single agent invocation on.  The raw lists in ``facts.yaml`` are far
more granular than that: an autopkgtest regression is recorded per
``(trigger, arch)`` pair, so a single broken reverse-dependency shows up once
per architecture it was tested on.

Grouping by trigger *source* (dropping both the trigger version and the
architecture) collapses those back into one finding.  ``rich`` for example has
7 regression entries that are really 2 stories: ``cmd2`` failing on 6
architectures, and ``python-meshio`` on 1.  The affected architectures are
payload of the finding, not part of its identity -- "cmd2's tests fail on 6
architectures" is one bug report, not six.
"""

from __future__ import annotations

from typing import Any

#: ``latest_result`` values that mean the regression no longer needs triage.
#: ``pass``/``neutral`` mean a later run superseded the failure; ``running``
#: means the answer is not in yet.  Anything else -- crucially including
#: ``unknown``, which is what we get when the history page could not be
#: fetched -- is *not* filtered: absence of evidence is not evidence of a pass.
RESOLVED_RESULTS = frozenset({"pass", "neutral", "running"})


def _trigger_source(trigger: str) -> str:
    """Return the source package name from a ``"source/version"`` trigger."""
    return str(trigger or "unknown").split("/", 1)[0]


def genuine_regressions(facts: dict[str, Any]) -> list[dict[str, Any]]:
    """Return only the entries that are actually ``result: REGRESSION``.

    ``facts.py`` already filters this when it writes ``facts.yaml``, but
    reports generated before that filter existed -- and any hand-edited file --
    can carry ``ALWAYSFAIL``/``OLD_PASS``/``RUNNING`` entries too.  Those are
    pre-existing or non-blocking and must never reach the agent.
    """
    autopkgtest = facts.get("autopkgtest") or {}
    entries = autopkgtest.get("regressions") or []
    return [
        entry
        for entry in entries
        if isinstance(entry, dict)
        and str(entry.get("result") or "REGRESSION").upper() == "REGRESSION"
    ]


def autopkgtest_findings(facts: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Group autopkgtest regressions into findings.

    Returns ``(findings, deferred)`` where ``findings`` need investigation and
    ``deferred`` names the trigger sources that were dropped because a later
    run already resolved them or is still in flight.  The caller needs the
    second list to tell "nothing was blocking" apart from "everything that was
    blocking has already been answered elsewhere".
    """
    grouped: dict[str, dict[str, Any]] = {}
    deferred: set[str] = set()

    for entry in genuine_regressions(facts):
        source = _trigger_source(entry.get("trigger", ""))
        latest = str(entry.get("latest_result") or "unknown").lower()
        if latest in RESOLVED_RESULTS:
            deferred.add(source)
            continue

        finding = grouped.setdefault(
            source,
            {"kind": "autopkgtest", "source": source, "arches": [], "entries": []},
        )
        arch = entry.get("arch")
        if arch and arch not in finding["arches"]:
            finding["arches"].append(arch)
        finding["entries"].append(entry)

    for finding in grouped.values():
        finding["arches"].sort()

    findings = [grouped[source] for source in sorted(grouped)]
    # A source with one arch still failing is not deferred, even if its other
    # arches passed on a later run.
    return findings, sorted(deferred - set(grouped))
