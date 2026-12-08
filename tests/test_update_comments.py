"""Update comments on pmtriage's own bugs (ticket 04, amended 2026-11-13;
slice 18): a material change in the same blockage (a new version, a
changed architecture set) is commented on the first run that sees it,
with no wait, once builds have finished; once per change."""

import datetime

import pytest

from pmtriage import update_comments
from pmtriage.builds import BuildFacts, BuildsReadFailed
from pmtriage.fix_evidence import Result, RunView

from .fakes import FakeWriteLaunchpad, build, package_facts
from .test_writer_close import OWN
from .test_writer_filing import NOW, START, _condition
from .test_writer_update_comment import NEWER, _filed

TAGS = ["tenacious", "update-excuse", "nbs", "leftover-binary"]


def _next_run(store, status="New", tags=TAGS, management_ended=False):
    """The next run, with the own bug read back as ``status``."""
    run_id = store.start_run(
        started_at=NOW,
        mode="unattended",
        excuses_generated=NOW,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=False,
    )
    own = store.own_bug(OWN)
    store.add_observation(
        run_id,
        own.id,
        read_failed=False,
        statuses={"hello": status},
        tags=tags,
        management_ended=management_ended,
    )
    return run_id


def _view(condition=NEWER, states=("Successfully built",), reason="own-bug", bug=OWN, start=START):
    """This run's view of hello: its builds, and the case result the
    record held for the own bug."""
    view = RunView()
    view.facts["hello"] = package_facts(
        "hello",
        new_version=condition.new_version,
        builds=BuildFacts(
            candidate=[build(f"arch{i}", s) for i, s in enumerate(states)],
            release=None,
            missing=[],
        ),
    )
    outcome = "covered" if reason == "own-bug" else "report-only"
    result = Result(outcome, reason, None, condition, bug=bug, blockage_start=start)
    view.add("hello", "leftover-binary", result)
    return view


def _check(writer, store, run_id, view, packages=None):
    return update_comments.check(
        store=store,
        writer=writer,
        run_id=run_id,
        series="tenacious",
        view=view,
        packages=packages,
        now=lambda: NOW,
    )


def _rows(store, run_id):
    return [
        (r.bug, r.package, r.outcome, r.reason, r.human_closed)
        for r in store.comment_evaluations(run_id)
    ]


def test_a_new_version_in_the_same_blockage_is_commented(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)

    checked = _check(writer, store, run_id, _view())

    assert checked.written == 1
    [comment] = lp.all_bugs[0].comments
    assert "hello 2.1-1" in comment
    assert "version: now 2.1-1 (was 2.0-1)" in comment
    assert _rows(store, run_id) == [(OWN, "hello", "commented", None, False)]
    assert store.comment_evaluations(run_id)[0].comment == comment


def test_a_partial_run_that_selected_nothing_comments_nothing(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)

    checked = _check(writer, store, run_id, _view(), packages=[])

    assert checked.written == 0
    assert lp.all_bugs[0].comments == []
    assert _rows(store, run_id) == []


def test_an_unchanged_condition_is_not_commented(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)

    checked = _check(writer, store, run_id, _view(condition=_condition()))

    assert checked.written == 0
    assert lp.all_bugs[0].comments == []
    assert _rows(store, run_id) == []


def test_each_change_is_commented_once(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    _check(writer, store, _next_run(store), _view())
    # the same condition again: said already
    again = _next_run(store)
    _check(writer, store, again, _view())
    assert _rows(store, again) == []
    # then the architecture set changes
    arm64 = NEWER.model_copy(
        update={
            "leftovers": [
                lo.model_copy(update={"architectures": ["amd64", "arm64"]})
                for lo in NEWER.leftovers
            ]
        }
    )
    third = _next_run(store)
    _check(writer, store, third, _view(condition=arm64))

    comments = lp.all_bugs[0].comments
    assert len(comments) == 2
    assert "architectures: now amd64, arm64 (was amd64)" in comments[1]
    assert "version:" not in comments[1]


@pytest.mark.parametrize("age", [0.0, 3.1, 90.0])
def test_a_change_is_commented_with_no_wait(tmp_path, age):
    """The row's 3-day wait is for filing only (ticket 04, amended 2026-11-13)."""
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)
    view = _view()
    view.facts["hello"] = view.facts["hello"].model_copy(update={"current_age": age})

    assert _check(writer, store, run_id, view).written == 1


@pytest.mark.parametrize("state", ["Needs building", "Currently building", "Uploading build"])
def test_a_new_upload_with_builds_not_finished_comments_nothing_until_they_finish(tmp_path, state):
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)

    checked = _check(writer, store, run_id, _view(states=("Successfully built", state)))

    assert checked.written == 0
    assert lp.all_bugs[0].comments == []
    assert _rows(store, run_id) == [(OWN, "hello", "report-only", "builds-pending", False)]
    # finished: commented on the next run
    later = _next_run(store)
    assert _check(writer, store, later, _view(states=("Successfully built",) * 2)).written == 1


def test_a_build_pending_in_an_older_series_does_not_hold_the_comment(tmp_path):
    """The record that counts on an architecture is the newest series' one."""
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)
    view = _view()
    view.facts["hello"] = view.facts["hello"].model_copy(
        update={
            "builds": BuildFacts(
                candidate=[
                    build("amd64", "Successfully built", series="tenacious"),
                    build("amd64", "Needs building", series="steadfast"),
                ],
                release=None,
                missing=[],
            )
        }
    )

    assert _check(writer, store, run_id, view).written == 1


def test_builds_not_read_are_a_failed_lookup_not_finished_builds(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)
    view = _view()
    view.facts["hello"] = view.facts["hello"].model_copy(
        update={"builds": BuildsReadFailed(failed_lookup="candidate-builds")}
    )

    checked = _check(writer, store, run_id, view)

    # on the comment's row only: the package's facts count it on the run
    assert (checked.written, checked.failed_lookups) == (0, [])
    assert lp.all_bugs[0].comments == []
    assert _rows(store, run_id) == [(OWN, "hello", "lookup-failed", None, False)]
    assert store.comment_evaluations(run_id)[0].failed_lookups == ["candidate-builds"]


def test_a_retry_in_progress_is_not_a_change(tmp_path):
    """FTBFS on armhf and arm64, arm64 retried: the set read this run lacks
    arm64 only because its retry has not finished."""
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)
    fewer = _condition().model_copy(
        update={
            "leftovers": [
                lo.model_copy(update={"architectures": []}) for lo in _condition().leftovers
            ]
        }
    )

    view = _view(condition=fewer, states=("Failed to build", "Needs building"))
    _check(writer, store, run_id, view)

    assert lp.all_bugs[0].comments == []


def test_a_task_a_person_closed_gets_the_comment_and_is_flagged(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    lp.all_bugs[0].status = "Fix Released"
    run_id = _next_run(store, status="Fix Released")

    checked = _check(writer, store, run_id, _view(reason="human-closed"))

    assert checked.written == 1
    bug = lp.all_bugs[0]
    assert bug.status == "Fix Released"
    assert "This task was closed, but the problem is still there" in bug.comments[0]
    assert _rows(store, run_id) == [(OWN, "hello", "commented", None, True)]


def test_a_bug_whose_case_tag_was_removed_gets_nothing(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    own = store.own_bug(OWN)
    store.end_management(own.id)
    run_id = _next_run(store, tags=TAGS[:-1], management_ended=True)

    assert _check(writer, store, run_id, _view()).written == 0
    assert lp.all_bugs[0].comments == []
    assert _rows(store, run_id) == []


def test_a_dry_run_records_would_comment_with_its_text_and_says_it_again(tmp_path):
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp, own="dry-run")
    first = _next_run(store)
    _check(writer, store, first, _view())
    second = _next_run(store)
    _check(writer, store, second, _view())

    assert lp.all_bugs[0].comments == []
    for run_id in (first, second):
        [row] = store.comment_evaluations(run_id)
        assert (row.outcome, row.reason) == ("would-comment", "dry-run")
        assert "version: now 2.1-1 (was 2.0-1)" in row.comment


def test_a_result_held_for_another_bug_is_not_this_bugs_condition(tmp_path):
    """A new blockage is a new key: its result names no own bug, or another."""
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)
    assert _check(writer, store, run_id, _view(bug=None)).written == 0
    assert _rows(store, run_id) == []


def test_a_result_of_another_blockage_is_not_this_bugs_condition(tmp_path):
    """A shared or declined key holds its bug across blockages: a later
    blockage's condition is not a change in the one the bug was filed for
    (slice 18 review)."""
    lp = FakeWriteLaunchpad()
    writer, store, _ = _filed(tmp_path, lp)
    run_id = _next_run(store)
    later = _view(start=START + datetime.timedelta(days=40))
    assert _check(writer, store, run_id, later).written == 0
    assert _rows(store, run_id) == []
