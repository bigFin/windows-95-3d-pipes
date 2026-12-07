# SPDX-License-Identifier: GPL-3.0-only
"""Constrain one event clock offset from independently identified events.

This module answers two narrow timing questions for fidelity work, using only
times a person supplied. It reads no captures, traces, or clocks, and every
test input is synthetic.

Two clocks
----------
Times arrive on two clocks. *Event* times are readings of the source program's
own clock. *Capture* times are readings of the recorder's clock. An event
clock reading ``t_e`` is assumed to appear at capture time ``t_e + offset`` for
one unknown constant ``offset``. Both clocks are assumed to advance at the same
rate: the offset is a single number, not a function of time, so no drift is
modelled. Use the same time unit for both clocks. Input times are finite
numbers; ``bool`` and non-numbers are rejected.

One event, one pair of captures
-------------------------------
For one event the caller states three times:

* ``event``: the independently observed event time, on the event clock.
* ``before``: capture time of the latest capture taken before the event was
  visible, or ``None`` if no such capture exists.
* ``after``: capture time of the earliest capture taken at or after the event
  was visible. Required.

Visibility is assumed immediate: a capture taken while the event is visible
shows it, and one taken before it does not. The event's mapped time
``event + d`` must therefore be *strictly after* the ``before`` capture and
*at or before* the ``after`` capture:

    before < event + d <= after

which gives the offset interval ``(before - event, after - event]``: open at
the lower end, closed at the upper end. With ``before = None`` the lower end is
open at ``-inf``. The three identifications must not contradict each other, so
``before <= after`` is required; ``before == after`` leaves an empty interval
and is rejected.

Several events
--------------
:func:`offset_bounds` intersects the interval from every triple. Each event is
identified separately, so the four captures across two events need not
coincide; the two intervals are simply aligned by their event times. The
result is the one offset interval consistent with all of them:

    d_lo < offset <= d_hi

where ``d_lo`` and ``d_hi`` are the tightest lower (open) and upper (closed)
ends implied by the triples. An empty or reversed intersection -- including
two triples that only touch at one offset -- raises :class:`ClockBoundsError`,
because that would mean the identifications are inconsistent, not that the
offset is pinned:

* ``(0, 1]`` and ``(1, 2]`` touch at 1 but share nothing. Rejected.
* ``(0, 1]`` and ``[0]`` is not expressible: a triple never closes its lower
  end, so touching intervals are always rejected.

The returned bounds reproduce the arithmetic stated above for every triple:
``d_lo == before - event`` and ``d_hi == after - event`` for the tightest
lower and upper ends. The lower end is *exclusive*; the upper end is
*inclusive*.

Boundaries, floating point, latency
-----------------------------------
* The open lower end is not a formatting choice. The ``before`` capture did
  not show the event, so an offset that lands the event exactly on it is
  impossible. Tests exercise it directly.
* Times are IEEE-754 doubles and differences are computed exactly as written,
  with no epsilon and no widening. Numbers that are mathematically one offset
  apart may differ by one unit in the last place; this module will then
  accept or reject them on that representation, not on the ideal value.
* Immediate visibility is an idealisation. A real frame takes time to expose
  and a renderer presents a completed scene a little later, so the true
  capture time of an image is unknown by about one frame interval. This
  module cannot detect that; pass conservative ``before``/``after`` values if
  it matters.

The latest event at a capture time
----------------------------------
:func:`latest_event` asks which event is on screen at one capture time for
every offset in the bound. An event at ``event_time[i] + offset`` is on screen
at ``frame_time`` when ``event_time[i] + offset <= frame_time``. The latest
such event is chosen, and events with equal times resolve to the *last*
position, matching :func:`fidelity.alignment.align`.

The offset enters only through ``limit = frame_time - offset`` and a bisection
over ``event_times``. Larger offsets move events later. At the closed upper
end, include events at exactly ``frame_time - hi``. At the open lower end,
exclude events at exactly ``frame_time - lo``: every allowed offset moves
these events after the frame.

Comparisons use doubles with no epsilon. The result is one
of three states:

``BEFORE_FIRST``
    No event is on screen for any offset: the frame surely precedes the first
    event. ``index``, ``earliest`` and ``latest`` are all ``None``.
``DETERMINISTIC``
    The same event position is latest at both ends. ``index`` is it;
    ``earliest == latest == index``.
``AMBIGUOUS``
    The position changes inside the range. ``index`` is ``None``; ``earliest``
    and ``latest`` give the smallest and largest position that can be latest
    (input order, so a same-time group counts as its last position), and the
    frame may also show nothing at all when ``earliest`` can be ``None``.

Staleness tolerance is not modelled here. This reports which update a frame
would show under perfect latency, not whether a real observation had stopped
updating.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "AMBIGUOUS",
    "BEFORE_FIRST",
    "ClockBoundsError",
    "DETERMINISTIC",
    "LatestEvent",
    "OffsetBounds",
    "latest_event",
    "offset_bounds",
]

BEFORE_FIRST = "before_first"
DETERMINISTIC = "deterministic"
AMBIGUOUS = "ambiguous"


class ClockBoundsError(ValueError):
    """The triples cannot describe a non-empty offset interval."""


@dataclass(frozen=True)
class OffsetBounds:
    """An offset interval open at ``lo`` and closed at ``hi``.

    ``lo == -inf`` when every triple had no ``before`` capture. A non-empty
    bound satisfies ``lo < offset <= hi``.
    """

    lo: float
    hi: float

    def __post_init__(self) -> None:
        if not self.lo < self.hi:
            raise ClockBoundsError(
                f"offset bounds must be non-empty: lo {self.lo!r} is not "
                f"strictly below hi {self.hi!r}"
            )


@dataclass(frozen=True)
class LatestEvent:
    """Outcome of :func:`latest_event`.

    ``state`` is one of ``BEFORE_FIRST``, ``DETERMINISTIC`` or ``AMBIGUOUS``.
    ``index`` is the stable position, or ``None`` when not deterministic.
    ``earliest`` and ``latest`` are the extreme positions that can be latest;
    a ``None`` among them means the frame can show nothing yet. ``earliest``
    and ``latest`` are equal to ``index`` when deterministic.
    """

    state: str
    index: int | None
    earliest: int | None
    latest: int | None


# --- validation -------------------------------------------------------------

def _time(name: str, value) -> float:
    """Return one finite time, rejecting ``bool`` and non-numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ClockBoundsError(
            f"{name} must be a number of seconds, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ClockBoundsError(f"{name} must be finite, got {value!r}")
    return result


def _triples(anchors) -> list[tuple[float, float | None, float]]:
    """Validate ``(event, before, after)`` triples into float tuples."""
    if isinstance(anchors, (str, bytes)) or not isinstance(anchors, Sequence):
        raise ClockBoundsError("anchors must be a sequence of (event, before, after)")
    if not anchors:
        raise ClockBoundsError("anchors must not be empty")
    result = []
    for index, anchor in enumerate(anchors):
        if isinstance(anchor, (str, bytes)) or not isinstance(anchor, Sequence):
            raise ClockBoundsError(
                f"anchors[{index}] must be an (event, before, after) triple"
            )
        if len(anchor) != 3:
            raise ClockBoundsError(
                f"anchors[{index}] must have 3 times, got {len(anchor)}"
            )
        event = _time(f"anchors[{index}][0]", anchor[0])
        before = (
            None
            if anchor[1] is None
            else _time(f"anchors[{index}][1]", anchor[1])
        )
        after = _time(f"anchors[{index}][2]", anchor[2])
        if before is not None and before > after:
            raise ClockBoundsError(
                f"anchors[{index}] has before {before!r} later than after "
                f"{after!r}"
            )
        result.append((event, before, after))
    return result


# --- offset bounds ----------------------------------------------------------

def offset_bounds(anchors) -> OffsetBounds:
    """Intersect ``(before-event, after-event]`` over independently identified events.

    ``anchors`` is a non-empty sequence of ``(event, before, after)`` triples in
    a common time unit. ``event`` is on the event clock; ``before`` (or
    ``None`` for no earlier frame) and ``after`` are on the capture clock.
    Each triple must satisfy ``before <= after`` and the event times
    are the caller's own estimates, independent of the alignment being checked.

    Returns an :class:`OffsetBounds` with ``lo < offset <= hi``. Raises
    :class:`ClockBoundsError` when a triple is malformed, reversed, or when the
    intervals do not all share an offset. Two intervals that only touch at one
    offset are rejected because the shared point lies on the open lower end of
    one of them.
    """
    triples = _triples(anchors)
    lo = -math.inf
    hi = math.inf
    for event, before, after in triples:
        triple_lo = -math.inf if before is None else before - event
        triple_hi = after - event
        lo = max(lo, triple_lo)
        hi = min(hi, triple_hi)
    if not lo < hi:
        raise ClockBoundsError(
            f"the anchors share no offset: the intersection is empty "
            f"(lo {lo!r}, hi {hi!r}); a shared point on the open lower end "
            "does not count"
        )
    return OffsetBounds(lo, hi)


# --- latest event -----------------------------------------------------------

def _last_position(position: int) -> int | None:
    return None if position == 0 else position - 1


def latest_event(frame_time, event_times, bounds: OffsetBounds) -> LatestEvent:
    """Return the latest on-screen event and whether it is offset-invariant.

    ``frame_time`` is on the capture clock. ``event_times`` is the event clock
    series in ascending order; equal times are allowed and the last of an
    equal-time group wins. ``bounds`` is the interval from
    :func:`offset_bounds`; only its two ends matter, because the latest event
    is monotonic in the offset.

    Returns a :class:`LatestEvent`. The ``AMBIGUOUS`` state also covers the
    case where some offsets show nothing and others show events; check for
    ``None`` in ``earliest`` for that. Staleness tolerance is not applied here.
    """
    frame = _time("frame_time", frame_time)
    if isinstance(event_times, (str, bytes)) or not isinstance(event_times, Sequence):
        raise ClockBoundsError("event_times must be a sequence of times")
    times = [_time(f"event_times[{index}]", value) for index, value in enumerate(event_times)]
    for index in range(1, len(times)):
        if times[index] < times[index - 1]:
            raise ClockBoundsError(
                f"event_times[{index}] {times[index]!r} is earlier than the "
                f"previous event time {times[index - 1]!r}"
            )
    if not isinstance(bounds, OffsetBounds):
        raise ClockBoundsError("bounds must be an OffsetBounds from offset_bounds")

    # A time exactly at the open-end cutoff cannot be current for any
    # allowed offset. Equal times at the closed-end cutoff choose last.
    latest = _last_position(bisect_left(times, frame - bounds.lo))
    earliest = _last_position(bisect_right(times, frame - bounds.hi))

    if latest is None:
        return LatestEvent(BEFORE_FIRST, None, None, None)
    if earliest == latest:
        return LatestEvent(DETERMINISTIC, latest, latest, latest)
    return LatestEvent(AMBIGUOUS, None, earliest, latest)
