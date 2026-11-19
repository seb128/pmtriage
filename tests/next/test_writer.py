"""The writer's decision (ticket 05), with no write behind it yet."""

import datetime
import os

import pytest

from pmtriage import policy, teams
from pmtriage.cases.leftover_binary import LeftoverCondition
from pmtriage.proposals import FileBugProposal
from pmtriage.store import OwnBugKey, Store
from pmtriage.writer import STOP_FILE, Filing, Writer, WriterNotBuiltError

from .fakes import no_client

POLICY = """
schema-version = 1

[cases.leftover-binary]
scope = "all"
wait  = "2d"
file  = { mode = "dry-run", cap = 10 }

[cases.mir-requirement]
scope = "all"
wait  = "0h"
file  = { mode = "dry-run", cap = 10 }

[cases.ftbfs]
scope = { teams = ["debcrafters-packages", "foundations-packages"] }
wait  = "0h"
file  = { mode = "dry-run", cap = 10 }
"""

MAPPING = teams.TeamMapping(
    teams={
        "debcrafters-packages": ["hello", "both"],
        "foundations-packages": ["glibc"],
        "desktop-packages": ["both", "gnome-shell"],
        "unsubscribed": ["orphan"],
    }
)

AUTOMATIC = POLICY.replace(
    '"2d"\nfile  = { mode = "dry-run"', '"2d"\nfile  = { mode = "automatic"'
)


def _policy(tmp_path, text=POLICY):
    path = tmp_path / "policy.toml"
    path.write_text(text)
    return policy.load(str(path))


def _writer(tmp_path, mode="dry-run", text=POLICY, mapping=MAPPING):
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    return Writer(
        mode,
        _policy(tmp_path, text),
        state_dir=str(state),
        team_mapping=mapping,
        store=Store.open(str(state)),
        connect=no_client,
    )


START = datetime.datetime(2026, 10, 1, tzinfo=datetime.timezone.utc)


def _filing(source):
    # Never stored: no decision here reaches a real write.
    return Filing(
        run_id=0,
        key=OwnBugKey(source=source, case="leftover-binary", blockage_start=START),
        version="1.0-1",
        condition=LeftoverCondition(new_version="1.0-1", leftovers=[]),
    )


def _proposal(source="hello"):
    return FileBugProposal(
        target=f"ubuntu/+source/{source}", title="t", body="b", tags=[], subscribers=[]
    )


def _file(writer, row="leftover-binary", source="hello", age=5.0):
    d = writer.file_bug(row, _proposal(source), _filing(source), current_age=age)
    return (d.outcome, d.reason)


def test_dry_run_would_file(tmp_path):
    assert _file(_writer(tmp_path)) == ("would-file", "dry-run")


def test_a_case_without_a_row_is_report_only(tmp_path):
    w = _writer(tmp_path)
    assert _file(w, row="missing-from-ubuntu") == ("report-only", "no-policy-row")


def test_a_row_without_the_write_kind_is_report_only(tmp_path):
    text = POLICY.replace('file  = { mode = "dry-run", cap = 10 }\n\n[cases.mir', "\n[cases.mir")
    w = _writer(tmp_path, text=text)
    assert _file(w) == ("report-only", "no-policy-row")


@pytest.mark.parametrize(
    "age, expected",
    [
        (1.99, ("report-only", "waiting")),
        (2.0, ("would-file", "dry-run")),
        (None, ("report-only", "waiting")),
    ],
)
def test_the_wait_boundary(tmp_path, age, expected):
    assert _file(_writer(tmp_path), age=age) == expected


@pytest.mark.parametrize(
    "source, expected",
    [
        ("hello", ("would-file", "dry-run")),
        ("glibc", ("would-file", "dry-run")),  # the second opted-in team
        ("both", ("would-file", "dry-run")),  # any of its teams counts
        ("gnome-shell", ("report-only", "out-of-scope")),
        ("orphan", ("report-only", "out-of-scope")),  # unsubscribed never counts
        ("nowhere", ("report-only", "out-of-scope")),  # in no team
    ],
)
def test_scope_by_team(tmp_path, source, expected):
    assert _file(_writer(tmp_path), row="ftbfs", source=source) == expected


def test_a_failed_team_mapping_read_makes_team_scoped_cases_lookup_failed(tmp_path):
    w = _writer(tmp_path, mapping=None)
    d = w.file_bug("ftbfs", _proposal(), _filing("hello"), current_age=5.0)
    assert (d.outcome, d.failed_lookup) == ("lookup-failed", "team-mapping")
    assert _file(w) == ("would-file", "dry-run")  # scope "all" is unaffected


def test_the_eleventh_match_is_cap_exceeded_and_other_cases_keep_going(tmp_path):
    w = _writer(tmp_path)
    results = [_file(w, source=f"p{i}") for i in range(11)]
    assert results[:10] == [("would-file", "dry-run")] * 10
    assert results[10] == ("would-file", "cap-exceeded")
    assert _file(w, row="mir-requirement") == ("would-file", "dry-run")


def test_report_only_matches_do_not_count_towards_the_cap(tmp_path):
    w = _writer(tmp_path)
    for i in range(20):
        _file(w, source=f"p{i}", age=0.0)
    assert _file(w) == ("would-file", "dry-run")


def test_the_stop_file_appearing_mid_run_stops_the_next_write(tmp_path):
    w = _writer(tmp_path)
    assert _file(w) == ("would-file", "dry-run")
    assert not w.writes_stopped
    open(os.path.join(tmp_path, "state", STOP_FILE), "w").close()
    assert _file(w) == ("would-file", "stopped")
    assert w.writes_stopped
    # report-only stays report-only: the stop file only holds back writes
    assert _file(w, age=0.0) == ("report-only", "waiting")


def test_unattended_with_every_row_in_dry_run_writes_nothing(tmp_path):
    w = _writer(tmp_path, mode="unattended")
    assert _file(w) == ("would-file", "dry-run")


#: An automatic write kind with no writer behind it yet.
AUTOMATIC_CLOSE = POLICY.replace(
    '"2d"\nfile  = { mode = "dry-run", cap = 10 }',
    '"2d"\nfile  = { mode = "dry-run", cap = 10 }\nclose = { mode = "automatic", cap = 10 }',
)


def test_unattended_with_an_automatic_file_row_is_accepted_now_recovery_exists(tmp_path):
    Writer.check_mode("unattended", _policy(tmp_path, AUTOMATIC))


def test_unattended_with_an_automatic_row_of_an_unbuilt_kind_is_refused(tmp_path):
    with pytest.raises(WriterNotBuiltError, match="leftover-binary close"):
        Writer.check_mode("unattended", _policy(tmp_path, AUTOMATIC_CLOSE))


def test_dry_run_flag_overrides_an_automatic_row(tmp_path):
    text = AUTOMATIC
    assert _file(_writer(tmp_path, text=text)) == ("would-file", "dry-run")


def test_interactive_is_not_built_yet(tmp_path):
    with pytest.raises(WriterNotBuiltError):
        _writer(tmp_path, mode="interactive")


def test_the_writer_takes_only_a_proposal_object(tmp_path):
    with pytest.raises(TypeError):
        _writer(tmp_path).file_bug(
            "leftover-binary", {"target": "x"}, _filing("hello"), current_age=5.0
        )


def test_check_mode_refuses_before_any_mapping_is_read(tmp_path):
    with pytest.raises(WriterNotBuiltError, match="not built yet"):
        Writer.check_mode("unattended", _policy(tmp_path, AUTOMATIC_CLOSE))
    with pytest.raises(WriterNotBuiltError):
        Writer.check_mode("interactive", _policy(tmp_path))
    Writer.check_mode("dry-run", _policy(tmp_path, AUTOMATIC))


NO_FILE = POLICY.replace(
    'scope = { teams = ["debcrafters-packages", "foundations-packages"] }\nwait  = "0h"\n'
    'file  = { mode = "dry-run", cap = 10 }',
    'scope = { teams = ["debcrafters-packages", "foundations-packages"] }\nwait  = "0h"\n'
    'close = { mode = "dry-run", cap = 10 }',
)


def test_precheck_answers_row_write_kind_and_scope_before_dedupe(tmp_path):
    w = _writer(tmp_path)
    assert w.precheck("leftover-binary", "file", "anything") is None
    assert w.precheck("ftbfs", "file", "hello") is None
    assert w.precheck("ftbfs", "file", "gnome-shell").reason == "out-of-scope"
    assert w.precheck("missing-from-ubuntu", "file", "hello").reason == "no-policy-row"
    assert w.precheck("ftbfs", "update-own", "hello").reason == "no-policy-row"


@pytest.mark.parametrize("mapping", [MAPPING, None], ids=["mapping", "no-mapping"])
def test_a_missing_write_kind_wins_over_scope(tmp_path, mapping):
    w = _writer(tmp_path, text=NO_FILE, mapping=mapping)
    assert w.precheck("ftbfs", "file", "gnome-shell").reason == "no-policy-row"
    assert _file(w, row="ftbfs", source="gnome-shell") == ("report-only", "no-policy-row")
