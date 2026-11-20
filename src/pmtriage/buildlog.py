"""Build logs as Launchpad serves them: gzip-compressed text, kept in the
store as downloaded (about a tenth of their text's size)."""

from __future__ import annotations

import gzip

_GZIP_MAGIC = b"\x1f\x8b"


def text(data: bytes) -> bytes:
    """The log's text: ``data`` uncompressed if it is gzip, else as is.
    A stream cut short raises ``EOFError``, corrupt data ``OSError``."""
    return gzip.decompress(data) if data.startswith(_GZIP_MAGIC) else data
