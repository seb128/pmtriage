"""Large inputs live beside the database as files named by content hash (ticket 03)."""

import hashlib

import pytest

from pmtriage.store import Store, StoreError


def test_a_file_is_stored_under_its_hash_once(tmp_path):
    store = Store.open(str(tmp_path))
    data = b"Fail-Stage: build\n"
    digest = store.put_file(data)
    assert digest == hashlib.sha256(data).hexdigest()
    assert (tmp_path / "files" / digest).read_bytes() == data
    assert store.put_file(data) == digest
    assert len(list((tmp_path / "files").iterdir())) == 1
    assert store.read_file(digest) == data


def test_a_file_whose_content_no_longer_matches_its_name_is_refused(tmp_path):
    store = Store.open(str(tmp_path))
    digest = store.put_file(b"original")
    (tmp_path / "files" / digest).write_bytes(b"tampered")
    with pytest.raises(StoreError, match="does not match"):
        store.read_file(digest)


def test_a_missing_file_is_a_store_error(tmp_path):
    store = Store.open(str(tmp_path))
    with pytest.raises(StoreError, match="no file"):
        store.read_file("0" * 64)
