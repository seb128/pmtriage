"""Tiny opt-in progress reporter for the ``-v`` / ``--verbose`` mode.

Runs can be slow (mostly the LLM, but also the excuses fetch and prep), so a
verbose mode prints what the tool is doing to stderr. The default is quiet: a
disabled ``Status`` is a no-op, and ``None`` is accepted everywhere a ``Status``
is, so callers never have to branch on verbosity.
"""

from __future__ import annotations

import sys
import time
from typing import IO


class Status:
    """A callable progress reporter. Disabled instances print nothing."""

    def __init__(self, enabled: bool = False, stream: IO[str] | None = None) -> None:
        self.enabled = enabled
        self.stream = stream if stream is not None else sys.stderr
        self._t0 = time.monotonic()

    def __call__(self, message: str) -> None:
        if not self.enabled:
            return
        elapsed = time.monotonic() - self._t0
        print(f"[pmtriage +{elapsed:5.1f}s] {message}", file=self.stream, flush=True)


def resolve(status: Status | None) -> Status:
    """Return ``status`` or a disabled no-op ``Status`` when ``None``."""
    return status if status is not None else Status(enabled=False)
