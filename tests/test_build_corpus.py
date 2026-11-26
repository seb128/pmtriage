"""The old corpus build snapshots, loaded into the new classes (slice 8).

Copied from the old corpus's ``builds.yaml`` files (deleted in slice 16). The old
format names fields differently and has no series: it is read from the
record's title ("… in ubuntu stonking PROPOSED").
"""

import os
import re

import pytest
import yaml

from pmtriage import builds
from pmtriage.builds import BuildRecord
from pmtriage.facts import from_excuse

from .conftest import FIXTURES
from .fakes import FakeReader, keep_log

CORPUS = os.path.join(FIXTURES, "builds")
NAMES = sorted(f.removesuffix(".yaml") for f in os.listdir(CORPUS))
_SERIES = re.compile(r" in ubuntu (\S+) [A-Z]+$")


def _record(old):
    m = _SERIES.search(old["title"])
    assert m, old["title"]
    return BuildRecord(
        architecture=old["arch"],
        series=m.group(1),
        state=old["state"],
        build_log_url=old.get("buildlog_url"),
        dependencies=old.get("dependencies"),
    )


def _load(name):
    with open(os.path.join(CORPUS, f"{name}.yaml")) as f:
        snap = yaml.safe_load(f)
    source, new, old = snap["package"], snap["candidate-version"], snap["current-version"]
    facts = from_excuse(
        {
            "source": source,
            "old-version": old,
            "new-version": new,
            "reason": ["missingbuild"],
            "missing-builds": {"on-architectures": snap["classification"]["missing-arches"]},
        }
    )
    reader = FakeReader(
        builds={
            (source, new): [_record(r) for r in snap["candidate-builds"]],
            (source, old): [_record(r) for r in snap.get("release-builds") or []],
        }
    )
    found = builds.gather(facts, reader, save_log=keep_log)
    return found, builds.group(facts.model_copy(update={"builds": found}))


@pytest.mark.parametrize("name", NAMES)
def test_every_corpus_snapshot_loads_into_the_new_classes(name):
    found, _ = _load(name)
    assert isinstance(found, builds.BuildFacts)
    assert found.candidate


@pytest.mark.parametrize("name", ["cracklib2_2.9.6-5.3", "libheif_1.23.3-1"])
def test_the_old_nbs_fixtures_are_built_and_unpublished_never_a_match(name):
    # Ticket 09: both were riscv64 publication lag, and migrated untouched.
    found, group = _load(name)
    assert [(a.architecture, a.state) for a in found.missing] == [("riscv64", "built")]
    assert group == "unpublished or in NEW"


def test_the_old_ftbfs_not_regression_fixture_is_failing_in_release():
    found, group = _load("embree_4.4.1+dfsg-2")
    assert {a.state for a in found.missing} == {"failing-in-release"}
    assert group == "already failing in release"


def test_the_old_arch_restriction_fixture_is_a_dependency_wait_left_to_slice_9():
    found, group = _load("verilator_5.048-1")
    assert [(a.architecture, a.state) for a in found.missing] == [("armhf", "dependency-wait")]
    assert group == "not yet classified"


@pytest.mark.parametrize(
    "name", ["acl_2.4.0-1", "bubblewrap_0.11.2-2", "diffutils_1_3.12-1ubuntu2"]
)
def test_the_old_ftbfs_fixtures_keep_a_regressing_failure_for_slice_10(name):
    found, group = _load(name)
    assert "failed" in {a.state for a in found.missing}
    assert group == "not yet classified"


def test_the_old_ftbfs_fixture_without_build_logs_is_a_builder_fault():
    # Failed on i386 and ppc64el with no log on either (ticket 02: a fact).
    found, group = _load("pcsc-lite_2.5.1-1")
    assert [(a.architecture, a.state) for a in found.missing] == [
        ("i386", "builder-fault"),
        ("ppc64el", "builder-fault"),
    ]
    assert group == "builder fault"
