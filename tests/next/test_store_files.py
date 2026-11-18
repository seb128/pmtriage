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


def test_storing_the_right_bytes_again_repairs_a_corrupted_file(tmp_path):
    store = Store.open(str(tmp_path))
    digest = store.put_file(b"original")
    (tmp_path / "files" / digest).write_bytes(b"tampered")
    assert store.put_file(b"original") == digest
    assert store.read_file(digest) == b"original"


@pytest.mark.parametrize("bad", ["../pmtriage.db", "/etc/passwd", "ABC", "0" * 63, "g" * 64, ""])
def test_a_name_that_is_not_a_sha256_is_refused_before_any_read(tmp_path, bad):
    store = Store.open(str(tmp_path))
    with pytest.raises(StoreError, match="not a SHA-256"):
        store.read_file(bad)


def test_put_file_syncs_the_directory_after_publishing(tmp_path, monkeypatch):
    import os

    synced = []
    real_fsync = os.fsync

    def fsync(fd):
        synced.append(os.readlink(f"/proc/self/fd/{fd}"))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    Store.open(str(tmp_path)).put_file(b"data")
    assert synced[-1] == str(tmp_path / "files")


def _dir_fsyncs(monkeypatch, fail_once=None):
    """Record directory syncs; the first sync of directory ``fail_once``
    (a path) fails with EIO."""
    import os

    synced = []
    real_fsync = os.fsync
    pending = {str(fail_once)} if fail_once is not None else set()

    def fsync(fd):
        target = os.readlink(f"/proc/self/fd/{fd}")
        if os.path.isdir(target):
            if target in pending:
                pending.discard(target)
                raise OSError(5, "Input/output error")
            synced.append(target)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    return synced


def test_a_retry_after_a_failed_files_sync_syncs_files_again(tmp_path, monkeypatch):
    """The sync after the rename fails: the file is already visible under its
    name, and the retry must still sync files/ before returning the hash."""
    store = Store.open(str(tmp_path))
    files = tmp_path / "files"
    synced = _dir_fsyncs(monkeypatch, fail_once=files)
    with pytest.raises(StoreError, match="Input/output error"):
        store.put_file(b"data")
    digest = hashlib.sha256(b"data").hexdigest()
    assert (files / digest).read_bytes() == b"data"
    assert synced == [str(tmp_path)]

    assert store.put_file(b"data") == digest
    assert synced == [str(tmp_path), str(files)]


def test_creating_the_files_directory_syncs_its_parent(tmp_path, monkeypatch):
    store = Store.open(str(tmp_path))
    synced = _dir_fsyncs(monkeypatch)
    store.put_file(b"data")
    assert str(tmp_path) in synced
    assert synced[-1] == str(tmp_path / "files")


def test_a_retry_after_a_failed_parent_sync_on_first_put_syncs_the_parent(tmp_path, monkeypatch):
    store = Store.open(str(tmp_path))
    assert not (tmp_path / "files").exists()
    synced = _dir_fsyncs(monkeypatch, fail_once=tmp_path)  # the parent sync fails
    with pytest.raises(StoreError, match="Input/output error"):
        store.put_file(b"data")
    assert (tmp_path / "files").is_dir()
    store.put_file(b"data")
    assert synced == [str(tmp_path), str(tmp_path / "files")]


def test_a_new_store_object_syncs_the_parent_once_more(tmp_path, monkeypatch):
    Store.open(str(tmp_path)).put_file(b"one")
    synced = _dir_fsyncs(monkeypatch)
    store = Store.open(str(tmp_path))
    store.put_file(b"two")
    store.put_file(b"three")
    assert synced.count(str(tmp_path)) == 1


def test_a_new_nested_state_dir_is_durable_after_a_failed_then_retried_open(tmp_path, monkeypatch):
    state = tmp_path / "a" / "b" / "state"
    synced = _dir_fsyncs(monkeypatch, fail_once=tmp_path / "a")
    with pytest.raises(StoreError, match="Input/output error"):
        Store.open(str(state))
    assert state.is_dir()
    Store.open(str(state)).close()
    for parent in (state.parent, tmp_path / "a", tmp_path):
        assert str(parent) in synced
