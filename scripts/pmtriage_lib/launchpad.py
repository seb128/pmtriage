"""Structured Launchpad **reads** and **writes** via ``launchpadlib``.

Deterministic fact-gathering uses the native Launchpad API (anonymous, typed)
for reads, and the same API performs approved writes from ``pmtriage execute``.
``lpcli`` is reserved for the *LLM agent's* own Launchpad interaction; the
deterministic scripts do not shell out to it.

A single anonymous ``Launchpad`` client is created lazily and reused for reads.
An authenticated client is created on first write (OAuth flow on first use,
credentials stored in ``~/.cache/pmtriage/credentials``).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

_APP_NAME = "pmtriage"
_SERVICE = os.environ.get("PMTRIAGE_LP_SERVICE", "production")
_LP_API_BASE = "https://api.launchpad.net/devel"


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


@lru_cache(maxsize=1)
def _auth_client() -> Any:
    """Return a cached authenticated Launchpad client (for writes).

    On first use this triggers an interactive OAuth flow (opens a browser URL
    to authorise pmtriage). Credentials are persisted in
    ``~/.cache/pmtriage/credentials`` so subsequent calls are non-interactive.
    """
    try:
        from launchpadlib.launchpad import Launchpad
    except ImportError as exc:  # pragma: no cover
        raise LaunchpadError(
            "launchpadlib is required; install python3-launchpadlib"
        ) from exc

    creds_file = os.environ.get(
        "PMTRIAGE_LP_CREDENTIALS",
        os.path.join(os.path.expanduser("~"), ".cache", "pmtriage", "credentials"),
    )
    cache_dir = os.environ.get(
        "PMTRIAGE_LP_CACHE",
        os.path.join(os.path.expanduser("~"), ".cache", "pmtriage", "launchpadlib"),
    )
    os.makedirs(cache_dir, exist_ok=True)
    try:
        return Launchpad.login_with(
            application_name=_APP_NAME,
            service_root=_SERVICE,
            credentials_file=creds_file,
            launchpadlib_dir=cache_dir,
            version="devel",
        )
    except Exception as exc:  # pragma: no cover
        raise LaunchpadError(
            f"could not authenticate with Launchpad: {exc}\n"
            "Run `python3 -c \"from launchpadlib.launchpad import Launchpad; "
            f"Launchpad.login_with(application_name='{_APP_NAME}', "
            "service_root='production', "
            "credentials_file='~/.cache/pmtriage/credentials', "
            "launchpadlib_dir='~/.cache/pmtriage/launchpadlib')\"` "
            "to authorise pmtriage."
        ) from exc


def _load_lp_target(lp: Any, target: str) -> Any:
    """Load an LP target object from an action target string.

    Accepts paths like ``ubuntu/+source/bubblewrap`` and converts them to
    full LP API URLs before loading.
    """
    if target.startswith("http"):
        url = target
    else:
        url = f"{_LP_API_BASE}/{target.lstrip('/')}"
    return lp.load(url)


class AttachmentPending(Exception):
    """Raised when a bug was filed but the patch attachment failed.

    The TODO placeholders in the local debdiff have already been substituted
    with the real bug number.  The caller should record an ``attach-patch``
    action so the attachment can be retried via ``pmtriage execute``.
    """
    def __init__(self, bug_url: str, bug_id: str, original_error: Exception) -> None:
        self.bug_url = bug_url
        self.bug_id = bug_id
        self.original_error = original_error
        super().__init__(
            f"bug {bug_url} filed but patch attachment failed: {original_error}"
        )


def _substitute_todo(debdiff_path: str, bug_id: str) -> bytes:
    """Replace every ``TODO`` in the debdiff with the real bug number.

    Writes the substituted content back to ``debdiff_path`` and returns it.
    This is done immediately after bug creation so the local source tree is
    always consistent with the filed bug, regardless of whether the upload
    subsequently succeeds.
    """
    with open(debdiff_path, "rb") as fh:
        raw = fh.read()
    data = raw.replace(b"TODO", bug_id.encode())
    if data != raw:
        with open(debdiff_path, "wb") as fh:
            fh.write(data)
    return data


def _attachment_comment(action: dict[str, Any], bug_id: str) -> str:
    patch_block = action.get("patch") or {}
    new_version = action.get("new-version") or patch_block.get("new-version", "")
    patch_model = action.get("patch-model") or patch_block.get("patch-model", "")
    return (
        "Proposed debdiff for review"
        + (f" (new version: {new_version})" if new_version else "")
        + (f" — generated by {patch_model}" if patch_model else " — generated by GitHub Copilot")
        + f" — LP: #{bug_id}. Needs test build and human review before upload."
    )


def file_bug(action: dict[str, Any], *, client: Any = None) -> str:
    """File a Launchpad bug from a ``file-bug`` action dict.

    Returns the web URL of the created bug.

    If the action contains a ``debdiff-path`` key, the TODO placeholders in the
    local debdiff are substituted with the real bug number immediately after the
    bug is created.  The attachment is then uploaded.  If the upload fails,
    ``AttachmentPending`` is raised — the bug was filed and local files are
    already updated, but the caller must record an ``attach-patch`` action and
    retry.
    """
    lp = client if client is not None else _auth_client()
    target = _load_lp_target(lp, action["target"])
    bug = lp.bugs.createBug(
        target=target,
        title=action["title"],
        description=action["body"],
    )
    tags = action.get("tags") or []
    if tags:
        bug.tags = list(tags)
        bug.lp_save()
    for subscriber_name in action.get("subscribers") or []:
        try:
            person = lp.people[subscriber_name]
            bug.subscribe(person=person)
        except Exception as exc:  # noqa: BLE001 - best-effort subscription
            import warnings
            warnings.warn(f"could not subscribe {subscriber_name!r}: {exc}", stacklevel=2)

    # debdiff-path should be a top-level field; tolerate it nested under "patch:".
    debdiff_path = action.get("debdiff-path") or (
        (action.get("patch") or {}).get("debdiff-path")
    )
    if debdiff_path:
        if "patch" not in bug.tags:
            bug.tags = list(bug.tags) + ["patch"]
            bug.lp_save()
        bug_id = str(bug.id)
        # Substitute TODO → real bug number in local files immediately.
        # This happens before the upload so the source tree is always consistent
        # even if the network call below fails.
        data = _substitute_todo(debdiff_path, bug_id)
        try:
            bug.addAttachment(
                comment=_attachment_comment(action, bug_id),
                filename=os.path.basename(debdiff_path),
                data=data,
                content_type="text/plain",
                is_patch=True,
            )
        except Exception as exc:  # noqa: BLE001
            raise AttachmentPending(bug.web_link, bug_id, exc) from exc

    return bug.web_link


def attach_patch(bug: Any, debdiff_path: str, action: dict[str, Any]) -> None:
    """Attach a debdiff to an existing Launchpad bug object.

    Substitutes TODO placeholders, writes back to disk, and uploads.
    Used by ``attach_patch_to_bug_id`` when replaying an ``attach-patch`` action.
    """
    bug_id = str(bug.id)
    data = _substitute_todo(debdiff_path, bug_id)
    bug.addAttachment(
        comment=_attachment_comment(action, bug_id),
        filename=os.path.basename(debdiff_path),
        data=data,
        content_type="text/plain",
        is_patch=True,
    )


def attach_patch_to_bug_id(
    action: dict[str, Any], *, client: Any = None
) -> str:
    """Attach a debdiff to an existing LP bug from an ``attach-patch`` action.

    Used to replay a previously failed attachment.  Returns a short status string.
    """
    lp = client if client is not None else _auth_client()
    bug_id = str(action["bug-id"])
    debdiff_path = action["debdiff-path"]
    bug = lp.bugs[int(bug_id)]
    if "patch" not in bug.tags:
        bug.tags = list(bug.tags) + ["patch"]
        bug.lp_save()
    attach_patch(bug, debdiff_path, action)
    return f"LP#{bug_id}: debdiff attached ({os.path.basename(debdiff_path)})"


def retry_builds(action: dict[str, Any], *, client: Any = None) -> str:
    """Retry failed builds from a ``retry-build`` action dict.

    Finds the candidate source publication in Proposed (status=Published) and
    calls ``build.retry()`` on the specified architectures. Returns a summary.
    """
    lp = client if client is not None else _auth_client()
    target = action["target"]
    pkg = target.rsplit("/", 1)[-1]
    arches: list[str] = action.get("arches") or []
    version: str | None = action.get("version")

    ubuntu = lp.distributions["ubuntu"]
    archive = ubuntu.main_archive
    kwargs: dict[str, Any] = {
        "source_name": pkg,
        "pocket": "Proposed",
        "status": "Published",
        "exact_match": True,
    }
    # Scope to the devel series when provided.
    series_name: str | None = action.get("series")
    if series_name:
        kwargs["distro_series"] = ubuntu.getSeries(name_or_version=series_name)

    # LP's getPublishedSources does not reliably support version filtering;
    # fetch all matching publications and filter locally if version is given.
    pubs = list(archive.getPublishedSources(**kwargs))
    if version:
        pubs = [p for p in pubs if p.source_package_version == version]
    if not pubs:
        raise LaunchpadError(
            f"no Published Proposed source found for {pkg!r}"
            + (f" {version}" if version else "")
        )
    pub = pubs[0]

    retried: list[str] = []
    skipped: list[str] = []
    for build in pub.getBuilds():
        arch = build.arch_tag
        if arches and arch not in arches:
            continue
        try:
            build.retry()
            retried.append(arch)
        except Exception as exc:  # noqa: BLE001
            skipped.append(f"{arch} ({exc})")

    parts = []
    if retried:
        parts.append(f"retried: {', '.join(retried)}")
    if skipped:
        parts.append(f"skipped: {', '.join(skipped)}")
    return "; ".join(parts) if parts else "no builds matched"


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
