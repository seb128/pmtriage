"""Deterministic prep: build and write ``reports/<pkg>/facts.yaml`` for a package."""

from __future__ import annotations

import glob
import os

import yaml

from . import config, excuses, launchpad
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
    excuses_path: str = config.EXCUSES_PATH,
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
    excuses_path: str = config.EXCUSES_PATH,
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
    log(f"loading excuses report from {excuses_path}")
    data = excuses.load_excuses(excuses_path)
    entry = excuses.find_package_anywhere(data, package)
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
    return out
