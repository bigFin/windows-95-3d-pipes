# SPDX-License-Identifier: GPL-3.0-only
"""Pair a bounded screen sample with a completed, bounded framebuffer update.

Both brackets must use the same monotonic clock. A write bracket must start
before any part of the update could be visible and end only after the whole
update is visible to the recorder. This module does not establish those
guarantees; it only applies them. Marking all overlaps ambiguous prevents the
RGB comparison from choosing a timestamp or assuming an update was atomic.
"""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from fidelity.clock_bounds import AMBIGUOUS, BEFORE_FIRST, DETERMINISTIC, LatestEvent


@dataclass(frozen=True)
class Bracket:
    """Two inclusive times, in integer nanoseconds, on one clock."""

    start: int
    end: int

    def __post_init__(self):
        if any(isinstance(t, bool) or not isinstance(t, int) for t in (self.start, self.end)):
            raise TypeError("bracket times must be integer nanoseconds")
        if not 0 <= self.start <= self.end:
            raise ValueError("bracket times must be nonnegative and ordered")


class Visibility:
    """Index ordered write brackets. The bracket position is the state ID."""

    def __init__(self, writes):
        starts, ends = [], []
        for i, write in enumerate(writes):
            if not isinstance(write, Bracket):
                raise TypeError(f"write {i} must be a Bracket")
            if ends and write.start < ends[-1]:
                raise ValueError(f"write {i} overlaps or precedes the previous bracket")
            starts.append(write.start)
            ends.append(write.end)
        self._starts = tuple(starts)
        self._ends = tuple(ends)

    def pair(self, sample: Bracket) -> LatestEvent:
        """Return the state strictly between writes, or mark an overlap ambiguous."""
        if not isinstance(sample, Bracket):
            raise TypeError("sample must be a Bracket")
        completed = bisect_left(self._ends, sample.start) - 1
        possible = bisect_right(self._starts, sample.end) - 1
        if possible < 0:
            return LatestEvent(BEFORE_FIRST, None, None, None)
        if completed == possible:
            return LatestEvent(DETERMINISTIC, completed, completed, completed)
        earliest = completed if completed >= 0 else None
        return LatestEvent(AMBIGUOUS, None, earliest, possible)
