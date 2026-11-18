"""Blockage start (ticket 04, GLOSSARY.md), from -proposed source publications."""

import datetime

from pmtriage.dedupe import blockage_start
from pmtriage.lp_read import SourcePublication

UTC = datetime.timezone.utc


def day(n):
    return datetime.datetime(2026, 10, n, 12, 0, tzinfo=UTC)


def spub(version, created, status="Superseded"):
    return SourcePublication(version=version, status=status, created=created)


def test_first_upload_newer_than_the_release_pocket_starts_the_blockage():
    pubs = [
        spub("1.0-3", day(20), "Published"),
        spub("1.0-2", day(10)),
        spub("1.0-1", day(1)),  # the version now in release: an earlier blockage
    ]
    assert blockage_start(pubs, release_version="1.0-1") == day(10)


def test_a_new_package_starts_at_its_first_upload():
    pubs = [spub("0.2-1", day(15), "Published"), spub("0.1-1", day(5))]
    assert blockage_start(pubs, release_version=None) == day(5)


def test_a_deletion_ends_a_blockage_and_a_later_upload_starts_a_new_one():
    pubs = [
        spub("1.0-4", day(25), "Published"),
        spub("1.0-3", day(20), "Deleted"),
        spub("1.0-2", day(10)),
    ]
    assert blockage_start(pubs, release_version="1.0-1") == day(25)


def test_no_upload_newer_than_release_has_no_blockage_start():
    assert blockage_start([spub("1.0-1", day(1))], release_version="1.0-1") is None
    assert blockage_start([], release_version="1.0-1") is None


def test_versions_are_compared_as_debian_versions():
    pubs = [spub("1.0-10", day(20), "Published"), spub("1.0-9", day(10))]
    assert blockage_start(pubs, release_version="1.0-8") == day(10)
