"""Tests for the build-records classifier and the launchpadlib gatherer.

``classify_builds`` is pure and is the core of FTBFS disambiguation. ``get_builds``
is exercised with a stub client mimicking the launchpadlib object chain, so no
real Launchpad call occurs.
"""

from pmtriage_lib import builds
from pmtriage_lib.builds import BuildRecord


def _rec(arch, state, **kw):
    return BuildRecord(arch=arch, state=state, **kw)


def test_ftbfs_regression_detected():
    candidate = [
        _rec("amd64", "Failed to build", buildlog_url="http://log/amd64"),
        _rec("arm64", "Successfully built"),
    ]
    release = [
        _rec("amd64", "Successfully built"),
        _rec("arm64", "Successfully built"),
    ]
    c = builds.classify_builds(candidate, ["amd64"], release)
    assert c["sub-verdict"] == "ftbfs"
    assert c["regressions"] == ["amd64"]
    assert c["pre-existing-failures"] == []
    assert c["buildlog-urls"] == {"amd64": "http://log/amd64"}


def test_pre_existing_failure_is_not_a_regression():
    candidate = [_rec("amd64", "Failed to build", buildlog_url="http://l")]
    release = [_rec("amd64", "Failed to build")]
    c = builds.classify_builds(candidate, ["amd64"], release)
    assert c["sub-verdict"] == "ftbfs-not-regression"
    assert c["regressions"] == []
    assert c["pre-existing-failures"] == ["amd64"]
    # No buildlog for a non-regressing failure (we don't report it).
    assert c["buildlog-urls"] == {}


def test_no_release_records_treats_all_failures_as_regression():
    candidate = [_rec("amd64", "Failed to build")]
    c = builds.classify_builds(candidate, ["amd64"], None)
    assert c["sub-verdict"] == "ftbfs"
    assert c["regressions"] == ["amd64"]


def test_failed_to_upload_is_not_ftbfs():
    candidate = [_rec("amd64", "Failed to upload")]
    c = builds.classify_builds(candidate, ["amd64"], [])
    assert c["sub-verdict"] == "failed-to-upload"


def test_chroot_problem_is_retry_not_ftbfs():
    candidate = [_rec("amd64", "Chroot problem")]
    c = builds.classify_builds(candidate, ["amd64"], [])
    assert c["sub-verdict"] == "chroot-problem"


def test_transient_still_building():
    candidate = [
        _rec("amd64", "Currently building"),
        _rec("arm64", "Needs building"),
    ]
    c = builds.classify_builds(candidate, ["amd64", "arm64"], [])
    assert c["sub-verdict"] == "transient"


def test_nbs_when_built_but_binary_missing():
    candidate = [
        _rec("amd64", "Successfully built"),
        _rec("arm64", "Successfully built"),
    ]
    # Excuse still reports a missing binary on amd64 although the build succeeded.
    c = builds.classify_builds(candidate, ["amd64"], [])
    assert c["sub-verdict"] == "nbs"


def test_nbs_records_built_and_missing_arches():
    """NBS classification preserves both built arches and the missing-arches list."""
    candidate = [
        _rec("amd64", "Successfully built"),
        _rec("arm64", "Successfully built"),
        _rec("s390x", "Successfully built"),
    ]
    missing = ["amd64", "arm64"]
    c = builds.classify_builds(candidate, missing, [])
    assert c["sub-verdict"] == "nbs"
    assert sorted(c["built"]) == ["amd64", "arm64", "s390x"]
    assert sorted(c["missing-arches"]) == ["amd64", "arm64"]
    assert c["regressions"] == []
    assert c["failed"] == []


def test_nbs_not_triggered_when_still_building():
    """A package still building should be transient, not NBS."""
    candidate = [
        _rec("amd64", "Successfully built"),
        _rec("arm64", "Currently building"),
    ]
    c = builds.classify_builds(candidate, ["arm64"], [])
    assert c["sub-verdict"] == "transient"


def test_dependency_wait():
    candidate = [_rec("amd64", "Dependency wait")]
    c = builds.classify_builds(candidate, ["amd64"], [])
    assert c["sub-verdict"] == "dependency-wait"
    assert c["dependency-wait-deps"] == []


def test_dependency_wait_deps_captured():
    candidate = [
        _rec("amd64", "Dependency wait", dependencies="debhelper-compat (= 14)"),
        _rec("arm64", "Dependency wait", dependencies="debhelper-compat (= 14)"),
        _rec("s390x", "Dependency wait", dependencies="libfoo-dev (>= 2.0)"),
    ]
    c = builds.classify_builds(candidate, ["amd64", "arm64", "s390x"], [])
    assert c["sub-verdict"] == "dependency-wait"
    # Deduplicated and sorted
    assert c["dependency-wait-deps"] == ["debhelper-compat (= 14)", "libfoo-dev (>= 2.0)"]


def test_superseded():
    candidate = [_rec("amd64", "Build for superseded Source")]
    c = builds.classify_builds(candidate, [], [])
    assert c["sub-verdict"] == "superseded"


def test_none_when_clean_and_nothing_missing():
    candidate = [_rec("amd64", "Successfully built")]
    c = builds.classify_builds(candidate, [], [])
    assert c["sub-verdict"] == "none"


def test_ftbfs_wins_over_other_failure_states():
    candidate = [
        _rec("amd64", "Failed to build"),
        _rec("arm64", "Chroot problem"),
        _rec("s390x", "Failed to upload"),
    ]
    c = builds.classify_builds(candidate, ["amd64"], [])
    assert c["sub-verdict"] == "ftbfs"
    assert c["regressions"] == ["amd64"]


# --- get_builds with a stub launchpadlib chain (no real Launchpad) ---


class _FakeBuild:
    def __init__(self, arch, state, log=None):
        self.arch_tag = arch
        self.buildstate = state
        self.build_log_url = log
        self.datebuilt = None
        self.title = f"{arch} build"


class _FakePub:
    def __init__(self, builds_):
        self._builds = builds_

    def getBuilds(self):
        return self._builds


class _FakeArchive:
    def __init__(self, builds_):
        self._builds = builds_
        self.last_kwargs = None

    def getPublishedSources(self, *, source_name, version, exact_match, **kw):
        assert source_name == "widget"
        assert version == "1.0-2"
        assert exact_match is True
        self.last_kwargs = kw
        # Multiple publications (e.g. across series) of the same source.
        return [_FakePub(b) for b in self._builds]


class _FakeDistro:
    def __init__(self, builds_):
        self.main_archive = _FakeArchive(builds_)
        self.requested_series = None

    def getSeries(self, *, name_or_version):
        self.requested_series = name_or_version
        return f"<series {name_or_version}>"


class _FakeClient:
    def __init__(self, builds_):
        self._distro = _FakeDistro(builds_)
        self.distributions = {"ubuntu": self._distro}


def test_get_builds_maps_records_from_client():
    client = _FakeClient([[_FakeBuild("amd64", "Failed to build", "http://log/amd64")]])
    records = builds.get_builds("widget", "1.0-2", client=client)
    assert len(records) == 1
    assert records[0].arch == "amd64"
    assert records[0].state == "Failed to build"
    assert records[0].buildlog_url == "http://log/amd64"


def test_get_builds_dedupes_arch_across_publications():
    # Same arch published twice (e.g. devel + a prior series); newest wins.
    client = _FakeClient(
        [
            [_FakeBuild("amd64", "Failed to build", "http://new")],
            [_FakeBuild("amd64", "Successfully built", "http://old")],
        ]
    )
    records = builds.get_builds("widget", "1.0-2", client=client)
    assert [r.arch for r in records] == ["amd64"]
    assert records[0].state == "Failed to build"  # first (newest) publication wins


def test_get_builds_scopes_to_series_when_given():
    client = _FakeClient([[_FakeBuild("amd64", "Failed to build")]])
    builds.get_builds("widget", "1.0-2", series="stonking", client=client)
    assert client._distro.requested_series == "stonking"
    assert "distro_series" in client._distro.main_archive.last_kwargs


def test_get_builds_unscoped_omits_distro_series():
    client = _FakeClient([[_FakeBuild("amd64", "Failed to build")]])
    builds.get_builds("widget", "1.0-2", client=client)
    assert "distro_series" not in client._distro.main_archive.last_kwargs


def test_arch_restriction_nbs_64bit():
    """Dep-wait on architecture-is-64-bit only → arch-restriction-nbs."""
    candidate = [
        _rec("amd64", "Successfully built"),
        _rec("arm64", "Successfully built"),
        _rec("armhf", "Dependency wait", dependencies="architecture-is-64-bit"),
    ]
    release = [
        _rec("amd64", "Successfully built"),
        _rec("arm64", "Successfully built"),
        _rec("armhf", "Successfully built"),
    ]
    c = builds.classify_builds(candidate, ["armhf"], release)
    assert c["sub-verdict"] == "arch-restriction-nbs"
    assert c["dependency-wait"] == ["armhf"]
    assert c["dependency-wait-deps"] == ["architecture-is-64-bit"]
    assert c["built"] == ["amd64", "arm64"]


def test_arch_restriction_nbs_little_endian():
    """Dep-wait on architecture-is-little-endian only → arch-restriction-nbs."""
    candidate = [
        _rec("amd64", "Successfully built"),
        _rec("s390x", "Dependency wait", dependencies="architecture-is-little-endian"),
    ]
    c = builds.classify_builds(candidate, ["s390x"], [])
    assert c["sub-verdict"] == "arch-restriction-nbs"
    assert c["dependency-wait-deps"] == ["architecture-is-little-endian"]


def test_arch_restriction_nbs_multiple_arch_packages():
    """Dep-wait on multiple architecture-is-* packages → arch-restriction-nbs."""
    candidate = [
        _rec("amd64", "Successfully built"),
        _rec(
            "armhf",
            "Dependency wait",
            dependencies="architecture-is-64-bit architecture-is-little-endian",
        ),
    ]
    c = builds.classify_builds(candidate, ["armhf"], [])
    assert c["sub-verdict"] == "arch-restriction-nbs"


def test_mixed_dep_wait_not_arch_restriction():
    """Dep-wait on real missing dep (not arch-restriction) → regular dependency-wait."""
    candidate = [
        _rec("amd64", "Dependency wait", dependencies="libfoo-dev"),
        _rec("armhf", "Dependency wait", dependencies="architecture-is-64-bit"),
    ]
    c = builds.classify_builds(candidate, ["amd64", "armhf"], [])
    assert c["sub-verdict"] == "dependency-wait"


def test_dep_wait_no_deps_not_arch_restriction():
    """Dep-wait with no recorded deps string → regular dependency-wait (not arch-restriction)."""
    candidate = [_rec("armhf", "Dependency wait")]
    c = builds.classify_builds(candidate, ["armhf"], [])
    assert c["sub-verdict"] == "dependency-wait"


def test_records_to_yaml_drops_none_fields():
    rows = builds.records_to_yaml([BuildRecord(arch="amd64", state="Successfully built")])
    assert rows == [{"arch": "amd64", "state": "Successfully built"}]
