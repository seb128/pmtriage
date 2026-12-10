"""A build log's text never held whole: each line cut at ``MAX_LINE`` bytes
while the log is uncompressed (journal #40: run 76 killed for memory by
qlogo's 2 GB line on ppc64el)."""

import gzip
import tracemalloc

import pytest

from pmtriage import buildlog

from .test_lp_read_logs import LOG_URL, log_reader

FOOTER = b"Fail-Stage: build\nE: Build failure (dpkg-buildpackage died)\n"


def test_a_normal_log_reads_as_it_was():
    log = b"".join(f"line {i}: {'x' * (i % 300)}\n".encode() for i in range(5000)) + FOOTER
    assert buildlog.text(gzip.compress(log)) == log
    assert buildlog.text(log) == log


def test_a_long_line_keeps_its_start_and_says_what_was_cut():
    long = b"> ?" + b" " * (buildlog.MAX_LINE * 3)
    log = b"before\n" + long + b"\n" + FOOTER

    lines = buildlog.text(gzip.compress(log)).split(b"\n")

    assert lines[0] == b"before"
    kept = buildlog.MAX_LINE
    cut = len(long) - kept
    assert (
        lines[1] == long[:kept] + f" [pmtriage: {cut} more bytes of this line left out]".encode()
    )
    assert lines[2:] == FOOTER.split(b"\n")  # same line numbers after it


def test_a_flood_of_carriage_returns_is_one_line_cut_too():
    log = b"progress" + b"\r50%" * buildlog.MAX_LINE + b"\n" + FOOTER

    lines = buildlog.text(log).split(b"\n")

    assert len(lines[0]) < buildlog.MAX_LINE + 100
    assert lines[1:] == FOOTER.split(b"\n")


def test_a_last_line_without_newline_is_cut_too():
    text = buildlog.text(b"x" * (buildlog.MAX_LINE + 5))
    assert text.endswith(b" [pmtriage: 5 more bytes of this line left out]")


def test_a_runaway_line_never_sits_in_memory_whole():
    # 64 MB of spaces compress to 64 KB; the text read back is about one line.
    huge = 64 * 1024 * 1024
    data = gzip.compress(b"start\n> ?" + b" " * huge + b"\n" + FOOTER, compresslevel=1)

    tracemalloc.start()
    try:
        text = buildlog.text(data)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert text.endswith(FOOTER)
    assert peak < 16 * 1024 * 1024


def test_several_gzip_members_are_read_as_gzip_decompress_reads_them():
    data = gzip.compress(b"one\n") + gzip.compress(b"two\n") + b"\x00" * 8
    assert buildlog.text(data) == gzip.decompress(data) == b"one\ntwo\n"


def test_a_stream_cut_short_is_eof():
    with pytest.raises(EOFError):
        buildlog.text(gzip.compress(FOOTER * 100)[:-6])
    with pytest.raises(EOFError):
        buildlog.text(gzip.compress(FOOTER * 100)[:40])


def test_a_log_too_large_even_cut_is_refused_without_another_download(monkeypatch):
    monkeypatch.setattr(buildlog, "MAX_TEXT", 1000)
    downloaded = []

    def download(url):
        downloaded.append(url)
        return gzip.compress(FOOTER * 100)

    from pmtriage.lp_read import LookupFailedError

    with pytest.raises(LookupFailedError, match="build log too large"):
        log_reader(download).build_log(LOG_URL)
    assert downloaded == [LOG_URL]
