import datetime
import os

from pmtriage import excuses

from .conftest import FIXTURES

CRUFT = os.path.join(FIXTURES, "excuses_cruft.yaml")


def _by_source(path=CRUFT):
    parsed = excuses.parse(path)
    return parsed, {f.source: f for f in parsed.packages}


def test_records_generated_date_and_every_source():
    parsed, by = _by_source()
    assert parsed.generated_date == datetime.datetime(2026, 11, 17, 19, 11, 3, 34413)
    assert sorted(by) == sorted(
        ["eclib", "brial", "kas", "pcaff", "debos", "golang-github-containers-toolbox"]
    )


def test_eclib_facts_carry_leftover_lines_and_old_binaries():
    _, by = _by_source()
    eclib = by["eclib"]
    assert eclib.old_version == "20250122-2"
    assert eclib.new_version == "20260707-4"
    assert eclib.reasons == ["autopkgtest", "cruft", "missingbuild"]
    assert 15.0 < eclib.current_age < 15.2
    assert [(o.architecture, o.binaries, o.from_version) for o in eclib.old_binaries_left] == [
        ("riscv64", ["libec14"], "20250627-1")
    ]
    assert eclib.old_binaries == {"20250627-1": ["eclib-tools", "libec-dev", "libec14"]}


def test_new_package_has_no_old_version():
    _, by = _by_source()
    assert by["brial"].old_version is None
    assert by["pcaff"].old_version is None


def test_source_without_cruft_has_no_leftover_lines():
    _, by = _by_source()
    assert by["kas"].old_binaries_left == []
    assert "missingbuild" in by["kas"].reasons
