"""Case ``ftbfs`` (slices 10, 11; tickets 01, 02, 04)."""

import hashlib

import pytest

from pmtriage import builds
from pmtriage.cases import ftbfs
from pmtriage.facts import MissingBuild, from_excuse
from pmtriage.lp_read import Upload

from .fakes import FakeReader, build, sbuild_log

OLD, NEW = "0.3.0-1build1", "0.4.0-1"
INSTALL_DEPS = b"The following packages have unmet dependencies:\nFail-Stage: install-deps\n"


def excuse(missing=("amd64",), old=OLD, reasons=("missingbuild",), age=16.9):
    entry = {
        "source": "fontpens",
        "old-version": old or "-",
        "new-version": NEW,
        "reason": list(reasons),
        "excuses": [],
        "policy_info": {"age": {"current-age": age}},
    }
    if missing:
        entry["missing-builds"] = {"on-architectures": list(missing)}
    return from_excuse(entry)


def log_url(arch):
    return build(arch, "Failed to build", version=NEW).build_log_url


def candidate(arch, state, **kw):
    return build(arch, state, version=NEW, **kw)


def release(arch, state):
    return build(arch, state, series="resolute", version=OLD)


def evaluate(facts, reader):
    """Gather the build facts as the pipeline does, keeping the logs as the
    store would, then run the rule."""
    kept = {}

    def save_log(data):
        digest = hashlib.sha256(data).hexdigest()
        kept[digest] = data
        return digest

    found = builds.gather(facts, reader, save_log=save_log)
    facts = facts.model_copy(update={"builds": found})
    [result] = ftbfs.evaluate(facts, reader, series="tenacious", read_log=kept.__getitem__)
    return result


def test_a_failure_where_the_release_version_built_is_a_regression():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("arm64", "Successfully built"),
            ],
            ("fontpens", OLD): [release("amd64", "Successfully built")],
        }
    )
    result = evaluate(excuse(), reader)
    assert (result.case, result.status) == ("ftbfs", "matched")
    assert result.condition.kind == "regression"
    assert [(f.architecture, f.build_log_url) for f in result.condition.failed] == [
        ("amd64", log_url("amd64"))
    ]
    assert result.condition.architectures() == ["amd64"]


def test_a_failure_already_present_with_the_release_version_does_not_match():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [candidate("amd64", "Failed to build")],
            ("fontpens", OLD): [release("amd64", "Failed to build")],
        }
    )
    assert evaluate(excuse(), reader).status == "not-matched"


def test_a_failure_installing_build_dependencies_does_not_match():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [candidate("amd64", "Failed to build")],
            ("fontpens", OLD): [release("amd64", "Successfully built")],
        },
        logs={log_url("amd64"): INSTALL_DEPS},
    )
    assert evaluate(excuse(), reader).status == "not-matched"


def test_a_failure_without_a_log_is_a_builder_fault_not_a_match():
    reader = FakeReader(
        builds={("fontpens", NEW): [candidate("amd64", "Failed to build", log=False)]}
    )
    assert evaluate(excuse(), reader).status == "not-matched"


def test_a_new_package_failing_on_every_architecture_it_tried_matches():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("arm64", "Failed to build"),
                candidate("riscv64", "Dependency wait", dependencies="libfoo-dev"),
            ]
        }
    )
    result = evaluate(excuse(missing=(), old=None, reasons=("no-binaries",)), reader)
    assert result.status == "matched"
    assert result.condition.kind == "new-package"
    assert result.condition.architectures() == ["amd64", "arm64"]


def test_a_new_package_built_somewhere_does_not_block_and_does_not_match():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Successfully built"),
                candidate("arm64", "Failed to build"),
            ]
        }
    )
    result = evaluate(excuse(missing=(), old=None, reasons=("no-binaries",)), reader)
    assert result.status == "not-matched"


def test_a_new_package_still_building_somewhere_does_not_match_yet():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Currently building"),
                candidate("arm64", "Failed to build"),
            ]
        }
    )
    result = evaluate(excuse(missing=(), old=None, reasons=("no-binaries",)), reader)
    assert result.status == "not-matched"


def test_a_regression_matches_while_another_architecture_is_still_building():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("riscv64", "Currently building"),
            ],
            ("fontpens", OLD): [release("amd64", "Successfully built")],
        }
    )
    result = evaluate(excuse(missing=("amd64", "riscv64")), reader)
    assert result.status == "matched"
    assert result.condition.architectures() == ["amd64"]


def test_a_new_package_built_on_an_architecture_britney_does_not_list_does_not_match():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Successfully built"),
                candidate("arm64", "Failed to build"),
            ]
        }
    )
    facts = excuse(missing=("arm64",), old=None, reasons=("no-binaries",))
    assert evaluate(facts, reader).status == "not-matched"


def regression_reader(**kwargs):
    return FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("arm64", "Successfully built"),
            ],
            ("fontpens", OLD): [release("amd64", "Successfully built")],
        },
        **kwargs,
    )


@pytest.mark.parametrize(
    ("upload", "assignee", "subscribers"),
    [
        (Upload(kind="upload", author="rikmills", sponsor=None), "rikmills", []),
        (Upload(kind="upload", author="peb", sponsor="nadzeya"), "peb", ["nadzeya"]),
        (Upload(kind="sync", author="jbicha", sponsor=None), "jbicha", []),
        (Upload(kind="sync", author="newcomer", sponsor="jbicha"), "newcomer", ["jbicha"]),
        (Upload(kind="auto-sync", author=None, sponsor=None), None, []),
    ],
)
def test_the_bug_is_assigned_from_the_upload(upload, assignee, subscribers):
    reader = regression_reader(uploads={("fontpens", NEW): upload})
    proposal = evaluate(excuse(), reader).proposal
    assert proposal.target == "ubuntu/+source/fontpens"
    assert proposal.tags == ["tenacious", "update-excuse", "ftbfs"]
    assert (proposal.assignee, proposal.subscribers) == (assignee, subscribers)


def test_a_failed_upload_read_is_a_lookup_failure():
    reader = regression_reader(failing={f"upload:fontpens/{NEW}"})
    result = evaluate(excuse(), reader)
    assert (result.status, result.failed_lookups) == ("lookup-failed", ["upload"])


def test_the_bug_names_architectures_only_when_some_still_build():
    proposal = evaluate(excuse(), regression_reader()).proposal
    assert proposal.title == "fontpens 0.4.0-1 FTBFS on amd64"
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("riscv64", "Failed to build"),
            ],
            ("fontpens", OLD): [
                release("amd64", "Successfully built"),
                release("riscv64", "Failed to build"),
            ],
        }
    )
    proposal = evaluate(excuse(missing=("amd64", "riscv64")), reader).proposal
    assert proposal.title == "fontpens 0.4.0-1 FTBFS"


def test_the_body_links_the_logs_and_names_the_architectures_already_failing():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("riscv64", "Failed to build"),
            ],
            ("fontpens", OLD): [
                release("amd64", "Successfully built"),
                release("riscv64", "Failed to build"),
            ],
        },
        uploads={("fontpens", NEW): Upload(kind="sync", author="jbicha", sponsor=None)},
    )
    body = evaluate(excuse(missing=("amd64", "riscv64")), reader).proposal.body
    assert body == (
        "fontpens 0.4.0-1 fails to build from source in tenacious-proposed.\n"
        "\n"
        "Regressing architectures (built with 0.3.0-1build1, fail now): amd64.\n"
        "\n"
        "Build logs:\n"
        f"  amd64: {log_url('amd64')}\n"
        "\n"
        "Already failing with the release version: riscv64.\n"
        "\n"
        "Synced from Debian by jbicha.\n"
    )


def test_a_release_failure_britney_does_not_list_is_context_not_a_regression():
    # Journal #18: where the release version failed there are no old
    # binaries, so britney lists no missing build there.
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("arm64", "Failed to build"),
                candidate("riscv64", "Failed to build"),
            ],
            ("fontpens", OLD): [
                release("amd64", "Successfully built"),
                release("arm64", "Successfully built"),
                release("riscv64", "Failed to build"),
            ],
        }
    )
    result = evaluate(excuse(missing=("amd64", "arm64")), reader)
    assert result.condition.architectures() == ["amd64", "arm64"]
    assert result.proposal.title == "fontpens 0.4.0-1 FTBFS"
    body = result.proposal.body
    assert "Already failing with the release version: riscv64." in body
    assert "riscv64:" not in body
    asked = [c[3] for c in reader.calls if c[:3] == ("builds", "fontpens", OLD)]
    assert asked == [["amd64", "arm64", "riscv64"]]


def test_the_body_says_what_launchpad_records_for_the_release_version_on_each_architecture():
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("arm64", "Failed to build"),
                candidate("ppc64el", "Failed to build"),
                candidate("riscv64", "Failed to build"),
            ],
            ("fontpens", OLD): [
                release("amd64", "Successfully built"),
                release("arm64", "Successfully built"),
                # Newest series first: tenacious's record is the one that counts.
                build("riscv64", "Dependency wait", version=OLD),
                release("riscv64", "Successfully built"),
            ],
        }
    )
    facts = excuse(missing=("riscv64", "ppc64el", "arm64", "amd64"))
    body = evaluate(facts, reader).proposal.body
    assert (
        "Failing now where the release version 0.3.0-1build1 is not recorded as failing:\n"
        "  amd64, arm64: built with 0.3.0-1build1\n"
        "  ppc64el: no build record of 0.3.0-1build1 found\n"
        "  riscv64: Launchpad records the build of 0.3.0-1build1 as Dependency wait\n"
    ) in body
    # The logs follow the architectures' order, not the excuse's.
    assert "Build logs:\n  amd64: " in body


TESTSUITE = "FAILED tests/test_pens.py::test_draw - AssertionError: 2 != 3"
KILLED = "E: Build killed with signal TERM after 150 minutes of inactivity"


def _log(*lines):
    return sbuild_log(["dh_auto_build", *lines]).encode()


def two_failing(amd64, arm64):
    """A regression on amd64 and arm64, whose logs hold these lines."""
    return FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("arm64", "Failed to build"),
            ],
            ("fontpens", OLD): [
                release("amd64", "Successfully built"),
                release("arm64", "Successfully built"),
            ],
        },
        logs={log_url("amd64"): _log(*amd64), log_url("arm64"): _log(*arm64)},
    )


def test_the_body_quotes_the_failure_and_its_label_under_each_log():
    reader = two_failing(amd64=[f"  {TESTSUITE}"], arm64=["nothing the heuristic knows"])
    result = evaluate(excuse(missing=("amd64", "arm64")), reader)
    assert (
        "Build logs:\n"
        f"  amd64: {log_url('amd64')}\n"
        "    testsuite-failure:\n"
        f"    >   {TESTSUITE}\n"
        f"  arm64: {log_url('arm64')}\n"
    ) in result.proposal.body
    assert result.detail.endswith("; amd64 testsuite-failure, arm64 log links only")
    answers = {e.input.architecture: e.answer.label for e in result.extractions}
    assert answers == {"amd64": "testsuite-failure", "arm64": None}


def test_the_body_cuts_a_long_excerpt_line_the_answer_keeps_whole():
    # Journal #24: autopkgtest's assertion carried 6 KB of captured output.
    long = TESTSUITE + " " + "x" * 6000
    result = evaluate(excuse(missing=("amd64", "arm64")), two_failing(amd64=[long], arm64=[]))
    assert f"    > {long[:240]} [...]\n" in result.proposal.body
    [amd64] = [e for e in result.extractions if e.input.architecture == "amd64"]
    assert amd64.answer.excerpt == [long]


def test_a_builder_failure_everywhere_files_nothing():
    reader = two_failing(amd64=[KILLED], arm64=[KILLED])
    result = evaluate(excuse(missing=("amd64", "arm64")), reader)
    assert (result.status, result.proposal) == ("builder-failure", None)
    assert result.blocker == (
        "failed to build on amd64, arm64 for a builder reason; a retry may fix it"
    )
    assert result.detail == "builder failure on amd64, arm64: a retry may fix it"
    assert len(result.extractions) == 2


def test_a_builder_failure_on_one_architecture_files_for_the_others():
    reader = two_failing(amd64=[TESTSUITE], arm64=[KILLED])
    result = evaluate(excuse(missing=("amd64", "arm64")), reader)
    assert result.status == "matched"
    assert result.condition.architectures() == ["amd64"]
    assert result.proposal.title == "fontpens 0.4.0-1 FTBFS on amd64"
    assert "arm64: " not in result.proposal.body
    assert "Failed on arm64 too, for a builder reason; a retry may fix it." in (
        result.proposal.body
    )


@pytest.mark.parametrize("other", ["Successfully built", "Currently building"])
def test_a_new_package_built_or_building_elsewhere_is_no_match_whatever_its_log_says(other):
    # Review of slice 11: the new-package gate comes before extraction, so a
    # builder failure there is not reported, and no log is read for nothing.
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", other),
                candidate("arm64", "Failed to build"),
            ]
        },
        logs={log_url("arm64"): _log(KILLED)},
    )
    result = evaluate(excuse(missing=(), old=None, reasons=("no-binaries",)), reader)
    assert (result.status, result.extractions) == ("not-matched", [])


DXVK, DXVK_OLD = "3.1.1+ds-2", "2.7.1-2"
MESON = "meson.build:106:20: ERROR: C++ shared or static library 'd3d9' not found"


def _dxvk_missing(arch, binaries):
    """One "missing build on" line as britney writes it, links included."""
    return (
        f'missing build on <a href="https://launchpad.net/ubuntu/+source/dxvk/3.1.1%2Bds-2/'
        f'+latestbuild/{arch}" target="_blank">{arch}</a>: {binaries} '
        f'(from <a href="https://launchpad.net/ubuntu/+source/dxvk/2.7.1-2/+latestbuild/{arch}" '
        f'target="_blank">2.7.1-2</a>)'
    )


def dxvk_entry():
    """dxvk in the excuses of 2026-11-26 (journal #32): no old version, its
    source not in the release pocket, yet 2.7.1-2's binaries still there on
    amd64, arm64 and armhf, which britney waits for."""
    common = "libdxvk-d3d10core0, libdxvk-d3d11-0, libdxvk-d3d8-0, libdxvk-d3d9-0"
    return {
            "source": "dxvk",
            "old-version": "-",
            "new-version": DXVK,
            "reason": ["autopkgtest", "missingbuild"],
            "excuses": [
                _dxvk_missing("amd64", f"dxvk-wine64, {common}, libdxvk-native-dev"),
                _dxvk_missing("arm64", f"dxvk-wine64, {common}, libdxvk-native-dev"),
                _dxvk_missing("armhf", f"dxvk-wine32, {common}, libdxvk-native-dev"),
                "arch:all not built yet, autopkgtest delayed",
            ],
            "missing-builds": {"on-architectures": ["amd64", "arm64", "armhf"]},
            "old-binaries": {DXVK_OLD: ["dxvk", "dxvk-wine32", "dxvk-wine64"]},
            "policy_info": {
                "age": {"current-age": 23.8},
                "update-excuse": {"2147987": 1775836831, "verdict": "PASS"},
            },
        }


def dxvk_excuse():
    return from_excuse(dxvk_entry())


def dxvk_reader():
    failing = ("amd64", "arm64", "armhf")
    return FakeReader(
        builds={
            ("dxvk", DXVK): [
                build(a, "Failed to build", version=DXVK, source="dxvk") for a in failing
            ]
            + [
                build(a, "Successfully built", version=DXVK, source="dxvk")
                for a in ("ppc64el", "riscv64", "s390x")
            ]
        },
        logs={
            build(a, "Failed to build", version=DXVK, source="dxvk").build_log_url: sbuild_log(
                ["dh_auto_configure", MESON]
            ).encode()
            for a in failing
        },
    )


def test_old_binaries_britney_waits_for_make_a_regression_not_a_new_package():
    # dxvk (journal #32): taken for a new package that migrates without the
    # failing architectures, it matched nothing.
    facts = dxvk_excuse()
    assert facts.old_version is None
    result = evaluate(facts, dxvk_reader())
    assert (result.status, result.condition.kind) == ("matched", "regression")
    assert result.condition.architectures() == ["amd64", "arm64", "armhf"]
    assert result.blocker == "fails to build on amd64, arm64, armhf"
    assert result.proposal.title == "dxvk 3.1.1+ds-2 FTBFS on amd64, arm64, armhf"
    assert (
        "Regressing architectures (binaries from 2.7.1-2 still in the release, fail now): "
        "amd64, arm64, armhf.\n"
    ) in result.proposal.body
    assert facts.linked_bugs == [2147987]  # for the coverage check


def test_old_binaries_from_several_versions_are_each_named():
    facts = excuse(missing=("amd64", "arm64"), old=None)
    facts = facts.model_copy(
        update={
            "missing_build_on": [
                MissingBuild(architecture="amd64", binaries=["fontpens"], from_version="0.3.0-1"),
                MissingBuild(architecture="arm64", binaries=["fontpens"], from_version="0.2.0-1"),
            ]
        }
    )
    reader = FakeReader(
        builds={
            ("fontpens", NEW): [
                candidate("amd64", "Failed to build"),
                candidate("arm64", "Failed to build"),
                candidate("riscv64", "Successfully built"),
            ]
        }
    )
    body = evaluate(facts, reader).proposal.body
    assert (
        "Regressing architectures, failing now where the release still has binaries of:\n"
        "  0.2.0-1: arm64\n"
        "  0.3.0-1: amd64\n"
    ) in body


def _without_old_version(lines, builds, logs=None):
    """No old version in the excuse; ``lines`` maps each architecture named
    by a "missing build on" line to the version its binaries are from."""
    # britney lists every architecture not built; only those with old
    # binaries get a line (ticket 09).
    unbuilt = tuple(a for a, state in builds if state != "Successfully built")
    facts = excuse(missing=unbuilt, old=None).model_copy(
        update={
            "missing_build_on": [
                MissingBuild(architecture=a, binaries=["fontpens"], from_version=v)
                for a, v in sorted(lines.items())
            ]
        }
    )
    reader = FakeReader(
        builds={("fontpens", NEW): [candidate(a, s) for a, s in builds]},
        logs={log_url(a): _log(*lines) for a, lines in (logs or {}).items()},
    )
    return evaluate(facts, reader)


def test_a_failure_no_missing_build_line_names_is_no_regression():
    # Kimi's review: the old binaries are on arm64, still building; amd64
    # fails with none there, and riscv64 built: nothing blocks on amd64.
    result = _without_old_version(
        {"arm64": "0.3.0-1"},
        [
            ("amd64", "Failed to build"),
            ("arm64", "Currently building"),
            ("riscv64", "Successfully built"),
        ],
    )
    assert result.status == "not-matched"


def test_only_failures_with_old_binaries_left_are_filed_for():
    result = _without_old_version(
        {"amd64": "0.3.0-1"},
        [
            ("amd64", "Failed to build"),
            ("arm64", "Failed to build"),
            ("riscv64", "Successfully built"),
        ],
    )
    assert result.condition.architectures() == ["amd64"]
    body = result.proposal.body
    assert "(binaries from 0.3.0-1 still in the release, fail now): amd64." in body
    assert "arm64" not in body


def test_a_failure_without_old_binaries_joins_when_nothing_built_or_pending():
    # Kimi's second review: the new-package rule still applies to it.
    result = _without_old_version(
        {"amd64": "0.3.0-1"}, [("amd64", "Failed to build"), ("arm64", "Failed to build")]
    )
    assert result.condition.architectures() == ["amd64", "arm64"]
    body = result.proposal.body
    assert "(binaries from 0.3.0-1 still in the release, fail now): amd64." in body
    assert "Failing too where no earlier version's binaries are left: arm64." in body
    assert result.proposal.title == "fontpens 0.4.0-1 FTBFS"


def test_a_builder_failure_with_old_binaries_hides_no_real_failure_elsewhere():
    result = _without_old_version(
        {"amd64": "0.3.0-1"},
        [("amd64", "Failed to build"), ("arm64", "Failed to build")],
        logs={"amd64": [KILLED], "arm64": [TESTSUITE]},
    )
    assert result.status == "matched"
    assert result.condition.architectures() == ["arm64"]


def test_old_binaries_only_where_nothing_failed_never_read_as_a_new_package():
    # Kimi's second review: arm64 waits on a dependency, its old binaries
    # still in the release; amd64 fails with none there.
    result = _without_old_version(
        {"arm64": "0.3.0-1"}, [("amd64", "Failed to build"), ("arm64", "Dependency wait")]
    )
    assert result.condition.architectures() == ["amd64"]
    body = result.proposal.body
    assert "A new package" not in body
    assert (
        "Failing on amd64, where no earlier version's binaries are left; "
        "the release still has binaries of 0.3.0-1 on arm64."
    ) in body


def test_a_builder_failure_beside_a_match_is_named_on_the_other_bugs_too():
    # Kimi's second review; its own bug says so in its body.
    reader = two_failing(amd64=[TESTSUITE], arm64=[KILLED])
    result = evaluate(excuse(missing=("amd64", "arm64")), reader)
    assert result.blocker == (
        "fails to build on amd64; "
        "failed to build on arm64 for a builder reason; a retry may fix it"
    )
    assert result.set_aside == []
