"""Deterministic prep: build and write ``reports/<pkg>/facts.yaml`` for a package."""

from __future__ import annotations

import datetime
import os
import subprocess
from typing import Any, Callable

import yaml

from . import actions, atp_fetch, buildlog, builds, config, debian, excuses, revdeps
from .facts import build_facts
from .status import Status, resolve


def _lpcli_bug_search(package: str) -> list[dict[str, str]]:
    """Run ``lpcli bug search`` for *package* and return a list of bug dicts.

    Each dict has ``id`` and ``title``.  Returns an empty list on any error
    (network failure, lpcli not found, etc.) so the orchestrator can still run.
    """
    try:
        result = subprocess.run(
            ["lpcli", "bug", "search", "--target", "ubuntu", "--package", package],
            capture_output=True,
            text=True,
            timeout=30,
        )
        bugs = []
        for line in result.stdout.splitlines():
            # lpcli table rows look like: │ 1234567 ┆ Title … ┆ Status ┆ Target │
            parts = [p.strip() for p in line.replace("┆", "│").split("│") if p.strip()]
            if len(parts) >= 2 and parts[0].isdigit():
                bugs.append({"id": parts[0], "title": parts[1]})
        return bugs
    except Exception:
        return []


def _rmadison(package: str, series: str) -> str:
    """Run ``rmadison`` for *package* across release and proposed pockets."""
    try:
        result = subprocess.run(
            ["rmadison", "-s", f"{series},{series}-proposed", package],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return result.stdout.strip()
    except Exception:
        return ""


def _changelog_entry(package: str, version: str, series: str) -> str:
    """Fetch and extract the changelog entry for *package* at *version*.

    Uses changelogs.ubuntu.com.  The component is derived from the ``rmadison``
    output for the source package.  Returns an empty string on any failure.
    """
    try:
        # Derive component from rmadison source output.
        mad = _rmadison(package, series)
        component = "main"
        for line in mad.splitlines():
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 3:
                suite_comp = parts[2]  # e.g. "stonking/universe"
                if "/" in suite_comp:
                    component = suite_comp.split("/")[1].strip()
                    break

        # Pool subdirectory: lib* → first 4 chars, everything else → first char.
        first = package[:4] if package.startswith("lib") else package[0]
        url = (
            f"https://changelogs.ubuntu.com/changelogs/pool/"
            f"{component}/{first}/{package}/{package}_{version}/changelog"
        )
        result = subprocess.run(
            ["curl", "-sLf", "--max-time", "15", url],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if result.returncode != 0 or not result.stdout.strip():
            return ""

        # Extract only the first changelog entry (the one for *version*).
        lines = result.stdout.splitlines()
        entry: list[str] = []
        for line in lines:
            if not entry and not line.startswith(f"{package} ("):
                continue  # skip until the first entry header
            entry.append(line)
            if line.startswith(" -- "):
                break  # end of first entry
        return "\n".join(entry)
    except Exception:
        return ""


def _rmadison_removal_pockets(
    rmadison_raw: str, excluded_arches: list[str], series: str
) -> list[str]:
    """Parse *rmadison_raw* and return the pockets that contain any of *excluded_arches*.

    Returns a sorted list of pocket names (e.g. ``["stonking"]`` or
    ``["stonking", "stonking-proposed"]``) where the NBS binaries still exist
    and need to be removed.  Only the release and proposed pockets of *series*
    are considered.
    """
    pockets_with_nbs: set[str] = set()
    release_pocket = series
    proposed_pocket = f"{series}-proposed"

    for line in rmadison_raw.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 4:
            continue
        suite_comp = parts[2]  # e.g. "stonking/universe" or "stonking-proposed/universe"
        suite = suite_comp.split("/")[0].strip()
        if suite not in (release_pocket, proposed_pocket):
            continue
        arches_field = parts[3]  # e.g. "source, amd64, amd64v3, arm64, armhf, ..."
        row_arches = {a.strip() for a in arches_field.split(",")}
        if any(arch in row_arches for arch in excluded_arches):
            pockets_with_nbs.add(suite)

    return sorted(pockets_with_nbs)


class PackageNotFoundError(LookupError):
    """Raised when a package has no package-in-proposed entry anywhere."""


# Facts fields that change on every run but carry no classification signal.
# Excluded from the write-if-different comparison so a no-op refresh preserves
# facts.yaml's mtime and does not needlessly re-run the orchestrator.
_VOLATILE_FACTS = frozenset({"generated-at", "age"})


def _strip_volatile(facts: dict) -> dict:
    return {k: v for k, v in facts.items() if k not in _VOLATILE_FACTS}


def _newest_input_mtime(
    excuses_path: str,
    skills_dir: str,
    agents_path: str = config.AGENTS_PATH,
) -> float:
    """Latest mtime among the analysis inputs (excuses cache + triage knowledge)."""
    inputs = [excuses_path, *config.knowledge_files(skills_dir, agents_path)]
    return max(
        (os.path.getmtime(p) for p in inputs if os.path.exists(p)),
        default=0.0,
    )


def facts_up_to_date(
    package: str,
    *,
    excuses_path: str = config.FULL_EXCUSES_PATH,
    reports_dir: str = config.REPORTS_DIR,
) -> bool:
    """True if ``facts.yaml`` exists and is at least as new as the excuses cache."""
    facts = config.facts_path(package, reports_dir)
    if not os.path.exists(facts):
        return False
    if not os.path.exists(excuses_path):
        return False
    return os.path.getmtime(facts) >= os.path.getmtime(excuses_path)


def outputs_up_to_date(
    package: str,
    *,
    reports_dir: str = config.REPORTS_DIR,
    skills_dir: str = config.SKILLS_DIR,
    agents_path: str = config.AGENTS_PATH,
) -> bool:
    """True if ``report.md``/``action.yaml`` are newer than ``facts.yaml`` + the skills.

    Compares against ``facts.yaml`` (not the excuses cache directly) so that a
    cache refresh that doesn't change the package's entry does not needlessly
    re-run the LLM orchestrator.  ``facts_up_to_date`` handles the first stage;
    this handles the second.

    The triage knowledge (``skills/*/SKILL.md`` and ``skills/orchestrator.md``) is an input
    too: editing a rule must invalidate cached results.  This globbed the old
    ``playbook/`` directory, which Phase 11 removed -- leaving the glob empty
    and the invalidation silently dead.
    """
    report = config.report_path(package, reports_dir)
    action = config.action_path(package, reports_dir)
    facts = config.facts_path(package, reports_dir)
    if not (os.path.exists(report) and os.path.exists(action) and os.path.exists(facts)):
        return False
    oldest_output = min(os.path.getmtime(report), os.path.getmtime(action))
    knowledge_mtimes = [
        os.path.getmtime(p)
        for p in config.knowledge_files(skills_dir, agents_path)
        if os.path.exists(p)
    ]
    newest_input = max([os.path.getmtime(facts)] + knowledge_mtimes, default=0.0)
    if oldest_output < newest_input:
        return False
    # An unparsed agent reply is not a result: never serve it from cache.
    try:
        return not actions.has_invalid(actions.load_actions(action))
    except (actions.ActionError, OSError, yaml.YAMLError):
        return False


def add_debian_facts(
    facts: dict[str, Any],
    series: str,
    *,
    status_of: Callable[[str], dict[str, Any]] = debian.debian_status,
    bugs_of: Callable[[str], dict[str, Any]] = debian.debian_bugs,
    reverse_depends: Callable[[str, str], dict[str, Any]] = revdeps.fetch_reverse_depends,
    log: Callable[[str], None] = lambda _: None,
) -> None:
    """Add ``debian-status`` and, for removal candidates, ``reverse-depends``."""
    package = facts.get("package") or ""
    status = status_of(package)
    facts["debian-status"] = status
    log(f"debian status: {status.get('status')}")
    if status.get("status") not in ("ubuntu-only", "unknown"):
        facts["debian-bugs"] = bugs_of(package)
        log(f"debian bugs: {len(facts['debian-bugs'].get('open') or [])} open")
    if status.get("status") in debian.REMOVAL_STATUSES:
        facts["reverse-depends"] = reverse_depends(package, series)
        log(f"reverse-depends clean: {facts['reverse-depends'].get('clean')}")


def write_facts(
    package: str,
    *,
    excuses_path: str = config.FULL_EXCUSES_PATH,
    reports_dir: str = config.REPORTS_DIR,
    devel_series: str | None = None,
    recheck_bugs: bool = False,
    force: bool = False,
    status: Status | None = None,
) -> str:
    """Build the base facts for ``package`` and write them as YAML. Returns the path.

    The package is located anywhere in the excuses report (the blockage data is
    team-independent). ``devel_series`` is resolved from Launchpad when omitted.

    When ``force`` is True the deep-fact gathering step (``write_builds``) is
    always re-run even if the facts content has not changed.  This ensures that
    code changes to the classifier or enrichment steps (e.g. a new sub-verdict
    or a new reverse-depends enrichment) take effect without requiring the
    caller to delete cached files manually.
    """
    log = resolve(status)
    log(f"loading full excuses from {excuses_path}")
    data = excuses.load_full_excuses(excuses_path)
    entry = excuses.find_package_in_full(data, package)
    if entry is None:
        raise PackageNotFoundError(f"package {package!r} is not in proposed")
    log(f"found {package!r} in proposed-migration report")

    series = devel_series or config.DEVEL_SERIES
    log(f"devel series: {series}")
    if recheck_bugs:
        log("--recheck-bugs: gathering linked-bug evidence from Launchpad")
    facts = build_facts(
        entry,
        devel_series=series,
        recheck_bugs=recheck_bugs,
    )

    # Pre-fetch autopkgtest history + log excerpts so the orchestrator needs
    # no network calls of its own (eliminates background-task issues in the agent).
    if facts.get("autopkgtest", {}).get("regressions"):
        facts["autopkgtest"]["regressions"] = atp_fetch.enrich_regressions(
            facts["autopkgtest"]["regressions"],
            facts["package"],
            facts.get("candidate-version", ""),
            log=log,
        )

    # Is the package still in Debian?  One madison request; the tracker and
    # reverse-depends only when it is not in testing (emoslib, journal #11).
    add_debian_facts(facts, series, log=log)

    out = config.facts_path(package, reports_dir)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    new_content = yaml.safe_dump(facts, sort_keys=False, default_flow_style=False)
    # Preserve mtime if only volatile fields changed — unchanged content means
    # the orchestrator stage is still valid and should not be re-run.
    facts_changed = True
    if os.path.exists(out):
        try:
            with open(out) as handle:
                existing = yaml.safe_load(handle) or {}
            if _strip_volatile(facts) == _strip_volatile(existing):
                log(f"facts unchanged -> {out} (mtime preserved)")
                facts_changed = False
        except (OSError, yaml.YAMLError) as exc:
            # An unreadable or corrupt previous facts.yaml just means we
            # cannot prove the content is unchanged; rewrite it.
            log(f"could not compare against existing {out} ({exc}); rewriting")
    if facts_changed:
        with open(out, "w") as handle:
            handle.write(new_content)
        log(f"wrote base facts -> {out}")

    if config.BUILD_REASONS & set(facts.get("reasons") or []):
        if facts_changed or force:
            try:
                write_builds(package, facts, reports_dir=reports_dir, status=status)
            except Exception as exc:  # surface, don't crash the run
                log(f"build-records gather failed: {exc}")

    return out


def builds_path(package: str, reports_dir: str = config.REPORTS_DIR) -> str:
    return os.path.join(config.package_dir(package, reports_dir), "builds.yaml")


def is_reportable_ftbfs(package: str, reports_dir: str = config.REPORTS_DIR) -> bool:
    """Return True when builds.yaml says this is a reportable FTBFS.

    Used by the CLI to decide whether to pre-run the debug-build skill.
    """
    path = builds_path(package, reports_dir)
    if not os.path.exists(path):
        return False
    try:
        with open(path) as fh:
            data = yaml.safe_load(fh)
        return bool(
            isinstance(data, dict) and (data.get("classification") or {}).get("reportable-ftbfs")
        )
    except Exception:
        return False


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
    candidate_records = get_builds(package, candidate, series=series) if candidate else []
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
            # nothing-to-do and record the blocking dep(s) (per skills/investigate-ftbfs/SKILL.md).
            #
            # Judged per arch, not on the headline: the headline is the single
            # highest-confidence match, so one arch's unmet dep (0.9) could
            # hide another arch's real configure error (0.8) -- emoslib, where
            # CMake 4 broke amd64/s390x while arm64 waited on build-deps.
            per_arch = diagnosis.get("per-arch") or {}
            labels = {a: r.get("label") for a, r in per_arch.items()} or {"*": label}
            code_arches = sorted(
                a for a, lbl in labels.items() if lbl not in buildlog.NON_CODE_FTBFS_LABELS
            )
            reportable = bool(code_arches)
            classification["reportable-ftbfs"] = reportable
            if per_arch and reportable:
                classification["code-failure-arches"] = code_arches
            if "unmet-build-dependency" in labels.values():
                classification["blocked-build-deps"] = buildlog.extract_unmet_build_deps(diagnosis)
            log(
                f"build-log diagnosis: {label} ({diagnosis['confidence']}); "
                f"reportable-ftbfs={reportable}"
            )

    if classification.get("sub-verdict") == "arch-restriction-nbs":
        series = facts.get("devel-series") or config.DEVEL_SERIES
        dep_wait_arches: list[str] = classification.get("dependency-wait") or []
        excluded_arches = ", ".join(dep_wait_arches)
        classification["bug-title"] = f"remove NBS binaries from {excluded_arches}"
        log(f"arch-restriction-nbs: fetching reverse-depends for {package!r}")
        # Use first excluded arch so the runtime query is scoped with -a <arch>;
        # build-depends query is always arch-independent.
        revdep_arch = dep_wait_arches[0] if dep_wait_arches else None
        try:
            classification["reverse-depends"] = revdeps.fetch_reverse_depends(
                package, series, arch=revdep_arch
            )
            has_strong = classification["reverse-depends"]["has-strong-dependents"]
            log(f"reverse-depends: has-strong-dependents={has_strong}")
        except Exception as exc:
            log(f"reverse-depends fetch failed: {exc}")
        log(f"arch-restriction-nbs: dedupe LP bug search for {package!r}")
        try:
            existing_bugs = _lpcli_bug_search(package)
            classification["lp-bugs"] = existing_bugs
            log(f"lp-bugs: {len(existing_bugs)} found")
        except Exception as exc:
            log(f"lp bug search failed: {exc}")
        log(f"arch-restriction-nbs: rmadison + changelog for {package!r}")
        try:
            rmadison_raw = _rmadison(package, series)
            excluded = classification.get("dependency-wait") or []
            removal_pockets = _rmadison_removal_pockets(rmadison_raw, excluded, series)
            classification["removal-pockets"] = removal_pockets
            log(f"removal-pockets: {removal_pockets}")
        except Exception as exc:
            log(f"rmadison failed: {exc}")
        try:
            entry = _changelog_entry(package, candidate or "", series)
            if entry:
                classification["changelog-entry"] = entry
                log("changelog-entry: fetched")
            else:
                log("changelog-entry: not found")
        except Exception as exc:
            log(f"changelog fetch failed: {exc}")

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
