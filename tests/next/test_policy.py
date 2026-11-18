import os

import pytest

from pmtriage import policy

from .conftest import ROOT

GOOD = """
schema-version = 1

[cases.leftover-binary]
scope = "all"
wait  = "0h"
file  = { mode = "dry-run", cap = 20 }

[cases.ftbfs]
scope = { teams = ["debcrafters-packages"] }
wait  = "24h"
file  = { mode = "automatic", cap = 30 }
"""


def _load(tmp_path, text):
    path = tmp_path / "policy.toml"
    path.write_text(text)
    return policy.load(str(path))


def test_loads_rows_with_scope_wait_and_write_kinds(tmp_path):
    pol = _load(tmp_path, GOOD)
    row = pol.row("leftover-binary")
    assert row.scope == "all"
    assert row.wait_days == 0
    assert row.file.mode == "dry-run"
    assert row.file.cap == 20
    assert row.close is None
    ftbfs = pol.row("ftbfs")
    assert ftbfs.scope.teams == ["debcrafters-packages"]
    assert ftbfs.wait_days == 1
    assert pol.row("mir-requirement") is None


def test_committed_policy_has_every_write_kind_in_dry_run():
    pol = policy.load(os.path.join(ROOT, "policy.toml"))
    assert pol.row("leftover-binary").scope == "all"
    modes = [
        rule.mode
        for row in pol.cases.values()
        for rule in (row.file, row.close, row.update_own, row.update_other)
        if rule is not None
    ]
    assert modes and set(modes) == {"dry-run"}


@pytest.mark.parametrize(
    "bad",
    [
        GOOD.replace('wait  = "0h"', 'wait  = "0h"\nsurprise = 1'),
        GOOD.replace('mode = "dry-run"', 'mode = "off"'),
        GOOD.replace("cap = 20", "cap = 9"),
        GOOD.replace('wait  = "24h"', 'wait  = "soon"'),
        GOOD.replace("schema-version = 1", "schema-version = 2"),
        GOOD.replace("schema-version = 1", "schema-version = true"),
        GOOD.replace("schema-version = 1", "schema-version = 1.0"),
    ],
    ids=[
        "unknown-key",
        "bad-mode",
        "cap-under-10",
        "bad-wait",
        "unknown-schema",
        "schema-bool",
        "schema-float",
    ],
)
def test_invalid_policy_stops_the_run(tmp_path, bad):
    with pytest.raises(policy.PolicyError):
        _load(tmp_path, bad)


def test_policy_hash_changes_with_the_file(tmp_path):
    a = _load(tmp_path, GOOD).config_hash
    b = _load(tmp_path, GOOD.replace("cap = 20", "cap = 21")).config_hash
    assert a != b


def test_an_unknown_row_name_stops_the_run(tmp_path):
    with pytest.raises(policy.PolicyError, match="leftover-binaries"):
        _load(tmp_path, GOOD.replace("[cases.leftover-binary]", "[cases.leftover-binaries]"))


def test_dropped_architecture_has_two_rows_for_one_case():
    pol = policy.load(os.path.join(ROOT, "policy.toml"))
    assert policy.case_of("dropped-architecture-virtual") == "dropped-architecture"
    assert policy.case_of("dropped-architecture-narrowed") == "dropped-architecture"
    assert policy.case_of("leftover-binary") == "leftover-binary"
    assert pol.row("dropped-architecture-virtual").file.cap == 20
    assert pol.row("dropped-architecture-narrowed").file.cap == 10


def test_a_row_named_after_the_dropped_architecture_case_is_refused(tmp_path):
    with pytest.raises(policy.PolicyError):
        _load(tmp_path, GOOD.replace("[cases.ftbfs]", "[cases.dropped-architecture]"))


def test_committed_policy_scopes_team_cases_to_debcrafters():
    pol = policy.load(os.path.join(ROOT, "policy.toml"))
    for name in ("ftbfs", "missing-from-ubuntu"):
        assert pol.row(name).scope.teams == ["debcrafters-packages"]


def _mapping(**teams_):
    from pmtriage import teams

    return teams.TeamMapping(teams=teams_)


def test_team_names_found_in_the_mapping_pass(tmp_path):
    pol = _load(tmp_path, GOOD)
    pol.check_teams(_mapping(**{"debcrafters-packages": ["a"]}))


def test_a_team_absent_from_the_mapping_stops_the_run(tmp_path):
    pol = _load(tmp_path, GOOD)
    with pytest.raises(policy.PolicyError, match="debcrafters-packages"):
        pol.check_teams(_mapping(**{"foundations-packages": ["a"]}))


def test_unsubscribed_cannot_be_opted_in(tmp_path):
    pol = _load(tmp_path, GOOD.replace('"debcrafters-packages"', '"unsubscribed"'))
    with pytest.raises(policy.PolicyError, match="unsubscribed"):
        pol.check_teams(_mapping(unsubscribed=["a"]))


def test_automatic_rules_are_listed(tmp_path):
    assert _load(tmp_path, GOOD).automatic_rules() == [("ftbfs", "file")]
