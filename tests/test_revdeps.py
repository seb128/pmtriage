"""Tests for revdeps.py — reverse-dependency output parser."""

from pmtriage_lib import revdeps


def test_parse_recommends_only():
    raw = """Reverse-Recommends
==================
* hamradio-sdr

Packages without architectures listed are reverse-dependencies in: amd64
"""
    result = revdeps._parse_output(raw)
    assert result["depends"] == []
    assert result["recommends"] == ["hamradio-sdr"]
    assert result["suggests"] == []
    assert result["build-depends"] == []


def test_parse_depends_section():
    raw = """Reverse-Depends
===============
* foo-bar
* libzap [amd64 arm64]
"""
    result = revdeps._parse_output(raw)
    assert result["depends"] == ["foo-bar", "libzap"]
    assert result["recommends"] == []


def test_parse_build_depends():
    raw = """Reverse-Build-Depends
=====================
* gnupg2                        (for libgpg-error-dev)
* kmail                         (for libgpg-error-dev)
"""
    result = revdeps._parse_output(raw)
    assert result["build-depends"] == ["gnupg2", "kmail"]


def test_parse_multiple_sections():
    raw = """Reverse-Depends
===============
* pkg-hard

Reverse-Recommends
==================
* pkg-soft
"""
    result = revdeps._parse_output(raw)
    assert result["depends"] == ["pkg-hard"]
    assert result["recommends"] == ["pkg-soft"]


def test_parse_no_reverse_dependencies():
    raw = "No reverse dependencies found"
    result = revdeps._parse_output(raw)
    assert result == {"depends": [], "recommends": [], "suggests": [], "build-depends": []}


def test_parse_unknown_package():
    raw = b"<p>Unknown package</p>".decode()
    result = revdeps._parse_output(raw)
    assert result == {"depends": [], "recommends": [], "suggests": [], "build-depends": []}


def test_parse_suggests():
    raw = """Reverse-Suggests
================
* pkg-optional
"""
    result = revdeps._parse_output(raw)
    assert result["suggests"] == ["pkg-optional"]
    assert result["depends"] == []


def test_has_strong_dependents_only_recommends(monkeypatch):
    monkeypatch.setattr(
        revdeps,
        "_run",
        lambda cmd: (
            "Reverse-Recommends\n==================\n* harmless-pkg\n"
            if "-b" not in cmd
            else "No reverse dependencies found"
        ),
    )
    data = revdeps.fetch_reverse_depends("somepkg", "stonking")
    assert data["has-strong-dependents"] is False
    assert data["runtime"]["recommends"] == ["harmless-pkg"]
    assert data["build"]["build-depends"] == []


def test_has_strong_dependents_with_depends(monkeypatch):
    monkeypatch.setattr(
        revdeps,
        "_run",
        lambda cmd: (
            "Reverse-Depends\n===============\n* critical-pkg\n"
            if "-b" not in cmd
            else "No reverse dependencies found"
        ),
    )
    data = revdeps.fetch_reverse_depends("somepkg", "stonking")
    assert data["has-strong-dependents"] is True
    assert data["runtime"]["depends"] == ["critical-pkg"]


def test_has_strong_dependents_with_build_depends(monkeypatch):
    monkeypatch.setattr(
        revdeps,
        "_run",
        lambda cmd: (
            "No reverse dependencies found"
            if "-b" not in cmd
            else "Reverse-Build-Depends\n=====================\n* builder-pkg\n"
        ),
    )
    data = revdeps.fetch_reverse_depends("somepkg", "stonking")
    assert data["has-strong-dependents"] is True
    assert data["build"]["build-depends"] == ["builder-pkg"]


def test_arch_flag_included_in_runtime_command(monkeypatch):
    """When an arch is given, runtime command and args must include -a <arch>."""
    captured: list[list[str]] = []

    def fake_run(cmd: list[str]) -> str:
        captured.append(cmd)
        return "No reverse dependencies found"

    monkeypatch.setattr(revdeps, "_run", fake_run)
    data = revdeps.fetch_reverse_depends("somepkg", "stonking", arch="armhf")
    runtime_cmd = data["runtime"]["command"]
    assert "-a" in runtime_cmd
    assert "armhf" in runtime_cmd
    # The first captured call should be the runtime one (contains -a)
    runtime_call = captured[0]
    assert "-a" in runtime_call
    assert "armhf" in runtime_call
    # Build-depends call must NOT include -a
    build_call = captured[1]
    assert "-a" not in build_call


def test_no_arch_flag_when_arch_is_none(monkeypatch):
    """When no arch is given, -a must not appear in the runtime command."""
    captured: list[list[str]] = []

    def fake_run(cmd: list[str]) -> str:
        captured.append(cmd)
        return "No reverse dependencies found"

    monkeypatch.setattr(revdeps, "_run", fake_run)
    data = revdeps.fetch_reverse_depends("somepkg", "stonking")
    assert "-a" not in data["runtime"]["command"]
    assert "-a" not in captured[0]


def _fixture_output(which):
    import os

    path = os.path.join(os.path.dirname(__file__), "fixtures", "debian", "rdepends_emoslib.txt")
    runtime, build = open(path).read().split("=====BUILD\n")
    return runtime if which == "runtime" else build


def test_queries_use_src_prefix(monkeypatch):
    captured = []
    monkeypatch.setattr(revdeps, "_run", lambda cmd: captured.append(cmd) or "")
    revdeps.fetch_reverse_depends("emoslib", "stonking")
    assert all(cmd[-1] == "src:emoslib" for cmd in captured)


def test_unknown_package_is_never_clean(monkeypatch):
    """A bare source name used to answer "Unknown package" -> parsed as clean."""
    monkeypatch.setattr(revdeps, "_run", lambda cmd: "b'<p>Unknown package</p>'")
    data = revdeps.fetch_reverse_depends("emoslib", "stonking")
    assert data["lookup-ok"] is False
    assert data["clean"] is False


def test_failed_lookup_is_never_clean(monkeypatch):
    monkeypatch.setattr(revdeps, "_run", lambda cmd: "")
    assert revdeps.fetch_reverse_depends("x", "stonking")["clean"] is False


def test_emoslib_real_output_is_clean_with_recommends(monkeypatch):
    monkeypatch.setattr(
        revdeps,
        "_run",
        lambda cmd: _fixture_output("build" if "-b" in cmd else "runtime"),
    )
    data = revdeps.fetch_reverse_depends("emoslib", "stonking")
    assert data["clean"] is True
    assert data["runtime"]["recommends"] == [
        "gis-devel",
        "science-meteorology",
        "science-meteorology-dev",
    ]
    assert "Reverse-Recommends" in data["runtime"]["raw"]


def test_not_in_release_is_recorded_not_clean(monkeypatch):
    """m2crypto: only in -proposed; reverse-depends says so on stderr."""
    monkeypatch.setattr(
        revdeps, "_run", lambda cmd: "b'<p>Package not published in specified release</p>'"
    )
    data = revdeps.fetch_reverse_depends("m2crypto", "stonking")
    assert data["not-in-release"] is True
    assert data["clean"] is False
    assert "not published" in data["runtime"]["raw"]
