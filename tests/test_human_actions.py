"""Respecting what humans did to pmtriage's own bugs (tickets 03, 04): each
run reads them back and derives human actions by comparison."""

import datetime

from pmtriage import summary

from .fakes import FakeWriteLaunchpad, live_like_reader, make_bug, spub
from .test_pipeline import _run
from .test_recovery_pipeline import _outcomes, _unattended

UTC = datetime.timezone.utc
TAGS = ["tenacious", "update-excuse", "nbs", "leftover-binary"]


def _filed(tmp_path):
    """A first unattended run that files both leftover-binary bugs."""
    lp = FakeWriteLaunchpad()
    store, run_id = _run(tmp_path, live_like_reader(), writer=_unattended(tmp_path, lp))
    bugs = {b.title.split()[0]: b.id for b in lp.bugs_created}
    return lp, store, bugs


def _reader(bugs, eclib_status="New", eclib_tags=TAGS):
    """Launchpad as the next run reads it: brial's bug untouched, eclib's
    with the given status and tags."""
    return live_like_reader(
        bugs=[
            make_bug(bugs["brial"], "brial", tags=TAGS),
            make_bug(bugs["eclib"], "eclib", tags=eclib_tags, status=eclib_status),
        ]
    )


def test_a_bug_a_human_closed_suppresses_refiling_for_its_key(tmp_path):
    lp, _, bugs = _filed(tmp_path)

    store, run_id = _run(
        tmp_path, _reader(bugs, eclib_status="Invalid"), writer=_unattended(tmp_path, lp)
    )

    outcomes = _outcomes(store, run_id)
    assert outcomes["eclib"] == ("report-only", "human-closed", bugs["eclib"])
    assert outcomes["brial"] == ("covered", "own-bug", bugs["brial"])
    assert len(lp.bugs_created) == 2
    text = summary.render(summary.load(store, run_id))
    assert f"closed by a human (Invalid): eclib leftover-binary, LP: #{bugs['eclib']}" in text


def test_a_new_blockage_start_lifts_the_human_close(tmp_path):
    lp, _, bugs = _filed(tmp_path)
    reader = _reader(bugs, eclib_status="Won't Fix")
    # eclib was deleted from -proposed and uploaded again: a new blockage
    later = datetime.datetime(2026, 11, 10, 9, 0, tzinfo=UTC)
    reader.sources["eclib"] = [spub("20260707-4", later)]

    store, run_id = _run(tmp_path, reader, writer=_unattended(tmp_path, lp))

    assert _outcomes(store, run_id)["eclib"][:2] == ("filed", None)
    assert len(lp.bugs_created) == 3


def test_a_human_reopening_their_close_makes_it_an_own_bug_again(tmp_path):
    lp, _, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs, eclib_status="Invalid"), writer=_unattended(tmp_path, lp))
    store, run_id = _run(tmp_path, _reader(bugs), writer=_unattended(tmp_path, lp))
    assert _outcomes(store, run_id)["eclib"] == ("covered", "own-bug", bugs["eclib"])


def test_a_removed_case_tag_ends_management_and_is_listed(tmp_path):
    lp, _, bugs = _filed(tmp_path)
    reader = _reader(bugs, eclib_tags=["tenacious", "update-excuse", "nbs"])

    store, run_id = _run(tmp_path, reader, writer=_unattended(tmp_path, lp))

    assert store.own_bug(bugs["eclib"]).management_ended
    assert not store.own_bug(bugs["brial"]).management_ended
    # still pmtriage's bug for the key: nothing is filed again
    assert _outcomes(store, run_id)["eclib"] == ("covered", "own-bug", bugs["eclib"])
    text = summary.render(summary.load(store, run_id))
    assert (
        f"case tag removed, management ended: eclib leftover-binary, LP: #{bugs['eclib']}" in text
    )

    # sticky: the tag coming back does not resume management
    store, _ = _run(tmp_path, _reader(bugs), writer=_unattended(tmp_path, lp))
    assert store.own_bug(bugs["eclib"]).management_ended


def test_a_failed_own_bug_read_is_counted_and_the_last_known_state_holds(tmp_path):
    lp, _, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs, eclib_status="Invalid"), writer=_unattended(tmp_path, lp))
    reader = _reader(bugs)
    reader.failing = {f"bug:{bugs['eclib']}"}

    store, run_id = _run(tmp_path, reader, writer=_unattended(tmp_path, lp))

    result = summary.load(store, run_id)
    assert result.failed_lookups["own-bug"] == 1
    assert _outcomes(store, run_id)["eclib"] == ("report-only", "human-closed", bugs["eclib"])
    assert f"read failed: eclib leftover-binary, LP: #{bugs['eclib']}" in summary.render(result)


def test_own_bugs_are_read_back_in_a_dry_run_too(tmp_path):
    from .test_pipeline import _writer

    lp, _, bugs = _filed(tmp_path)
    store, run_id = _run(tmp_path, _reader(bugs, eclib_status="Invalid"), writer=_writer(tmp_path))
    assert _outcomes(store, run_id)["eclib"] == ("report-only", "human-closed", bugs["eclib"])


NO_CASE_TAG = ["tenacious", "update-excuse", "nbs"]


def test_a_later_tag_removal_leaves_earlier_summaries_as_they_were(tmp_path):
    lp, _, bugs = _filed(tmp_path)
    store, before = _run(tmp_path, _reader(bugs), writer=_unattended(tmp_path, lp))
    shown_before = summary.render(summary.load(store, before))
    _run(tmp_path, _reader(bugs, eclib_tags=NO_CASE_TAG), writer=_unattended(tmp_path, lp))
    assert summary.render(summary.load(store, before)) == shown_before
    assert "management ended" not in shown_before


def test_management_ended_stays_listed_after_the_tag_comes_back(tmp_path):
    lp, _, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs, eclib_tags=NO_CASE_TAG), writer=_unattended(tmp_path, lp))
    store, run_id = _run(tmp_path, _reader(bugs), writer=_unattended(tmp_path, lp))
    text = summary.render(summary.load(store, run_id))
    assert (
        f"case tag removed, management ended: eclib leftover-binary, LP: #{bugs['eclib']}" in text
    )


def test_a_human_close_is_listed_beside_a_removed_case_tag(tmp_path):
    lp, _, bugs = _filed(tmp_path)
    reader = _reader(bugs, eclib_status="Invalid", eclib_tags=NO_CASE_TAG)
    store, run_id = _run(tmp_path, reader, writer=_unattended(tmp_path, lp))
    text = summary.render(summary.load(store, run_id))
    assert "case tag removed, management ended: eclib" in text
    assert "closed by a human (Invalid): eclib" in text


def test_a_failed_read_is_listed_only_as_a_failed_read(tmp_path):
    lp, _, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs, eclib_tags=NO_CASE_TAG), writer=_unattended(tmp_path, lp))
    reader = _reader(bugs)
    reader.failing = {f"bug:{bugs['eclib']}"}
    store, run_id = _run(tmp_path, reader, writer=_unattended(tmp_path, lp))
    eclib = [
        line
        for line in summary.render(summary.load(store, run_id)).splitlines()
        if f"LP: #{bugs['eclib']}" in line and line.startswith("  ") and "eclib leftover" in line
    ]
    assert eclib == [
        f"  read failed: eclib leftover-binary, LP: #{bugs['eclib']}  "
        f"https://bugs.launchpad.net/bugs/{bugs['eclib']}"
    ]
