"""Deep fact: per-architecture build records for a candidate version.

``missingbuild`` in the excuses is ambiguous — the same excuse line covers a
genuine FTBFS, an NBS (a binary no longer produced by the new source), and a
transient "still building" state. They are indistinguishable from the excuses
text alone; the only way to tell them apart is to query the **candidate
version's build state** from Launchpad. This module performs that structured
read (via ``launchpadlib``, anonymous) and provides a pure classifier over the
resulting records.

The gatherer is deterministic Python (consistent with the Phase-1 split:
``lpcli`` is the LLM agent's tool, not used by the scripts). Results are cached
as ``reports/<pkg>/builds.yaml`` by the caller.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

# Launchpad ``buildstate`` strings, grouped by what they mean for migration.
# (Verbatim values from the Launchpad build records.)
#
# Only "Failed to build" is a genuine FTBFS. The other failure-ish states are
# deliberately separated because they need different handling:
#   - "Chroot problem"   -> infrastructure flake; the build should be RETRIED,
#                            not reported.
#   - "Failed to upload" -> a packaging problem, not a build failure; it deserves
#                            a bug but with the UPLOAD log/error, not the build log
#                            (its own case, out of scope for plain FTBFS).
FTBFS_STATE = "Failed to build"
CHROOT_STATE = "Chroot problem"
UPLOAD_FAIL_STATE = "Failed to upload"
BUILDING_STATES = {
    "Needs building",
    "Currently building",
    "Uploading build",
    "Gathering build output",
}
SUCCESS_STATE = "Successfully built"
DEPENDENCY_WAIT_STATE = "Dependency wait"
SUPERSEDED_STATE = "Build for superseded Source"


@dataclass
class BuildRecord:
    """One architecture's build of a source publication."""

    arch: str
    state: str
    buildlog_url: str | None = None
    datebuilt: str | None = None
    title: str | None = None
    dependencies: str | None = None  # LP "Dependency wait" missing-deps string


def get_builds(
    package: str,
    version: str,
    *,
    distro: str = "ubuntu",
    series: str | None = None,
    client: Any | None = None,
) -> list[BuildRecord]:
    """Return the build records for ``package`` at ``version`` from Launchpad.

    A ``client`` may be injected (tests pass a stub mimicking the launchpadlib
    object chain); by default the shared anonymous client is used. The chain is
    ``archive.getPublishedSources(source_name, version[, distro_series])`` -> each
    publication's ``getBuilds()``.

    ``series`` scopes the query to one distro series (e.g. ``stonking``). This is
    important: the *same* version can be published in several series (a package
    that moved across release cycles), and an unscoped query returns all of them,
    yielding duplicate per-arch records that corrupt classification and the
    regression check. Records are de-duplicated per arch (newest publication
    wins) as a second line of defence.
    """
    if client is None:
        from .launchpad import _client

        client = _client()

    distribution = client.distributions[distro]
    archive = distribution.main_archive

    kwargs: dict[str, Any] = {
        "source_name": package,
        "version": version,
        "exact_match": True,
    }
    if series:
        kwargs["distro_series"] = distribution.getSeries(name_or_version=series)

    pubs = archive.getPublishedSources(**kwargs)

    records: list[BuildRecord] = []
    seen: set[str] = set()
    for pub in pubs:
        for build in pub.getBuilds():
            arch = build.arch_tag
            if arch in seen:
                continue
            seen.add(arch)
            datebuilt = getattr(build, "datebuilt", None)
            records.append(
                BuildRecord(
                    arch=arch,
                    state=build.buildstate,
                    buildlog_url=getattr(build, "build_log_url", None),
                    datebuilt=str(datebuilt) if datebuilt else None,
                    title=getattr(build, "title", None),
                    dependencies=getattr(build, "dependencies", None) or None,
                )
            )
    return records


def _is_arch_restriction_dep(dep_str: str) -> bool:
    """Return True iff every token in *dep_str* is an ``architecture-is-*`` virtual package.

    The Launchpad ``dependencies`` field for a dep-wait build is a
    space-separated list of unsatisfied build-dependencies.  A string like
    ``"architecture-is-64-bit"`` or ``"architecture-is-little-endian"`` means
    the maintainer deliberately restricted builds to certain CPU families; it is
    **not** a missing library that will eventually land.
    """
    return bool(dep_str) and all(
        tok.startswith("architecture-is-") for tok in dep_str.split()
    )


def classify_builds(
    records: list[BuildRecord],
    missing_arches: list[str] | None = None,
    release_records: list[BuildRecord] | None = None,
) -> dict[str, Any]:
    """Classify candidate-version build records into a migration sub-verdict.

    ``missing_arches`` is the excuses' ``missing-builds.on-architectures`` list;
    it distinguishes a clean build (NBS — binary dropped) from a genuine failure.

    ``release_records`` are the build records for the **current (release)**
    version. They drive the **regression check**: an arch that already failed to
    build in the release pocket and still fails is **not a regression** (the
    candidate didn't introduce it) — it is mentioned but not reported. Only arches
    that newly fail are reportable. When ``release_records`` is omitted, every
    failing arch is treated as a regression (no baseline to compare against).

    Precedence (first match wins):

    1. any **regressing** ``Failed to build``  -> ``ftbfs`` (report)
    2. only pre-existing ``Failed to build``   -> ``ftbfs-not-regression`` (mention)
    3. any ``Failed to upload``                -> ``failed-to-upload``
    4. any ``Chroot problem``                  -> ``chroot-problem`` (retry)
    5a. ``Dependency wait`` on ``architecture-is-*`` only
                                               -> ``arch-restriction-nbs`` (archive-admin removal)
    5b. any other ``Dependency wait``          -> ``dependency-wait``
    6. all built OK + arches still missing     -> ``nbs``
    7. any build still in progress             -> ``transient``
    8. any superseded build                    -> ``superseded``
    9. otherwise                               -> ``none``
    """
    missing = list(missing_arches or [])

    failed = sorted(r.arch for r in records if r.state == FTBFS_STATE)
    upload_failed = sorted(r.arch for r in records if r.state == UPLOAD_FAIL_STATE)
    chroot = sorted(r.arch for r in records if r.state == CHROOT_STATE)
    building = sorted(r.arch for r in records if r.state in BUILDING_STATES)
    built = sorted(r.arch for r in records if r.state == SUCCESS_STATE)
    dep_wait = sorted(r.arch for r in records if r.state == DEPENDENCY_WAIT_STATE)
    # Collect the LP-provided missing-dep strings for dep-wait arches (deduplicated).
    dep_wait_deps: list[str] = sorted(
        {r.dependencies for r in records if r.state == DEPENDENCY_WAIT_STATE and r.dependencies}
    )
    superseded = sorted(r.arch for r in records if r.state == SUPERSEDED_STATE)

    # Regression check against the release pocket: an arch already failing in the
    # release version is pre-existing, not introduced by the candidate.
    if release_records is None:
        regressions = list(failed)
        pre_existing: list[str] = []
    else:
        release_state = {r.arch: r.state for r in release_records}
        regressions = [a for a in failed if release_state.get(a) != FTBFS_STATE]
        pre_existing = [a for a in failed if release_state.get(a) == FTBFS_STATE]

    buildlog_urls = {
        r.arch: r.buildlog_url
        for r in records
        if r.state == FTBFS_STATE and r.arch in regressions and r.buildlog_url
    }

    if regressions:
        sub_verdict = "ftbfs"
    elif failed:  # all failures are pre-existing
        sub_verdict = "ftbfs-not-regression"
    elif upload_failed:
        sub_verdict = "failed-to-upload"
    elif chroot:
        sub_verdict = "chroot-problem"
    elif dep_wait and dep_wait_deps and all(
        _is_arch_restriction_dep(d) for d in dep_wait_deps
    ):
        # All dep-wait dependencies are architecture-is-* virtual packages.
        # The maintainer intentionally stopped building on these architectures;
        # stale binaries remain in the archive and need archive-admin removal.
        sub_verdict = "arch-restriction-nbs"
    elif dep_wait:
        sub_verdict = "dependency-wait"
    elif missing and built and not building:
        # Everything that built succeeded, yet the excuse still lists missing
        # binaries -> those binaries are no longer produced by the new source.
        sub_verdict = "nbs"
    elif building:
        sub_verdict = "transient"
    elif superseded:
        sub_verdict = "superseded"
    else:
        sub_verdict = "none"

    return {
        "sub-verdict": sub_verdict,
        "failed": failed,
        "regressions": regressions,
        "pre-existing-failures": pre_existing,
        "failed-to-upload": upload_failed,
        "chroot-problem": chroot,
        "building": building,
        "built": built,
        "dependency-wait": dep_wait,
        "dependency-wait-deps": dep_wait_deps,
        "superseded": superseded,
        "missing-arches": missing,
        "buildlog-urls": buildlog_urls,
    }


def records_to_yaml(records: list[BuildRecord]) -> list[dict[str, Any]]:
    """Serialize records to plain dicts (drops ``None`` fields) for ``builds.yaml``."""
    return [
        {k: v for k, v in asdict(r).items() if v is not None} for r in records
    ]
