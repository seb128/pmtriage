"""The Debian status of sources, against pages saved on 2026-09-26 (copied
from the old tree's ``tests/test_debian.py``)."""

import json
import os
import urllib.error

import pytest

from pmtriage import debian

from .conftest import FIXTURES

_DIR = os.path.join(FIXTURES, "debian")


def _read(name):
    with open(os.path.join(_DIR, name), "rb") as handle:
        return handle.read()


def _fetcher(pages):
    calls = []

    def fetch(url):
        calls.append(url)
        for key, name in pages.items():
            if key in url:
                return _read(name) if isinstance(name, str) else name
        raise urllib.error.HTTPError(url, 404, "not found", None, None)

    return fetch, calls


def _one(source, fetch):
    return debian.statuses([source], fetch=fetch, sleep=lambda _: None).statuses[source]


def test_emoslib_is_removed_from_debian_as_obsolete():
    fetch, _ = _fetcher(
        {
            "madison": "madison_emoslib.json",
            "/pkg/emoslib": "tracker_emoslib.html",
            "/news/1711600/": "news_1711600.html",
            "/news/1712283/": "news_1712283.html",
        }
    )
    s = _one("emoslib", fetch)
    assert s.status == "removed-from-debian"
    assert s.removed
    assert s.unstable_removal == debian.UnstableRemoval(
        date="2026-01-30",
        url="https://tracker.debian.org/news/1711600/removed-2459-12-from-unstable/",
        reason="ROM; Obsolete",
    )
    assert s.testing_removal is not None
    assert s.testing_removal.hint == "Package not in unstable"
    assert "unstable" not in s.suites


def test_aj_snapshot_is_removed_from_testing_with_bug():
    fetch, _ = _fetcher(
        {
            "madison": "madison_aj-snapshot.json",
            "/pkg/aj-snapshot": "tracker_aj-snapshot.html",
            "/news/1737156/": "news_1737156.html",
        }
    )
    s = _one("aj-snapshot", fetch)
    assert s.status == "removed-from-testing"
    assert s.removed
    assert s.testing_removal is not None
    assert s.testing_removal.bugs == [1093685]
    assert "auto-removals" in (s.testing_removal.hint or "")
    assert "unstable" in s.suites


def test_in_testing_needs_no_tracker_lookup():
    fetch, calls = _fetcher({"madison": "madison_gprbuild.json"})
    s = _one("gprbuild", fetch)
    assert s == debian.DebianStatus(status="in-testing")
    assert not s.removed
    assert len(calls) == 1


def test_unknown_to_debian_is_ubuntu_only():
    fetch, _ = _fetcher({"madison": b"[]"})
    assert _one("ubuntu-thing", fetch).status == "ubuntu-only"


def test_a_madison_failure_is_unknown_never_removed():
    def down(url):
        raise urllib.error.URLError("offline")

    s = _one("x", down)
    assert s.status == "unknown"
    assert s.failed_lookup == debian.MADISON_LOOKUP
    assert not s.removed


def test_madison_that_does_not_parse_is_unknown():
    fetch, _ = _fetcher({"madison": b"<html>busy</html>"})
    assert _one("x", fetch).failed_lookup == debian.MADISON_LOOKUP


def test_a_tracker_failure_is_unknown_never_removed():
    madison = json.dumps([{"x": {"stable": {"1": {"architectures": ["source"]}}}}]).encode()
    fetch, _ = _fetcher({"madison": madison})  # the tracker page is a 404
    s = _one("x", fetch)
    assert (s.status, s.failed_lookup, s.removed) == ("unknown", debian.TRACKER_LOOKUP, False)


def test_comeback_after_testing_removal_is_ignored():
    page = (
        '<li>[<span class="news-date">2026-03-01</span>] <a href="/news/2/x-migrated/">'
        '<span class="news-title">x 1.1 MIGRATED to testing</span></a></li>'
        '<li>[<span class="news-date">2026-02-01</span>] <a href="/news/1/x-removed/">'
        '<span class="news-title">x REMOVED from testing</span></a></li>'
    )
    testing, _ = debian.parse_tracker(page, "x", lambda path: "Hint: whatever")
    assert testing is None


def test_binary_only_entries_do_not_count_as_source_presence():
    madison = [
        {
            "libfoo1": {"testing": {"1": {"architectures": ["amd64"]}}},
            "foo": {"stable": {"1": {"architectures": ["source"]}}},
        }
    ]
    assert debian.source_suites(madison, "foo") == {"stable"}


def test_removed_without_tracker_notice_has_no_unstable_removal():
    madison = json.dumps([{"x": {"stable": {"1": {"architectures": ["source"]}}}}]).encode()
    page = b"<html><title>x - Debian Package Tracker</title>no news</html>"
    fetch, _ = _fetcher({"madison": madison, "/pkg/x": page})
    s = _one("x", fetch)
    assert (s.status, s.unstable_removal) == ("removed-from-debian", None)


def test_a_page_that_is_not_the_tracker_page_is_unknown_never_removed():
    # A proxy's error page, served with HTTP 200 (Kimi's review).
    madison = json.dumps([{"x": {"stable": {"1": {"architectures": ["source"]}}}}]).encode()
    fetch, _ = _fetcher({"madison": madison, "/pkg/x": b"<html>Service unavailable</html>"})
    s = _one("x", fetch)
    assert (s.status, s.failed_lookup) == ("unknown", debian.TRACKER_LOOKUP)


@pytest.mark.parametrize(
    "body",
    [
        b"null",
        b"false",
        b"[null]",
        b'[{"x": {"stable": ["1"]}}]',
        b'[{"x": ["stable"]}]',
        b'[{"x": null}]',
        b'[{"x": []}]',
        b'[{"x": {"stable": {"1": {"architectures": null}}}}]',
        b'[{"x": {"stable": {"1": {"architectures": ["source"]}}, '
        b'"unstable": {"2": {"architectures": ""}}}}]',
        b'[{"x": {"stable": {"1": {"architectures": ["source"]}}, '
        b'"unstable": {"2": {"architectures": [null]}}}}]',
    ],
)
def test_a_madison_answer_of_another_shape_fails_its_batch_only(body):
    def fetch(url):
        return body if "package=x&" in url else b"[]"

    read = debian.statuses(["x", "y"], fetch=fetch, sleep=lambda _: None, batch=1)
    assert read.statuses["x"].failed_lookup == debian.MADISON_LOOKUP
    assert read.statuses["y"].status == "ubuntu-only"
    assert read.failed_lookups == [debian.MADISON_LOOKUP]


def test_sources_are_asked_of_madison_together_in_batches():
    fetch, calls = _fetcher({"madison": b"[]"})
    names = [f"src{i}" for i in range(5)] + ["g++-16"]
    found = debian.statuses(names, fetch=fetch, sleep=lambda _: None, batch=4).statuses
    assert {s.status for s in found.values()} == {"ubuntu-only"}
    assert sorted(found) == sorted(names)
    assert len(calls) == 2
    assert "package=src0+src1+src2+src3&" in calls[0]
    assert "package=src4+g%2B%2B-16&" in calls[1]


def test_a_failed_batch_leaves_the_others_known():
    def fetch(url):
        if "src0" in url:
            raise urllib.error.HTTPError(url, 500, "boom", None, None)
        return b"[]"

    read = debian.statuses(["src0", "src1"], fetch=fetch, sleep=lambda _: None, batch=1)
    found = read.statuses
    assert (found["src0"].status, found["src1"].status) == ("unknown", "ubuntu-only")


def test_a_failed_batch_is_one_failed_lookup_however_many_sources_it_held():
    def down(url):
        raise urllib.error.HTTPError(url, 404, "gone", None, None)

    read = debian.statuses([f"s{i}" for i in range(250)], fetch=down, sleep=lambda _: None)
    assert read.failed_lookups == [debian.MADISON_LOOKUP] * 3
    assert {s.status for s in read.statuses.values()} == {"unknown"}


def test_a_transient_failure_is_retried():
    attempts = []

    def fetch(url):
        attempts.append(url)
        if len(attempts) == 1:
            raise urllib.error.URLError("reset")
        return b"[]"

    assert _one("x", fetch).status == "ubuntu-only"
    assert len(attempts) == 2


@pytest.mark.parametrize(
    "page", [b"<html>Service unavailable</html>", b"<html><pre>Service unavailable</pre></html>"]
)
def test_a_news_page_that_is_not_one_is_unknown_never_removed(page):
    # Kimi's second round: the tracker page is right, the linked notice not.
    fetch, _ = _fetcher(
        {
            "madison": "madison_aj-snapshot.json",
            "/pkg/aj-snapshot": "tracker_aj-snapshot.html",
            "/news/1737156/": page,
        }
    )
    s = _one("aj-snapshot", fetch)
    assert (s.status, s.failed_lookup) == ("unknown", debian.TRACKER_LOOKUP)


def test_an_unstable_notice_of_another_source_is_unknown():
    fetch, _ = _fetcher(
        {
            "madison": "madison_emoslib.json",
            "/pkg/emoslib": "tracker_emoslib.html",
            "/news/1711600/": b"<pre>   other | 1 | source\n</pre>",
            "/news/1712283/": "news_1712283.html",
        }
    )
    assert _one("emoslib", fetch).failed_lookup == debian.TRACKER_LOOKUP
