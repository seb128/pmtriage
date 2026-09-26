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
import hashlib
import html as html_lib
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


def _fetch_history_html(
    history_url: str, *, fetch: Callable[[str], bytes] = _get_url
) -> str | None:
    try:
        return fetch(history_url).decode("utf-8", errors="replace")
    except Exception:
        return None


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
    html = _fetch_history_html(history_url, fetch=fetch)
    if html is None:
        return "unknown"
    return _latest_from_html(html, candidate_pkg, candidate_ver)


def _latest_from_html(html: str, candidate_pkg: str, candidate_ver: str) -> str:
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


# --- baseline: does the test also fail without the candidate? --------------
#
# ``latest_result`` keeps one word from the history page.  The rest of the
# page answers the question every autopkgtest triage turns on -- does this
# test fail *without* the candidate? -- and in both harmful model errors of
# journal #7 that answer was on the page and went unread.  Summarised here as
# counts, enums, versions and dates only: never free text (journal #5).

_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.DOTALL)
_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
_ROW_LOG_RE = re.compile(r'href="(https?://[^"]+/log\.gz)"')
_MIGRATION_REFERENCE = "migration-reference/0"
_DECISIVE = ("pass", "fail")

#: Newest rows considered.  Older history says little about the current
#: archive, and a bounded window keeps the summary comparable across packages.
HISTORY_WINDOW = 20


def _cell_text(cell: str) -> str:
    text = _COMMENT_RE.sub("", cell)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    return " ".join(text.split())


def parse_history(html: str) -> list[dict[str, Any]]:
    """Parse an autopkgtest history page into rows, newest first.

    Columns: Version | Triggers | Env | Date | Duration | Requester | Result.
    Rows that do not have that shape (the header, anything unexpected) are
    skipped rather than guessed at.
    """
    rows: list[dict[str, Any]] = []
    for row in _ROW_RE.findall(_COMMENT_RE.sub("", html)):
        cells = [_cell_text(c) for c in _CELL_RE.findall(row)]
        log_link = _ROW_LOG_RE.search(row)
        if len(cells) < 7 or cells[0] == "Version":
            continue
        date = _DATE_RE.search(cells[3])
        result = _RESULT_RE.search(cells[6])
        if not date:
            continue
        rows.append(
            {
                "version": cells[0],
                "triggers": cells[1].split(),
                "date": date.group(0),
                "result": result.group(1).lower() if result else "other",
                "log": log_link.group(1) if log_link else "",
            }
        )
    # Newest first regardless of how the page happens to order them; the
    # dates are ISO-shaped, so string order is time order.
    rows.sort(key=lambda r: r["date"], reverse=True)
    return rows


def _group(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"pass": 0, "fail": 0, "other": 0}
    for r in rows:
        counts[r["result"] if r["result"] in _DECISIVE else "other"] += 1
    out: dict[str, Any] = dict(counts)
    decisive = next((r for r in rows if r["result"] in _DECISIVE), None)
    if decisive:
        out["latest"] = {k: decisive[k] for k in ("result", "date", "version")}
    return out


def summarise_history(
    rows: list[dict[str, Any]],
    candidate_pkg: str,
    candidate_ver: str,
    *,
    window: int = HISTORY_WINDOW,
) -> dict[str, Any]:
    """Split recent runs by whether the candidate was among their triggers.

    ``baseline`` summarises every decisive (pass/fail) run in the window that
    did *not* have the candidate among its triggers -- other triggers, older
    versions of the candidate, migration-reference:

    ``never-fails-without-candidate``
        Only passes without it.  The one pattern consistent with the
        candidate causing the failure.
    ``sometimes-fails-without-candidate``
        Both passes and failures without it: an intermittent test, or one
        whose failure depends on some other trigger (a transition).  The
        candidate failing is weak evidence on its own.
    ``always-fails-without-candidate``
        Only failures without it: the baseline is broken.
    ``no-baseline``
        No decisive run without the candidate in the window.

    Judged over the whole window, not the newest run: a flaky test's newest
    run is a coin toss, and treating it as the baseline made ada-bar-codes
    look like a clean pass (journal #7, second postscript).  Still a hint,
    not a verdict -- whether the failures *without* the candidate are the same
    failure needs the logs.
    """
    token = f"{candidate_pkg}/{candidate_ver}"
    recent = rows[:window]
    with_c = [r for r in recent if token in r["triggers"]]
    ref = [r for r in recent if token not in r["triggers"]
           and _MIGRATION_REFERENCE in r["triggers"]]
    without = [r for r in recent if token not in r["triggers"]
               and _MIGRATION_REFERENCE not in r["triggers"]]

    decisive = [r["result"] for r in without + ref if r["result"] in _DECISIVE]
    if not decisive:
        baseline = "no-baseline"
    elif "fail" not in decisive:
        baseline = "never-fails-without-candidate"
    elif "pass" not in decisive:
        baseline = "always-fails-without-candidate"
    else:
        baseline = "sometimes-fails-without-candidate"

    return {
        "baseline": baseline,
        "window": len(recent),
        "with-candidate": _group(with_c),
        "without-candidate": _group(without),
        "migration-reference": _group(ref),
    }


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


# --- same failure without the candidate? ------------------------------------
#
# ``baseline: sometimes-fails-without-candidate`` says the test also fails
# without the candidate, not that it fails the *same way*.  That second
# question decided gprbuild by hand (journal #7): the identical TASKING_ERROR
# in runs that predate the candidate.  Answered here by comparing failure
# signatures, so the agent is told rather than left to go and look.

#: Results that block migration.  FLAKY is excluded on purpose: the runner
#: itself has declared those non-blocking.
_BLOCKING_RESULTS = {"FAIL", "BAD"}
_HEX_RE = re.compile(r"0x[0-9a-f]+")
_NUM_RE = re.compile(r"\d+")
#: Normalised marker lines shorter than this are too generic to identify a
#: failure ("error:", "FAILED") and would make unrelated failures "match".
_MIN_SIGNATURE_CHARS = 20
_SIGNATURE_LINE_CHARS = 200
#: Wider than _FAILURE_MARKER_RE, which sizes the excerpt and misses some
#: languages' failure lines -- notably Ada's ``raised TASKING_ERROR``, where
#: the underscore defeats ``\bERROR\b`` (the gprbuild case itself).
_SIGNATURE_MARKER_RE = re.compile(
    _FAILURE_MARKER_RE.pattern
    + r"|\braised [A-Z][A-Z_.]+|panicked at|\b\w+(?:Error|Exception)\b:",
    re.IGNORECASE,
)
#: Lines every failure of a kind shares; matching on them would make any two
#: Python (or unittest) failures look identical.
_GENERIC_SIGNATURE_RE = re.compile(
    r"^(traceback \(most recent call last\):"
    r"|failed \(failures=n(, errors=n)?(, skipped=n)?\)"
    r"|ran n tests? in [n.]+s"
    r"|.*non-zero exit status n)$"
)
#: When no marker matches, the last lines of the test's section stand in.
_SIGNATURE_TAIL_LINES = 3


def _normalise(line: str) -> str:
    text = _strip_ts(line).strip().lower()
    text = _HEX_RE.sub("0x", text)
    text = _NUM_RE.sub("n", text)
    return " ".join(text.split())[:_SIGNATURE_LINE_CHARS]


def _distinctive(lines: set[str]) -> set[str]:
    return {
        ln for ln in lines
        if len(ln) >= _MIN_SIGNATURE_CHARS and not _GENERIC_SIGNATURE_RE.match(ln)
    }


def failure_signature(text: str) -> dict[str, set[str]]:
    """Map each blocking failed test to its normalised failure-marker lines.

    A run with no summary block (it died before any test) is keyed ``(run)``
    and signed by its terminating error.  Timestamps, numbers and hex
    addresses are masked so that run-to-run noise is not a difference.
    """
    lines = text.splitlines()
    outcomes = parse_summary(lines)
    if not outcomes:
        errors = {
            _normalise(ln) for ln in lines if _TERMINAL_ERROR_RE.search(_strip_ts(ln))
        }
        errors = _distinctive(errors)
        return {"(run)": errors} if errors else {}

    sections = find_test_sections(lines)
    signature: dict[str, set[str]] = {}
    for o in outcomes:
        if o["result"] not in _BLOCKING_RESULTS:
            continue
        span = sections.get(o["name"])
        markers: set[str] = set()
        if span:
            start, end = span
            markers = {
                _normalise(lines[i])
                for i in range(start, end)
                if _SIGNATURE_MARKER_RE.search(_strip_ts(lines[i]))
            }
            markers = _distinctive(markers)
            if not markers:
                tail = [_normalise(ln) for ln in lines[start:end] if ln.strip()]
                markers = _distinctive(set(tail[-_SIGNATURE_TAIL_LINES:]))
        signature[o["name"]] = markers
    return signature


def compare_failures(candidate: dict[str, set[str]], baseline: dict[str, set[str]]) -> str:
    """Judge each of the candidate's failing tests against the baseline run.

    ``same-failure``
        Every failing test in the candidate run fails the same way (a shared
        distinctive marker line) in the baseline run: pre-existing.
    ``partly-same-failure``
        Some do, some do not.  The extra failures are the ones to look at --
        the adwaita-icon-theme trap (journal #3) is a known failure hiding a
        new one.
    ``different-failure``
        None do.
    ``not-compared``
        Either run lacks a usable signature.  Never guessed.
    """
    usable_c = {k: v for k, v in candidate.items() if v}
    usable_b = {k: v for k, v in baseline.items() if v}
    if not usable_c or not usable_b:
        return "not-compared"
    matched = [bool(lines & usable_b.get(test, set())) for test, lines in usable_c.items()]
    if all(matched):
        return "same-failure"
    if any(matched):
        return "partly-same-failure"
    return "different-failure"


#: Line hashes kept per regression.  Enough to find a shared failure line,
#: small enough to stay an identifier rather than a copy of the log.
_MAX_FINGERPRINT_LINES = 16


def failure_fingerprint(signature: dict[str, set[str]]) -> list[str]:
    """Short hashes of a signature's distinctive lines, test names dropped.

    Used to spot one failure breaking several *different* tested packages:
    their tests have different names (gprbuild: ``link-with-shared`` vs
    ``gnatgcc-not-gcc``), but the failing line is the same.  Hashes, not
    text, so the facts never carry log content (journal #5).
    """
    lines = sorted({ln for lines in signature.values() for ln in lines})
    hashes = sorted({hashlib.sha1(ln.encode()).hexdigest()[:12] for ln in lines})
    return hashes[:_MAX_FINGERPRINT_LINES]


def _fetch_log_text(
    log_url: str, *, fetch: Callable[[str], bytes] = _get_url
) -> str | None:
    try:
        return gzip.decompress(fetch(log_url)).decode("utf-8", errors="replace")
    except Exception:
        return None


def _fetch_log_excerpt(
    log_url: str,
    *,
    fetch: Callable[[str], bytes] = _get_url,
) -> str:
    """Fetch a gzip-compressed autopkgtest log and summarise its failures."""
    text = _fetch_log_text(log_url, fetch=fetch)
    return extract_log_excerpt(text) if text is not None else ""


def _baseline_failure(
    rows: list[dict[str, Any]], candidate_pkg: str, candidate_ver: str,
    *, window: int = HISTORY_WINDOW,
) -> dict[str, Any] | None:
    """Newest failing run without the candidate that has a log, in the window."""
    token = f"{candidate_pkg}/{candidate_ver}"
    return next(
        (r for r in rows[:window]
         if token not in r["triggers"] and r["result"] == "fail" and r.get("log")),
        None,
    )


def enrich_regressions(
    regressions: list[dict[str, Any]],
    candidate_pkg: str,
    candidate_ver: str,
    *,
    fetch: Callable[[str], bytes] = _get_url,
    log: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """Add ``latest_result``, ``history-summary`` and ``failure_excerpt`` to each REGRESSION entry.

    ``latest_result`` reflects the most recent history-page result for runs
    triggered by this candidate.  ``failure_excerpt`` is included only for
    entries whose latest result is still ``fail`` or ``unknown``.  When the
    baseline also fails, ``history-summary`` additionally says whether the
    newest failing run without the candidate failed the *same way*
    (``same-failure-without-candidate``), at the cost of one more log fetch.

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
        rows: list[dict[str, Any]] = []
        if history_url:
            # One fetch serves both: the page that yields latest_result also
            # says whether the test fails without the candidate.
            page = _fetch_history_html(history_url, fetch=fetch)
            if page is not None:
                latest = _latest_from_html(page, candidate_pkg, candidate_ver)
                rows = parse_history(page)
                if rows:
                    e["history-summary"] = summarise_history(
                        rows, candidate_pkg, candidate_ver
                    )
        e["latest_result"] = latest

        candidate_text = None
        if latest in ("fail", "unknown") and log_url:
            candidate_text = _fetch_log_text(log_url, fetch=fetch)
            excerpt = extract_log_excerpt(candidate_text) if candidate_text else ""
            if excerpt:
                e["failure_excerpt"] = excerpt
            if candidate_text:
                fingerprint = failure_fingerprint(failure_signature(candidate_text))
                if fingerprint:
                    e["failure-fingerprint"] = fingerprint

        summary = e.get("history-summary")
        if summary and summary["baseline"] in (
            "sometimes-fails-without-candidate", "always-fails-without-candidate"
        ):
            _compare_with_baseline(summary, rows, candidate_text)

        return e

    def _compare_with_baseline(
        summary: dict[str, Any], rows: list[dict[str, Any]], candidate_text: str | None
    ) -> None:
        verdict = "not-compared"
        run = _baseline_failure(rows, candidate_pkg, candidate_ver)
        if run and candidate_text:
            baseline_text = _fetch_log_text(run["log"], fetch=fetch)
            if baseline_text:
                verdict = compare_failures(
                    failure_signature(candidate_text), failure_signature(baseline_text)
                )
        summary["same-failure-without-candidate"] = verdict
        if run:
            summary["compared-run"] = {"date": run["date"], "version": run["version"]}

    _log(f"fetching autopkgtest history+logs for {len(regressions)} regression(s)")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_enrich_one, regressions))
    _log("autopkgtest enrichment done")
    return results
