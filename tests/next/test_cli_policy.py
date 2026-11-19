"""The policy at the command line: errors stop the run before anything else."""

import os

import pytest

from pmtriage import cli, summary, writer
from pmtriage.store import Store

from .conftest import FIXTURES, ROOT
from .fakes import live_like_reader

EXCUSES = os.path.join(FIXTURES, "excuses_cruft.yaml")
SAMPLE_MAPPING = os.path.join(ROOT, "tests", "fixtures", "team_mapping_sample.json")
POLICY = open(os.path.join(ROOT, "policy.toml")).read()


@pytest.fixture(autouse=True)
def _fake_launchpad(monkeypatch):
    monkeypatch.setattr(cli, "LaunchpadReader", live_like_reader)


def _main(tmp_path, text, *extra):
    path = tmp_path / "policy.toml"
    path.write_text(text)
    state = str(tmp_path / "state")
    argv = ["run", "--state-dir", state, "--excuses", EXCUSES, "--policy", str(path), *extra]
    return cli.main(argv), state


def _no_run_recorded(state):
    return not os.path.exists(state) or Store.open(state).latest_run_id() is None


@pytest.mark.parametrize(
    "bad, shown",
    [
        (POLICY.replace('mode = "dry-run"', 'mode = "off"', 1), "mode"),
        (POLICY.replace("cap = 20", "cap = 5", 1), "cap"),
    ],
    ids=["mode-off", "cap-5"],
)
def test_an_invalid_policy_stops_the_run_with_the_validation_error(tmp_path, capsys, bad, shown):
    code, state = _main(tmp_path, bad)
    assert code == 2
    err = capsys.readouterr().err
    assert "invalid policy" in err and shown in err
    assert _no_run_recorded(state)


def test_a_team_absent_from_the_mapping_stops_the_run(tmp_path, capsys):
    code, state = _main(tmp_path, POLICY, "--team-mapping", SAMPLE_MAPPING)
    assert code == 2
    assert "debcrafters-packages" in capsys.readouterr().err
    assert _no_run_recorded(state)


def test_a_failed_team_mapping_download_does_not_stop_the_run(tmp_path, capsys):
    code, _ = _main(tmp_path, POLICY)
    assert code == 0
    assert "team-scoped cases are lookup-failed" in capsys.readouterr().err


def test_unattended_with_every_row_in_dry_run_writes_nothing(tmp_path, capsys):
    code, _ = _main(tmp_path, POLICY, "--unattended")
    assert code == 0
    assert "0 Launchpad writes" in capsys.readouterr().out


def test_unattended_with_an_automatic_row_exits_writer_not_built(tmp_path, capsys):
    text = POLICY.replace('mode = "dry-run"', 'mode = "automatic"', 1)
    code, state = _main(tmp_path, text, "--unattended")
    assert code == 2
    assert "unattended writes are not enabled yet" in capsys.readouterr().err
    assert _no_run_recorded(state)


def test_a_refused_mode_does_not_read_the_team_mapping(tmp_path, capsys):
    text = POLICY.replace('mode = "dry-run"', 'mode = "automatic"', 1)
    code, _ = _main(tmp_path, text, "--unattended")
    assert code == 2
    assert "package-team-mapping" not in capsys.readouterr().err


def test_a_dry_run_never_looks_for_the_write_credential(tmp_path, monkeypatch):
    def no_login(*args, **kwargs):
        raise AssertionError("the write credential was loaded")

    monkeypatch.setattr(writer, "authenticated_client", no_login)
    code, state = _main(tmp_path, POLICY, "--credentials", str(tmp_path / "nowhere"))
    assert code == 0
    store = Store.open(state)
    outcomes = {c.outcome for c in summary.load(store, store.latest_run_id()).cases}
    assert "would-file" in outcomes and "filed" not in outcomes
