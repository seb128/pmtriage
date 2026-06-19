"""Structured Launchpad **reads** via ``launchpadlib``.

Deterministic fact-gathering uses the native Launchpad API (anonymous, typed)
for reads, and the same API performs approved writes from ``pmtriage execute``.
``lpcli`` is reserved for the *LLM agent's* own Launchpad interaction; the
deterministic scripts do not shell out to it.

A single anonymous ``Launchpad`` client is created lazily and reused for reads.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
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

    Status is intentionally omitted: the excuses report only links *open* bugs,
    so a status fetch would be a redundant round-trip.
    """

    bug_id: str
    title: str | None
    description: str | None


def bug_show(bug_id: str) -> BugSummary:
    """Fetch a brief summary of a Launchpad bug for re-checking linked bugs."""
    try:
        bug = _client().bugs[int(bug_id)]
        return BugSummary(
            bug_id=str(bug_id),
            title=bug.title,
            description=bug.description,
        )
    except LaunchpadError:
        raise
    except Exception as exc:  # pragma: no cover - network dependent
        raise LaunchpadError(f"could not fetch bug {bug_id}: {exc}") from exc
