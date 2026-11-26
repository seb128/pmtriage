"""reverse-depends, run through an injected runner (slice 9; copied from the
old tree's ``tests/test_revdeps.py``). A lookup with no real answer is a failure,
never "nothing depends on it"."""

import os

import pytest

from pmtriage import revdeps
from pmtriage.lp_read import LookupFailedError

from .conftest import FIXTURES

NONE = "No reverse dependencies found"


def runner(output):
    calls = []

    def run(cmd):
        calls.append(cmd)
        return output

    run.calls = calls
    return run


def emoslib(which):
    with open(os.path.join(FIXTURES, "revdeps", "rdepends_emoslib.txt")) as f:
        runtime, build = f.read().split("=====BUILD\n")
    return runtime if which == "runtime" else build


def test_runtime_query_is_scoped_to_the_architecture_with_the_src_prefix():
    run = runner(NONE)
    result = revdeps.query("emoslib", "stonking", architecture="armhf", run=run)
    assert run.calls == [["reverse-depends", "-r", "stonking", "-a", "armhf", "src:emoslib"]]
    assert result.command == "reverse-depends -r stonking -a armhf src:emoslib"
    assert result.hard == [] and result.soft == []


def test_build_query_has_no_architecture():
    run = runner(NONE)
    revdeps.query("emoslib", "stonking", build=True, run=run)
    assert run.calls == [["reverse-depends", "-r", "stonking", "-b", "src:emoslib"]]


def test_depends_are_hard_and_recommends_and_suggests_soft():
    raw = (
        "Reverse-Depends\n===============\n* foo-bar\n* libzap [amd64 arm64]\n\n"
        "Reverse-Recommends\n==================\n* hamradio-sdr\n\n"
        "Reverse-Suggests\n================\n* pkg-optional\n"
    )
    result = revdeps.query("x", "stonking", run=runner(raw))
    assert result.hard == ["foo-bar", "libzap"]
    assert result.soft == ["hamradio-sdr", "pkg-optional"]
    assert result.output == raw.strip()


def test_build_depends_are_hard():
    raw = (
        "Reverse-Build-Depends\n=====================\n"
        "* gnupg2                        (for libgpg-error-dev)\n"
        "* kmail                         (for libgpg-error-dev)\n"
    )
    result = revdeps.query("x", "stonking", build=True, run=runner(raw))
    assert result.hard == ["gnupg2", "kmail"]


def test_emoslib_real_output_has_only_soft_dependents():
    result = revdeps.query("emoslib", "stonking", run=runner(emoslib("runtime")))
    assert result.hard == []
    assert result.soft == ["gis-devel", "science-meteorology", "science-meteorology-dev"]
    assert "Reverse-Recommends" in result.output


@pytest.mark.parametrize(
    "output",
    [
        "",  # the command failed or timed out
        "b'<p>Unknown package</p>'",  # a bare source name used to answer this
        "b'<p>Package not published in specified release</p>'",
        "something unexpected",
    ],
)
def test_an_output_that_is_no_answer_is_a_lookup_failure(output):
    with pytest.raises(LookupFailedError, match="reverse-depends"):
        revdeps.query("x", "stonking", run=runner(output))


def shell(script):
    """The real runner, on a stand-in command."""
    return lambda cmd: revdeps.run_command(["sh", "-c", script])


def test_a_failed_command_is_a_lookup_failure_even_with_a_partial_answer():
    script = "printf 'Reverse-Depends\\n===\\n* foo\\n'; echo 'connection reset' >&2; exit 1"
    with pytest.raises(LookupFailedError, match="connection reset"):
        revdeps.query("x", "stonking", run=shell(script))


@pytest.mark.parametrize(
    "stderr",
    [NONE, "Reverse-Depends\\n===\\n* foo"],  # an answer's words on stderr
)
def test_a_failed_command_is_a_lookup_failure_whatever_it_writes(stderr):
    script = f"printf '{stderr}\\n' >&2; exit 1"
    with pytest.raises(LookupFailedError, match="exit status 1"):
        revdeps.query("x", "stonking", run=shell(script))


def test_the_real_runner_reads_a_successful_answer():
    result = revdeps.query("x", "stonking", run=shell(f"echo '{NONE}'"))
    assert result.hard == [] and result.soft == []
