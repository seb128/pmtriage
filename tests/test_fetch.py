import errno
import http.client
import lzma
import urllib.error

import pytest

from pmtriage import excuses, fetch


def _http_error(code):
    return urllib.error.HTTPError("https://example.invalid/x", code, "status", {}, None)


class Flaky:
    """Raises the given errors in turn, then returns ``"ok"``."""

    def __init__(self, *errors):
        self.errors = list(errors)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


def test_succeeds_on_a_later_attempt_after_a_timeout():
    sleeps = []
    action = Flaky(TimeoutError("timed out"))
    assert fetch.retrying(action, what="x", sleep=sleeps.append) == "ok"
    assert action.calls == 2
    assert sleeps == [5]


def test_gives_up_after_three_attempts_with_growing_waits():
    sleeps = []
    action = Flaky(*(ConnectionResetError("reset") for _ in range(3)))
    with pytest.raises(fetch.FetchError, match="could not download the excuses after 3 attempts"):
        fetch.retrying(action, what="the excuses", sleep=sleeps.append)
    assert action.calls == 3
    assert sleeps == [5, 10]


def test_a_client_error_is_not_retried():
    action = Flaky(_http_error(404))
    with pytest.raises(fetch.FetchError, match="404"):
        fetch.retrying(action, what="x", sleep=lambda s: None)
    assert action.calls == 1


@pytest.mark.parametrize("code", [503, 429])
def test_server_errors_and_rate_limits_are_retried(code):
    action = Flaky(_http_error(code))
    assert fetch.retrying(action, what="x", sleep=lambda s: None) == "ok"


def test_a_truncated_stream_is_retried():
    action = Flaky(EOFError("Compressed file ended before the end-of-stream marker"))
    assert fetch.retrying(action, what="x", sleep=lambda s: None) == "ok"


def test_download_decompresses_into_place(tmp_path):
    src = tmp_path / "update_excuses.yaml.xz"
    src.write_bytes(lzma.compress(b"generated-date: 2026-11-17\nsources: []\n"))
    dest = tmp_path / "state" / "update_excuses.yaml"

    excuses.download(str(dest), url=src.as_uri())

    assert dest.read_bytes() == b"generated-date: 2026-11-17\nsources: []\n"
    assert not (tmp_path / "state" / "update_excuses.yaml.tmp").exists()


def test_download_of_a_missing_file_is_a_fetch_error(tmp_path):
    missing = (tmp_path / "nothing.xz").as_uri()
    with pytest.raises(fetch.FetchError, match="the excuses"):
        excuses.download(str(tmp_path / "out.yaml"), url=missing, sleep=lambda s: None)


def test_a_connection_dropped_mid_body_is_retried():
    action = Flaky(http.client.IncompleteRead(b"partial", 1000))
    assert fetch.retrying(action, what="x", sleep=lambda s: None) == "ok"
    assert action.calls == 2


def test_corrupt_compressed_data_is_a_fetch_error_without_retry():
    action = Flaky(lzma.LZMAError("Corrupt input data"))
    with pytest.raises(fetch.FetchError, match="Corrupt input data"):
        fetch.retrying(action, what="x", sleep=lambda s: None)
    assert action.calls == 1


@pytest.mark.parametrize(
    "error",
    [OSError(errno.ENOSPC, "No space left on device"), PermissionError("denied")],
    ids=["disk-full", "permission"],
)
def test_a_local_error_is_not_retried(error):
    action = Flaky(error)
    with pytest.raises(fetch.FetchError):
        fetch.retrying(action, what="x", sleep=lambda s: pytest.fail("slept"))
    assert action.calls == 1


def test_a_failed_download_leaves_no_temporary_file(tmp_path):
    src = tmp_path / "corrupt.xz"
    src.write_bytes(b"not xz at all")
    state = tmp_path / "state"

    with pytest.raises(fetch.FetchError):
        excuses.download(str(state / "update_excuses.yaml"), url=src.as_uri())

    assert list(state.iterdir()) == []
