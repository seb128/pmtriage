"""Blockage start (ticket 04, GLOSSARY.md), from -proposed source publications
in every series: the start of the last unbroken stretch in which -proposed
held a version newer than the release pocket (decided 2026-11-18)."""

import datetime

import pytest

from pmtriage.dedupe import blockage_start
from pmtriage.lp_read import SourcePublication

UTC = datetime.timezone.utc


def day(n, month=10):
    return datetime.datetime(2026, month, n, 12, 0, tzinfo=UTC)


#: When each series was released; the development series has no date.
RELEASED = {"tenacious": None, "stonking": day(9), "questing": day(1, 4)}


def spub(version, created, ended=None, status=None, series="tenacious"):
    return SourcePublication(
        series=series,
        version=version,
        status=status or ("Published" if ended is None else "Superseded"),
        created=created,
        ended=ended,
    )


def start(pubs, release_version="1.0-1"):
    return blockage_start(pubs, release_version, devel_series="tenacious", released=RELEASED)


def test_first_upload_newer_than_the_release_pocket_starts_the_blockage():
    pubs = [
        spub("1.0-3", day(20)),
        spub("1.0-2", day(10), ended=day(20)),
        spub("1.0-1", day(1), ended=day(5), status="Deleted"),  # migrated: now in release
    ]
    assert start(pubs) == day(10)


def test_a_new_package_starts_at_its_first_upload():
    pubs = [spub("0.2-1", day(15)), spub("0.1-1", day(5), ended=day(15))]
    assert start(pubs, release_version=None) == day(5)


def test_a_series_opening_copy_does_not_restart_the_blockage():
    # The copy into the new series overlaps the original in the old one,
    # which was uploaded while the old series was in development.
    pubs = [
        spub("1.0-3", day(20)),
        spub("1.0-2", day(15), ended=day(20)),  # copied when tenacious opened
        spub("1.0-2", day(1), ended=day(19), status="Deleted", series="stonking"),
    ]
    assert start(pubs) == day(1)


def test_an_upload_to_a_released_series_is_an_sru_and_does_not_count():
    pubs = [
        spub("1.0-3", day(20)),
        spub("1.0-2ubuntu0.1", day(2, 6), series="questing"),  # SRU, still in -proposed
    ]
    assert start(pubs, release_version=None) == day(20)


def test_no_active_upload_in_the_development_series_has_no_blockage_start():
    # Deleted from tenacious-proposed; an old-series leftover is still active.
    pubs = [
        spub("1.0-3", day(15), ended=day(20), status="Deleted"),
        spub("1.0-3", day(1), series="stonking"),
    ]
    assert start(pubs) is None


def test_a_deletion_with_nothing_newer_ends_the_blockage():
    pubs = [
        spub("1.0-4", day(25)),
        spub("1.0-3", day(10), ended=day(20), status="Deleted"),
    ]
    assert start(pubs) == day(25)


def test_a_deletion_while_a_newer_upload_is_present_keeps_the_blockage():
    pubs = [
        spub("1.0-3", day(15)),
        spub("1.0-2", day(10), ended=day(20), status="Deleted"),
    ]
    assert start(pubs) == day(10)


def test_a_deleted_newer_upload_leaves_the_older_published_one_blocking():
    pubs = [
        spub("1.0-2", day(10)),
        spub("1.0-3", day(15), ended=day(16), status="Deleted"),
    ]
    assert start(pubs) == day(10)


def test_an_earlier_superseded_upload_later_marked_deleted_keeps_the_blockage():
    pubs = [
        spub("1.0-3", day(20)),
        spub("1.0-2", day(10), ended=day(20), status="Deleted"),
    ]
    assert start(pubs) == day(10)


def test_an_unknown_end_date_does_not_make_a_gap():
    # Superseded, but Launchpad gave no end date: it is not taken to have
    # ended at once, which would start a new blockage at 1.0-4.
    pubs = [
        spub("1.0-4", day(25)),
        spub("1.0-3", day(10), status="Superseded"),
    ]
    assert start(pubs) == day(10)


def test_equal_creation_times_do_not_break_the_order():
    pubs = [spub("1.0-3", day(10)), spub("1.0-2", day(10), ended=day(12))]
    assert start(pubs) == day(10)


def test_no_active_upload_newer_than_release_has_no_blockage_start():
    assert start([spub("1.0-1", day(1))]) is None
    assert start([]) is None
    assert start([spub("1.0-2", day(1), ended=day(2), status="Deleted")]) is None


def test_versions_are_compared_as_debian_versions():
    # As strings "1.0-10" < "1.0-9"; as Debian versions it is newer than 1.0-9.
    pubs = [spub("1.0-10", day(20)), spub("1.0-9", day(10), ended=day(20))]
    assert start(pubs, release_version="1.0-9") == day(20)


def test_a_series_missing_from_the_release_dates_is_refused():
    with pytest.raises(KeyError):
        start([spub("1.0-2", day(1), series="unknown")])


def test_an_old_series_leftover_does_not_bridge_a_deletion_in_development():
    # stonking's pre-release upload was never cleaned up; in tenacious the
    # blockage was deleted, then a new upload arrived: a new blockage.
    pubs = [
        spub("1.0-2", day(1), series="stonking"),  # still Published
        spub("1.0-2", day(15, 10), ended=day(18), status="Deleted"),
        spub("1.0-3", day(25)),
    ]
    assert start(pubs) == day(25)


def test_an_old_series_leftover_still_carries_the_blockage_to_its_copy():
    pubs = [
        spub("1.0-2", day(1), series="stonking"),  # still Published
        spub("1.0-2", day(15)),  # the copy when tenacious opened
    ]
    assert start(pubs) == day(1)


def test_an_unknown_end_bridges_to_the_next_upload_whatever_the_order_of_equals():
    unknown = spub("1.0-2", day(10), status="Superseded")
    ended = spub("1.0-2", day(10), ended=day(11), status="Deleted", series="stonking")
    later = spub("1.0-3", day(20))
    assert start([unknown, ended, later]) == day(10)
    assert start([ended, unknown, later]) == day(10)
