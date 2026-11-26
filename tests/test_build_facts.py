"""Build facts for sources with a build reason (slice 8, tickets 01, 02, 09)."""

from pmtriage import builds
from pmtriage.facts import from_excuse

from .fakes import FakeReader, build, keep_log


def excuse(source="hello", old="1.0-1", new="1.0-2", reasons=("missingbuild",), missing=()):
    entry = {
        "source": source,
        "old-version": old,
        "new-version": new,
        "reason": list(reasons),
        "excuses": [],
    }
    if missing:
        entry["missing-builds"] = {"on-architectures": list(missing)}
    return from_excuse(entry)


def test_a_missing_architecture_still_building_is_pending():
    facts = excuse(missing=["riscv64"])
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [
                build("amd64", "Successfully built"),
                build("riscv64", "Currently building"),
            ]
        }
    )
    found = builds.gather(facts, reader, save_log=keep_log)
    assert [(a.architecture, a.state) for a in found.missing] == [("riscv64", "pending")]
    assert builds.group(facts.model_copy(update={"builds": found})) == "pending or running"


def _grouped(facts, reader):
    found = builds.gather(facts, reader, save_log=keep_log)
    return found, builds.group(facts.model_copy(update={"builds": found}))


def test_a_successful_build_on_a_missing_architecture_is_unpublished_or_in_new():
    # cracklib2 and libheif in the corpus: the old ``nbs`` rule matched this.
    facts = excuse(missing=["riscv64"])
    reader = FakeReader(builds={("hello", "1.0-2"): [build("riscv64", "Successfully built")]})
    found, group = _grouped(facts, reader)
    assert [(a.architecture, a.state) for a in found.missing] == [("riscv64", "built")]
    assert group == "unpublished or in NEW"


def test_a_failure_already_present_with_the_release_version_is_failing_in_release():
    facts = excuse(missing=["armhf", "riscv64"])
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [
                build("armhf", "Failed to build"),
                build("riscv64", "Failed to build"),
            ],
            ("hello", "1.0-1"): [
                build("armhf", "Failed to build", series="stonking"),
                build("riscv64", "Failed to build", series="stonking"),
            ],
        }
    )
    found, group = _grouped(facts, reader)
    assert [a.state for a in found.missing] == ["failing-in-release", "failing-in-release"]
    assert group == "already failing in release"
    # The release version is read only for the architectures that failed.
    assert ("builds", "hello", "1.0-1", ["armhf", "riscv64"]) in reader.calls
    assert [r.series for r in found.release] == ["stonking", "stonking"]


def test_a_failure_where_the_release_version_built_is_not_yet_classified():
    # The FTBFS case (slice 10) will read this; nothing claims it yet.
    facts = excuse(missing=["riscv64"])
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [build("riscv64", "Failed to build")],
            ("hello", "1.0-1"): [build("riscv64", "Successfully built")],
        }
    )
    found, group = _grouped(facts, reader)
    assert [a.state for a in found.missing] == ["failed"]
    assert group == "not yet classified"


def test_nothing_from_the_release_version_is_read_without_a_failure():
    facts = excuse(missing=["riscv64"])
    reader = FakeReader(builds={("hello", "1.0-2"): [build("riscv64", "Currently building")]})
    found, _ = _grouped(facts, reader)
    assert found.release is None
    assert [c for c in reader.calls if c[0] == "builds"] == [("builds", "hello", "1.0-2", None)]


def test_a_chroot_problem_or_a_failure_without_a_log_is_a_builder_fault():
    facts = excuse(missing=["amd64", "riscv64"])
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [
                build("amd64", "Chroot problem"),
                build("riscv64", "Failed to build", log=False),
            ],
            # Even where the release version failed too: without a log the
            # failure cannot be compared, and a retry is the remedy.
            ("hello", "1.0-1"): [build("riscv64", "Failed to build")],
        }
    )
    found, group = _grouped(facts, reader)
    assert [a.state for a in found.missing] == ["builder-fault", "builder-fault"]
    assert group == "builder fault"
    assert found.release is None


def test_another_architectures_log_does_not_hide_a_builder_fault():
    facts = excuse(missing=["amd64", "riscv64"])
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [
                build("amd64", "Failed to build"),
                build("riscv64", "Failed to build", log=False),
            ],
            ("hello", "1.0-1"): [build("amd64", "Failed to build")],
        }
    )
    found, group = _grouped(facts, reader)
    assert [(a.architecture, a.state) for a in found.missing] == [
        ("amd64", "failing-in-release"),
        ("riscv64", "builder-fault"),
    ]
    assert ("builds", "hello", "1.0-1", ["amd64"]) in reader.calls
    assert group == "not yet classified"


def test_states_left_to_later_slices_are_kept_and_not_yet_classified():
    facts = excuse(missing=["amd64", "armhf", "i386", "riscv64"])
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [
                build("amd64", "Cancelled build"),
                build("armhf", "Dependency wait", dependencies="architecture-is-64-bit"),
                build("i386", "Failed to upload"),
            ]
        }
    )
    found, group = _grouped(facts, reader)
    assert [(a.architecture, a.state) for a in found.missing] == [
        ("amd64", "other"),
        ("armhf", "dependency-wait"),
        ("i386", "other"),
        ("riscv64", "no-record"),
    ]
    assert group == "not yet classified"


def test_a_new_source_with_no_binaries_is_judged_on_every_architecture_it_has_a_record_for():
    facts = excuse(old="-", reasons=["no-binaries"])
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [
                build("amd64", "Successfully built"),
                build("riscv64", "Currently building"),
            ]
        }
    )
    found, group = _grouped(facts, reader)
    assert [(a.architecture, a.state) for a in found.missing] == [
        ("amd64", "built"),
        ("riscv64", "pending"),
    ]
    # A built architecture clears on its own: the pending one decides.
    assert group == "pending or running"


def test_a_new_source_without_any_build_record_is_not_yet_classified():
    facts = excuse(old="-", reasons=["no-binaries"])
    found, group = _grouped(facts, FakeReader())
    assert found.missing == []
    assert group == "not yet classified"


def test_a_cruft_only_source_has_its_builds_read_but_no_group():
    # Nothing is missing: the leftover-binary case speaks for it.
    facts = excuse(reasons=["cruft"])
    reader = FakeReader(builds={("hello", "1.0-2"): [build("amd64", "Successfully built")]})
    found, group = _grouped(facts, reader)
    assert [r.architecture for r in found.candidate] == ["amd64"]
    assert group is None


def test_a_source_without_a_build_reason_reads_nothing():
    facts = excuse(reasons=["autopkgtest"])
    reader = FakeReader()
    assert builds.gather(facts, reader, save_log=keep_log) is None
    assert reader.calls == []


def test_the_newest_series_record_wins_on_each_architecture():
    # The reader gives newest series first: a retry in the new series
    # decides; the older series still speaks where the new one has nothing.
    facts = excuse(missing=["armhf", "riscv64"])
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [
                build("armhf", "Currently building", series="tenacious"),
                build("armhf", "Successfully built", series="stonking"),
                build("riscv64", "Successfully built", series="stonking"),
            ]
        }
    )
    found, _ = _grouped(facts, reader)
    assert [(a.architecture, a.state) for a in found.missing] == [
        ("armhf", "pending"),
        ("riscv64", "built"),
    ]


def test_a_failed_candidate_read_is_a_lookup_failure_not_an_empty_list():
    facts = excuse(missing=["riscv64"])
    warnings = []
    reader = FakeReader(failing={"builds:hello/1.0-2"})
    found = builds.gather(facts, reader, save_log=keep_log, warn=warnings.append)
    assert found == builds.BuildsReadFailed(failed_lookup="candidate-builds")
    assert builds.group(facts.model_copy(update={"builds": found})) == "lookup failed"
    # The reason goes to the person running, not into the hashed facts.
    assert warnings == ["hello 1.0-2: timeout reading builds:hello/1.0-2"]


def test_a_failed_release_read_keeps_no_partial_records():
    facts = excuse(missing=["riscv64"])
    reader = FakeReader(
        builds={("hello", "1.0-2"): [build("riscv64", "Failed to build")]},
        failing={"builds:hello/1.0-1"},
    )
    found = builds.gather(facts, reader, save_log=keep_log, warn=lambda _: None)
    assert found == builds.BuildsReadFailed(failed_lookup="release-builds")


def test_a_cruft_only_source_whose_read_failed_has_no_group():
    # Its reasons already say nothing is missing; the failure is still a
    # failed lookup, counted in the summary and told on stderr.
    facts = excuse(reasons=["cruft"])
    reader = FakeReader(failing={"builds:hello/1.0-2"})
    found = builds.gather(facts, reader, save_log=keep_log, warn=lambda _: None)
    assert found == builds.BuildsReadFailed(failed_lookup="candidate-builds")
    assert builds.group(facts.model_copy(update={"builds": found})) is None


def test_only_the_release_records_on_the_architectures_asked_about_are_kept():
    # The read stops once each such architecture has a record, so how much
    # else it brings depends on where it stopped; the facts do not.
    facts = excuse(missing=["armhf", "riscv64"])
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [
                build("armhf", "Currently building"),
                build("riscv64", "Failed to build"),
            ],
            ("hello", "1.0-1"): [
                build("amd64", "Successfully built", series="stonking"),
                build("armhf", "Successfully built", series="stonking"),
                build("riscv64", "Failed to build", series="stonking"),
            ],
        }
    )
    found = builds.gather(facts, reader, save_log=keep_log)
    assert [r.architecture for r in found.release] == ["riscv64"]


# Slice 10: the build log of a failure is read, kept, and its Fail-Stage
# line recorded as a fact (ticket 02).

BUILD_STAGE_LOG = b"| Build |\nmake: *** [all] Error 1\nFail-Stage: build\n"
INSTALL_DEPS_LOG = (
    b"| Install package build dependencies |\n"
    b"The following packages have unmet dependencies:\n"
    b" sbuild-build-depends-main-dummy : Depends: libfoo-dev but it is not installable\n"
    b"Fail-Stage: install-deps\n"
)


def _regression(log):
    url = build("riscv64", "Failed to build").build_log_url
    reader = FakeReader(
        builds={
            ("hello", "1.0-2"): [build("riscv64", "Failed to build")],
            ("hello", "1.0-1"): [build("riscv64", "Successfully built")],
        },
        logs={url: log},
    )
    return reader, url


def test_the_log_of_a_failure_is_kept_and_its_fail_stage_recorded():
    facts = excuse(missing=["riscv64"])
    reader, url = _regression(BUILD_STAGE_LOG)
    kept = []

    def save_log(data):
        kept.append(data)
        return "d" * 64

    found = builds.gather(facts, reader, save_log=save_log)
    [riscv64] = found.missing
    assert (riscv64.state, riscv64.fail_stage, riscv64.log) == ("failed", "build", "d" * 64)
    assert kept == [BUILD_STAGE_LOG]
    assert ("log", url) in reader.calls


def test_a_failure_installing_build_dependencies_is_its_own_group():
    # Choices table: not an FTBFS; "build-dependencies not installable".
    facts = excuse(missing=["riscv64"])
    reader, _ = _regression(INSTALL_DEPS_LOG)
    found, group = _grouped(facts, reader)
    [riscv64] = found.missing
    assert (riscv64.state, riscv64.fail_stage) == ("dependencies-uninstallable", "install-deps")
    assert group == "build-dependencies not installable"


def test_a_failed_log_download_is_a_lookup_failure():
    facts = excuse(missing=["riscv64"])
    reader, url = _regression(BUILD_STAGE_LOG)
    reader.failing.add(f"log:{url}")
    found = builds.gather(facts, reader, save_log=keep_log, warn=lambda _: None)
    assert found == builds.BuildsReadFailed(failed_lookup="build-log")
