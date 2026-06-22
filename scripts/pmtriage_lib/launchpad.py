"""Structured Launchpad **reads** via ``launchpadlib``.

Deterministic fact-gathering uses the native Launchpad API (anonymous, typed)
for reads, and the same API performs approved writes from ``pmtriage execute``.
``lpcli`` is reserved for the *LLM agent's* own Launchpad interaction; the
deterministic scripts do not shell out to it.

A single anonymous ``Launchpad`` client is created lazily and reused for reads.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

_APP_NAME = "pmtriage"
_SERVICE = os.environ.get("PMTRIAGE_LP_SERVICE", "production")


class LaunchpadError(RuntimeError):
    """Raised when a Launchpad read fails."""


@lru_cache(maxsize=1)
def _client() -> Any:
    """Return a cached anonymous Launchpad client.

    Imported lazily so that code paths which never touch Launchpad (and the
    tests, which inject stubs) don't require launchpadlib or network access.
    """
    try:
        from launchpadlib.launchpad import Launchpad
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise LaunchpadError(
            "launchpadlib is required for Launchpad reads; install python3-launchpadlib"
        ) from exc

    cache_dir = os.environ.get(
        "PMTRIAGE_LP_CACHE",
        os.path.join(os.path.expanduser("~"), ".cache", "pmtriage", "launchpadlib"),
    )
    os.makedirs(cache_dir, exist_ok=True)
    try:
        return Launchpad.login_anonymously(
            _APP_NAME, _SERVICE, cache_dir, version="devel"
        )
    except Exception as exc:  # pragma: no cover - network dependent
        raise LaunchpadError(f"could not connect to Launchpad: {exc}") from exc


def devel_series(distro: str = "ubuntu") -> str:
    """Return the current development series name (e.g. ``stonking``)."""
    try:
        series = _client().distributions[distro].current_series
        return series.name
    except LaunchpadError:
        raise
    except Exception as exc:  # pragma: no cover - network dependent
        raise LaunchpadError(f"could not resolve devel series: {exc}") from exc


@dataclass
class BugSummary:
    """Minimal view of a Launchpad bug used for the recheck-bugs path.

    Status is intentionally omitted at the top level: the excuses report only
    links *open* bugs, so a bug-level status fetch would be redundant. Per-task
    status *is* captured in ``series_tasks`` because a task explicitly targeting
    the devel series (e.g. ``acl (Ubuntu Stonking)``) is the authoritative signal
    that the bug already tracks the current blockage — stronger than text-matching
    the (often older) description.
    """

    bug_id: str
    title: str | None
    description: str | None
    series_tasks: list[dict[str, Any]] = field(default_factory=list)


# "acl (Ubuntu Stonking)" -> ("acl", "stonking"); "acl (Ubuntu)" -> ("acl", None).
_TARGET_RE = re.compile(r"^(?P<pkg>\S+)\s*\(([^)]+)\)\s*$")


def _parse_target(bug_target_name: str | None) -> tuple[str | None, str | None]:
    """Parse a Launchpad ``bug_target_name`` into ``(package, series)``.

    A series task renders as ``<src> (<Distro> <Series>)``; a distro-wide task as
    ``<src> (<Distro>)`` (no series). The series is returned lowercased; either
    component may be ``None`` when it cannot be parsed.
    """
    if not bug_target_name:
        return None, None
    match = _TARGET_RE.search(bug_target_name)
    if not match:
        return None, None
    pkg = match.group("pkg")
    tokens = match.group(2).split()
    # [Distro] -> distro-wide (no series); [Distro, Series] -> a series task.
    series = tokens[-1].lower() if len(tokens) >= 2 else None
    return pkg, series


def _parse_series(bug_target_name: str | None) -> str | None:
    """Series name from a ``bug_target_name`` (``None`` for a distro-wide task)."""
    return _parse_target(bug_target_name)[1]


def _assignee_name(task: Any) -> str | None:
    """Best-effort assignee login for a bug task, without extra round-trips."""
    link = getattr(task, "assignee_link", None)
    if link:
        return str(link).rstrip("/").rsplit("/~", 1)[-1]
    assignee = getattr(task, "assignee", None)
    return getattr(assignee, "name", None) if assignee else None


def _extract_series_tasks(bug: Any) -> list[dict[str, Any]]:
    """Series-targeted bug tasks: ``[{package, series, status, assignee}, …]``.

    Only tasks that target a specific series are kept (the distro-wide task is not
    series-specific). ``package`` is preserved so the caller can tell which
    package a series task covers — a single bug can affect several packages.
    Duplicate entries are collapsed; failures are swallowed so a recheck never
    crashes a run.
    """
    tasks: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    try:
        bug_tasks = list(bug.bug_tasks)
    except Exception:  # noqa: BLE001 - never fail the run on task enumeration
        return tasks
    for task in bug_tasks:
        package, series = _parse_target(getattr(task, "bug_target_name", None))
        if not series:
            continue
        entry = {
            "package": package,
            "series": series,
            "status": getattr(task, "status", None),
            "assignee": _assignee_name(task),
        }
        key = (entry["package"], entry["series"], entry["status"], entry["assignee"])
        if key in seen:
            continue
        seen.add(key)
        tasks.append(entry)
    return tasks


def bug_show(bug_id: str) -> BugSummary:
    """Fetch a brief summary of a Launchpad bug for re-checking linked bugs."""
    try:
        bug = _client().bugs[int(bug_id)]
        return BugSummary(
            bug_id=str(bug_id),
            title=bug.title,
            description=bug.description,
            series_tasks=_extract_series_tasks(bug),
        )
    except LaunchpadError:
        raise
    except Exception as exc:  # pragma: no cover - network dependent
        raise LaunchpadError(f"could not fetch bug {bug_id}: {exc}") from exc
