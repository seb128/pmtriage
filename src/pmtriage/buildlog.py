"""Build logs as Launchpad serves them: gzip-compressed text, kept in the
store as downloaded (about a tenth of their text's size)."""

from __future__ import annotations

import gzip
import zlib

_GZIP_MAGIC = b"\x1f\x8b"


def text(data: bytes) -> bytes:
    """The log's text: ``data`` uncompressed if it is gzip, else as is.
    An empty log (no bytes, or a gzip of nothing) or a stream cut short
    raises ``EOFError``, corrupt data ``OSError`` (``gzip.BadGzipFile``)."""
    log = data
    if data.startswith(_GZIP_MAGIC):
        try:
            log = gzip.decompress(data)
        except zlib.error as exc:
            raise gzip.BadGzipFile(f"corrupt build log: {exc}") from exc
    if not log:
        # Launchpad never serves an empty log for a failed build.
        raise EOFError("empty build log")
    return log
