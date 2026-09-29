"""Debian status of a source package: is it still in Debian, and if not, why.

A package Debian has removed is a strong hint for Ubuntu too (emoslib,
2026-09-26): removed from Debian and nothing depending on it usually means
remove it from Ubuntu rather than fix its build. Removed from testing but
still in unstable is weaker -- Debian may bring it back -- but suggests
deleting the candidate from the release pocket rather than chasing its
blockers.

Two sources, both queried per package:

* **madison** (api.ftp-master.debian.org) -- which suites carry the source.
  One small JSON request, instead of downloading every ``Sources.xz``.
* **tracker.debian.org** -- only when the source is not in testing: the
  "REMOVED from testing" notice (britney hint, bug numbers) and the
  "Removed ... from unstable" notice (the ftp-master ``Reason``, e.g.
  ``ROM; Obsolete``).

Ideas and regexes adapted from a local archive-admin script
(``list_not_in_testing.py``), not imported from it. Recorded as enums,
dates, bug numbers, URLs and the short ftp-master/britney reason strings --
those are written by Debian's own tools, not by the package. Any fetch
failure yields ``status: unknown``; it is never guessed.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import urllib.parse
import urllib.request
from typing import Any, Callable

MADISON = "https://api.ftp-master.debian.org/madison"
TRACKER = "https://tracker.debian.org"
_TIMEOUT = 30

_NEWS_RE = re.compile(
    r'news-date">(\d{4}-\d{2}-\d{2})</span>\]\s*<a href="(/news/\d+/[^"]+)">\s*'
    r'<span class="news-title">\s*([^<]+?)\s*</span>',
    re.S,
)
_PRE_RE = re.compile(r"<pre>(.*?)</pre>", re.S)
_REASON_RE = re.compile(r"-+ Reason -+\n(.*?)\n-{10,}", re.S)
_HINT_RE = re.compile(r"Hint:\s*(.*)")
_BUG_RE = re.compile(r"Bug #(\d+)")
# Bare numbers in hint comments ("# 1093685"); 8-digit dates excluded.
_HINT_BUG_RE = re.compile(r"(?<!\d)(\d{5,7})(?!\d)")
_MAX_REASON_CHARS = 300

Fetch = Callable[[str], bytes]


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=_TIMEOUT) as resp:  # noqa: S310
        return resp.read()


def source_suites(madison: Any, source: str) -> set[str]:
    """Suites whose madison entry for ``source`` includes the source itself."""
    suites: set[str] = set()
    for block in madison if isinstance(madison, list) else [madison]:
        for suite, versions in (block or {}).get(source, {}).items():
            if any("source" in (v.get("architectures") or []) for v in versions.values()):
                suites.add(suite)
    return suites


def _news_text(page: str) -> str:
    m = _PRE_RE.search(page)
    return html_lib.unescape(m.group(1)) if m else ""


def parse_tracker(page: str, source: str, fetch_news: Callable[[str], str]) -> dict[str, Any]:
    """Newest testing- and unstable-removal notices, unless later undone.

    A later "MIGRATED to testing" means the package came back after a testing
    removal; a later "Accepted ... into unstable" undoes an unstable removal.
    News is newest first, so a comeback is seen before the removal it undoes.
    """
    out: dict[str, Any] = {"testing-removal": None, "unstable-removal": None}
    done = {"testing-removal": False, "unstable-removal": False}
    for date, path, title in _NEWS_RE.findall(page):
        low = html_lib.unescape(title).strip().lower()
        if low.endswith("migrated to testing"):
            done["testing-removal"] = True
        elif low.startswith("accepted") and "into unstable" in low:
            done["unstable-removal"] = True
        elif not done["testing-removal"] and low == f"{source} removed from testing".lower():
            text = fetch_news(path)
            hint = _HINT_RE.search(text)
            bugs = set(_BUG_RE.findall(text))
            hint_text = ""
            if hint:
                hint_text = hint.group(1).strip().strip("<>")
                block = text[hint.end():].split("\n\n", 1)[0]
                bugs.update(n for ln in block.splitlines() if ln.strip().startswith("#")
                            for n in _HINT_BUG_RE.findall(ln))
            out["testing-removal"] = {
                "date": date,
                "url": TRACKER + path,
                "hint": hint_text[:_MAX_REASON_CHARS] or None,
                "bugs": sorted(int(b) for b in bugs),
            }
            done["testing-removal"] = True
        elif not done["unstable-removal"] and re.match(r"removed \S+ from unstable", low):
            text = fetch_news(path)
            reason = _REASON_RE.search(text)
            out["unstable-removal"] = {
                "date": date,
                "url": TRACKER + path,
                "reason": " ".join(reason.group(1).split())[:_MAX_REASON_CHARS]
                if reason else None,
            }
            done["unstable-removal"] = True
        if all(done.values()):
            break
    return out


def debian_status(source: str, *, fetch: Fetch = _get) -> dict[str, Any]:
    """Return the ``debian-status`` fact for ``source``.

    ``status`` is one of ``in-testing``, ``removed-from-testing`` (still in
    unstable, a testing removal on record), ``unstable-only`` (in unstable,
    never removed from testing: new, or never migrates),
    ``removed-from-debian`` (in neither), ``experimental-only``,
    ``ubuntu-only`` (Debian has no such source) or ``unknown``.
    """
    quoted = urllib.parse.quote(source)
    try:
        madison = json.loads(fetch(f"{MADISON}?package={quoted}&f=json&S=true"))
    except Exception:  # noqa: BLE001 - never guess on a failed lookup
        return {"status": "unknown", "error": "madison lookup failed"}

    suites = source_suites(madison, source)
    tracker = f"{TRACKER}/pkg/{quoted}"
    if "testing" in suites:
        return {"status": "in-testing"}
    if not suites:
        return {"status": "ubuntu-only"}
    if suites <= {"experimental", "experimental-debug"}:
        return {"status": "experimental-only", "tracker": tracker}

    try:
        page = fetch(tracker).decode("utf-8", errors="replace")
        removals = parse_tracker(
            page, source,
            lambda path: _news_text(fetch(TRACKER + path).decode("utf-8", errors="replace")),
        )
    except Exception:  # noqa: BLE001
        removals = None

    in_unstable = "unstable" in suites
    if removals is None:
        status = "unknown"
    elif not in_unstable:
        status = "removed-from-debian"
    elif removals["testing-removal"]:
        status = "removed-from-testing"
    else:
        status = "unstable-only"

    result: dict[str, Any] = {
        "status": status,
        "suites": sorted(s for s in suites if not s.endswith("-debug")),
        "tracker": tracker,
    }
    if removals:
        result.update({k: v for k, v in removals.items() if v})
        if status == "removed-from-debian" and not removals.get("unstable-removal"):
            # Seen for mokomaze: gone from unstable, but no ftp-master notice
            # on the tracker.  Say so, rather than leave the agent guessing.
            result["unstable-removal"] = {"reason": None, "note": "no removal notice on tracker"}
    if removals is None:
        result["error"] = "tracker lookup failed"
    return result


BTS = "https://bugs.debian.org/cgi-bin"
_BUG_BLOCK_RE = re.compile(r'<li><div class="shortbugstatus">(.*?)</div>\s*</div>', re.S)
_MAX_BUGS = 15
_MAX_TITLE_CHARS = 160


def parse_pkgreport(page: str) -> list[dict[str, Any]]:
    """Open bugs from a BTS ``pkgreport.cgi?src=`` page.

    Titles are submitter text, so they are clipped; they are also exactly
    what matches a build error ("FTBFS: e2/e2.c:10:28: error: too many
    arguments ..."), which is why they are kept.
    """
    bugs: list[dict[str, Any]] = []
    for block in _BUG_BLOCK_RE.findall(page):
        num = re.search(r"bug=(\d+)", block)
        links = re.findall(r'<a href="bugreport\.cgi\?bug=\d+">([^<]*)</a>', block)
        sev = re.search(r"Severity: (?:<em[^>]*>)?(\w+)", block)
        tags = re.search(r"<span>Tags: ([^;<]*);", block)
        if not num:
            continue
        title = html_lib.unescape(links[-1]).strip() if len(links) > 1 else ""
        bugs.append({
            "bug": int(num.group(1)),
            "url": f"https://bugs.debian.org/{num.group(1)}",
            "title": title[:_MAX_TITLE_CHARS],
            "severity": sev.group(1) if sev else "unknown",
            "tags": [t.strip() for t in tags.group(1).split(",")] if tags else [],
        })
    return bugs[:_MAX_BUGS]


def debian_bugs(source: str, *, fetch: Fetch = _get) -> dict[str, Any]:
    """Open Debian bugs filed against ``src:<source>``.

    Queried by *source*: a binary-package query (``querybts -b``) misses
    everything filed against ``src:`` -- which is where FTBFS and autopkgtest
    reports go (cfortran #1114078, 2026-09-26).
    """
    url = f"{BTS}/pkgreport.cgi?src={urllib.parse.quote(source)}"
    try:
        page = fetch(url).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return {"lookup-ok": False, "url": url}
    return {"lookup-ok": True, "url": url, "open": parse_pkgreport(page)}


#: Statuses that suggest the package should leave Ubuntu (or at least the
#: release pocket) rather than have its blockers fixed.
REMOVAL_STATUSES = frozenset({"removed-from-debian", "removed-from-testing"})
