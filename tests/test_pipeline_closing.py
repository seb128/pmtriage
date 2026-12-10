"""Closing pmtriage's own bugs as a run sees them (ticket 04; slice 17):
what a dry run lists, what an unattended run closes, and what people did
to a closed bug since."""

import datetime

import pytest

from pmtriage import closing, own_bugs, run, summary

from .fakes import FakeWriteLaunchpad, live_like_reader, make_bug, pub, spub
from .test_pipeline import EXCUSES, MAPPING, NOW, POLICY, _run, _writer
from .test_recovery_pipeline import _automatic, _outcomes, _unattended

UTC = datetime.timezone.utc
TAGS = ["tenacious", "update-excuse", "nbs", "leftover-binary"]
GONE = "The leftover binaries are no longer published in tenacious-proposed: libec14 20250627-1."


def _filed(tmp_path):
    lp = FakeWriteLaunchpad()
    _run(tmp_path, live_like_reader(), writer=_unattended(tmp_path, lp))
    return lp, {b.title.split()[0]: b.id for b in lp.bugs_created}


def _reader(bugs, eclib_status="New", leftover_gone=True):
    """Launchpad as a later run reads it: eclib's leftover binaries gone
    from -proposed (its fix evidence), brial's still there."""
    reader = live_like_reader(
        bugs=[
            make_bug(bugs["brial"], "brial", tags=TAGS),
            make_bug(bugs["eclib"], "eclib", tags=TAGS, status=eclib_status),
        ]
    )
    if leftover_gone:
        reader.publications["libec14"] = []
    return reader


def _closing(tmp_path, lp):
    """An unattended writer whose leftover-binary row closes automatically."""
    path = _automatic(tmp_path)
    with open(path) as f:
        text = f.read()
    marker = 'file  = { mode = "automatic", cap = 20 }\nclose = { mode = "dry-run"'
    assert text.count(marker) == 1
    with open(path, "w") as f:
        f.write(text.replace(marker, marker.replace('"dry-run"', '"automatic"')))
    return _writer(tmp_path, path, mode="unattended", connect=lambda: lp)


def test_a_dry_run_lists_would_close_with_the_evidence_and_still_holds(tmp_path):
    lp, bugs = _filed(tmp_path)

    store, run_id = _run(tmp_path, _reader(bugs), writer=_writer(tmp_path))

    text = summary.render(summary.load(store, run_id))
    assert "Closing own bugs: 2 open tasks checked: would close 1, still holds 1" in text
    assert (
        f"  would close (dry-run) Fix Released: eclib leftover-binary, LP: #{bugs['eclib']}"
        in text
    )
    assert f"    {GONE}" in text
    assert f"  still holds: brial leftover-binary, LP: #{bugs['brial']}" in text
    # nothing written: the task is open on Launchpad and on record
    assert all(b.status == "New" for b in lp.bugs_created)
    assert store.own_bug(bugs["eclib"]).tasks[0].closed_at is None


def test_an_unattended_run_closes_on_evidence_and_counts_the_write(tmp_path):
    lp, bugs = _filed(tmp_path)

    store, run_id = _run(tmp_path, _reader(bugs), writer=_closing(tmp_path, lp))

    [eclib] = [b for b in lp.bugs_created if b.id == bugs["eclib"]]
    assert eclib.status == "Fix Released"
    assert eclib.comments[-1].startswith(GONE)
    assert store.own_bug(bugs["eclib"]).closed_status == "Fix Released"
    result = summary.load(store, run_id)
    assert result.launchpad_writes == 1
    assert f"  closed Fix Released: eclib leftover-binary, LP: #{bugs['eclib']}" in (
        summary.render(result)
    )


def test_a_closed_own_bug_holds_its_key_and_is_not_closed_again(tmp_path):
    lp, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs), writer=_closing(tmp_path, lp))
    calls = len(lp.calls)

    # the leftover back in -proposed, in the same blockage
    reader = _reader(bugs, eclib_status="Fix Released", leftover_gone=False)
    store, run_id = _run(tmp_path, reader, writer=_closing(tmp_path, lp))

    # the same blockage files nothing new, and nothing is written
    assert _outcomes(store, run_id)["eclib"] == ("report-only", "own-bug-closed", bugs["eclib"])
    assert len(lp.bugs_created) == 2
    assert [c for c in lp.calls[calls:] if c[0] in ("status", "comment", "createBug")] == []
    text = summary.render(summary.load(store, run_id))
    assert "closed by a human" not in text
    assert "eclib" not in text.split("Closing own bugs")[-1].split("\n\n")[0]


def test_a_human_reopen_is_sticky_and_the_evidence_is_listed(tmp_path):
    lp, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs), writer=_closing(tmp_path, lp))
    [eclib] = [b for b in lp.bugs_created if b.id == bugs["eclib"]]
    eclib.status = "Confirmed"  # a person reopened it
    calls = len(lp.calls)

    store, run_id = _run(
        tmp_path, _reader(bugs, eclib_status="Confirmed"), writer=_closing(tmp_path, lp)
    )

    own = store.own_bug(bugs["eclib"])
    assert own.human_reopened and own.tasks[0].human_reopened
    assert [c for c in lp.calls[calls:] if c[0] in ("status", "comment")] == []
    text = summary.render(summary.load(store, run_id))
    assert "reopened by a human after pmtriage closed it: eclib leftover-binary" in text
    assert (
        "  reopened by a human, not closed again; fix evidence for Fix Released: "
        f"eclib leftover-binary, LP: #{bugs['eclib']}" in text
    )

    # sticky, and open again: the key's own bug, never a refiling
    store, run_id = _run(
        tmp_path,
        _reader(bugs, eclib_status="New", leftover_gone=False),
        writer=_closing(tmp_path, lp),
    )
    assert _outcomes(store, run_id)["eclib"] == ("covered", "own-bug", bugs["eclib"])
    store, run_id = _run(
        tmp_path, _reader(bugs, eclib_status="New"), writer=_closing(tmp_path, lp)
    )
    assert [c for c in lp.calls[calls:] if c[0] in ("status", "comment")] == []
    assert len(lp.bugs_created) == 2


def test_a_deleted_upload_is_closed_invalid_and_a_later_blockage_refers_to_it(tmp_path):
    lp, bugs = _filed(tmp_path)
    deleted = spub(
        "20260707-4",
        datetime.datetime(2026, 11, 2, 11, 12, 3, tzinfo=UTC),
        datetime.datetime(2026, 11, 18, 9, 0, tzinfo=UTC),
        "Deleted",
        removed_by="archive-admin",
        removal_comment="stuck for a year",
    )
    reader = _reader(bugs, leftover_gone=False)
    reader.sources["eclib"] = [deleted]

    store, run_id = _run(tmp_path, reader, writer=_closing(tmp_path, lp))

    [eclib] = [b for b in lp.bugs_created if b.id == bugs["eclib"]]
    assert eclib.status == "Invalid"
    assert "deleted from tenacious-proposed by ~archive-admin" in eclib.comments[-1]

    # a later upload, blocked again: a new blockage, a new bug naming the old
    later = datetime.datetime(2026, 11, 19, 9, 0, tzinfo=UTC)
    reader = _reader(bugs, eclib_status="Invalid", leftover_gone=False)
    reader.sources["eclib"] = [deleted, spub("20260707-4", later)]
    store, run_id = _run(tmp_path, reader, writer=_closing(tmp_path, lp))

    assert _outcomes(store, run_id)["eclib"][0] == "filed"
    new = lp.bugs_created[-1]
    assert new.id not in bugs.values()
    assert (
        f"an earlier one was reported as LP: #{bugs['eclib']} and closed when its upload "
        "was deleted from -proposed" in new.description
    )


def test_a_failed_read_back_records_lookup_failed_and_closes_nothing(tmp_path):
    lp, bugs = _filed(tmp_path)
    reader = _reader(bugs)
    reader.failing = {f"bug:{bugs['eclib']}"}
    calls = len(lp.calls)

    store, run_id = _run(tmp_path, reader, writer=_closing(tmp_path, lp))

    rows = {c.key.source: c for c in store.close_evaluations(run_id)}
    assert (rows["eclib"].outcome, rows["eclib"].failed_lookups) == ("lookup-failed", ["own-bug"])
    assert [c for c in lp.calls[calls:] if c[0] in ("status", "comment")] == []


def test_a_failed_evidence_read_is_lookup_failed(tmp_path):
    lp, bugs = _filed(tmp_path)
    reader = _reader(bugs)
    reader.failing = {"release:eclib"}

    store, run_id = _run(tmp_path, reader, writer=_closing(tmp_path, lp))

    rows = {c.key.source: c for c in store.close_evaluations(run_id)}
    assert (rows["eclib"].outcome, rows["eclib"].failed_lookups) == (
        "lookup-failed",
        [closing.CLOSE_EVIDENCE_LOOKUP],
    )


def test_a_condition_gone_without_evidence_stays_open_and_is_listed(tmp_path):
    """A package no longer matching, with nothing to show it was fixed (it
    left the excuses, say): the bug stays open."""
    lp, bugs = _filed(tmp_path)
    store, run_id = _run(
        tmp_path, _reader(bugs, leftover_gone=False), writer=_writer(tmp_path), packages=["brial"]
    )
    rows = {c.key.source: c for c in store.close_evaluations(run_id)}
    # a partial run checks only the bugs of the packages it evaluated
    assert set(rows) == {"brial"}
    assert rows["brial"].outcome == "still-holds"

    view = closing.RunView()  # nothing evaluated: every condition gone
    run_id = store.start_run(
        started_at=datetime.datetime(2026, 11, 30, tzinfo=UTC),
        mode="dry-run",
        excuses_generated=datetime.datetime(2026, 11, 30, tzinfo=UTC),
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )
    reader = _reader(bugs, leftover_gone=False)
    own_bugs.observe(store, reader, run_id)
    closing.check(
        store=store,
        reader=reader,
        writer=_writer(tmp_path),
        run_id=run_id,
        series="tenacious",
        view=view,
        packages=None,
        now=lambda: datetime.datetime(2026, 11, 30, tzinfo=UTC),
    )
    rows = {c.key.source: c.outcome for c in store.close_evaluations(run_id)}
    assert rows == {"brial": "condition-gone", "eclib": "condition-gone"}
    lines = summary._close_lines(summary.load(store, run_id))
    assert (
        f"  condition gone, no evidence: eclib leftover-binary, LP: #{bugs['eclib']}  "
        + (f"https://bugs.launchpad.net/bugs/{bugs['eclib']}")
        in lines
    )


@pytest.mark.parametrize("stopped, closing_tasks", [(True, 0), (False, 1)])
def test_only_a_close_made_or_a_dry_runs_would_close_skips_the_update_comment(
    tmp_path, stopped, closing_tasks
):
    """A close held back (stopped, capped, declined) leaves the task open:
    an update comment is still its due (slice 18 review)."""
    lp, bugs = _filed(tmp_path)
    writer = _closing(tmp_path, lp) if stopped else _writer(tmp_path)
    if stopped:
        open(writer.stop_path, "w").close()
    store = writer.store
    when = datetime.datetime(2026, 11, 30, tzinfo=UTC)
    run_id = store.start_run(
        started_at=when,
        mode="unattended" if stopped else "dry-run",
        excuses_generated=when,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )
    reader = _reader(bugs)
    own_bugs.observe(store, reader, run_id)

    checked = closing.check(
        store=store,
        reader=reader,
        writer=writer,
        run_id=run_id,
        series="tenacious",
        view=closing.RunView(),
        packages=["eclib"],
        now=lambda: when,
    )

    [row] = store.close_evaluations(run_id)
    assert (row.outcome, row.reason) == (
        ("would-close", "stopped") if stopped else ("would-close", "dry-run")
    )
    assert len(checked.closing) == closing_tasks


def test_a_reopened_bug_is_open_again_on_record(tmp_path):
    """A shared bug a person reopened is found as the key's open own bug
    again, for joining (slice 17 review)."""
    lp, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs), writer=_closing(tmp_path, lp))
    store, _ = _run(
        tmp_path, _reader(bugs, eclib_status="Confirmed"), writer=_closing(tmp_path, lp)
    )
    own = store.own_bug(bugs["eclib"])
    assert own.closed_at is None and own.human_reopened
    assert store.open_own_bug(own.key).bug == bugs["eclib"]


def test_a_bug_filed_in_the_run_is_not_close_checked(tmp_path):
    lp = FakeWriteLaunchpad()
    store, run_id = _run(tmp_path, live_like_reader(), writer=_closing(tmp_path, lp))
    assert len(lp.bugs_created) == 2
    assert store.close_evaluations(run_id) == []


def test_close_evidence_lookup_failures_are_counted_on_the_run(tmp_path):
    lp, bugs = _filed(tmp_path)
    reader = _reader(bugs)
    reader.failing = {"release:eclib"}
    store, run_id = _run(tmp_path, reader, writer=_closing(tmp_path, lp))
    assert summary.load(store, run_id).failed_lookups[closing.CLOSE_EVIDENCE_LOOKUP] == 1


def test_the_reason_for_an_interactive_no_is_kept_and_shown(tmp_path):
    lp, bugs = _filed(tmp_path)
    store, run_id = _run(tmp_path, _reader(bugs), writer=_writer(tmp_path))
    task = store.own_bug(bugs["brial"]).tasks[0]
    store.add_close_evaluation(
        run_id,
        task.id,
        outcome="would-close",
        reason="declined",
        status="Fix Released",
        comment="gone",
        failed_lookups=[],
        created_at=datetime.datetime(2026, 11, 30, tzinfo=UTC),
        answered="no",
        note="the binary is back",
    )
    rows = [c for c in store.close_evaluations(run_id) if c.note]
    assert [(c.answered, c.note) for c in rows] == [("no", "the binary is back")]
    assert "    reason given: the binary is back" in summary.render(summary.load(store, run_id))


def test_a_reopen_blocked_by_another_bug_is_retried_on_a_later_read(tmp_path):
    lp, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs), writer=_closing(tmp_path, lp))
    store = _writer(tmp_path).store
    eclib = store.own_bug(bugs["eclib"])
    # another own bug held the key when the person reopened it
    store._conn.execute("UPDATE own_bug SET human_reopened = 1 WHERE id = ?", (eclib.id,))
    store._conn.execute(
        "UPDATE own_bug_task SET human_reopened = 1 WHERE own_bug_id = ?", (eclib.id,)
    )
    store._conn.commit()
    assert store.own_bug(bugs["eclib"]).closed_at is not None

    store, _ = _run(
        tmp_path, _reader(bugs, eclib_status="Confirmed"), writer=_closing(tmp_path, lp)
    )

    assert store.own_bug(bugs["eclib"]).closed_at is None


def test_a_status_a_person_changed_after_pmtriage_closed_it_is_listed(tmp_path):
    lp, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs), writer=_closing(tmp_path, lp))
    store, run_id = _run(
        tmp_path, _reader(bugs, eclib_status="Won't Fix"), writer=_closing(tmp_path, lp)
    )
    text = summary.render(summary.load(store, run_id))
    assert "changed by a human (Won't Fix) after pmtriage closed it (Fix Released): eclib" in text


def test_a_failed_archive_index_is_counted_once(tmp_path):
    from pmtriage.cases.missing_from_ubuntu import ARCHIVE_INDEX_LOOKUP

    from .fakes import FakeArchive

    lp, bugs = _filed(tmp_path)
    reader = _reader(bugs)
    reader.archive = FakeArchive(failing={"amd64"})
    store, run_id = _run(tmp_path, reader, writer=_closing(tmp_path, lp))
    failed = summary.load(store, run_id).failed_lookups
    assert closing.CLOSE_EVIDENCE_LOOKUP not in failed
    assert failed.get(ARCHIVE_INDEX_LOOKUP, 0) <= 1


def test_a_dry_run_lists_would_comment_with_the_comment_for_a_changed_condition(tmp_path):
    """eclib's leftover binaries are now on two architectures, no longer
    six: a material change in the same blockage (slice 18)."""
    lp, bugs = _filed(tmp_path)
    reader = _reader(bugs, leftover_gone=False)
    reader.publications["libec14"] = [pub(a, "eclib", "20250627-1") for a in ("amd64", "arm64")]

    store, run_id = _run(tmp_path, reader, writer=_writer(tmp_path))

    text = summary.render(summary.load(store, run_id))
    assert "Update comments on own bugs: 1 changed: would comment 1" in text
    assert f"  would comment (dry-run): eclib leftover-binary, LP: #{bugs['eclib']}" in text
    assert (
        "    - architectures: now amd64, arm64 "
        "(was amd64, amd64v3, arm64, ppc64el, riscv64, s390x)" in text
    )
    assert all(b.comments == [] for b in lp.bugs_created)


def test_a_failed_build_read_holding_an_update_comment_is_counted_once(tmp_path):
    """The package's facts count the failed read on the run; the comment's
    row only names it (slice 18, second review)."""
    lp, bugs = _filed(tmp_path)
    reader = _reader(bugs, leftover_gone=False)
    reader.publications["libec14"] = [pub(a, "eclib", "20250627-1") for a in ("amd64", "arm64")]
    reader.failing = {"builds:eclib/20260707-4"}

    store, run_id = _run(tmp_path, reader, writer=_writer(tmp_path))

    [row] = store.comment_evaluations(run_id)
    assert (row.outcome, row.failed_lookups) == ("lookup-failed", ["candidate-builds"])
    assert summary.load(store, run_id).failed_lookups["candidate-builds"] == 1
    assert all(b.comments == [] for b in lp.bugs_created)


def _policy_without(tmp_path, old, new):
    """The committed policy with leftover-binary's ``old`` line replaced."""
    with open(POLICY) as f:
        text = f.read()
    start = text.index("[cases.leftover-binary]")
    at = text.index(old, start)
    path = tmp_path / "policy-variant.toml"
    path.write_text(text[:at] + new + text[at + len(old) :])
    return str(path)


@pytest.mark.parametrize(
    ("old", "new", "mapping", "outcome"),
    [
        # A row with no `file`: the record still leads to the comment.
        ('file  = { mode = "dry-run", cap = 20 }\n', "", MAPPING, "would-comment"),
        # A scoped row whose team mapping failed: a lookup-failed row.
        ('scope = "all"', 'scope = { teams = ["debcrafters-packages"] }', None, "lookup-failed"),
    ],
)
def test_an_own_bug_whose_filing_is_not_due_still_gets_its_comment_row(
    tmp_path, old, new, mapping, outcome
):
    """Backlog (slice 18 review): the precheck on the `file` kind held the
    result before the own-bug record was read, so the changed condition
    got no comment and no row."""
    lp, bugs = _filed(tmp_path)
    reader = _reader(bugs, leftover_gone=False)
    reader.publications["libec14"] = [pub(a, "eclib", "20250627-1") for a in ("amd64", "arm64")]
    writer = _writer(tmp_path, _policy_without(tmp_path, old, new), mapping=mapping)

    store, run_id = _run(tmp_path, reader, writer=writer)

    [row] = store.comment_evaluations(run_id)
    assert (row.bug, row.package, row.outcome) == (bugs["eclib"], "eclib", outcome)
    assert all(b.comments == [] for b in lp.bugs_created)
    # One failed mapping read, counted once (second review, Kimi).
    assert summary.load(store, run_id).failed_lookups.get("team-mapping", 0) == (
        1 if mapping is None else 0
    )


NO_FILE = ('file  = { mode = "dry-run", cap = 20 }\n', "")


def test_a_later_blockage_with_no_filing_due_keeps_its_policy_outcome(tmp_path):
    """Review (Kimi): an own bug from an earlier blockage, a person's close,
    is no reason to search for this one; a human bug covering it must not
    replace the row's no-policy-row."""
    lp, bugs = _filed(tmp_path)
    reader = live_like_reader(
        bugs=[
            make_bug(bugs["brial"], "brial", tags=TAGS),
            make_bug(bugs["eclib"], "eclib", tags=TAGS, status="Won't Fix"),
            make_bug(
                2199999,
                "eclib",
                tags=TAGS,
                created=datetime.datetime(2026, 11, 25, tzinfo=UTC),
            ),
        ]
    )
    reader.sources["eclib"] = [spub("20260707-4", datetime.datetime(2026, 11, 20, tzinfo=UTC))]
    writer = _writer(tmp_path, _policy_without(tmp_path, *NO_FILE))

    store, run_id = _run(tmp_path, reader, writer=writer)

    assert _outcomes(store, run_id)["eclib"] == ("report-only", "no-policy-row", None)
    assert store.comment_evaluations(run_id) == []


def test_a_task_pmtriage_closed_with_no_filing_due_keeps_its_policy_outcome(tmp_path):
    """Review (Kimi, Gemini): a task pmtriage closed gets no comment, so it
    is no reason to read the record."""
    lp, bugs = _filed(tmp_path)
    _run(tmp_path, _reader(bugs), writer=_closing(tmp_path, lp))
    reader = _reader(bugs, eclib_status="Fix Released", leftover_gone=False)
    writer = _writer(tmp_path, _policy_without(tmp_path, *NO_FILE))

    store, run_id = _run(tmp_path, reader, writer=writer)

    assert _outcomes(store, run_id)["eclib"] == ("report-only", "no-policy-row", None)
    assert store.comment_evaluations(run_id) == []


def test_a_failed_blockage_start_read_for_the_comment_is_counted(tmp_path):
    """Second review (Kimi, Gemini): the policy outcome stands, and the
    failed read is on the case row and the run's count."""
    lp, bugs = _filed(tmp_path)
    reader = _reader(bugs, leftover_gone=False)
    reader.failing = {"source:eclib"}
    writer = _writer(tmp_path, _policy_without(tmp_path, *NO_FILE))

    store, run_id = _run(tmp_path, reader, writer=writer)

    [case] = [
        c
        for c in summary.load(store, run_id).cases
        if c.source == "eclib" and c.case == "leftover-binary"
    ]
    assert (case.outcome, case.reason) == ("report-only", "no-policy-row")
    assert "source-publications" in case.failed_lookups
    assert summary.load(store, run_id).failed_lookups["source-publications"] >= 1
    assert store.comment_evaluations(run_id) == []


def test_a_newest_run_that_finds_nothing_late_checks_no_own_bug(tmp_path):
    lp, bugs = _filed(tmp_path)
    writer = _closing(tmp_path, lp)
    store = writer.store

    run_id = run.run_pipeline(
        store=store,
        reader=_reader(bugs),
        writer=writer,
        excuses_path=EXCUSES,
        newest=5,
        min_age=1000,
        now=lambda: NOW,
    )

    # A full run would close eclib (its evidence is there): this one is partial.
    assert all(b.status == "New" for b in lp.bugs_created)
    result = summary.load(store, run_id)
    assert result.partial
    assert result.packages_evaluated == 0
    assert result.launchpad_writes == 0
    assert "would close" not in summary.render(result)
    assert "still holds" not in summary.render(result)


def test_an_empty_package_selection_is_a_partial_run_of_nothing(tmp_path):
    # A direct caller's [] without --newest is the selection it says, not a
    # full run (backlog "one selection type for partial runs").
    lp, bugs = _filed(tmp_path)
    writer = _closing(tmp_path, lp)
    store = writer.store

    run_id = run.run_pipeline(
        store=store,
        reader=_reader(bugs),
        writer=writer,
        excuses_path=EXCUSES,
        packages=[],
        now=lambda: NOW,
    )

    assert all(b.status == "New" for b in lp.bugs_created)
    result = summary.load(store, run_id)
    assert result.partial
    assert result.packages_evaluated == 0
    assert "would close" not in summary.render(result)
