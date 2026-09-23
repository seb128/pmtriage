"""Pre-fetch autopkgtest history and log excerpts for REGRESSION entries.

Called from ``prep.write_facts()`` when ``autopkgtest.regressions`` is
non-empty.  By fetching history check results and log excerpts here (in the
deterministic prep step, with parallelism), the LLM orchestrator can analyse
all regressions without making any network calls of its own — eliminating the
background-task issue in the agent's non-interactive mode.
"""

from __future__ import annotations

import concurrent.futures
import gzip
import re
import urllib.request
from typing import Any, Callable

_RESULT_RE = re.compile(r"\b(pass|fail|neutral|tmpfail|error)\b", re.IGNORECASE)

# Number of log lines to capture when the log has no parseable summary block.
_LOG_TAIL_LINES = 100

# An autopkgtest log ends with a summary block listing every test and its
# result.  The detail for a failing test lives in that test's own section,
# which can be many hundreds of lines above the summary -- so a blind tail
# reliably captures the summary while missing every actual failure.
_SUMMARY_RE = re.compile(r"@{3,}\s*summary\s*$")
_SECTION_START_RE = re.compile(r"autopkgtest \[[^\]]*\]: test (?P<name>\S+?): \[-{5,}")
_SECTION_END_RE = re.compile(r"autopkgtest \[[^\]]*\]: test (?P<name>\S+?): -{5,}\]")
_SUMMARY_LINE_RE = re.compile(
    r"^(?P<name>\S+)\s+(?P<result>PASS|FAIL|FLAKY|SKIP|BAD)\b(?P<detail>.*)$"
)
_TS_RE = re.compile(r"^\d+s\s+")

# Lines that mark where something actually went wrong inside a test section.
_FAILURE_MARKER_RE = re.compile(
    r"(#\s*FAIL:|^not ok\b|\bFAILED\b|\bTraceback\b|assertion fail"
    r"|Segmentation fault|core dumped|\bERROR\b|\berror:|Killed by signal)",
    re.IGNORECASE,
)

# A test counts as needing detail unless it passed outright.
_PASSING_RESULTS = {"PASS", "SKIP"}

# Progress chatter re-emitted every few seconds by slow TAP tests; it crowds
# out real evidence without carrying any.
_NOISE_RE = re.compile(r"^#\s*Executing:")

# Line budgets, to keep the excerpt useful without flooding the prompt.
_CONTEXT_BEFORE = 20
_CONTEXT_AFTER = 5
_MAX_DETAIL_LINES_PER_TEST = 60
_SECTION_TAIL_LINES = 40
# Rust/C++ builds emit single lines thousands of characters wide, and a log
# with several failing tests can otherwise produce a larger excerpt than the
# prompt can usefully carry.
_MAX_LINE_CHARS = 500
_MAX_DETAIL_CHARS_PER_TEST = 3000
_MAX_EXCERPT_CHARS = 12000

# A run can die before any test executes -- testbed timeouts, unsatisfiable
# build-dependencies, broken packages.  Such logs have no summary block, and
# their one informative line sits at the very end under a mound of apt noise.
_TERMINAL_ERROR_RE = re.compile(
    r"(autopkgtest \[[^\]]*\]: ERROR:|^badpkg:|^blame:|^erroneous package)",
    re.IGNORECASE,
)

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


def _strip_ts(line: str) -> str:
    return _TS_RE.sub("", line)


def parse_summary(lines: list[str]) -> list[dict[str, str]]:
    """Return the per-test outcomes from the log's trailing summary block.

    Each entry has ``name``, ``result`` and ``detail``.  Returns an empty list
    when the log has no summary block (truncated log, testbed failure, ...).
    """
    start = None
    for i, raw in enumerate(lines):
        if _SUMMARY_RE.search(_strip_ts(raw).strip()):
            start = i + 1
    if start is None:
        return []

    outcomes: list[dict[str, str]] = []
    for raw in lines[start:]:
        m = _SUMMARY_LINE_RE.match(_strip_ts(raw).strip())
        if not m:
            continue
        outcomes.append(
            {
                "name": m.group("name"),
                "result": m.group("result"),
                "detail": m.group("detail").strip(),
            }
        )
    return outcomes


def find_test_sections(lines: list[str]) -> dict[str, tuple[int, int]]:
    """Map each test name to the ``[start, end)`` line range of its section."""
    open_at: dict[str, int] = {}
    sections: dict[str, tuple[int, int]] = {}
    for i, raw in enumerate(lines):
        if m := _SECTION_START_RE.search(raw):
            open_at[m.group("name")] = i + 1
        elif m := _SECTION_END_RE.search(raw):
            name = m.group("name")
            if name in open_at:
                sections[name] = (open_at.pop(name), i)
    return sections


def _merge_windows(windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _clip(line: str) -> str:
    if len(line) <= _MAX_LINE_CHARS:
        return line
    return line[:_MAX_LINE_CHARS] + " ...[truncated]"


def _cap_chars(lines: list[str], limit: int) -> list[str]:
    out: list[str] = []
    used = 0
    for ln in lines:
        if used + len(ln) + 1 > limit:
            out.append("...[detail truncated]")
            break
        out.append(ln)
        used += len(ln) + 1
    return out


def _terminal_error_excerpt(lines: list[str]) -> list[str]:
    """Surface the fatal error from a run that never produced a summary."""
    hits = [i for i in range(len(lines)) if _TERMINAL_ERROR_RE.search(_strip_ts(lines[i]))]
    if not hits:
        return []
    out = ["== autopkgtest run error (no test summary produced) =="]
    # Anchor on the *last* error: a long run can log recoverable errors early,
    # and it is the final one that aborted the run.
    start = max(0, hits[-1] - _CONTEXT_BEFORE)
    out.extend(_clip(ln) for ln in lines[start:])
    return _cap_chars(out, _MAX_DETAIL_CHARS_PER_TEST)


def _failure_detail(lines: list[str], start: int, end: int) -> list[str]:
    """Return the lines around failure markers within ``lines[start:end]``.

    Falls back to the tail of the section when no marker matches, so a test
    that fails without a recognised marker still contributes evidence.
    """
    hits = [i for i in range(start, end) if _FAILURE_MARKER_RE.search(_strip_ts(lines[i]))]
    if not hits:
        return _cap_chars(
            [_clip(ln) for ln in lines[max(start, end - _SECTION_TAIL_LINES) : end]],
            _MAX_DETAIL_CHARS_PER_TEST,
        )

    windows = [(max(start, i - _CONTEXT_BEFORE), min(end, i + _CONTEXT_AFTER + 1)) for i in hits]
    out: list[str] = []
    for w_start, w_end in _merge_windows(windows):
        if out:
            out.append("...")
        out.extend(_clip(ln) for ln in lines[w_start:w_end] if not _NOISE_RE.match(_strip_ts(ln)))
        if len(out) >= _MAX_DETAIL_LINES_PER_TEST:
            break
    if len(out) > _MAX_DETAIL_LINES_PER_TEST:
        # Keep the end of the region: the final failure is the informative one.
        out = ["..."] + out[-_MAX_DETAIL_LINES_PER_TEST:]
    return _cap_chars(out, _MAX_DETAIL_CHARS_PER_TEST)


def extract_log_excerpt(text: str) -> str:
    """Summarise an autopkgtest log: every outcome, plus each failure's detail.

    A blind tail of the log captures the summary block but not the failure
    detail sitting hundreds of lines above it, which invites an analysis of
    whichever test is merely *named* nearest the end.  This instead reports
    the full outcome list followed by the relevant region of every non-passing
    test's section.
    """
    lines = text.splitlines()
    outcomes = parse_summary(lines)
    if not outcomes:
        if error := _terminal_error_excerpt(lines):
            return "\n".join(error)
        return "\n".join(_clip(ln) for ln in lines[-_LOG_TAIL_LINES:])

    blocks = ["== autopkgtest summary =="]
    blocks.extend(f"{o['name']} {o['result']} {o['detail']}".rstrip() for o in outcomes)

    sections = find_test_sections(lines)
    for o in outcomes:
        if o["result"] in _PASSING_RESULTS:
            continue
        header = f"\n== failure detail: {o['name']} ({o['result']}) =="
        span = sections.get(o["name"])
        if span is None:
            blocks.append(header)
            blocks.append("(no test section found in log)")
            continue
        blocks.append(header)
        blocks.extend(_failure_detail(lines, *span))

    return "\n".join(_cap_chars(blocks, _MAX_EXCERPT_CHARS))


def _fetch_log_excerpt(
    log_url: str,
    *,
    fetch: Callable[[str], bytes] = _get_url,
) -> str:
    """Fetch a gzip-compressed autopkgtest log and summarise its failures."""
    try:
        data = fetch(log_url)
        text = gzip.decompress(data).decode("utf-8", errors="replace")
    except Exception:
        return ""
    return extract_log_excerpt(text)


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
            latest = _fetch_history_result(history_url, candidate_pkg, candidate_ver, fetch=fetch)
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
