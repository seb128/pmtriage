"""Tests for atp_fetch — the autopkgtest history + log enrichment module."""

import gzip

from pmtriage_lib.atp_fetch import _fetch_history_result, _fetch_log_excerpt, enrich_regressions

# Minimal history HTML with two rows (newest first).
# The "Triggers" column shows the candidate package (the one that triggered the test run).
_HISTORY_FAIL_HTML = b"""
<table>
<tr><th>Version</th><th>Triggers</th><th>Date</th><th>Result</th></tr>
<tr><td>1.0-2</td><td>dep/1.0-1</td><td>2026-06-22</td><td><a href="/x">fail</a></td></tr>
<tr><td>1.0-1</td><td>migration-reference/0</td><td>2026-06-20</td><td><a href="/y">pass</a></td></tr>
</table>
"""

_HISTORY_PASS_HTML = b"""
<table>
<tr><th>Version</th><th>Triggers</th><th>Date</th><th>Result</th></tr>
<tr><td>1.0-2</td><td>dep/1.0-1</td><td>2026-06-23</td><td><a href="/z">pass</a></td></tr>
<tr><td>1.0-2</td><td>dep/1.0-1</td><td>2026-06-22</td><td><a href="/x">fail</a></td></tr>
</table>
"""

_HISTORY_NO_TRIGGER_HTML = b"""
<table>
<tr><th>Version</th><th>Triggers</th><th>Date</th><th>Result</th></tr>
<tr><td>1.0-1</td><td>migration-reference/0</td><td>2026-06-20</td><td><a href="/y">pass</a></td></tr>
</table>
"""

_SAMPLE_LOG = b"line1\nline2\nTest case X ... FAIL\nTest case Y ... PASS\n"


def _gzip(data: bytes) -> bytes:
    import io

    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as f:
        f.write(data)
    return buf.getvalue()


# --- _fetch_history_result ---


def test_history_fail():
    def fetch(url):
        return _HISTORY_FAIL_HTML

    result = _fetch_history_result("http://h/", "dep", "1.0-1", fetch=fetch)
    assert result == "fail"


def test_history_pass():
    def fetch(url):
        return _HISTORY_PASS_HTML

    result = _fetch_history_result("http://h/", "dep", "1.0-1", fetch=fetch)
    assert result == "pass"


def test_history_no_matching_trigger():
    """If no row matches the candidate trigger, return unknown."""

    def fetch(url):
        return _HISTORY_NO_TRIGGER_HTML

    result = _fetch_history_result("http://h/", "dep", "1.0-1", fetch=fetch)
    assert result == "unknown"


def test_history_network_error():
    def fetch(url):
        raise OSError("network down")

    result = _fetch_history_result("http://h/", "mylib", "2.0-1", fetch=fetch)
    assert result == "unknown"


# --- _fetch_log_excerpt ---


def test_log_excerpt_returns_last_lines():
    def fetch(url):
        return _gzip(_SAMPLE_LOG)

    excerpt = _fetch_log_excerpt("http://log.gz", fetch=fetch)
    assert "Test case X ... FAIL" in excerpt
    assert "Test case Y ... PASS" in excerpt


def test_log_excerpt_network_error():
    def fetch(url):
        raise OSError("timeout")

    excerpt = _fetch_log_excerpt("http://log.gz", fetch=fetch)
    assert excerpt == ""


def test_log_excerpt_bad_gzip():
    def fetch(url):
        return b"not gzip"

    excerpt = _fetch_log_excerpt("http://log.gz", fetch=fetch)
    assert excerpt == ""


# --- enrich_regressions ---


def test_enrich_empty():
    assert enrich_regressions([], "pkg", "1.0-1") == []


def test_enrich_fail_adds_excerpt():
    regression = {
        "trigger": "dep/1.0-1",
        "arch": "amd64",
        "result": "REGRESSION",
        "history": "http://history/",
        "log": "http://log.gz",
    }
    calls = []

    def fetch(url):
        calls.append(url)
        if "history" in url:
            return _HISTORY_FAIL_HTML
        return _gzip(_SAMPLE_LOG)

    enriched = enrich_regressions([regression], "dep", "1.0-1", fetch=fetch)
    assert len(enriched) == 1
    e = enriched[0]
    assert e["latest_result"] == "fail"
    assert "failure_excerpt" in e
    assert "FAIL" in e["failure_excerpt"]


def test_enrich_pass_no_excerpt():
    regression = {
        "trigger": "dep/1.0-1",
        "arch": "amd64",
        "result": "REGRESSION",
        "history": "http://history/",
        "log": "http://log.gz",
    }

    def fetch(url):
        if "history" in url:
            return _HISTORY_PASS_HTML
        raise AssertionError("log should not be fetched when latest is pass")

    enriched = enrich_regressions([regression], "dep", "1.0-1", fetch=fetch)
    e = enriched[0]
    assert e["latest_result"] == "pass"
    assert "failure_excerpt" not in e


def test_enrich_no_history_url():
    """Missing history URL → latest_result: unknown, still fetches log."""
    regression = {
        "trigger": "dep/1.0-1",
        "arch": "amd64",
        "result": "REGRESSION",
        "log": "http://log.gz",
    }

    def fetch(url):
        return _gzip(_SAMPLE_LOG)

    enriched = enrich_regressions([regression], "dep", "1.0-1", fetch=fetch)
    e = enriched[0]
    assert e["latest_result"] == "unknown"
    assert "failure_excerpt" in e
