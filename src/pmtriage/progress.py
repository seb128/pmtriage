"""What a person running the tool wants to see during a run that is silent
for an hour (journal #35): ``pmtriage run --verbose``'s progress lines, and
the notice that Launchpad is slow (journal #39). Plain lines, never
``\\r``, so the output reads the same in a log as at a terminal."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

#: A line every this many packages evaluated...
EVERY = 100
#: ...or once this many seconds have passed since the last line, whichever
#: comes first, so a slow start shows within minutes (journal #39).
EVERY_S = 5 * 60


class Progress:
    """Counts the packages of a run's loop; every ``EVERY`` of them, or at
    the first package done ``EVERY_S`` seconds or more after the last line,
    emits
    how many, the time so far and the time left, estimated from the average
    time per package so far. Minutes are rounded to the nearest.

    ``waiting`` (an interactive run) gives the seconds spent at prompts so
    far: they are said apart and left out of the average, since which
    prompts are still to come cannot be known (journal #36)."""

    def __init__(
        self,
        emit: Callable[[str], None],
        *,
        clock: Callable[[], float] = time.monotonic,
        waiting: Callable[[], float] | None = None,
    ) -> None:
        self._emit = emit
        self._clock = clock
        self._waiting = waiting
        self._total = 0
        self._done = 0
        self._started = 0.0
        self._waited_before = 0.0
        self._last_line = 0.0

    def start(self, total: int) -> None:
        """At the start of the package loop: the time before it (recovery,
        own bugs) is not counted in the average, nor its prompts."""
        self._total = total
        self._done = 0
        self._started = self._clock()
        self._waited_before = self._waited()
        self._last_line = self._started

    def package_done(self) -> None:
        self._done += 1
        if self._done % EVERY and self._clock() - self._last_line < EVERY_S:
            return
        self._last_line = self._clock()
        elapsed, prompts = self._times()
        left = (elapsed - prompts) / self._done * (self._total - self._done)
        self._emit(
            f"pmtriage: {self._done}/{self._total} packages, {self._spent(elapsed, prompts)}, "
            f"about {_minutes(left)} min left"
        )

    def loop_done(self) -> None:
        """After the package loop: the close check and update comments that
        follow it can take minutes (journal #36)."""
        elapsed, prompts = self._times()
        self._emit(
            f"pmtriage: {self._done} packages evaluated, {self._spent(elapsed, prompts)}; "
            "now the close check and update comments"
        )

    def _waited(self) -> float:
        return self._waiting() if self._waiting is not None else 0.0

    def _times(self) -> tuple[float, float]:
        return self._clock() - self._started, self._waited() - self._waited_before

    def _spent(self, elapsed: float, prompts: float) -> str:
        if self._waiting is None:
            return f"{_minutes(elapsed)} min"
        return f"{_minutes(elapsed)} min ({_minutes(prompts)} at prompts)"


def _minutes(seconds: float) -> int:
    return round(seconds / 60)


#: A read is slow past half the reader's timeout (``lp_read.TIMEOUT_S``,
#: ``lp_read.DOWNLOAD_TIMEOUT_S``): over it, it may well be retried.
SLOW_S = 30.0
#: The reads the notice looks back over.
WINDOW = 10
#: Launchpad is slow once this many of the last ``WINDOW`` reads were slow
#: or retried (a retry waits ``fetch.DELAY_S`` and more after a failure);
#: it is back once none of them was.
SLOW_READS = 3


class LaunchpadPace:
    """Told the time and retries of each Launchpad read; emits a notice
    when Launchpad turns slow, and one when it is back, so a run that looks
    hung says why (journal #39). Each read is one call of ``read``, its
    retries included."""

    def __init__(self, emit: Callable[[str], None]) -> None:
        self._emit = emit
        self._recent: deque[tuple[bool, bool]] = deque(maxlen=WINDOW)
        self.slow = False

    def read(self, seconds: float, *, retried: bool) -> None:
        self._recent.append((seconds > SLOW_S, retried))
        over = sum(s for s, _ in self._recent)
        again = sum(r for _, r in self._recent)
        bad = sum(s or r for s, r in self._recent)
        if not self.slow and bad >= SLOW_READS:
            self.slow = True
            self._emit(
                f"pmtriage: Launchpad slow: {over} of the last {len(self._recent)} reads "
                f"over {SLOW_S:.0f} s, {again} retried"
            )
        elif self.slow and len(self._recent) == WINDOW and not bad:
            self.slow = False
            self._emit(f"pmtriage: Launchpad back to speed: the last {WINDOW} reads quick")
