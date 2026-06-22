"""Tests for the deterministic build-log error-signature matcher."""

from pmtriage_lib import buildlog


def test_testsuite_failure():
    log = "make[1]: *** [debian/rules:12: override_dh_auto_test] Error 1\n"
    result = buildlog.classify_log(log)
    assert result["label"] == "testsuite-failure"
    assert result["confidence"] > 0


def test_unmet_build_dependency():
    log = "E: Unable to correct problems, you have held broken packages.\n"
    result = buildlog.classify_log(log)
    assert result["label"] == "unmet-build-dependency"


def test_symbols_mismatch():
    log = "dpkg-gensymbols: error: some symbols or patterns disappeared\n"
    result = buildlog.classify_log(log)
    assert result["label"] == "dpkg-gensymbols-mismatch"


def test_missing_library():
    log = "/usr/bin/ld: cannot find -lfoo\n"
    result = buildlog.classify_log(log)
    assert result["label"] == "missing-library-or-header"


def test_configure_error():
    log = "configure: error: C compiler cannot create executables\n"
    result = buildlog.classify_log(log)
    assert result["label"] == "configure-error"


def test_compiler_error():
    log = "src/widget.c:42:5: error: 'foo' undeclared (first use in this function)\n"
    result = buildlog.classify_log(log)
    assert result["label"] == "compiler-error"


def test_unknown_when_no_signature():
    log = "Build started\nEverything is fine\nBuild finished\n"
    result = buildlog.classify_log(log)
    assert result["label"] == "unknown"
    assert result["confidence"] == 0.0
    assert result["evidence"] is None


def test_evidence_is_the_matching_line():
    log = "line one\n/usr/bin/ld: cannot find -lbar\nline three\n"
    result = buildlog.classify_log(log)
    assert result["evidence"] == "/usr/bin/ld: cannot find -lbar"


def test_specific_signature_wins_over_generic_compiler_error():
    # Both a generic "error:" and an unmet-dependency marker are present; the more
    # specific unmet-build-dependency signature comes first and should win.
    log = (
        "E: Unable to locate package libfoo-dev\n"
        "some error: later generic message\n"
    )
    result = buildlog.classify_log(log)
    assert result["label"] == "unmet-build-dependency"


def test_trim_drops_teardown_and_keeps_root_cause():
    # Real build logs put teardown noise AFTER the failure; trim must keep the
    # root cause (above the conclusion) and drop the trailing teardown.
    lines = [f"build step {i}" for i in range(300)]
    lines += [
        "dh_auto_test: error: make check returned exit code 2",
        "make[1]: *** [debian/rules:25: override_dh_auto_test] Error 25",
        "dpkg-buildpackage: error: debian/rules binary subprocess failed",
        "E: Build failure (dpkg-buildpackage died)",
    ]
    lines += [f"scan-for-processes teardown {i}" for i in range(20)]
    trimmed = buildlog.trim("\n".join(lines))
    assert "dh_auto_test: error" in trimmed
    assert "scan-for-processes teardown 19" not in trimmed
    # The matcher then classifies it correctly.
    assert buildlog.classify_log(trimmed)["label"] == "testsuite-failure"


def test_diagnose_failures_headline_and_per_arch():
    logs = {
        "amd64": "make[1]: *** [override_dh_auto_test] Error 1\n",
        "arm64": "configure: error: missing libfoo\n",
    }
    urls = {"amd64": "u-amd64", "arm64": "u-arm64"}

    # map url back to arch
    def fetcher(url):
        arch = "amd64" if url == "u-amd64" else "arm64"
        return logs[arch]

    result = buildlog.diagnose_failures(urls, ["amd64", "arm64"], fetcher=fetcher)
    assert set(result["per-arch"]) == {"amd64", "arm64"}
    assert result["per-arch"]["amd64"]["label"] == "testsuite-failure"
    assert result["per-arch"]["arm64"]["label"] == "configure-error"
    # Headline is the strongest match (testsuite-failure 0.8 > configure 0.8? tie)
    assert result["label"] in {"testsuite-failure", "configure-error"}
    assert result["confidence"] > 0


def test_diagnose_failures_fetch_error_is_unknown():
    def boom(url):
        raise OSError("network down")

    result = buildlog.diagnose_failures({"amd64": "u"}, ["amd64"], fetcher=boom)
    assert result["label"] == "unknown"
    assert result["per-arch"]["amd64"]["label"] == "unknown"


def test_diagnose_failures_skips_missing_url():
    result = buildlog.diagnose_failures({}, ["amd64"], fetcher=lambda u: "")
    assert result["per-arch"] == {}
    assert result["label"] == "unknown"


def test_unmet_build_dependency_label():
    log = "The following packages have unmet dependencies:\n Depends: cargo but it is not going to be installed\n"
    assert buildlog.classify_log(log)["label"] == "unmet-build-dependency"


def test_extract_unmet_build_deps_from_diagnosis():
    diagnosis = {
        "label": "unmet-build-dependency",
        "evidence": "Depends: cargo but it is not going to be installed",
        "per-arch": {
            "amd64": {"evidence": "Depends: cargo but it is not going to be installed"},
            "s390x": {
                "evidence": "Depends: gir1.2-glib-2.0-dev but it is not installable"
            },
        },
    }
    assert buildlog.extract_unmet_build_deps(diagnosis) == [
        "cargo",
        "gir1.2-glib-2.0-dev",
    ]


def test_extract_unmet_build_deps_empty_when_no_match():
    assert buildlog.extract_unmet_build_deps({"label": "compiler-error"}) == []


def test_unmet_build_dependency_is_non_code_label():
    assert "unmet-build-dependency" in buildlog.NON_CODE_FTBFS_LABELS
    assert "compiler-error" not in buildlog.NON_CODE_FTBFS_LABELS
