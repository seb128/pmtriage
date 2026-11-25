"""Tests for atp_fetch — the autopkgtest history + log enrichment module."""

import gzip
import os

import pytest
from pmtriage_lib.atp_fetch import (
    _fetch_history_result,
    _fetch_log_excerpt,
    compare_failures,
    enrich_regressions,
    extract_log_excerpt,
    failure_signature,
    parse_history,
    summarise_history,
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


# --- history-summary: does the test fail without the candidate? ------------
#
# The three pages are real autopkgtest.ubuntu.com history pages saved on
# 2026-09-26, one per case that decided a verdict in journal #7.

_HIST_DIR = os.path.join(os.path.dirname(__file__), "fixtures", "atp_history")


def _page(name):
    with open(os.path.join(_HIST_DIR, name), encoding="utf-8") as handle:
        return handle.read()


def test_parse_history_reads_real_rows():
    rows = parse_history(_page("ada-bar-codes_s390x.html"))
    assert rows, "no rows parsed"
    newest = rows[0]
    assert newest == {
        "version": "005-3build2",
        "triggers": ["gprbuild/2025.0.0-4.2"],
        "date": "2026-09-21 13:27:46",
        "result": "fail",
        "log": "https://autopkgtest.ubuntu.com/results/autopkgtest-stonking/stonking/"
        "s390x/a/ada-bar-codes/20260921_132746_4a29a@/log.gz",
    }
    # Header row and HTML comments (which contain duplicate log links) ignored.
    assert all(r["version"] != "Version" for r in rows)
    dates = [r["date"] for r in rows]
    assert dates == sorted(dates, reverse=True)


def test_parse_history_splits_bundled_triggers():
    rows = parse_history(_page("rust-libadwaita_amd64v3.html"))
    assert any(len(r["triggers"]) > 1 for r in rows)


@pytest.mark.parametrize(
    "page, pkg, ver",
    [
        # ada-bar-codes: the same TASKING_ERROR on 08-15, 08-16 and 09-01 with
        # the old gprbuild, passes in between.  Its newest run without the
        # candidate is a pass -- which is why a newest-run baseline wrongly
        # called it clean (journal #7, second postscript).
        ("ada-bar-codes_s390x.html", "gprbuild", "2025.0.0-4.2"),
        # libtemplates-parser: 11 of 12 runs without the candidate fail.
        ("libtemplates-parser_s390x.html", "gprbuild", "2025.0.0-4.2"),
        # rust-libadwaita: old 0.9.1 fails under the rust-glib trigger while
        # its migration-reference runs pass -- a transition.
        ("rust-libadwaita_amd64v3.html", "rust-libadwaita", "0.9.2-1"),
    ],
)
def test_baseline_on_real_pages_is_not_clean(page, pkg, ver):
    summary = summarise_history(parse_history(_page(page)), pkg, ver)
    assert summary["baseline"] == "sometimes-fails-without-candidate"


def test_flaky_test_whose_newest_baseline_run_passed_is_not_clean():
    """The ada-bar-codes shape: a pass on top of older identical failures."""
    s = summarise_history(
        parse_history(_page("ada-bar-codes_s390x.html")), "gprbuild", "2025.0.0-4.2"
    )
    assert s["without-candidate"]["latest"]["result"] == "pass"
    assert s["without-candidate"]["fail"] >= 3
    assert s["baseline"] != "never-fails-without-candidate"


def _row(trigger, date, result):
    return {"version": "1", "triggers": [trigger], "date": date, "result": result}


def test_never_fails_without_candidate():
    rows = [
        _row("dep/1.0-2", "2026-09-03 00:00:00", "fail"),
        _row("other/2", "2026-09-02 00:00:00", "pass"),
        _row("migration-reference/0", "2026-09-01 00:00:00", "pass"),
    ]
    assert summarise_history(rows, "dep", "1.0-2")["baseline"] == ("never-fails-without-candidate")


def test_always_fails_without_candidate():
    rows = [
        _row("dep/1.0-2", "2026-09-03 00:00:00", "fail"),
        _row("migration-reference/0", "2026-09-02 00:00:00", "fail"),
        _row("other/2", "2026-09-01 00:00:00", "fail"),
    ]
    assert summarise_history(rows, "dep", "1.0-2")["baseline"] == (
        "always-fails-without-candidate"
    )


def test_summary_groups_ada_bar_codes():
    s = summarise_history(
        parse_history(_page("ada-bar-codes_s390x.html")), "gprbuild", "2025.0.0-4.2"
    )
    assert s["with-candidate"]["pass"] == 0
    assert s["with-candidate"]["fail"] >= 3
    assert s["without-candidate"]["latest"] == {
        "result": "pass",
        "date": "2026-09-14 01:22:54",
        "version": "005-3build2",
    }


def test_older_candidate_version_counts_as_without():
    """gprbuild/4build3 is not the candidate gprbuild/4.2 -- exact match only."""
    rows = [
        {
            "version": "1",
            "triggers": ["dep/1.0-2"],
            "date": "2026-09-02 00:00:00",
            "result": "fail",
        },
        {
            "version": "1",
            "triggers": ["dep/1.0-1"],
            "date": "2026-09-01 00:00:00",
            "result": "pass",
        },
    ]
    s = summarise_history(rows, "dep", "1.0-2")
    assert s["baseline"] == "never-fails-without-candidate"
    assert s["with-candidate"]["fail"] == 1


def test_no_baseline_when_only_candidate_runs():
    rows = [
        {
            "version": "1",
            "triggers": ["dep/1.0-2"],
            "date": "2026-09-02 00:00:00",
            "result": "fail",
        }
    ]
    assert summarise_history(rows, "dep", "1.0-2")["baseline"] == "no-baseline"


def test_non_decisive_results_do_not_set_baseline():
    rows = [
        {
            "version": "1",
            "triggers": ["migration-reference/0"],
            "date": "2026-09-03 00:00:00",
            "result": "neutral",
        },
        {"version": "1", "triggers": ["other/2"], "date": "2026-09-02 00:00:00", "result": "fail"},
    ]
    s = summarise_history(rows, "dep", "1.0-2")
    assert s["baseline"] == "always-fails-without-candidate"
    assert s["migration-reference"]["other"] == 1


def test_window_bounds_rows_considered():
    rows = [
        {
            "version": "1",
            "triggers": ["dep/1.0-2"],
            "date": f"2026-09-{d:02d} 00:00:00",
            "result": "fail",
        }
        for d in range(28, 0, -1)
    ]
    assert summarise_history(rows, "dep", "1.0-2", window=5)["window"] == 5


def test_summary_carries_no_free_text():
    """Journal #5: counts, enums, versions and dates only -- never prose."""
    s = summarise_history(
        parse_history(_page("rust-libadwaita_amd64v3.html")), "rust-libadwaita", "0.9.2-1"
    )
    allowed = {"baseline", "window", "with-candidate", "without-candidate", "migration-reference"}
    assert set(s) == allowed
    for group in ("with-candidate", "without-candidate", "migration-reference"):
        assert set(s[group]) <= {"pass", "fail", "other", "latest"}


def test_enrich_adds_history_summary_with_one_fetch():
    page = _page("ada-bar-codes_s390x.html").encode()
    calls = []

    def fetch(url):
        calls.append(url)
        if "history" in url:
            return page
        return _gzip(_SAMPLE_LOG)

    regression = {
        "trigger": "ada-bar-codes/005-3build2",
        "arch": "s390x",
        "result": "REGRESSION",
        "history": "http://history/",
        "log": "http://log.gz",
    }
    e = enrich_regressions([regression], "gprbuild", "2025.0.0-4.2", fetch=fetch)[0]
    assert e["latest_result"] == "fail"
    assert e["history-summary"]["baseline"] == "sometimes-fails-without-candidate"
    assert calls.count("http://history/") == 1


def test_enrich_without_parseable_history_omits_summary():
    def fetch(url):
        if "history" in url:
            return _HISTORY_FAIL_HTML  # minimal page: no Date/Result column shape
        return _gzip(_SAMPLE_LOG)

    regression = {
        "trigger": "dep/1.0-1",
        "arch": "amd64",
        "result": "REGRESSION",
        "history": "http://history/",
        "log": "http://log.gz",
    }
    e = enrich_regressions([regression], "dep", "1.0-1", fetch=fetch)[0]
    assert e["latest_result"] == "fail"
    assert "history-summary" not in e


# --- same failure without the candidate? ------------------------------------

_TASKING = "raised TASKING_ERROR : System.Tasking.Stages.Activate_Tasks: Failure during activation"


def _tasking_log(ts="809s", addr="0x7f3a"):
    return _log(
        [
            ("link-with-shared", [f"{ts} build ok", f"{ts} {_TASKING} at {addr}"]),
            ("smoke", ["ok"]),
        ],
        [("link-with-shared", "FAIL non-zero exit status 1"), ("smoke", "PASS")],
    )


def test_signature_keys_blocking_failures_only():
    text = _log(
        [
            ("a", ["# FAIL: some/test.case (Child process killed by signal 6)"]),
            ("b", ["# FAIL: other/flaky.case timed out after 300 seconds"]),
        ],
        [("a", "FAIL non-zero exit status 2"), ("b", "FLAKY non-zero exit status 1")],
    )
    sig = failure_signature(text)
    assert set(sig) == {"a"}
    assert sig["a"]


def test_signature_masks_timestamps_numbers_and_addresses():
    assert failure_signature(_tasking_log("809s", "0x7f3a")) == failure_signature(
        _tasking_log("1309s", "0xdead")
    )


def test_same_failure_is_detected():
    assert (
        compare_failures(
            failure_signature(_tasking_log("809s")), failure_signature(_tasking_log("1309s"))
        )
        == "same-failure"
    )


def test_different_failure_is_detected():
    other = _log(
        [("link-with-shared", ["error: undefined reference to `gnat_runtime_init'"])],
        [("link-with-shared", "FAIL non-zero exit status 1")],
    )
    assert (
        compare_failures(failure_signature(_tasking_log()), failure_signature(other))
        == "different-failure"
    )


def test_generic_marker_lines_do_not_make_a_match():
    """'FAILED' alone would make any two failures look identical."""
    a = _log([("t", ["FAILED"])], [("t", "FAIL")])
    b = _log([("t", ["FAILED"])], [("t", "FAIL")])
    assert compare_failures(failure_signature(a), failure_signature(b)) == "not-compared"


def test_run_without_summary_is_signed_by_terminal_error():
    text = "1s start\n2s autopkgtest [10:00:00]: ERROR: testbed failure: sent `auxverb_debug_fail'"
    sig = failure_signature(text)
    assert list(sig) == ["(run)"] and sig["(run)"]


def _history_row(date, trigger, result, log):
    cell_log = f'<a href="{log}">log</a>' if log else ""
    return (
        f"<tr><td>1.0</td><td>{trigger}</td><td></td><td>{date} UTC</td><td>1m</td>"
        f"<td></td><td>{result}</td><td>{cell_log}</td></tr>"
    )


def _history_page(*rows):
    return ("<table><tr><td>Version</td></tr>" + "".join(rows) + "</table>").encode()


def _enrich_with(page, logs):
    calls = []

    def fetch(url):
        calls.append(url)
        if url == "http://history/":
            return page
        return _gzip(logs[url].encode())

    regression = {
        "trigger": "abc/1.0",
        "arch": "s390x",
        "result": "REGRESSION",
        "history": "http://history/",
        "log": "http://cand/log.gz",
    }
    return enrich_regressions([regression], "dep", "2.0", fetch=fetch)[0], calls


def test_enrich_marks_same_failure_without_candidate():
    """The gprbuild shape: identical failure in a run that predates the candidate."""
    page = _history_page(
        _history_row("2026-09-21 13:27:46", "dep/2.0", "fail", "http://cand/log.gz"),
        _history_row("2026-09-14 01:22:54", "dep/1.9", "pass", "http://p/log.gz"),
        _history_row("2026-09-01 12:09:01", "glibc/2.44", "fail", "http://old/log.gz"),
    )
    e, calls = _enrich_with(
        page,
        {"http://cand/log.gz": _tasking_log("809s"), "http://old/log.gz": _tasking_log("1309s")},
    )
    s = e["history-summary"]
    assert s["baseline"] == "sometimes-fails-without-candidate"
    assert s["same-failure-without-candidate"] == "same-failure"
    assert s["compared-run"] == {"date": "2026-09-01 12:09:01", "version": "1.0"}
    assert "http://p/log.gz" not in calls  # only the failing baseline run is fetched


def test_enrich_skips_comparison_when_baseline_never_fails():
    page = _history_page(
        _history_row("2026-09-21 13:27:46", "dep/2.0", "fail", "http://cand/log.gz"),
        _history_row("2026-09-14 01:22:54", "dep/1.9", "pass", "http://p/log.gz"),
    )
    e, calls = _enrich_with(page, {"http://cand/log.gz": _tasking_log()})
    assert e["history-summary"]["baseline"] == "never-fails-without-candidate"
    assert "same-failure-without-candidate" not in e["history-summary"]
    assert calls == ["http://history/", "http://cand/log.gz"]


def test_enrich_unreachable_baseline_log_is_not_compared():
    page = _history_page(
        _history_row("2026-09-21 13:27:46", "dep/2.0", "fail", "http://cand/log.gz"),
        _history_row("2026-09-01 12:09:01", "glibc/2.44", "fail", "http://gone/log.gz"),
    )

    def fetch(url):
        if url == "http://history/":
            return page
        if url == "http://cand/log.gz":
            return _gzip(_tasking_log().encode())
        raise OSError("404")

    regression = {
        "trigger": "abc/1.0",
        "arch": "s390x",
        "result": "REGRESSION",
        "history": "http://history/",
        "log": "http://cand/log.gz",
    }
    s = enrich_regressions([regression], "dep", "2.0", fetch=fetch)[0]["history-summary"]
    assert s["same-failure-without-candidate"] == "not-compared"


def test_extra_failure_in_candidate_run_is_partly_same():
    """dhcpcd/netplan amd64v3: ovs fails in both, wifi only with the candidate."""
    ovs = ("ovs", ["AssertionError: 'openvswitch database is not running' not found in ''"])
    cand = _log(
        [ovs, ("wifi", ["wlan0 error: websocket: close 1006 (abnormal closure)"])],
        [("ovs", "FAIL"), ("wifi", "FAIL")],
    )
    base = _log([ovs], [("ovs", "FAIL")])
    assert compare_failures(failure_signature(cand), failure_signature(base)) == (
        "partly-same-failure"
    )


def test_generic_python_lines_do_not_make_a_match():
    a = _log(
        [
            (
                "t",
                [
                    "Traceback (most recent call last):",
                    "FAILED (failures=1)",
                    "KeyError: 'missing_configuration_key'",
                ],
            )
        ],
        [("t", "FAIL")],
    )
    b = _log(
        [
            (
                "t",
                [
                    "Traceback (most recent call last):",
                    "FAILED (failures=2)",
                    "ValueError: invalid literal for int() with base 10",
                ],
            )
        ],
        [("t", "FAIL")],
    )
    assert compare_failures(failure_signature(a), failure_signature(b)) == "different-failure"


def test_testbed_failure_versus_test_failure_is_different():
    """dhcpcd/netplan amd64: the candidate run died on infrastructure."""
    cand = "1s x\n2s autopkgtest [10:00:00]: ERROR: testbed failure: EOF from the virtualisation server"
    base = _log(
        [("ovs", ["AssertionError: 'openvswitch database is not running'"])], [("ovs", "FAIL")]
    )
    assert compare_failures(failure_signature(cand), failure_signature(base)) == (
        "different-failure"
    )


def test_fingerprint_ignores_test_names():
    """gprbuild: different consumer tests, same failing line -> shared hash."""
    from pmtriage_lib.atp_fetch import failure_fingerprint

    a = _log([("link-with-shared", [f"809s {_TASKING}"])], [("link-with-shared", "FAIL")])
    b = _log(
        [("gnatgcc-not-gcc", [f"851s {_TASKING}", "853s Error: Command not found"])],
        [("gnatgcc-not-gcc", "FAIL")],
    )
    fa = failure_fingerprint(failure_signature(a))
    fb = failure_fingerprint(failure_signature(b))
    assert fa and set(fa) & set(fb)
    assert all(len(h) == 12 and int(h, 16) >= 0 for h in fa + fb)  # hashes, not text
