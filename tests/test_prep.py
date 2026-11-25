"""Tests for prep.write_builds — the deep-facts (builds.yaml) writer.

Launchpad reads and the build-log matcher are injected, so no network is used.
"""

import yaml
from pmtriage_lib import prep
from pmtriage_lib.builds import BuildRecord


def _facts():
    return {
        "candidate-version": "1.0-2",
        "current-version": "1.0-1",
        "devel-series": "stonking",
        "missing-builds": {"on-architectures": ["amd64"]},
    }


def _get_builds_factory(candidate_state, release_state="Successfully built"):
    def get_builds(package, version, *, series=None, **_):
        if version == "1.0-2":
            return [BuildRecord("amd64", candidate_state, "http://log/amd64")]
        return [BuildRecord("amd64", release_state, "http://old/amd64")]

    return get_builds


def test_write_builds_unmet_dep_is_not_reportable(tmp_path):
    diagnosis = {
        "label": "unmet-build-dependency",
        "confidence": 0.9,
        "evidence": "Depends: cargo but it is not going to be installed",
        "per-arch": {
            "amd64": {
                "label": "unmet-build-dependency",
                "confidence": 0.9,
                "evidence": "Depends: cargo but it is not going to be installed",
            }
        },
    }
    out = prep.write_builds(
        "widget",
        _facts(),
        reports_dir=str(tmp_path),
        get_builds=_get_builds_factory("Failed to build"),
        diagnose=lambda urls, arches, **_: diagnosis,
    )
    payload = yaml.safe_load(open(out))
    classification = payload["classification"]
    assert classification["sub-verdict"] == "ftbfs"
    assert classification["reportable-ftbfs"] is False
    assert classification["blocked-build-deps"] == ["cargo"]


def test_write_builds_code_failure_on_one_arch_outweighs_unmet_dep(tmp_path):
    """emoslib: arm64 waits on build-deps (0.9), amd64 hits CMake 4 (0.8).

    The headline picks the higher-confidence unmet dep; the package is still a
    reportable FTBFS because amd64's failure is in the source itself.
    """
    diagnosis = {
        "label": "unmet-build-dependency",
        "confidence": 0.9,
        "evidence": "Depends: gfortran but it is not going to be installed",
        "per-arch": {
            "amd64": {
                "label": "configure-error",
                "confidence": 0.8,
                "evidence": "CMake Error at CMakeLists.txt:1",
            },
            "arm64": {
                "label": "unmet-build-dependency",
                "confidence": 0.9,
                "evidence": "Depends: gfortran but it is not going to be installed",
            },
        },
    }
    out = prep.write_builds(
        "widget",
        _facts(),
        reports_dir=str(tmp_path),
        get_builds=_get_builds_factory("Failed to build"),
        diagnose=lambda urls, arches, **_: diagnosis,
    )
    classification = yaml.safe_load(open(out))["classification"]
    assert classification["reportable-ftbfs"] is True
    assert classification["code-failure-arches"] == ["amd64"]
    assert classification["blocked-build-deps"] == ["gfortran"]


def test_write_builds_no_build_log_is_not_reportable(tmp_path):
    """Failed-to-build with no log URL → builder infra problem, not a code FTBFS."""
    diagnose_called = []

    def get_builds(package, version, *, series=None, **_):
        if version == "1.0-2":
            # No buildlog_url: builder crashed before producing output.
            return [BuildRecord("amd64", "Failed to build")]
        return [BuildRecord("amd64", "Successfully built")]

    out = prep.write_builds(
        "widget",
        _facts(),
        reports_dir=str(tmp_path),
        get_builds=get_builds,
        diagnose=lambda *a, **kw: diagnose_called.append(1) or {},
    )
    classification = yaml.safe_load(open(out))["classification"]
    assert classification["sub-verdict"] == "ftbfs"
    assert classification["reportable-ftbfs"] is False
    assert classification["no-build-logs"] is True
    assert "diagnosis" not in classification
    assert diagnose_called == []  # matcher must not be invoked when there are no logs

    diagnosis = {
        "label": "compiler-error",
        "confidence": 0.6,
        "evidence": "foo.c:1: error: boom",
        "per-arch": {},
    }
    out = prep.write_builds(
        "widget",
        _facts(),
        reports_dir=str(tmp_path),
        get_builds=_get_builds_factory("Failed to build"),
        diagnose=lambda urls, arches, **_: diagnosis,
    )
    classification = yaml.safe_load(open(out))["classification"]
    assert classification["reportable-ftbfs"] is True
    assert "blocked-build-deps" not in classification


# ── _rmadison_removal_pockets ────────────────────────────────────────────────


def test_removal_pockets_release_only():
    raw = (
        " pkg | 1.0-1 | stonking/universe          | source, amd64, armhf\n"
        " pkg | 2.0-1 | stonking-proposed/universe  | source, amd64\n"
    )
    result = prep._rmadison_removal_pockets(raw, ["armhf"], "stonking")
    assert result == ["stonking"]


def test_removal_pockets_both():
    raw = (
        " pkg | 1.0-1 | stonking/universe          | source, amd64, armhf\n"
        " pkg | 2.0-1 | stonking-proposed/universe  | source, amd64, armhf\n"
    )
    result = prep._rmadison_removal_pockets(raw, ["armhf"], "stonking")
    assert result == ["stonking", "stonking-proposed"]


def test_removal_pockets_none():
    raw = (
        " pkg | 1.0-1 | stonking/universe          | source, amd64\n"
        " pkg | 2.0-1 | stonking-proposed/universe  | source, amd64\n"
    )
    result = prep._rmadison_removal_pockets(raw, ["armhf"], "stonking")
    assert result == []


def test_removal_pockets_ignores_other_series():
    raw = (
        " pkg | 1.0-1 | noble/universe  | source, amd64, armhf\n"
        " pkg | 2.0-1 | stonking/universe | source, amd64\n"
    )
    result = prep._rmadison_removal_pockets(raw, ["armhf"], "stonking")
    assert result == []


def test_removal_pockets_multiple_excluded_arches():
    raw = (
        " pkg | 1.0-1 | stonking/universe | source, amd64, armhf, i386\n"
        " pkg | 2.0-1 | stonking-proposed/universe | source, amd64, i386\n"
    )
    result = prep._rmadison_removal_pockets(raw, ["armhf", "i386"], "stonking")
    assert result == ["stonking", "stonking-proposed"]


def test_debian_facts_add_reverse_depends_only_for_removals():
    calls = []

    def rdeps(pkg, series):
        calls.append((pkg, series))
        return {"clean": True}

    facts = {"package": "emoslib"}
    prep.add_debian_facts(
        facts,
        "stonking",
        bugs_of=lambda p: {},
        status_of=lambda p: {"status": "removed-from-debian"},
        reverse_depends=rdeps,
    )
    assert facts["debian-status"]["status"] == "removed-from-debian"
    assert facts["reverse-depends"] == {"clean": True}
    assert calls == [("emoslib", "stonking")]

    facts = {"package": "gprbuild"}
    prep.add_debian_facts(
        facts,
        "stonking",
        bugs_of=lambda p: {},
        status_of=lambda p: {"status": "in-testing"},
        reverse_depends=rdeps,
    )
    assert "reverse-depends" not in facts and len(calls) == 1
