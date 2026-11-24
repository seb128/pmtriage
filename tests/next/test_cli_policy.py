"""The policy at the command line: errors stop the run before anything else."""

import datetime
import os

import pytest

from pmtriage import cli, summary, writer
from pmtriage.store import Store

from .conftest import FIXTURES, ROOT
from .fakes import Crash, FakeWriteLaunchpad, live_like_reader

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


#: An automatic close: a write kind with no writer behind it yet.
AUTOMATIC_CLOSE = POLICY.replace('close = { mode = "dry-run"', 'close = { mode = "automatic"', 1)

#: Leftover binary filing automatically.
AUTOMATIC_FILE = POLICY.replace(
    '# britney reason cruft\nscope = "all"\nwait  = "0h"\nfile  = { mode = "dry-run"',
    '# britney reason cruft\nscope = "all"\nwait  = "0h"\nfile  = { mode = "automatic"',
)


def test_unattended_with_an_automatic_row_of_an_unbuilt_kind_exits_not_built(tmp_path, capsys):
    code, state = _main(tmp_path, AUTOMATIC_CLOSE, "--unattended")
    assert code == 2
    assert "not built yet" in capsys.readouterr().err
    assert _no_run_recorded(state)


def test_unattended_files_and_the_next_run_recovers_a_crashed_filing(
    tmp_path, monkeypatch, capsys
):
    assert AUTOMATIC_FILE != POLICY
    lp = FakeWriteLaunchpad(fail_after={"createBug": Crash()})
    # the CLI stamps the intent with the real clock; Launchpad dates the bug later
    lp.now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=1)
    monkeypatch.setattr(writer, "authenticated_client", lambda path: lp)
    with pytest.raises(Crash):
        _main(tmp_path, AUTOMATIC_FILE, "--unattended")
    lp._fail_after.clear()
    [bug] = lp.bugs_created
    capsys.readouterr()

    code, _ = _main(tmp_path, AUTOMATIC_FILE, "--unattended")

    assert code == 0
    out = capsys.readouterr().out
    assert f"adopted: {bug.title.split()[0]} leftover-binary" in out
    assert bug.subscribers == ["~ubuntu-archive"]
    assert len(lp.bugs_created) == 2  # the other package, filed once


def test_a_refused_mode_does_not_read_the_team_mapping(tmp_path, capsys):
    code, _ = _main(tmp_path, AUTOMATIC_CLOSE, "--unattended")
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


def test_a_run_reports_its_launchpad_requests_and_duration(tmp_path, capsys, monkeypatch):
    # Slice 8's measurement: the cost of a full run, on stderr.
    def reader():
        r = live_like_reader()
        r.http_requests = 42
        return r

    monkeypatch.setattr(cli, "LaunchpadReader", reader)
    code, _ = _main(tmp_path, POLICY)
    assert code == 0
    assert "pmtriage: 42 Launchpad HTTP requests after connecting in " in capsys.readouterr().err


MIR_KINDS = ("file", "update-own", "update-other")
MIR_ROW = "\n".join(f'{k:<12} = {{ mode = "dry-run", cap = 10 }}' for k in MIR_KINDS)


@pytest.mark.parametrize("automatic", MIR_KINDS)
def test_unattended_runs_with_any_one_mir_write_kind_automatic(tmp_path, capsys, automatic):
    """Every MIR write kind has a writer: an automatic row of any one does
    not stop an unattended run (update-own from slice 13a)."""
    assert MIR_ROW in POLICY
    text = POLICY.replace(
        MIR_ROW,
        "\n".join(
            f'{k:<12} = {{ mode = "{"automatic" if k == automatic else "dry-run"}", cap = 10 }}'
            for k in MIR_KINDS
        ),
    )
    code, _ = _main(tmp_path, text, "--unattended")
    assert code == 0, capsys.readouterr().err
