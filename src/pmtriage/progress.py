"""``pmtriage run --verbose``: what a person running the tool wants to see
during a run that is silent for an hour (journal #35). Plain lines, never
``\\r``, so the output reads the same in a log as at a terminal."""

from __future__ import annotations

import time
from collections.abc import Callable

#: A line every this many packages evaluated.
EVERY = 100


class Progress:
    """Counts the packages of a run's loop; every ``EVERY`` of them, emits
    how many, the time so far and the time left, estimated from the average
    time per package so far. Minutes are rounded to the nearest."""

    def __init__(
        self, emit: Callable[[str], None], *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._emit = emit
        self._clock = clock
        self._total = 0
        self._done = 0
        self._started = 0.0

    def start(self, total: int) -> None:
        """At the start of the package loop: the time before it (recovery,
        own bugs) is not counted in the average."""
        self._total = total
        self._done = 0
        self._started = self._clock()

    def package_done(self) -> None:
        self._done += 1
        if self._done % EVERY:
            return
        elapsed = self._clock() - self._started
        left = elapsed / self._done * (self._total - self._done)
        self._emit(
            f"pmtriage: {self._done}/{self._total} packages, {round(elapsed / 60)} min, "
            f"about {round(left / 60)} min left"
        )
