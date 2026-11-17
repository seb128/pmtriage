"""Stored payloads are read through the upgrade chain (ticket 03): one stored
example per old schema version must still load."""

from pmtriage import payloads
from pmtriage.cases.leftover_binary import Leftover, LeftoverCondition

# Stored by the live dry run of 2026-11-18, before the field was split.
LEFTOVER_CONDITION_V1 = (
    '{"new_version":"0.9.0+dfsg2-1","leftovers":[{"binary":"libifcopenshell0.8.1",'
    '"from_version":"0.8.1+dfsg1-10build1",'
    '"architectures":["amd64","amd64v3","arm64","ppc64el","s390x"]}]}'
)


def test_leftover_condition_v1_reads_from_version_as_both_versions():
    """Every v1 row ever written came from a source whose binary and source
    versions were equal, so the one value stands for both."""
    loaded = payloads.load("LeftoverCondition", 1, LEFTOVER_CONDITION_V1)
    assert loaded == LeftoverCondition(
        new_version="0.9.0+dfsg2-1",
        leftovers=[
            Leftover(
                binary="libifcopenshell0.8.1",
                source_version="0.8.1+dfsg1-10build1",
                binary_version="0.8.1+dfsg1-10build1",
                architectures=["amd64", "amd64v3", "arm64", "ppc64el", "s390x"],
            )
        ],
    )


def test_new_leftover_conditions_are_stored_as_v2():
    condition = LeftoverCondition(new_version="1", leftovers=[])
    _, name, version, _ = payloads.dump(condition)
    assert (name, version) == ("LeftoverCondition", 2)
