"""The one retry helper every HTTP download goes through (build plan, section 2).

Each download keeps its own timeout; this module decides what is worth
another attempt. A timeout, a dropped or refused connection, a body cut
short (``IncompleteRead``, or a compressed stream that ends early), HTTP 5xx
and HTTP 429 are retried. Any other HTTP error, corrupt compressed data and
local errors (disk full, permissions) are not, because they will not fix
themselves within a run; they still become a ``FetchError``.
"""

from __future__ import annotations

import http.client
import lzma
import time
import urllib.error
from collections.abc import Callable
from typing import TypeVar

ATTEMPTS = 3
DELAY_S = 5.0

T = TypeVar("T")


class FetchError(RuntimeError):
    """A download failed for good."""


#: Everything a download can raise that ``retrying`` turns into a ``FetchError``.
_FAILURES = (OSError, EOFError, http.client.HTTPException, lzma.LZMAError)


def _transient(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500 or exc.code == 429
    return isinstance(
        exc,
        (
            urllib.error.URLError,
            TimeoutError,
            ConnectionError,
            http.client.HTTPException,
            EOFError,
        ),
    )


def retrying(
    action: Callable[[], T],
    *,
    what: str,
    attempts: int = ATTEMPTS,
    delay_s: float = DELAY_S,
    sleep: Callable[[float], object] = time.sleep,
) -> T:
    """Call ``action`` until it succeeds or fails for good.

    Waits ``delay_s`` after the first failure, and doubles it after each next one.
    """
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except _FAILURES as exc:
            if not _transient(exc):
                raise FetchError(f"could not download {what}: {exc}") from exc
            if attempt == attempts:
                raise FetchError(
                    f"could not download {what} after {attempts} attempts: {exc}"
                ) from exc
            sleep(delay_s * 2 ** (attempt - 1))
    raise AssertionError("unreachable")
