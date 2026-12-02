import datetime
import os

import pytest

from pmtriage import excuses
from pmtriage.facts import from_excuse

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


def test_linked_bugs_are_the_launchpad_numbers_on_the_update_excuse_policy():
    from pmtriage.facts import from_excuse

    entry = {
        "source": "foo",
        "new-version": "1.0-1",
        "policy_info": {
            "update-excuse": {"2100002": 1730000000, "2100001": 1720000000, "verdict": "PASS"},
            "rc-bugs": {"unique-source-bugs": ["1090000"]},
        },
    }
    assert from_excuse(entry).linked_bugs == [2100001, 2100002]


def test_fixture_sources_have_no_linked_bugs():
    _, by = _by_source()
    assert all(f.linked_bugs == [] for f in by.values())


def _lines_entry(*lines):
    return {
        "source": "foo",
        "old-version": "1.0",
        "new-version": "2.0",
        "reason": ["cruft", "missingbuild"],
        "excuses": list(lines),
    }


def test_a_line_with_several_old_versions_gives_one_record_per_version():
    # britney joins the versions left on one architecture with "; ".
    facts = from_excuse(
        _lines_entry(
            'missing build on s390x: foo, libfoo1 (from <a href="x">1.0</a>); '
            'libfoo0 (from <a href="y">0.9</a>)',
            "old binaries left on amd64: libfoo0 (from 0.9); libfoo1 (from 1.0)",
        )
    )
    assert [(m.architecture, m.binaries, m.from_version) for m in facts.missing_build_on] == [
        ("s390x", ["foo", "libfoo1"], "1.0"),
        ("s390x", ["libfoo0"], "0.9"),
    ]
    assert [(o.architecture, o.binaries, o.from_version) for o in facts.old_binaries_left] == [
        ("amd64", ["libfoo0"], "0.9"),
        ("amd64", ["libfoo1"], "1.0"),
    ]


def test_unsatisfiable_dependency_lines_give_each_binary_and_architecture():
    facts = from_excuse(
        _lines_entry(
            "csaf-tools/amd64 has unsatisfiable dependency",
            "csaf-tools/arm64 has unsatisfiable dependency",
            "libcsaf-dev/amd64 has unsatisfiable dependency",
            "uninstallable on arch amd64, not running autopkgtest there",
        )
    )
    assert [(u.binary, u.architecture) for u in facts.unsatisfiable] == [
        ("csaf-tools", "amd64"),
        ("csaf-tools", "arm64"),
        ("libcsaf-dev", "amd64"),
    ]
    assert from_excuse(_lines_entry("missing build on s390x: foo (from 1.0)")).unsatisfiable == []


def test_the_items_an_excuse_waits_on_are_read():
    entry = _lines_entry()
    entry["dependencies"] = {"blocked-by": ["shadow"], "migrate-after": ["perl", "glibc"]}
    facts = from_excuse(entry)
    assert (facts.blocked_by, facts.migrate_after) == (["shadow"], ["perl", "glibc"])
    assert (from_excuse(_lines_entry()).blocked_by, from_excuse(_lines_entry()).migrate_after) == (
        [],
        [],
    )


def test_main_on_universe_lines_merge_architectures_per_binary_and_dependency():
    lines = [
        "python3-all/amd64 in main cannot depend on python3.15 in universe",
        "python3-all/amd64 in main cannot depend on python3.15 in universe",
        "python3-all/s390x in main cannot depend on python3.15 in universe",
        "python3-all-dev/amd64 in main cannot depend on python3.15-dev in universe",
        "python3-all/amd64 in main cannot depend on python3-foo in multiverse",
        "python3-bar/amd64 in universe cannot depend on python3-foo in multiverse",
    ]
    facts = from_excuse(
        {"source": "python3-defaults", "new-version": "3.14.8-1", "excuses": lines}
    )
    assert [(m.binary, m.dependency, m.architectures) for m in facts.component_mismatches] == [
        ("python3-all", "python3.15", ["amd64", "s390x"]),
        ("python3-all-dev", "python3.15-dev", ["amd64"]),
    ]


def test_an_excuse_with_no_mismatch_line_has_none():
    facts = from_excuse({"source": "foo", "new-version": "1.0-1", "excuses": ["Migration status"]})
    assert facts.component_mismatches == []


def test_a_valid_candidate_is_read_as_one():
    entry = _lines_entry()
    entry["is-candidate"] = True
    assert from_excuse(entry).is_candidate is True
    assert from_excuse(_lines_entry()).is_candidate is False


def test_the_bugs_of_a_block_hint_are_read():
    # libdbd-mariadb-perl in the excuses of 2026-11-25: "Not touching
    # package as requested in bug 2165786".
    entry = _lines_entry()
    entry["reason"] = ["block"]
    entry["policy_info"] = {
        "block": {"verdict": "PASS"},
        "block-bugs": {"2165786": 1795349365, "verdict": "REJECTED_PERMANENTLY"},
    }
    assert from_excuse(entry).block_bugs == [2165786]
    assert from_excuse(_lines_entry()).block_bugs == []


def test_the_autopkgtest_verdict_is_read():
    entry = _lines_entry()
    entry["policy_info"] = {"autopkgtest": {"verdict": "REJECTED_TEMPORARILY"}}
    assert from_excuse(entry).autopkgtest_verdict == "REJECTED_TEMPORARILY"
    assert from_excuse(_lines_entry()).autopkgtest_verdict is None


def test_a_missing_excuses_file_raises_excuses_error(tmp_path):
    missing = str(tmp_path / "no-such.yaml")
    with pytest.raises(excuses.ExcusesError, match=missing) as info:
        excuses.parse(missing)
    assert isinstance(info.value.__cause__, FileNotFoundError)


@pytest.mark.parametrize(
    "content",
    [
        b": [\n",
        b"sources: not-a-list\n",
        b"sources: []\n",
        b"sources: []\ngenerated-date: not-a-date\n",
    ],
    ids=["bad-yaml", "no-sources-list", "no-date", "bad-date"],
)
def test_a_malformed_excuses_file_raises_excuses_error(tmp_path, content):
    path = tmp_path / "excuses.yaml"
    path.write_bytes(content)
    with pytest.raises(excuses.ExcusesError, match=str(path)):
        excuses.parse(str(path))
