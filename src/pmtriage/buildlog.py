"""Build logs as Launchpad serves them: gzip-compressed text, kept in the
store as downloaded (about a tenth of their text's size).

Read back, a log is never held whole: a test that prints without end can
fill one line up to sbuild's 2 GB limit (run 76, qlogo on ppc64el, journal
#40), so each line keeps its first ``MAX_LINE`` bytes and says how much was
cut. Lines end at ``\\n`` only, so a flood of ``\\r`` is one line, cut too."""

from __future__ import annotations

import gzip
import zlib

_GZIP_MAGIC = b"\x1f\x8b"

#: The bytes a line keeps; the longest line of a normal log is about 10 KB.
MAX_LINE = 64 * 1024
#: The text a log may still have once its lines are cut: past it, the log
#: is refused as corrupt, which no new download would fix.
MAX_TEXT = 256 * 1024 * 1024
#: Uncompressed bytes taken from the stream at a time.
_CHUNK = 1024 * 1024


class _Cutter:
    """Collects a log's text a piece at a time, cutting each line at
    ``MAX_LINE`` bytes."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []
        self._size = 0
        self._line = 0  # bytes of the current line seen so far
        self._cut = 0  # bytes of the current line left out

    def feed(self, data: bytes) -> None:
        start = 0
        while start < len(data):
            end = data.find(b"\n", start)
            stop = len(data) if end < 0 else end
            room = max(MAX_LINE - self._line, 0)
            kept = data[start : min(stop, start + room)]
            self._keep(kept)
            self._cut += stop - start - len(kept)
            self._line += stop - start
            if end < 0:
                return
            self._end_line()
            self._keep(b"\n")
            start = end + 1

    def text(self) -> bytes:
        self._end_line()
        return b"".join(self._parts)

    def _end_line(self) -> None:
        if self._cut:
            self._keep(f" [pmtriage: {self._cut} more bytes of this line left out]".encode())
        self._line = 0
        self._cut = 0

    def _keep(self, data: bytes) -> None:
        if not data:
            return
        self._size += len(data)
        if self._size > MAX_TEXT:
            raise gzip.BadGzipFile(
                f"build log too large: over {MAX_TEXT} bytes with lines cut at {MAX_LINE}"
            )
        self._parts.append(data)


def text(data: bytes) -> bytes:
    """The log's text: ``data`` uncompressed if it is gzip, else as is,
    each line cut at ``MAX_LINE`` bytes. An empty log (no bytes, or a gzip
    of nothing) or a stream cut short raises ``EOFError``, so the download
    is tried again; corrupt data, or a log too large even with its lines
    cut, ``OSError`` (``gzip.BadGzipFile``), which no retry fixes."""
    cutter = _Cutter()
    if data.startswith(_GZIP_MAGIC):
        try:
            _gunzip(data, cutter)
        except zlib.error as exc:
            raise gzip.BadGzipFile(f"corrupt build log: {exc}") from exc
    else:
        cutter.feed(data)
    log = cutter.text()
    if not log:
        # Launchpad never serves an empty log for a failed build.
        raise EOFError("empty build log")
    return log


def _gunzip(data: bytes, cutter: _Cutter) -> None:
    """Every gzip member of ``data``, as ``gzip.decompress`` reads them,
    never more than ``_CHUNK`` uncompressed bytes at a time."""
    while data:
        stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
        pending = data
        while not stream.eof:
            out = stream.decompress(pending, _CHUNK)
            pending = stream.unconsumed_tail
            if not out and not pending:
                break  # all input read, the stream not ended: cut short
            cutter.feed(out)
        if not stream.eof:
            raise EOFError("build log cut short")
        data = stream.unused_data
        # Padding after the last member, as gzip.decompress allows.
        if not data.strip(b"\x00"):
            return
