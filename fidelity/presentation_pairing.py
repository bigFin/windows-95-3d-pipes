# SPDX-License-Identifier: GPL-3.0-only
"""Pair one bounded screen region with one plausible final writer.

Unlike :mod:`fidelity.visibility`, which turns any overlap into an ambiguous
sample, this module keeps the last state that was *proved* complete and does
not reject overlapping write candidates outright. It answers one narrow
question for one predeclared root rectangle: at read time, which drawable
label (if any) could be the one whose completed update the screen shows?

The caller's job
----------------
The caller owns nearly everything this module cannot know:

* ``root`` is the X11 read's time bracket for a rectangle the caller chose.
  No geometry is computed here.
* ``writes`` is the list of every event that the caller has confirmed can
  touch that root rectangle. If an event is missing, no result here can notice.
* Each write carries a ``label`` (the source drawable/context identity, any
  hashable value) and whether the caller considers it *qualified*. A qualified
  write is one whose bracket is trusted for this pairing. An unqualified write
  still invalidates the state, because it could have changed the pixels, but
  it can never be the witness.
* ``coverage`` is a ``Bracket`` of times over which the caller guarantees the
  write list is complete. Reads that are not wholly inside it are refused
  rather than assumed to have no writes. There is no notion of "no writes
  after the trace".
* ``completion`` is the qualified end of potentially visible work, or
  ``None`` if it might still be in flight. It is not proof that the root
  displays the source pixels; comparing the paired images tests that.
* A qualified label should identify the particular sampled write (for
  example, a drawable plus sequence number), not merely its source.

Times are integer nanoseconds on one monotonic clock. Brackets are inclusive
at both ends and the caller asserts them. A write occupies the closed interval
from ``start`` to ``completion``. A write with an unknown completion might
still be in flight, so it leaves no later state.

Rules
-----
1. **Reads are strict.** A read is proved only when its start is *strictly
   after* the completion of the last proved completed qualified write and its
   end is *strictly before* the start of every write that could still be in
   flight. Touching either edge is unscored.
2. **Ties are poison.** Any overlap among write intervals, or two intervals
   that only touch at one instant, leaves no unique final writer. The whole
   cluster is poisoned forever: later reads are ``POISONED_CLUSTER`` even
   after it ends. Only a later *wholly disjoint* qualified write with a proved
   completion clears the poison, by replacing an unknown final state with a
   new proved one.
3. **Unqualified writes are silent but real.** A disjoint unqualified write
   starts a new last state that no label can name. Reads after it are
   ``UNKNOWN_WRITER``, and a later disjoint qualified write recovers.
4. **Unproved completion spooks later reads.** A write with
   ``completion = None`` may change the root at any time, so any read at or
   after its start is ``UNPROVEN_COMPLETION``. Nothing proves when or whether
   it ended, and nothing proves a later write replaced it, so the rest of the
   coverage stays ``UNPROVEN_COMPLETION``.
5. **A read inside a write is unscored.** A read must sit strictly in a gap
   between writes: its start after a writer's completion and its end before
   the next writer's start. A read that begins or ends inside a write is
   ``UNKNOWN_WRITER``, even when that write is qualified, because the read's
   opening or closing instant is not proved to show one whole state.

Conservative edge decisions
---------------------------
* A read not strictly inside ``coverage`` is ``OUTSIDE_COVERAGE``.
* An empty read (``start == end``) is rejected with ``ValueError``: a read can
  be in flight at an instant, so an instant proves nothing.
* ``Bracket`` already rejects non-integer, negative or reversed times.
* A write that starts after ``coverage.end`` raises ``ValueError``: the caller
  promised completeness only inside the coverage. A write may start before
  ``coverage.start``; it may invalidate a read, but cannot be its witness
  because the trace does not cover its entire interval.
* A reversed unqualified completion is treated like an unknown completion
  (``UNPROVEN_COMPLETION``). A reversed qualified completion raises
  ``ValueError``, because that bracket was presented as trusted.
* A qualified write must have a hashable, non-``None`` label.
* ``writes`` must be an iterable of :class:`Write`; strings are rejected.

Result
------
:func:`pair` returns a :class:`Pairing`. ``scored`` says whether the read has
one qualified writer. With no such write, ``NO_WITNESS`` does not assert
anything about the starting pixels. Other unscored reasons are
``OUTSIDE_COVERAGE``, ``POISONED_CLUSTER``, ``UNPROVEN_COMPLETION``,
``AMBIGUOUS_ORDER`` or ``UNKNOWN_WRITER``.

``AMBIGUOUS_ORDER`` is reported when the read spans more than one separate
effect (for example one wide read covering a qualified write and a later
disjoint write). No single writer is the last state for the whole read.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from fidelity.visibility import Bracket

__all__ = [
    "AMBIGUOUS_ORDER",
    "NO_WITNESS",
    "OUTSIDE_COVERAGE",
    "POISONED_CLUSTER",
    "UNKNOWN_WRITER",
    "UNPROVEN_COMPLETION",
    "Pairing",
    "Write",
    "pair",
]

OUTSIDE_COVERAGE = "outside_coverage"
POISONED_CLUSTER = "poisoned_cluster"
UNPROVEN_COMPLETION = "unproven_completion"
AMBIGUOUS_ORDER = "ambiguous_order"
NO_WITNESS = "no_witness"
UNKNOWN_WRITER = "unknown_writer"


@dataclass(frozen=True)
class Write:
    """One write candidate for the root rectangle, supplied by the caller.

    ``start`` is the earliest instant any part of the update could be visible.
    ``completion`` is the instant by which the whole write is proved ended,
    or ``None`` when the caller cannot prove it. ``label`` names the source
    drawable or context; it is required when ``qualified`` is true because
    only a qualified write can be the witness. When ``qualified`` is false the
    label is optional and never used. ``qualified`` is the caller's claim that
    the label and the bracket are trusted for this pairing.
    """

    label: object
    start: int
    completion: int | None
    qualified: bool


@dataclass(frozen=True)
class Pairing:
    """Outcome of :func:`pair`.

    ``scored`` is true only when the read has one proved final state.
    ``witness`` is that writer's label, or ``None`` when ``scored`` is false.
    ``reason`` is ``None`` when scored and one of the module constants
    otherwise.
    """

    scored: bool
    witness: object | None
    reason: str | None


# --- validation -------------------------------------------------------------

def _bracket(name, value):
    if not isinstance(value, Bracket):
        raise TypeError(f"{name} must be a fidelity.visibility.Bracket")
    return value


def _write(index, value):
    if not isinstance(value, Write):
        raise TypeError(f"write {index} must be a Write")
    if isinstance(value.start, bool) or not isinstance(value.start, int):
        raise TypeError(f"write {index} start must be integer nanoseconds")
    if value.start < 0:
        raise ValueError(f"write {index} start must be nonnegative")
    completion = value.completion
    if completion is not None:
        if isinstance(completion, bool) or not isinstance(completion, int):
            raise TypeError(
                f"write {index} completion must be integer nanoseconds or None"
            )
        if completion < 0:
            raise ValueError(f"write {index} completion must be nonnegative")
        if value.qualified and completion < value.start:
            raise ValueError(f"qualified write {index} completes before it starts")
    if not isinstance(value.qualified, bool):
        raise TypeError(f"write {index} qualified must be a bool")
    if value.qualified:
        if value.label is None:
            raise ValueError(f"write {index} is qualified but has no witness label")
        try:
            hash(value.label)
        except TypeError:
            raise TypeError(f"write {index} label must be hashable") from None
    return value


def _checked_writes(writes, coverage):
    if isinstance(writes, (str, bytes)) or not isinstance(writes, Iterable):
        raise TypeError("writes must be an iterable of Write")
    parsed = [_write(i, w) for i, w in enumerate(writes)]
    for i, write in enumerate(parsed):
        if write.start > coverage.end:
            raise ValueError(
                f"write {i} starts at {write.start}, after coverage ends at "
                f"{coverage.end}; the write list is complete only inside the "
                "coverage"
            )
    return [
        replace(write, qualified=False) if write.start <= coverage.start else write
        for write in parsed
    ]


# --- interval structure -----------------------------------------------------

def _span(write: Write):
    """Return ``(start, end)`` with ``end = None`` for an unproved completion.

    A reversed unqualified completion is also treated as unproved: the caller
    did not supply a usable end.
    """
    end = write.completion
    if end is None or (not write.qualified and end < write.start):
        return write.start, None
    return write.start, end


def _touching(low_a, high_a, low_b, high_b):
    """Closed intervals (``None`` means open-ended) overlap or touch."""
    if high_a is None or high_b is None:
        return True
    return low_a <= high_b and low_b <= high_a


def _clusters(writes):
    """Group writes into clusters; overlapping or touching writes join.

    Each cluster is a ``(start, end, tiles_read, members)`` tuple. ``end`` is
    ``None`` while any member has an unproved completion: because its end is
    unknown, it is treated as touching every later write, so that neither a
    tie nor a silent replacement can be inferred. The caller may instead end
    coverage where the proof runs out.
    """
    clusters = []
    def order(write):
        start, end = _span(write)
        return start, -1 if end is None else end

    for write in sorted(writes, key=order):
        start, end = _span(write)
        if clusters:
            low, high, tiles, members = clusters[-1]
            if _touching(low, high, start, end):
                new_high = None if high is None or end is None else max(high, end)
                members.append(write)
                clusters[-1] = (low, new_high, tiles, members)
                continue
        clusters.append((start, end, write.qualified, [write]))
    return clusters


def _witness(cluster):
    """Return ``(reason, label)`` for a cluster wholly before a read.

    ``reason`` is ``None`` for a single qualified completed write, and the
    label is then its witness. Otherwise the reason is one of the module
    constants and the label is ``None``.
    """
    _, _, tiles, members = cluster
    if len(members) > 1:
        return POISONED_CLUSTER, None
    [only] = members
    if _span(only)[1] is None:
        return UNPROVEN_COMPLETION, None
    if not only.qualified:
        return UNKNOWN_WRITER, None
    return None, only.label


# --- pairing ----------------------------------------------------------------

def pair(root: Bracket, writes, coverage: Bracket) -> Pairing:
    """Pair the root rectangle with the latest provable final writer.

    ``root`` and ``coverage`` are :class:`fidelity.visibility.Bracket` values
    on one integer nanosecond clock. The read is the closed interval ``root``;
    ``coverage`` is the closed interval over which the caller guarantees the
    write list is complete. ``writes`` is every write that can reach the root,
    in any order, each a :class:`Write`.

    Returns a :class:`Pairing`. Raises ``TypeError`` for wrong types and
    ``ValueError`` for an empty read, a write after coverage, a qualified
    write without a hashable label, or a reversed qualified completion.

    The caller confirms that every event touching the root rectangle is
    listed. This function cannot detect a missing event and never assumes the
    trace says anything about time outside ``coverage``.
    """
    root = _bracket("root", root)
    coverage = _bracket("coverage", coverage)
    if root.start == root.end:
        raise ValueError("read must not be empty; an instant can be in flight")
    checked = _checked_writes(writes, coverage)
    if root.start <= coverage.start or root.end >= coverage.end:
        return Pairing(False, None, OUTSIDE_COVERAGE)
    clusters = _clusters(checked)
    return _resolve(root, clusters)


def _resolve(root: Bracket, clusters) -> Pairing:
    """Decide the read from its position between ordered, non-touching clusters.

    A read is scored only when it sits strictly between proved states: its
    start is strictly after the last completed qualified write's completion,
    and its end is strictly before the start of the next write. A read that
    touches or lies inside a write is unscored, because the opening or ending
    instant is then not proved to show one whole state.
    """
    read_start, read_end = root.start, root.end
    label = None
    state = NO_WITNESS
    index = 0

    # Fold every cluster proved finished strictly before the read starts.
    for index, cluster in enumerate(clusters):
        if cluster[1] is None or cluster[1] >= read_start:
            break
        reason, value = _witness(cluster)
        if reason is None:
            # A completed qualified write names a fresh state and clears a tie.
            state, label = None, value
        elif state == POISONED_CLUSTER:
            # Only a completed qualified write (handled above) clears a tie.
            continue
        else:
            state, label = reason, None
    else:
        return Pairing(state is None, label, state)

    # A read is scored only when it sits strictly between proved states: after
    # the last completed qualified write and before the next write starts.
    first = clusters[index]
    if first[0] <= read_end:
        if state == POISONED_CLUSTER:
            # A tie before the read leaves its final state unproved.
            return Pairing(False, None, POISONED_CLUSTER)
        if first[1] is None:
            return Pairing(False, None, UNPROVEN_COMPLETION)
        if len(first[3]) > 1:
            # The read touches a tied cluster.
            return Pairing(False, None, POISONED_CLUSTER)
        if not first[2]:
            return Pairing(False, None, UNKNOWN_WRITER)
        if first[0] < read_start:
            # The read begins strictly inside this write (it survived the fold
            # because it ends at or after the read start).
            return Pairing(False, None, UNKNOWN_WRITER)
        # The read begins in the gap but reaches into this write.
        return Pairing(False, None, AMBIGUOUS_ORDER)

    if state is not None:
        return Pairing(False, None, state)
    return Pairing(True, label, None)
