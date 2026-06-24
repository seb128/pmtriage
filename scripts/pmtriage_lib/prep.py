"""Deterministic prep: build and write ``reports/<pkg>/facts.yaml`` for a package."""

from __future__ import annotations

import datetime
import glob
import os
from typing import Any, Callable

import yaml

from . import builds, buildlog, config, excuses, launchpad
from .facts import build_facts
from .status import Status, resolve


class PackageNotFound(LookupError):
    """Raised when a package has no package-in-proposed entry anywhere."""


def _newest_input_mtime(
    excuses_path: str, playbook_dir: str
) -> float:
    """Latest mtime among the analysis inputs (excuses cache + playbook files)."""
    inputs = [excuses_path, *glob.glob(os.path.join(playbook_dir, "*.md"))]
    return max(
        (os.path.getmtime(p) for p in inputs if os.path.exists(p)),
        default=0.0,
    )


def outputs_up_to_date(
    package: str,
    *,
    excuses_path: str = config.FULL_EXCUSES_PATH,
    reports_dir: str = config.REPORTS_DIR,
    playbook_dir: str = config.PLAYBOOK_DIR,
) -> bool:
    """True if ``report.md`` and ``action.yaml`` exist and are newer than every input.

    Inputs are the excuses cache and the playbook markdown (classification depends
    on both). When the outputs are at least as new as the newest input, re-running
    the analysis would reproduce the same result, so it can be skipped.
    """
    report = config.report_path(package, reports_dir)
    action = config.action_path(package, reports_dir)
    if not (os.path.exists(report) and os.path.exists(action)):
        return False
    oldest_output = min(os.path.getmtime(report), os.path.getmtime(action))
    return oldest_output >= _newest_input_mtime(excuses_path, playbook_dir)


def write_facts(
    package: str,
    *,
    excuses_path: str = config.FULL_EXCUSES_PATH,
    reports_dir: str = config.REPORTS_DIR,
    devel_series: str | None = None,
    recheck_bugs: bool = False,
    status: Status | None = None,
) -> str:
    """Build the base facts for ``package`` and write them as YAML. Returns the path.

    The package is located anywhere in the excuses report (the blockage data is
    team-independent). ``devel_series`` is resolved from Launchpad when omitted.
    """
    log = resolve(status)
    log(f"loading full excuses from {excuses_path}")
    data = excuses.load_full_excuses(excuses_path)
    entry = excuses.find_package_in_full(data, package)
    if entry is None:
        raise PackageNotFound(f"package {package!r} is not in proposed")
    log(f"found {package!r} in proposed-migration report")

    if devel_series is None:
        log("querying current devel series from Launchpad")
    series = devel_series or launchpad.devel_series()
    log(f"devel series: {series}")
    if recheck_bugs:
        log("--recheck-bugs: gathering linked-bug evidence from Launchpad")
    facts = build_facts(
        entry,
        devel_series=series,
        recheck_bugs=recheck_bugs,
    )

    out = config.facts_path(package, reports_dir)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as handle:
        yaml.safe_dump(facts, handle, sort_keys=False, default_flow_style=False)
    log(f"wrote base facts -> {out}")

    if "missingbuild" in (facts.get("reasons") or []):
        try:
            write_builds(package, facts, reports_dir=reports_dir, status=status)
        except Exception as exc:  # surface, don't crash the run
            log(f"build-records gather failed: {exc}")

    return out


def builds_path(package: str, reports_dir: str = config.REPORTS_DIR) -> str:
    return os.path.join(config.package_dir(package, reports_dir), "builds.yaml")


def write_builds(
    package: str,
    facts: dict[str, Any],
    *,
    reports_dir: str = config.REPORTS_DIR,
    get_builds: Callable[..., list[builds.BuildRecord]] = builds.get_builds,
    diagnose: Callable[..., dict[str, Any]] = buildlog.diagnose_failures,
    status: Status | None = None,
) -> str:
    """Gather candidate + release build records and write ``builds.yaml``.

    This is the deep fact that disambiguates the ambiguous ``missingbuild``
    excuse. Both the candidate and the current (release) version are fetched so
    ``classify_builds`` can run the regression check (a pre-existing failure is
    not reported). ``get_builds`` is injectable for tests (no real Launchpad).
    """
    log = resolve(status)
    candidate = facts.get("candidate-version")
    current = facts.get("current-version")
    series = facts.get("devel-series")
    missing = (facts.get("missing-builds") or {}).get("on-architectures") or []

    log(f"gathering build records for {package!r} (candidate {candidate})")
    # Candidate: scope to the devel series. The same version can be published in
    # several series (a package carried across release cycles); scoping avoids
    # duplicate per-arch records and reflects the current migration attempt.
    candidate_records = (
        get_builds(package, candidate, series=series) if candidate else []
    )
    # Release baseline: query UNSCOPED. The prior version is often inherited into
    # the devel series by binary copy and last actually built in an earlier series,
    # so it has no devel-series build records. Unscoped + newest-per-arch dedupe
    # (in get_builds) yields the right "did the old version build here" baseline
    # for the regression check.
    release_records = get_builds(package, current) if current else []

    classification = builds.classify_builds(
        candidate_records,
        missing_arches=missing,
        release_records=release_records,
    )
    log(f"build sub-verdict: {classification['sub-verdict']}")

    # Tier-1 deterministic diagnosis: when it's a genuine FTBFS, label *why* each
    # regressing arch failed from its build log, so the orchestrator drops a real
    # matcher verdict into the bug body instead of inventing one (a headline
    # ``unknown`` is the documented cue to escalate to the LLM diagnosis sub-agent).
    if classification.get("sub-verdict") == "ftbfs":
        regressions = classification.get("regressions") or []
        urls = classification.get("buildlog-urls") or {}
        if regressions and not urls:
            # No build log available for any regressing arch. Main-archive build
            # logs do not expire; a null buildlog_url means the builder crashed
            # or the job was lost before producing output. The fix is a build
            # retry, not a bug report.
            classification["reportable-ftbfs"] = False
            classification["no-build-logs"] = True
            log("no build logs for regressing arches → builder/infra problem; propose retry-build")
        else:
            diagnosis = diagnose(urls, regressions)
            classification["diagnosis"] = diagnosis
            label = diagnosis.get("label")
            # Gate: an unmet-build-dependency failure is not a reportable code FTBFS —
            # the build is waiting on its (uninstallable) build-deps. Route it to
            # nothing-to-do and record the blocking dep(s) (per playbook/ftbfs.md).
            reportable = label not in buildlog.NON_CODE_FTBFS_LABELS
            classification["reportable-ftbfs"] = reportable
            if label == "unmet-build-dependency":
                classification["blocked-build-deps"] = buildlog.extract_unmet_build_deps(
                    diagnosis
                )
            log(
                f"build-log diagnosis: {label} ({diagnosis['confidence']}); "
                f"reportable-ftbfs={reportable}"
            )

    payload: dict[str, Any] = {
        "package": package,
        "candidate-version": candidate,
        "current-version": current,
        "candidate-builds": builds.records_to_yaml(candidate_records),
        "release-builds": builds.records_to_yaml(release_records),
        "classification": classification,
        "generated-at": datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat(),
    }

    out = builds_path(package, reports_dir)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as handle:
        yaml.safe_dump(payload, handle, sort_keys=False, default_flow_style=False)
    log(f"wrote build records -> {out}")
    return out
