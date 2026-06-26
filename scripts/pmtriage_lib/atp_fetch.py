"""Pre-fetch autopkgtest history and log excerpts for REGRESSION entries.

Called from ``prep.write_facts()`` when ``autopkgtest.regressions`` is
non-empty.  By fetching history check results and log excerpts here (in the
deterministic prep step, with parallelism), the LLM orchestrator can analyse
all regressions without making any network calls of its own — eliminating the
background-task issue in agy's ``--print`` mode.
"""

from __future__ import annotations

import concurrent.futures
import gzip
import re
import urllib.request
from typing import Any, Callable

_RESULT_RE = re.compile(r'\b(pass|fail|neutral|tmpfail|error)\b', re.IGNORECASE)

# Number of log lines to capture as the failure excerpt.
_LOG_TAIL_LINES = 100

# HTTP timeout per request (seconds).
_TIMEOUT = 30


def _get_url(url: str, timeout: int = _TIMEOUT) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


def _fetch_history_result(
    history_url: str,
    candidate_pkg: str,
    candidate_ver: str,
    *,
    fetch: Callable[[str], bytes] = _get_url,
) -> str:
    """Return the most recent result for runs triggered by this candidate.

    Result is one of: ``pass``, ``fail``, ``neutral``, ``tmpfail``, ``unknown``.
    """
    try:
        html = fetch(history_url).decode("utf-8", errors="replace")
    except Exception:
        return "unknown"

    trigger_token = f"{candidate_pkg}/{candidate_ver}"
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.DOTALL)
    for row in rows:
        text = re.sub(r"<[^>]+>", " ", row)
        text = re.sub(r"&[^;]+;", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if trigger_token not in text:
            continue
        m = _RESULT_RE.search(text)
        if m:
            return m.group(1).lower()
    return "unknown"


def _fetch_log_excerpt(
    log_url: str,
    *,
    fetch: Callable[[str], bytes] = _get_url,
) -> str:
    """Fetch a gzip-compressed autopkgtest log and return the last N lines."""
    try:
        data = fetch(log_url)
        text = gzip.decompress(data).decode("utf-8", errors="replace")
    except Exception:
        return ""
    lines = text.splitlines()
    return "\n".join(lines[-_LOG_TAIL_LINES:])


def enrich_regressions(
    regressions: list[dict[str, Any]],
    candidate_pkg: str,
    candidate_ver: str,
    *,
    fetch: Callable[[str], bytes] = _get_url,
    log: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """Add ``latest_result`` and ``failure_excerpt`` to each REGRESSION entry.

    ``latest_result`` reflects the most recent history-page result for runs
    triggered by this candidate.  ``failure_excerpt`` is included only for
    entries whose latest result is still ``fail`` or ``unknown``.

    Fetches are parallelised (up to 8 workers).
    """
    if not regressions:
        return regressions

    _log = log if callable(log) else lambda _: None

    def _enrich_one(entry: dict[str, Any]) -> dict[str, Any]:
        e = dict(entry)
        history_url = e.get("history", "")
        log_url = e.get("log", "")

        latest = "unknown"
        if history_url:
            latest = _fetch_history_result(
                history_url, candidate_pkg, candidate_ver, fetch=fetch
            )
        e["latest_result"] = latest

        if latest in ("fail", "unknown") and log_url:
            excerpt = _fetch_log_excerpt(log_url, fetch=fetch)
            if excerpt:
                e["failure_excerpt"] = excerpt

        return e

    _log(f"fetching autopkgtest history+logs for {len(regressions)} regression(s)")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_enrich_one, regressions))
    _log("autopkgtest enrichment done")
    return results
