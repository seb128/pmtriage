"""Tests for the Debian-status fact, against pages saved on 2026-09-26."""

import json
import os

from pmtriage_lib import debian

_DIR = os.path.join(os.path.dirname(__file__), "fixtures", "debian")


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
        raise OSError(f"unexpected fetch {url}")

    return fetch, calls


def test_emoslib_is_removed_from_debian_as_obsolete():
    fetch, _ = _fetcher(
        {
            "madison": "madison_emoslib.json",
            "/pkg/emoslib": "tracker_emoslib.html",
            "/news/1711600/": "news_1711600.html",
            "/news/1712283/": "news_1712283.html",
        }
    )
    s = debian.debian_status("emoslib", fetch=fetch)
    assert s["status"] == "removed-from-debian"
    assert s["unstable-removal"] == {
        "date": "2026-01-30",
        "url": "https://tracker.debian.org/news/1711600/removed-2459-12-from-unstable/",
        "reason": "ROM; Obsolete",
    }
    assert s["testing-removal"]["hint"] == "Package not in unstable"
    assert "unstable" not in s["suites"]


def test_aj_snapshot_is_removed_from_testing_with_bug():
    fetch, _ = _fetcher(
        {
            "madison": "madison_aj-snapshot.json",
            "/pkg/aj-snapshot": "tracker_aj-snapshot.html",
            "/news/1737156/": "news_1737156.html",
        }
    )
    s = debian.debian_status("aj-snapshot", fetch=fetch)
    assert s["status"] == "removed-from-testing"
    assert s["testing-removal"]["bugs"] == [1093685]
    assert "auto-removals" in s["testing-removal"]["hint"]
    assert "unstable" in s["suites"]


def test_in_testing_needs_no_tracker_lookup():
    fetch, calls = _fetcher({"madison": "madison_gprbuild.json"})
    assert debian.debian_status("gprbuild", fetch=fetch) == {"status": "in-testing"}
    assert len(calls) == 1


def test_unknown_to_debian_is_ubuntu_only():
    fetch, _ = _fetcher({"madison": b"[]"})
    assert debian.debian_status("ubuntu-thing", fetch=fetch)["status"] == "ubuntu-only"


def test_failed_lookups_are_unknown_never_guessed():
    def down(url):
        raise OSError("offline")

    assert debian.debian_status("x", fetch=down)["status"] == "unknown"

    madison = json.dumps([{"x": {"stable": {"1": {"architectures": ["source"]}}}}]).encode()
    fetch, _ = _fetcher({"madison": madison})  # tracker fetch raises
    s = debian.debian_status("x", fetch=fetch)
    assert s["status"] == "unknown" and s["error"] == "tracker lookup failed"


def test_comeback_after_testing_removal_is_ignored():
    page = (
        '<li>[<span class="news-date">2026-03-01</span>] <a href="/news/2/x-migrated/">'
        '<span class="news-title">x 1.1 MIGRATED to testing</span></a></li>'
        '<li>[<span class="news-date">2026-02-01</span>] <a href="/news/1/x-removed/">'
        '<span class="news-title">x REMOVED from testing</span></a></li>'
    )
    out = debian.parse_tracker(page, "x", lambda path: "Hint: whatever")
    assert out["testing-removal"] is None


def test_binary_only_entries_do_not_count_as_source_presence():
    madison = [
        {
            "libfoo1": {"testing": {"1": {"architectures": ["amd64"]}}},
            "foo": {"stable": {"1": {"architectures": ["source"]}}},
        }
    ]
    assert debian.source_suites(madison, "foo") == {"stable"}


def test_removed_without_tracker_notice_says_so():
    madison = json.dumps([{"x": {"stable": {"1": {"architectures": ["source"]}}}}]).encode()
    fetch, _ = _fetcher({"madison": madison, "/pkg/x": b"<html>no news</html>"})
    s = debian.debian_status("x", fetch=fetch)
    assert s["status"] == "removed-from-debian"
    assert s["unstable-removal"] == {"reason": None, "note": "no removal notice on tracker"}


def test_source_bugs_include_ftbfs_report():
    """cfortran: #1114078 is filed against src:cfortran; querybts -b missed it."""
    fetch, calls = _fetcher({"pkgreport.cgi?src=cfortran": "pkgreport_cfortran.html"})
    b = debian.debian_bugs("cfortran", fetch=fetch)
    assert b["lookup-ok"] is True
    first = b["open"][0]
    assert first["bug"] == 1114078 and first["severity"] == "serious"
    assert "ftbfs" in first["tags"]
    assert "too many arguments to function 'easy_'" in first["title"]
    assert [x["bug"] for x in b["open"]] == [1114078, 1119857, 720193, 249483]


def test_bug_lookup_failure_is_marked():
    def down(url):
        raise OSError

    assert debian.debian_bugs("x", fetch=down)["lookup-ok"] is False
