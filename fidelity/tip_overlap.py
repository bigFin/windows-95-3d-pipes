# SPDX-License-Identifier: GPL-3.0-only
"""Look for two tips growing at the same time in manually marked extension events.

This is a small pure checker for one question: within a short window, does a
hand-marked clip show tip A extended, then tip B extended, then A again, then B
again, with two *distinct* tips? That A-B-A-B "crossing" is a witness of true
interleaved growth at the sampled timescale, not simultaneous draw calls. Without it, this module
says only that no witness was observed in these marks. It does not prove that
the tips were sequential, and it does not measure pixels, curves, or geometry.

What the caller must supply
---------------------------
One already-verified, uninterrupted, single-scene clip, reduced to ordered
extension marks. Each mark is a pair ``(timestamp_ns, tip_id)``:

* ``timestamp_ns`` is a non-negative integer count of nanoseconds on the
  caller's own accurate clock. It is never re-derived here.
* ``tip_id`` is any hashable value that identifies one tube. ``bool`` is
  rejected as an ID, since ``True`` equals ``1`` and would silently merge two
  tips.

A mark means "at this instant, a person judged tip ``tip_id`` to be extending
in this clip." It is not a frame sample and not a per-tip start time. A tip may
be marked more than once. Nothing here knows about black frames, dropped frames,
ambiguous frames, scene changes, or resets.

Split before calling
--------------------
The caller must cut the mark stream at every black, dropped, or ambiguous frame
and at every scene change, then invoke this checker once per resulting run. If
those cuts are not made, a crossing that spans a reset or a cut can be reported
as overlap when it did not happen. This module cannot detect that mistake.

Rules
-----
* Input order is the order of observation. Times must be nondecreasing; a
  decrease raises :class:`TipOverlapError`.
* The window is inclusive and applies to the four chosen marks: the last time
  minus the first time must be ``<= window_ns``. The default is 250 ms
  (``250_000_000`` ns). ``window_ns`` must be a non-negative integer.
* The four chosen times must strictly increase. A group of equal-time marks
  cannot establish order by itself.
* Marks for other tips may sit between the chosen four; they are ignored.

Results
-------
:func:`find_overlap` returns a :class:`TipOverlapWitness` (the four chosen
positions and times) or ``None``. ``None`` means only "not observed in these
marks". It says nothing about what the clip itself shows.

:func:`verify_overlap` also returns a :class:`TipOverlapReport` with bounded
counters, so a caller can say how many marks it looked at instead of retyping
the "not observed" caveat. Both functions raise :class:`TipOverlapError` on
malformed input and on an out-of-order timestamp.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

__all__ = [
    "DEFAULT_WINDOW_NS",
    "TipOverlapError",
    "TipOverlapReport",
    "TipOverlapWitness",
    "find_overlap",
    "verify_overlap",
]

DEFAULT_WINDOW_NS = 250_000_000


class TipOverlapError(ValueError):
    """The marks or the window violate the documented input contract."""


@dataclass(frozen=True)
class TipOverlapWitness:
    """Four chosen extension marks and nothing else.

    ``indices`` are positions in the input sequence for marks ``first`` (tip
    A), ``second`` (tip B), ``third`` (tip A again) and ``fourth`` (tip B
    again). ``times_ns`` holds the four matching timestamps. ``first_id`` and
    ``second_id`` are the two distinct tips. ``span_ns`` is ``times_ns[3] -
    times_ns[0]`` and is at most the requested window.
    """

    first_id: object
    second_id: object
    indices: tuple[int, int, int, int]
    times_ns: tuple[int, int, int, int]

    @property
    def span_ns(self) -> int:
        return self.times_ns[3] - self.times_ns[0]


@dataclass(frozen=True)
class TipOverlapReport:
    """Outcome plus bounded counters over one caller-split run.

    ``witness`` is ``None`` exactly when no crossing was observed. The
    counters describe the marks that actually arrived: their count, the
    number of timestamp groups, how many marks came strictly later
    than their predecessor, and how many distinct tips appeared.
    """

    witness: TipOverlapWitness | None
    window_ns: int
    marks: int
    time_groups: int
    ordered_marks: int
    tips: int

    def reason(self) -> str:
        """One plain sentence a caller can attach to a negative result."""
        if self.witness is not None:
            return (
                f"Overlap observed: tips {self.witness.first_id!r} and "
                f"{self.witness.second_id!r} alternate A-B-A-B within "
                f"{self.witness.span_ns} ns (window {self.window_ns} ns)."
            )
        return (
            "No overlapping-tip witness observed in these marks; this does "
            "not show the tips were sequential."
        )


# --- validation -------------------------------------------------------------

def _window(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TipOverlapError(
            f"window_ns must be an integer number of nanoseconds, "
            f"got {type(value).__name__}"
        )
    if value < 0:
        raise TipOverlapError(f"window_ns must be non-negative, got {value}")
    return value


def _time(position: int, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TipOverlapError(
            f"mark {position} timestamp_ns must be an integer, "
            f"got {type(value).__name__}"
        )
    if value < 0:
        raise TipOverlapError(
            f"mark {position} timestamp_ns must be non-negative, got {value}"
        )
    return value


def _tip(position: int, value) -> object:
    if isinstance(value, bool):
        raise TipOverlapError(
            f"mark {position} tip_id must not be a bool (it aliases 0 and 1)"
        )
    try:
        hash(value)
    except TypeError:
        raise TipOverlapError(
            f"mark {position} tip_id must be hashable, got {type(value).__name__}"
        ) from None
    return value


def _marks(marks) -> list[tuple[int, object]]:
    """Validate the input sequence into ``(time_ns, tip_id)`` pairs."""
    if isinstance(marks, (str, bytes)) or not isinstance(marks, Iterable):
        raise TipOverlapError(
            f"marks must be an iterable of (timestamp_ns, tip_id), "
            f"got {type(marks).__name__}"
        )
    result = []
    previous = None
    for position, item in enumerate(marks):
        if isinstance(item, (str, bytes)) or not isinstance(
            item, (tuple, list)
        ):
            raise TipOverlapError(
                f"mark {position} must be a (timestamp_ns, tip_id) pair, "
                f"got {type(item).__name__}"
            )
        if len(item) != 2:
            raise TipOverlapError(
                f"mark {position} must have 2 items, got {len(item)}"
            )
        time = _time(position, item[0])
        if previous is not None and time < previous:
            raise TipOverlapError(
                f"mark {position} time {time} is before the previous time "
                f"{previous}; marks must be in nondecreasing time order"
            )
        previous = time
        result.append((time, _tip(position, item[1])))
    return result


# --- the crossing check -----------------------------------------------------

def _crossing(pairs, window: int) -> tuple[int, int, int, int] | None:
    """Return the first A-B-A-B positions, or ``None``.

    For each first pair, use the earliest strictly later A, then B.
    Choosing a later third mark cannot yield an earlier fourth mark.
    """
    total = len(pairs)
    by_tip = defaultdict(list)
    for index, (time, tip) in enumerate(pairs):
        by_tip[tip].append((time, index))

    def next_mark(tip, after):
        marks = by_tip[tip]
        position = bisect_right(marks, (after, total))
        return marks[position] if position < len(marks) else None

    for i, (time_i, id_a) in enumerate(pairs):
        deadline = time_i + window
        for j in range(i + 1, total):
            time_j, id_b = pairs[j]
            if time_j > deadline:
                break
            if time_j == time_i or id_b == id_a:
                continue
            third = next_mark(id_a, time_j)
            if third is None or third[0] > deadline:
                break
            fourth = next_mark(id_b, third[0])
            if fourth is not None and fourth[0] <= deadline:
                return (i, j, third[1], fourth[1])
    return None


def verify_overlap(
    marks,
    *,
    window_ns: int = DEFAULT_WINDOW_NS,
) -> TipOverlapReport:
    """Return the witness (if any) and bounded counters for one caller-split run.

    ``marks`` is an iterable of ``(timestamp_ns, tip_id)`` in nondecreasing
    time order, from one uninterrupted single-scene clip that the caller already
    cut at black, dropped and ambiguous frames and at scene changes. See the
    module docstring for the rules. Raises :class:`TipOverlapError` for
    malformed input, non-hashable or boolean tip IDs, a negative or non-integer
    window, negative or non-integer timestamps, or a decreasing timestamp.
    """
    limit = _window(window_ns)
    pairs = _marks(marks)

    crossing = _crossing(pairs, limit) if pairs else None
    witness = None
    if crossing is not None:
        i, j, k, m = crossing
        witness = TipOverlapWitness(
            first_id=pairs[i][1],
            second_id=pairs[j][1],
            indices=(i, j, k, m),
            times_ns=(pairs[i][0], pairs[j][0], pairs[k][0], pairs[m][0]),
        )

    ordered_marks = sum(left[0] < right[0] for left, right in zip(pairs, pairs[1:]))

    return TipOverlapReport(
        witness=witness,
        window_ns=limit,
        marks=len(pairs),
        time_groups=ordered_marks + bool(pairs),
        ordered_marks=ordered_marks,
        tips=len({tip_id for _time, tip_id in pairs}),
    )


def find_overlap(marks, *, window_ns: int = DEFAULT_WINDOW_NS):
    """Return the A-B-A-B :class:`TipOverlapWitness`, or ``None``.

    ``None`` means only "no crossing observed in these marks". The caller must
    still have split the clip at black, dropped and ambiguous frames and at
    scene changes. Use :func:`verify_overlap` when the counters or the plain
    negative-result sentence are wanted too.
    """
    return verify_overlap(marks, window_ns=window_ns).witness
