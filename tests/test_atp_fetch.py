"""Tests for atp_fetch — the autopkgtest history + log enrichment module."""

import gzip

from pmtriage_lib.atp_fetch import (
    _fetch_history_result,
    _fetch_log_excerpt,
    enrich_regressions,
    extract_log_excerpt,
)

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


# --- extract_log_excerpt ---


def _section(name, body):
    return (
        [f"10s autopkgtest [08:00:00]: test {name}: [-----------------------"]
        + body
        + [f"20s autopkgtest [08:00:10]: test {name}: -----------------------]"]
    )


def _log(sections, summary):
    lines = []
    for name, body in sections:
        lines += _section(name, body)
    lines.append("30s autopkgtest [08:01:00]: @@@@@@@@@@@@@@@@@@@@ summary")
    lines += [f"30s {n} {r}" for n, r in summary]
    return "\n".join(lines)


def test_excerpt_lists_every_outcome_and_details_each_failure():
    """The adwaita-icon-theme case: two failures, one FLAKY and one FAIL.

    A blind tail captured the summary but not the FAIL's detail, inviting an
    analysis of the FLAKY test alone.
    """
    text = _log(
        [
            ("build", ["ok - everything"]),
            (
                "installed-tests",
                ["ok - a.test"] * 200
                + ["# FAIL: gtk+/treeview.test (Child process killed by signal 6)"],
            ),
            ("futureproofing", ["+ grep -q ^Breaks:", "not ok - repack"]),
        ],
        [
            ("build", "PASS"),
            ("installed-tests", "FAIL non-zero exit status 2"),
            ("futureproofing", "FLAKY non-zero exit status 1"),
        ],
    )
    out = extract_log_excerpt(text)

    assert "installed-tests FAIL non-zero exit status 2" in out
    assert "futureproofing FLAKY non-zero exit status 1" in out
    assert "treeview.test (Child process killed by signal 6)" in out
    assert "== failure detail: installed-tests (FAIL) ==" in out
    assert "== failure detail: futureproofing (FLAKY) ==" in out
    # A passing test contributes no detail block.
    assert "== failure detail: build" not in out


def test_excerpt_skips_detail_for_passing_tests():
    text = _log([("build", ["ok"])], [("build", "PASS"), ("other", "SKIP")])
    out = extract_log_excerpt(text)
    assert "build PASS" in out
    assert "other SKIP" in out
    assert "failure detail" not in out


def test_excerpt_reports_missing_section():
    text = _log([("build", ["ok"])], [("build", "PASS"), ("ghost", "FAIL")])
    out = extract_log_excerpt(text)
    assert "(no test section found in log)" in out


def test_excerpt_drops_executing_progress_noise():
    text = _log(
        [("t", ["# Executing: t.test"] * 30 + ["not ok - t.test"])],
        [("t", "FAIL")],
    )
    out = extract_log_excerpt(text)
    assert "not ok - t.test" in out
    assert "# Executing:" not in out


def test_excerpt_falls_back_to_section_tail_without_markers():
    text = _log([("t", ["quiet line %d" % i for i in range(80)])], [("t", "FAIL")])
    out = extract_log_excerpt(text)
    assert "quiet line 79" in out
    assert "quiet line 0" not in out


def test_excerpt_surfaces_terminal_error_when_no_summary():
    """Testbed failures produce no summary; the one useful line is last."""
    text = "\n".join(
        ["100s Adding debian:some_CA.pem"] * 500
        + [
            '200s autopkgtest [18:49:21]: ERROR: "mkdir -p /tmp/x" failed with stderr "i/o timeout"'
        ]
    )
    out = extract_log_excerpt(text)
    assert "== autopkgtest run error (no test summary produced) ==" in out
    assert "i/o timeout" in out
    assert len(out) < 3200


def test_excerpt_terminal_error_anchors_on_last_error():
    text = "\n".join(
        ["10s autopkgtest [08:00:00]: ERROR: early recoverable problem"]
        + ["20s filler"] * 500
        + ["30s badpkg: rules build failed with exit code 3"]
    )
    out = extract_log_excerpt(text)
    assert "badpkg: rules build failed" in out
    assert "early recoverable problem" not in out


def test_excerpt_falls_back_to_tail_without_summary_or_error():
    text = "\n".join(f"line {i}" for i in range(500))
    out = extract_log_excerpt(text)
    assert "line 499" in out
    assert "line 0" not in out


def test_excerpt_clips_very_long_lines():
    text = _log([("t", ["x" * 5000, "not ok - t"])], [("t", "FAIL")])
    out = extract_log_excerpt(text)
    assert "...[truncated]" in out
    assert "x" * 5000 not in out


def test_excerpt_is_bounded_for_many_failing_tests():
    sections = [(f"t{i}", ["y" * 400] * 60 + [f"not ok - t{i}"]) for i in range(20)]
    summary = [(f"t{i}", "FAIL") for i in range(20)]
    out = extract_log_excerpt(_log(sections, summary))
    assert len(out) <= 12000
    # The summary always survives truncation, so no failure is hidden entirely.
    assert "t19 FAIL" in out
