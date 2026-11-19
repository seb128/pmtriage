"""Recovery and human actions as a run sees them (tickets 03, 04): what
the case outcomes say and what the run summary lists."""


import pytest

from pmtriage import summary

from .fakes import Crash, FakeWriteLaunchpad, LaunchpadWriteError, live_like_reader
from .test_pipeline import POLICY, _run, _writer


def _automatic(tmp_path):
    path = tmp_path / "automatic.toml"
    path.write_text(
        open(POLICY)
        .read()
        .replace(
            "[cases.leftover-binary]                  # britney reason cruft\n"
            'scope = "all"\nwait  = "0h"\nfile  = { mode = "dry-run"',
            '[cases.leftover-binary]\nscope = "all"\nwait  = "0h"\nfile  = { mode = "automatic"',
        )
    )
    return str(path)


def _unattended(tmp_path, lp):
    return _writer(tmp_path, _automatic(tmp_path), mode="unattended", connect=lambda: lp)


def _crashed_run(tmp_path, lp):
    """An unattended run that died in its first create, once Launchpad acted."""
    lp._fail_after["createBug"] = Crash()
    with pytest.raises(Crash):
        _run(tmp_path, live_like_reader(), writer=_unattended(tmp_path, lp))
    lp._fail_after.clear()
    [bug] = lp.bugs_created
    return bug


def _outcomes(store, run_id):
    return {
        c.source: (c.outcome, c.reason, c.bug)
        for c in summary.load(store, run_id).cases
        if c.outcome != "not-matched"
    }


def test_a_pending_intent_blocks_its_key_in_a_dry_run_and_is_listed(tmp_path):
    lp = FakeWriteLaunchpad()
    bug = _crashed_run(tmp_path, lp)
    crashed = bug.title.split()[0]
    other = ({"brial", "eclib"} - {crashed}).pop()

    store, run_id = _run(tmp_path, live_like_reader(), writer=_writer(tmp_path))

    outcomes = _outcomes(store, run_id)
    assert outcomes[crashed] == ("report-only", "intent-pending", None)
    assert outcomes[other] == ("would-file", "dry-run", None)
    text = summary.render(summary.load(store, run_id))
    assert f"blocked (dry-run): {crashed} leftover-binary" in text
    assert len(lp.bugs_created) == 1


def test_an_unattended_run_adopts_the_bug_then_finds_it_as_its_own(tmp_path):
    lp = FakeWriteLaunchpad()
    bug = _crashed_run(tmp_path, lp)
    crashed = bug.title.split()[0]

    store, run_id = _run(tmp_path, live_like_reader(), writer=_unattended(tmp_path, lp))

    assert _outcomes(store, run_id)[crashed] == ("covered", "own-bug", bug.id)
    assert bug.subscribers == ["~ubuntu-archive"]
    # the other package, never reached by the crashed run, is filed now
    assert len(lp.bugs_created) == 2
    text = summary.render(summary.load(store, run_id))
    assert f"adopted: {crashed} leftover-binary" in text
    assert f"LP: #{bug.id}" in text


def test_a_failed_recovery_search_is_counted_and_keeps_the_key_blocked(tmp_path):
    lp = FakeWriteLaunchpad()
    bug = _crashed_run(tmp_path, lp)
    crashed = bug.title.split()[0]
    lp._fail["searchTasks"] = LaunchpadWriteError("timeout")

    store, run_id = _run(tmp_path, live_like_reader(), writer=_unattended(tmp_path, lp))

    result = summary.load(store, run_id)
    assert result.failed_lookups["recovery-search"] == 1
    assert _outcomes(store, run_id)[crashed] == ("report-only", "intent-pending", None)
    assert f"blocked (search-failed): {crashed}" in summary.render(result)
