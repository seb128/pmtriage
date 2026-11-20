"""FTBFS through the pipeline (slice 10): the team scope, the 24h wait on
``current-age``, the assignment in the summary, and the own-bug key over
versions."""

import datetime
import os

from pmtriage import run, summary, teams
from pmtriage.lp_read import Upload

from .conftest import FIXTURES
from .fakes import FakeReader, build, spub
from .test_pipeline import NOW, _writer

EXCUSES = os.path.join(FIXTURES, "excuses_ftbfs.yaml")
OLD, NEW = "0.3.0-1build1", "0.4.0-1"
SOURCES = ["fontpens", "edge", "young", "othertool", "loner"]
UPLOADED = datetime.datetime(2026, 11, 3, tzinfo=datetime.timezone.utc)
MAPPING = teams.TeamMapping(
    teams={
        "debcrafters-packages": ["fontpens", "edge", "young"],
        "desktop-packages": ["fontpens", "othertool"],
        "unsubscribed": ["loner"],
    }
)


def _reader():
    return FakeReader(
        sources={s: [spub(NEW, UPLOADED)] for s in SOURCES},
        builds={
            **{(s, NEW): [build("amd64", "Failed to build", version=NEW)] for s in SOURCES},
            **{(s, OLD): [build("amd64", "Successfully built", version=OLD)] for s in SOURCES},
        },
        uploads={
            ("fontpens", NEW): Upload(kind="sync", author="jbicha", sponsor=None),
            ("edge", NEW): Upload(kind="upload", author="peb", sponsor="nadzeya"),
        },
    )


def _run(tmp_path, reader=None):
    writer = _writer(tmp_path, mapping=MAPPING)
    run_id = run.run_pipeline(
        store=writer.store,
        reader=reader or _reader(),
        writer=writer,
        excuses_path=EXCUSES,
        now=lambda: NOW,
    )
    return writer.store, run_id


def _outcomes(store, run_id):
    return {
        c.source: (c.outcome, c.reason)
        for c in summary.load(store, run_id).cases
        if c.case == "ftbfs"
    }


def test_debcrafters_matches_past_the_wait_would_file_and_the_others_say_why_not(tmp_path):
    store, run_id = _run(tmp_path)
    assert _outcomes(store, run_id) == {
        "fontpens": ("would-file", "dry-run"),  # also another team's: in scope
        "edge": ("would-file", "dry-run"),  # current-age 1.0, the wait is 24h
        "young": ("report-only", "waiting"),
        "othertool": ("report-only", "out-of-scope"),
        "loner": ("report-only", "out-of-scope"),  # unsubscribed is not a team
    }


def test_the_summary_shows_who_the_bug_would_be_assigned_to(tmp_path):
    store, run_id = _run(tmp_path)
    text = summary.render(summary.load(store, run_id))
    assert "ftbfs: 5 matched" in text
    assert "title: fontpens 0.4.0-1 FTBFS" in text
    assert "assignee: jbicha" in text
    assert "assignee: peb" in text
    assert "subscribers: nadzeya" in text


def test_a_newer_version_in_the_same_blockage_files_nothing_new(tmp_path):
    # Ticket 04: the key is (source, case, blockage start), not the version.
    from pmtriage.cases.ftbfs import FailedArchitecture, FtbfsCondition
    from pmtriage.proposals import FileBugProposal
    from pmtriage.store import OwnBugKey

    from .fakes import make_bug, task_link

    writer = _writer(tmp_path, mapping=MAPPING)
    store = writer.store
    earlier = store.start_run(
        started_at=NOW,
        mode="interactive",
        excuses_generated=NOW,
        devel_series="tenacious",
        pipeline_commit="test",
        config_hash="x",
        partial=True,
    )
    intent = store.add_filing_intent(
        earlier,
        OwnBugKey("fontpens", "ftbfs", UPLOADED),
        proposal=FileBugProposal(
            target="ubuntu/+source/fontpens",
            title="fontpens 0.4.0-0 FTBFS",
            body="body",
            tags=["tenacious", "update-excuse", "ftbfs"],
            subscribers=[],
        ),
        filed_version="0.4.0-0",
        condition=FtbfsCondition(
            new_version="0.4.0-0",
            kind="regression",
            failed=[FailedArchitecture(architecture="amd64", build_log_url="u", log=None)],
        ),
        created_at=NOW,
    )
    store.set_intent_bug(intent, 3000123)
    store.finish_filing(
        intent, task_link=task_link(3000123, "ubuntu/+source/fontpens"), finished_at=NOW
    )
    reader = _reader()
    reader.bugs[3000123] = make_bug(3000123, "fontpens", tags=["ftbfs"], created=UPLOADED)

    run_id = run.run_pipeline(
        store=store, reader=reader, writer=writer, excuses_path=EXCUSES, now=lambda: NOW
    )

    [fontpens] = [
        c
        for c in summary.load(store, run_id).cases
        if c.case == "ftbfs" and c.source == "fontpens"
    ]
    assert (fontpens.outcome, fontpens.reason, fontpens.bug) == ("covered", "own-bug", 3000123)
