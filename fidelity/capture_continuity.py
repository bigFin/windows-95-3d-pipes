# SPDX-License-Identifier: GPL-3.0-only
"""Measure how long a captured sequence stays continuously nonblack.

This module answers one narrow question for fidelity work: for a sequence of
decoded frames whose nonblack ("lit") pixel counts are already measured, how
long are the contiguous stretches of frames that contain no black frame and no
long pause? It reads nothing. The caller (the stock capture pipeline) supplies
an iterable of ``(timestamp_ns, lit_pixel_count)`` records and the largest
timestamp gap to tolerate; this module applies the counting rules mechanically.
It does not decode video, infer why a pause happened, or judge frame cadence.

Input contract
--------------
Each record is a two-item ``(timestamp_ns, lit_pixel_count)`` pair:

* ``timestamp_ns`` is an integer number of nanoseconds. It must be no earlier
  than the previous record's timestamp. Equal timestamps split a run because
  they do not establish presentation order. ``bool`` is rejected.
* ``lit_pixel_count`` is a non-negative integer count of nonblack pixels in
  the frame. ``bool`` is rejected for the same reason.

Any other record shape, a non-integer or negative count, or a decreasing
timestamp raises :class:`CaptureContinuityError`. An empty input is valid and
yields an empty result.

Sample identity
---------------
Records are numbered ``0..count-1`` in delivery order and called *samples*.
The report describes samples by index, not by timestamp, because the
timestamps belong to whichever clock the caller used. Every reported range is
half-open ``[first, last)``: it includes ``first`` and excludes ``last``.

What starts and ends a run
--------------------------
A frame with ``lit_pixel_count == 0`` is black; any positive count is nonblack.

A *run* is a maximal stretch of samples that are nonblack and joined by
permitted gaps. Three things end a run:

* a black sample,
* a timestamp equal to the previous sample, and
* an adjacent timestamp gap *strictly greater than* ``max_gap_ns``. A gap
  exactly equal to ``max_gap_ns`` is permitted, so the limit is closed at the
  top.

``max_gap_ns`` itself must be a non-negative integer, ``bool`` rejected.

Gaps are measured between adjacent samples only. A pause that spans many long
frames is counted once, on the adjacent pair whose difference exceeds the
limit, and a gap next to a black sample is still counted even though it cannot
split a run there.

Reporting
---------
:func:`analyze` returns a :class:`ContinuityReport` with:

* ``count``: total delivered samples.
* ``black_samples``: samples with a zero lit count.
* ``timestamp_gaps``: adjacent pairs whose timestamp difference is strictly
  greater than ``max_gap_ns``, counted whether or not they affect a run.
* ``equal_time_pairs``: adjacent pairs with the same timestamp.
* ``runs``: every run, in sample order, as half-open index ranges.
* ``longest``: the run with the most samples, or ``None`` when there is no
  nonblack sample. Ties keep the earliest run, so the choice is deterministic.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

__all__ = [
    "CaptureContinuityError",
    "ContinuityReport",
    "Run",
    "analyze",
]


class CaptureContinuityError(ValueError):
    """A record or the gap limit violates the declared input contract."""


@dataclass(frozen=True)
class Run:
    """One run of nonblack samples as a half-open index range.

    The run covers samples ``first`` through ``last - 1``; ``length`` is
    ``last - first``, which is the number of samples in the run.
    """

    first: int
    last: int

    @property
    def length(self) -> int:
        return self.last - self.first


@dataclass(frozen=True)
class ContinuityReport:
    """Bounded summary of one delivered sequence; see the module docstring."""

    count: int
    black_samples: int
    timestamp_gaps: int
    runs: tuple[Run, ...]
    equal_time_pairs: int = 0

    @property
    def longest(self) -> Run | None:
        """The longest run, earliest on ties, or ``None`` when there is none."""
        if not self.runs:
            return None
        return max(self.runs, key=lambda run: run.length)

    @property
    def lit_samples(self) -> int:
        """Samples with a positive lit count, summed over all runs."""
        return sum(run.length for run in self.runs)


def _integer(name: str, value, sample: int | None) -> int:
    where = "" if sample is None else f" in sample {sample}"
    if isinstance(value, bool) or not isinstance(value, int):
        raise CaptureContinuityError(
            f"{name}{where} must be an integer, got {type(value).__name__}"
        )
    return value


def _record(sample: int, record) -> tuple[int, int]:
    try:
        timestamp, lit = record
    except (TypeError, ValueError):
        raise CaptureContinuityError(
            f"sample {sample} must be a (timestamp_ns, lit_pixel_count) pair"
        ) from None
    timestamp = _integer("timestamp_ns", timestamp, sample)
    lit = _integer("lit_pixel_count", lit, sample)
    if lit < 0:
        raise CaptureContinuityError(
            f"lit_pixel_count in sample {sample} must be non-negative, got {lit}"
        )
    return timestamp, lit


def analyze(records: Iterable, max_gap_ns) -> ContinuityReport:
    """Summarize black frames and long gaps over ``(timestamp_ns, lit)`` pairs.

    ``records`` is consumed once, in order. ``max_gap_ns`` is the largest
    timestamp difference, in nanoseconds, permitted between adjacent samples
    inside one run; a difference strictly above it splits the run.
    """
    limit = _integer("max_gap_ns", max_gap_ns, None)
    if limit < 0:
        raise CaptureContinuityError(f"max_gap_ns must be non-negative, got {limit}")

    count = 0
    black = 0
    gaps = 0
    equal_times = 0
    runs: list[Run] = []
    run_first: int | None = None
    previous_ts: int | None = None

    for sample, record in enumerate(records):
        timestamp, lit = _record(sample, record)
        count += 1

        split = False
        if previous_ts is not None:
            gap = timestamp - previous_ts
            if gap < 0:
                raise CaptureContinuityError(
                    f"timestamp_ns in sample {sample} decreased from "
                    f"{previous_ts} to {timestamp}"
                )
            if gap == 0:
                equal_times += 1
                split = True
            elif gap > limit:
                gaps += 1
                split = True
        previous_ts = timestamp

        if lit == 0:
            black += 1
            if run_first is not None:
                runs.append(Run(run_first, sample))
                run_first = None
            continue

        if run_first is None:
            run_first = sample
        elif split:
            runs.append(Run(run_first, sample))
            run_first = sample

    if run_first is not None:
        runs.append(Run(run_first, count))

    return ContinuityReport(
        count=count,
        black_samples=black,
        timestamp_gaps=gaps,
        runs=tuple(runs),
        equal_time_pairs=equal_times,
    )
