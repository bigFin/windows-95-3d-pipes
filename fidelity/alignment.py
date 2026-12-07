# SPDX-License-Identifier: GPL-3.0-only
"""Pair recorder presentation times with observed replay update times.

This module answers a narrow timing question for fidelity work: a recorder
sees frames at its own presentation timestamps (seconds), and a separate
observation counts replay updates at times on a different clock (also
seconds). For each recorder frame, which replay update was on screen?

It does not look at pixels, read captures, or guess either clock. The caller
supplies the clock offset and the per-frame tolerance as explicit decisions,
and :func:`align` applies them mechanically. Nothing here fits an offset to
the frames it is aligning.

Coordinate assumptions
----------------------
All times are seconds as finite numbers, and the same unit is used for both
clocks. The two clocks run independently: they share a rate but have an
unknown constant offset, expressed by the :func:`estimate_offset` docstring
and the ``offset`` argument below.

Computing an offset
-------------------
:func:`estimate_offset` takes *anchors*: pairs
``(replay_time, recorder_time)`` that a person identified independently, for
example the presentation time of the first frame that visibly shows a new
piece and the replay event time that created it. It returns the median of
``recorder_time - replay_time`` over every pair, plus the residual of each
pair against that median, in the same order as the input. The median ignores
a minority of bad anchors; the residuals show which ones disagree and by how
much. Use the result as the ``offset`` for :func:`align` on frames that were
**not** used to build the anchors; fitting on the frames being aligned would
make the pairing circular. If the anchors need to be chosen from a list of
candidates, pick them by their labels, not by the alignment score.

Mapping and pairing
-------------------
An event clock reading ``t_e`` corresponds to capture time
``t_e + offset``. For one frame at time ``t_f``:

* map every event to capture time, ``mapped = t_e + offset``;
* keep the events with ``mapped <= t_f`` (an event exactly at ``t_f`` counts);
* pair the frame with the *most recent* kept event, meaning the largest
  mapped time, and the latest position in the input when several events map
  to the same time ("choose last");
* return ``None`` if no kept event exists, so the frame is before the first
  event rather than showing a guess;
* return ``None`` if ``t_f - mapped`` for the chosen event is greater than
  ``tolerance``, because the observation may have stopped updating and the
  last known event no longer describes the frame. Exactly ``tolerance``
  still pairs.

The result is a tuple with one entry per frame in the input order: the
event's position in ``event_times``, or ``None``. Because events at the
same time choose the last one, the returned indices are non-decreasing
across frames in timestamp order, ignoring ``None``. This pairing is static:
it does not test whether the replay was actually running or paused, and does
not interpret events as clears or pieces.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = ["AlignmentError", "OffsetEstimate", "align", "estimate_offset"]


class AlignmentError(ValueError):
    """The inputs cannot be paired under the stated assumptions."""


def _time(name: str, value) -> float:
    """Return one finite time in seconds, rejecting ``bool`` and non-numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AlignmentError(
            f"{name} must be a number of seconds, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise AlignmentError(f"{name} must be finite, got {value!r}")
    return result


def _series(name: str, values, *, allow_empty: bool) -> list[float]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise AlignmentError(f"{name} must be a sequence of times")
    result = [_time(f"{name}[{index}]", value) for index, value in enumerate(values)]
    if not result and not allow_empty:
        raise AlignmentError(f"{name} must not be empty")
    return result


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


@dataclass(frozen=True)
class OffsetEstimate:
    """A constant clock offset and how far the anchors sit from it.

    ``offset`` is ``median(recorder_time - replay_time)``. ``residuals`` holds
    ``recorder_time - replay_time - offset`` for each anchor, in input order.
    """

    offset: float
    residuals: tuple

    @property
    def worst_residual(self) -> float:
        """Largest absolute residual over all anchors."""
        return max((abs(value) for value in self.residuals), default=0.0)


def estimate_offset(anchors) -> OffsetEstimate:
    """Return the median offset of independently identified time pairs.

    ``anchors`` is a non-empty sequence of ``(replay_time, recorder_time)``
    pairs in seconds. Each pair must be a non-string sequence of exactly two
    finite numbers. The offset is the median of ``recorder_time -
    replay_time``; the residuals are each pair minus that offset. See the
    module docstring for why the caller, not this function, must keep the
    anchors independent of the frames that will later be aligned.
    """
    if isinstance(anchors, (str, bytes)) or not isinstance(anchors, Sequence):
        raise AlignmentError("anchors must be a sequence of (replay, recorder) pairs")
    if not anchors:
        raise AlignmentError("anchors must not be empty")
    differences = []
    for index, anchor in enumerate(anchors):
        if isinstance(anchor, (str, bytes)) or not isinstance(anchor, Sequence):
            raise AlignmentError(f"anchors[{index}] must be a (replay, recorder) pair")
        if len(anchor) != 2:
            raise AlignmentError(
                f"anchors[{index}] must have 2 times, got {len(anchor)}"
            )
        replay = _time(f"anchors[{index}][0]", anchor[0])
        recorder = _time(f"anchors[{index}][1]", anchor[1])
        differences.append(recorder - replay)
    offset = _median(differences)
    return OffsetEstimate(
        offset=offset,
        residuals=tuple(value - offset for value in differences),
    )


def align(frame_times, event_times, *, offset, tolerance) -> tuple:
    """Return one event index or ``None`` for each recorder frame time.

    See the module docstring for the mapping, the same-time rule and the
    tolerance rule. ``frame_times`` may be empty. ``event_times`` must not be
    empty and must not decrease, because they describe one ordered replay
    clock. ``offset`` and ``tolerance`` are required keyword arguments and
    must be finite, with ``tolerance >= 0``.
    """
    frames = _series("frame_times", frame_times, allow_empty=True)
    events = _series("event_times", event_times, allow_empty=False)
    offset = _time("offset", offset)
    tolerance = _time("tolerance", tolerance)
    if tolerance < 0:
        raise AlignmentError(f"tolerance must be non-negative, got {tolerance}")
    for index in range(1, len(events)):
        if events[index] < events[index - 1]:
            raise AlignmentError(
                f"event_times[{index}] {events[index]!r} is earlier than the "
                f"previous event time {events[index - 1]!r}"
            )

    mapped = [time + offset for time in events]
    result = []
    for index, frame in enumerate(frames):
        # Latest position with mapped <= frame; most recent time, then last.
        candidate = -1
        for position, time in enumerate(mapped):
            if time <= frame:
                candidate = position
        if candidate < 0:
            result.append(None)
            continue
        elapsed = frame - mapped[candidate]
        if elapsed > tolerance:
            result.append(None)
            continue
        result.append(candidate)
    return tuple(result)
