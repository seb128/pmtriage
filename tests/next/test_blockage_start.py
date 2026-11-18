"""Blockage start (ticket 04, GLOSSARY.md), from -proposed source publications
in every series: the start of the last unbroken stretch in which -proposed
held a version newer than the release pocket (decided 2026-11-18)."""

import datetime

from pmtriage.dedupe import blockage_start
from pmtriage.lp_read import SourcePublication

UTC = datetime.timezone.utc


def day(n, month=10):
    return datetime.datetime(2026, month, n, 12, 0, tzinfo=UTC)


def spub(version, created, ended=None, status=None, series="tenacious"):
    return SourcePublication(
        series=series,
        version=version,
        status=status or ("Published" if ended is None else "Superseded"),
        created=created,
        ended=ended,
    )


def test_first_upload_newer_than_the_release_pocket_starts_the_blockage():
    pubs = [
        spub("1.0-3", day(20)),
        spub("1.0-2", day(10), ended=day(20)),
        spub("1.0-1", day(1), ended=day(5), status="Deleted"),  # migrated: now in release
    ]
    assert blockage_start(pubs, release_version="1.0-1") == day(10)


def test_a_new_package_starts_at_its_first_upload():
    pubs = [spub("0.2-1", day(15)), spub("0.1-1", day(5), ended=day(15))]
    assert blockage_start(pubs, release_version=None) == day(5)


def test_a_series_opening_copy_does_not_restart_the_blockage():
    # The copy into the new series overlaps the original in the old one.
    pubs = [
        spub("1.0-3", day(20)),
        spub("1.0-2", day(15), ended=day(20)),  # copied when tenacious opened
        spub("1.0-2", day(1), ended=day(19), status="Deleted", series="stonking"),
    ]
    assert blockage_start(pubs, release_version="1.0-1") == day(1)


def test_a_deletion_with_nothing_newer_ends_the_blockage():
    pubs = [
        spub("1.0-4", day(25)),
        spub("1.0-3", day(10), ended=day(20), status="Deleted"),
    ]
    assert blockage_start(pubs, release_version="1.0-1") == day(25)


def test_a_deletion_while_a_newer_upload_is_present_keeps_the_blockage():
    pubs = [
        spub("1.0-3", day(15)),
        spub("1.0-2", day(10), ended=day(20), status="Deleted"),
    ]
    assert blockage_start(pubs, release_version="1.0-1") == day(10)


def test_a_deleted_newer_upload_leaves_the_older_published_one_blocking():
    pubs = [
        spub("1.0-2", day(10)),
        spub("1.0-3", day(15), ended=day(16), status="Deleted"),
    ]
    assert blockage_start(pubs, release_version="1.0-1") == day(10)


def test_an_earlier_superseded_upload_later_marked_deleted_keeps_the_blockage():
    pubs = [
        spub("1.0-3", day(20)),
        spub("1.0-2", day(10), ended=day(20), status="Deleted"),
    ]
    assert blockage_start(pubs, release_version="1.0-1") == day(10)


def test_no_active_upload_newer_than_release_has_no_blockage_start():
    assert blockage_start([spub("1.0-1", day(1))], release_version="1.0-1") is None
    assert blockage_start([], release_version="1.0-1") is None
    ended = [spub("1.0-2", day(1), ended=day(2), status="Deleted")]
    assert blockage_start(ended, release_version="1.0-1") is None


def test_versions_are_compared_as_debian_versions():
    # As strings "1.0-10" < "1.0-9"; as Debian versions it is newer than 1.0-9.
    pubs = [spub("1.0-10", day(20)), spub("1.0-9", day(10), ended=day(20))]
    assert blockage_start(pubs, release_version="1.0-9") == day(20)
