"""The Debian status of a source: is it still in Debian, and if not, why.

A package Debian has removed is a strong hint for Ubuntu too (emoslib,
2026-09-26): removed from Debian and nothing depending on it usually means
removing it from Ubuntu rather than fixing its build. Removed from testing
but still in unstable is weaker (Debian may bring it back), but points the
same way. Either is report-only in the alpha, and sets the package's other
proposals aside (ticket 01, ``reduce.py`` in ticket 06).

Two sources, neither Launchpad:

* **madison** (api.ftp-master.debian.org): which suites carry each source.
  It takes many names in one request, so the run asks it in batches.
* **tracker.debian.org**: only for a source in Debian but not in testing,
  the "REMOVED from testing" notice (britney hint, bug numbers) and the
  "Removed ... from unstable" notice (the ftp-master ``Reason``).

Copied from the old tree's ``debian.py``, typed. Recorded as states, dates,
bug numbers, URLs and the short reason strings Debian's own tools write.
Any failed read gives ``unknown`` with the lookup's name; never "removed".
"""

from __future__ import annotations

import html as html_lib
import json
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from typing import Any, Literal

from .fetch import FetchError, retrying
from .model import Model

MADISON = "https://api.ftp-master.debian.org/madison"
TRACKER = "https://tracker.debian.org"
TIMEOUT_S = 30
#: Sources per madison request.
BATCH = 100

#: The failed lookups, as counted in the run summary.
MADISON_LOOKUP = "debian-madison"
TRACKER_LOOKUP = "debian-tracker"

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

DebianState = Literal[
    "in-testing",
    "removed-from-testing",
    "unstable-only",
    "removed-from-debian",
    "experimental-only",
    "ubuntu-only",
    "unknown",
]

#: The states that say Debian removed the package.
REMOVAL_STATES: frozenset[str] = frozenset({"removed-from-debian", "removed-from-testing"})


class TestingRemoval(Model):
    """The newest "REMOVED from testing" notice not undone since."""

    date: str
    url: str
    hint: str | None
    bugs: list[int]


class UnstableRemoval(Model):
    """The newest "Removed ... from unstable" notice not undone since."""

    date: str
    url: str
    reason: str | None


class DebianStatus(Model):
    """``in-testing``; ``removed-from-testing`` (still in unstable, a
    testing removal on record); ``unstable-only`` (in unstable, never
    removed from testing: new, or never migrates); ``removed-from-debian``
    (in neither); ``experimental-only``; ``ubuntu-only`` (Debian has no such
    source); ``unknown`` (a read failed, ``failed_lookup``)."""

    status: DebianState
    #: The suites carrying the source, ``-debug`` ones left out.
    suites: list[str] = []
    testing_removal: TestingRemoval | None = None
    unstable_removal: UnstableRemoval | None = None
    failed_lookup: str | None = None

    @property
    def removed(self) -> bool:
        return self.status in REMOVAL_STATES


class DebianRead(Model):
    """The statuses of a run's sources, and each read that failed: one per
    failed request, however many sources it held back."""

    statuses: dict[str, DebianStatus]
    failed_lookups: list[str]


class _UnreadableError(ValueError):
    """A response that is not what was asked for (a proxy page, a schema
    madison never sends): a failed read, never "nothing found"."""


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:  # noqa: S310
        data: bytes = response.read()
    return data


def source_suites(madison: Any, source: str) -> set[str]:
    """Suites whose madison entry for ``source`` includes the source itself.
    Anything but madison's shape (a list of mappings of source, suite and
    version to entries) raises ``_UnreadableError``."""
    if not isinstance(madison, list) or not all(isinstance(b, dict) for b in madison):
        raise _UnreadableError("madison did not answer with a list of mappings")
    suites: set[str] = set()
    for block in madison:
        if source not in block:
            continue
        entry = block[source]
        if not isinstance(entry, dict):
            raise _UnreadableError(f"madison's entry for {source} is not a mapping")
        for suite, versions in entry.items():
            if not isinstance(versions, dict) or not all(
                isinstance(v, dict)
                and isinstance(v.get("architectures"), list)
                and all(isinstance(a, str) for a in v["architectures"])
                for v in versions.values()
            ):
                raise _UnreadableError(f"madison's {suite} entry for {source} is malformed")
            if any("source" in v["architectures"] for v in versions.values()):
                suites.add(suite)
    return suites


def _news_text(page: str) -> str:
    """The notice of a tracker news page; a page without one is not the
    news page asked for (a proxy page), never a notice with no reason."""
    m = _PRE_RE.search(page)
    if not m:
        raise _UnreadableError("not a Debian tracker news page")
    return html_lib.unescape(m.group(1))


def parse_tracker(
    page: str, source: str, fetch_news: Callable[[str], str]
) -> tuple[TestingRemoval | None, UnstableRemoval | None]:
    """The newest testing- and unstable-removal notices, unless later undone.

    A later "MIGRATED to testing" undoes a testing removal; a later
    "Accepted ... into unstable" undoes an unstable removal. News is newest
    first, so a comeback is seen before the removal it undoes.
    """
    testing: TestingRemoval | None = None
    unstable: UnstableRemoval | None = None
    testing_done = unstable_done = False
    for date, path, title in _NEWS_RE.findall(page):
        low = html_lib.unescape(title).strip().lower()
        if low.endswith("migrated to testing"):
            testing_done = True
        elif low.startswith("accepted") and "into unstable" in low:
            unstable_done = True
        elif not testing_done and low == f"{source} removed from testing".lower():
            text = fetch_news(path)
            if f"status of the {source} source package" not in text:
                raise _UnreadableError(f"not the testing notice of {source}")
            hint = _HINT_RE.search(text)
            bugs = set(_BUG_RE.findall(text))
            hint_text = ""
            if hint:
                hint_text = hint.group(1).strip().strip("<>")
                block = text[hint.end() :].split("\n\n", 1)[0]
                bugs.update(
                    n
                    for line in block.splitlines()
                    if line.strip().startswith("#")
                    for n in _HINT_BUG_RE.findall(line)
                )
            testing = TestingRemoval(
                date=date,
                url=TRACKER + path,
                hint=hint_text[:_MAX_REASON_CHARS] or None,
                bugs=sorted(int(b) for b in bugs),
            )
            testing_done = True
        elif not unstable_done and re.match(r"removed \S+ from unstable", low):
            text = fetch_news(path)
            if not re.search(rf"^\s*{re.escape(source)} \| \S+ \| source", text, re.M):
                raise _UnreadableError(f"not the unstable removal notice of {source}")
            reason = _REASON_RE.search(text)
            unstable = UnstableRemoval(
                date=date,
                url=TRACKER + path,
                reason=" ".join(reason.group(1).split())[:_MAX_REASON_CHARS] if reason else None,
            )
            unstable_done = True
        if testing_done and unstable_done:
            break
    return testing, unstable


def _status(source: str, suites: set[str], fetch: Callable[[str, str], bytes]) -> DebianStatus:
    """The status of one source madison has answered for."""
    if "testing" in suites:
        return DebianStatus(status="in-testing")
    if not suites:
        return DebianStatus(status="ubuntu-only")
    listed = sorted(s for s in suites if not s.endswith("-debug"))
    if suites <= {"experimental", "experimental-debug"}:
        return DebianStatus(status="experimental-only", suites=listed)
    quoted = urllib.parse.quote(source)
    try:
        page = fetch(f"{TRACKER}/pkg/{quoted}", f"the Debian tracker page of {source}").decode(
            "utf-8", errors="replace"
        )
        if f"<title>{source} - Debian Package Tracker</title>" not in page:
            # Not the tracker's page of the source: no notice in it means
            # nothing (ticket 06: never guess on a failed lookup).
            raise _UnreadableError(f"not the tracker page of {source}")
        testing, unstable = parse_tracker(
            page,
            source,
            lambda path: _news_text(
                fetch(TRACKER + path, f"Debian news of {source}").decode("utf-8", errors="replace")
            ),
        )
    except (FetchError, _UnreadableError):
        return DebianStatus(status="unknown", suites=listed, failed_lookup=TRACKER_LOOKUP)
    if "unstable" not in suites:
        status: DebianState = "removed-from-debian"
    elif testing is not None:
        status = "removed-from-testing"
    else:
        status = "unstable-only"
    return DebianStatus(
        status=status, suites=listed, testing_removal=testing, unstable_removal=unstable
    )


def statuses(
    sources: Iterable[str],
    *,
    fetch: Fetch = _get,
    sleep: Callable[[float], object] = time.sleep,
    batch: int = BATCH,
) -> DebianRead:
    """The Debian status of each of ``sources``. A failed madison request
    makes its whole batch ``unknown``; a failed tracker read, its source.
    Each failed request is one failed lookup."""

    def get(url: str, what: str) -> bytes:
        return retrying(lambda: fetch(url), what=what, sleep=sleep)

    names = list(dict.fromkeys(sources))
    found: dict[str, DebianStatus] = {}
    failed: list[str] = []
    for i in range(0, len(names), batch):
        chunk = names[i : i + batch]
        query = "+".join(urllib.parse.quote(n) for n in chunk)
        try:
            madison = json.loads(
                get(f"{MADISON}?package={query}&f=json&S=true", "Debian's madison")
            )
            suites = {name: source_suites(madison, name) for name in chunk}
        except (FetchError, ValueError):
            failed.append(MADISON_LOOKUP)
            for name in chunk:
                found[name] = DebianStatus(status="unknown", failed_lookup=MADISON_LOOKUP)
            continue
        for name in chunk:
            found[name] = _status(name, suites[name], get)
            if found[name].failed_lookup is not None:
                failed.append(TRACKER_LOOKUP)
    return DebianRead(statuses=found, failed_lookups=failed)
