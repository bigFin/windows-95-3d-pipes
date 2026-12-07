# SPDX-License-Identifier: GPL-3.0-only
"""Stream two RGB8 frame sequences and score exact per-frame difference.

This module answers one narrow question for fidelity work: over a declared
inclusive range of frame indices, how many RGB bytes differ between a
reference stream and a candidate stream, and where does the first difference
sit? It is synthetic-only: it reads nothing from disk and knows nothing about
ffmpeg, PPM files, or the original screensaver. The caller (the parent
pipeline) supplies two iterators of ``(frame_index, frame)`` pairs, and this
module applies the comparison rules mechanically.

Stream contract
---------------
Each stream yields ``(frame_index, payload)``:

* ``frame_index`` is a non-negative integer.
* ``payload`` is either ``None``, meaning the frame is ambiguous or unpaired
  (for example a capture that could not be read), or ``(width, height,
  rgb_bytes)`` with positive integer dimensions and a bytes-like raster whose
  length is exactly ``width * height * 3``.

Indices must strictly increase within a stream: no duplicate, no omission
inside the stream, no decrease. A stream that does not end after the last
frame of the declared range is an error too ("extra"), and so is a stream
that still has frames available when the run has consumed the whole declared
range. Missing or extra indices are never silently skipped; they raise
:class:`SequenceError` with the offending index named.

Declared range and alignment
----------------------------
``first`` and ``last`` are inclusive and both required. Every index in
``first..last`` must be delivered by *both* streams and no index outside it
may be delivered. The first delivered index must equal ``first`` and the last
delivered index must equal ``last``. The two streams are advanced together,
so every in-range index appears exactly once per stream and the comparison is
never off by one frame.

A ``None`` payload on either side marks the frame as **unaligned**. An
unaligned frame can never pass: the whole run fails, but its other frames are
still scored so the caller gets a complete report instead of stopping at the
first ambiguity.

And exact gate
--------------
Per frame with both rasters present:

* If the raw rasters are equal (bytes equality fast path), the frame is exact.
* Otherwise, rasters of different sizes (a width/height mismatch) are
  unaligned, and a byte count that does not match the declared size is
  reported invalid by the validator rather than compared.
* Rasters of the same size are compared byte by byte. ``differing_bytes``
  counts every RGB channel whose value differs, not the number of pixels and
  not a hash. The run's ``exact_bytes`` is the number of equal RGB bytes.

The overall result passes only when every declared frame was aligned and
exactly equal. ``mismatch_frames`` counts aligned frames with at least one
differing byte; ``unaligned_frames`` counts frames marked ``None`` including a
size mismatch, so ``total_frames == exact_frames + mismatch_frames +
unaligned_frames`` always holds.

Memory
------
The summary is bounded: the caller retains at most one reference frame and
one candidate frame at a time. The optional ``diagnostics`` iterator yields
one :class:`FrameComparison` per declared frame and then stops. The optional
``on_frame`` callback receives each :class:`FrameComparison` as it is scored
and is never retained.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

__all__ = [
    "FrameComparison",
    "SequenceError",
    "SequenceResult",
    "compare_sequence",
    "iter_comparisons",
    "summarize",
]


class SequenceError(ValueError):
    """A stream violates the declared range or frame contract."""


@dataclass(frozen=True)
class FrameComparison:
    """Exact outcome for one declared frame index.

    ``reference`` and ``candidate`` are the ``(width, height)`` pairs when a
    raster was delivered, or ``None`` otherwise. ``aligned`` is true only when
    both rasters were present and had the same size. ``differing_bytes`` is
    ``-1`` for an unaligned frame, because there is no byte-wise answer to
    give. ``first_byte`` is the zero-based offset of the first differing RGB
    byte within the rasters, or ``None`` when none was found (exact or
    unaligned).
    """

    frame_index: int
    reference: tuple | None
    candidate: tuple | None
    aligned: bool
    exact: bool
    differing_bytes: int
    first_byte: int | None

    @property
    def matching_bytes(self) -> int | None:
        """``total - differing_bytes`` when the rasters are aligned."""
        if not self.aligned:
            return None
        width, height = self.reference
        return width * height * 3 - self.differing_bytes

    @property
    def first_pixel(self) -> tuple | None:
        """Zero-based ``(x, y)`` of the first differing byte, if any."""
        if self.first_byte is None or self.reference is None:
            return None
        width = self.reference[0]
        return (self.first_byte % (width * 3)) // 3, self.first_byte // (width * 3)


@dataclass(frozen=True)
class SequenceResult:
    """Bounded-memory summary of one declared inclusive range.

    ``passed`` is true only when ``total_frames == exact_frames``,
    ``mismatch_frames == 0`` and ``unaligned_frames == 0``. ``bytes_total``
    counts the RGB bytes of every aligned frame compared; frames that were
    unaligned contribute nothing because they have no common raster.
    ``first_mismatch`` is the frame index of the lowest declared frame that
    was not exact, or ``None`` when the whole range passed.
    """

    first: int
    last: int
    total_frames: int
    exact_frames: int
    mismatch_frames: int
    unaligned_frames: int
    differing_bytes: int
    bytes_total: int
    first_mismatch: int | None
    first_mismatch_byte: int | None

    @property
    def exact_bytes(self) -> int:
        """RGB bytes that were compared and found equal."""
        return self.bytes_total - self.differing_bytes

    @property
    def passed(self) -> bool:
        return (
            self.total_frames == self.last - self.first + 1
            and self.exact_frames == self.total_frames
            and self.mismatch_frames == 0
            and self.unaligned_frames == 0
            and self.differing_bytes == 0
        )


def _index(name: str, value, expected_min: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SequenceError(f"{name} must be an integer, got {type(value).__name__}")
    if value < 0:
        raise SequenceError(f"{name} must be non-negative, got {value}")
    if value < expected_min:
        raise SequenceError(
            f"{name} {value} is not greater than the previous frame {expected_min - 1}"
        )
    return value


def _range_bound(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SequenceError(f"{name} must be an integer, got {type(value).__name__}")
    if value < 0:
        raise SequenceError(f"{name} must be non-negative, got {value}")
    return value


def _dimension(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SequenceError(f"{name} must be an integer, got {type(value).__name__}")
    if value <= 0:
        raise SequenceError(f"{name} must be positive, got {value}")
    return value


def _frame(name: str, frame_index: int, payload) -> tuple | None:
    """Validate one payload and return ``(width, height, memoryview)`` or None."""
    if payload is None:
        return None
    if isinstance(payload, (str, bytes, bytearray, memoryview)):
        raise SequenceError(
            f"{name} frame {frame_index} payload must be (width, height, "
            "rgb_bytes) or None, not a bare buffer"
        )
    try:
        size = len(payload)
    except TypeError:
        raise SequenceError(
            f"{name} frame {frame_index} payload must be (width, height, "
            f"rgb_bytes) or None, got {type(payload).__name__}"
        ) from None
    if size != 3:
        raise SequenceError(
            f"{name} frame {frame_index} payload must have 3 items "
            f"(width, height, rgb_bytes), got {size}"
        )
    width = _dimension(f"{name} frame {frame_index} width", payload[0])
    height = _dimension(f"{name} frame {frame_index} height", payload[1])
    raster = payload[2]
    if not isinstance(raster, (bytes, bytearray, memoryview)):
        raise SequenceError(
            f"{name} frame {frame_index} rgb_bytes must be bytes-like, "
            f"got {type(raster).__name__}"
        )
    view = memoryview(raster)
    if view.format not in ("B", "b") or view.ndim != 1 or view.itemsize != 1:
        view = view.cast("B") if view.c_contiguous else None
        if view is None:
            raise SequenceError(
                f"{name} frame {frame_index} rgb_bytes must be a contiguous "
                "one-byte buffer"
            )
    expected = width * height * 3
    if len(view) != expected:
        raise SequenceError(
            f"{name} frame {frame_index} rgb_bytes has {len(view)} bytes, "
            f"expected {expected} for {width}x{height} RGB8"
        )
    return (width, height, view)


def _pair(name: str, item) -> tuple:
    """Return ``(frame_index, payload)`` from one raw stream item."""
    if isinstance(item, (str, bytes)) or not isinstance(item, (tuple, list)):
        raise SequenceError(
            f"{name} stream must yield (frame_index, payload) pairs, "
            f"got {type(item).__name__}"
        )
    if len(item) != 2:
        raise SequenceError(
            f"{name} stream must yield (frame_index, payload) pairs with 2 "
            f"items, got {len(item)}"
        )
    return item[0], item[1]


def _pull(name: str, iterator: Iterator) -> tuple:
    """Return ``(frame_index, payload)`` for the next item and normalise it."""
    try:
        item = next(iterator)
    except StopIteration:
        raise SequenceError(f"{name} stream ended early") from None
    return _pair(name, item)


def _differ(reference: bytes, candidate: bytes) -> tuple:
    """Return ``(count, first_offset)`` of differing bytes, or ``(0, None)``.

    Callers should try plain equality first; this helper only runs on frames
    already known to differ.
    """
    if reference == candidate:
        return 0, None
    first = None
    count = 0
    for offset in range(len(reference)):
        if reference[offset] != candidate[offset]:
            count += 1
            if first is None:
                first = offset
    return count, first


def _extend(name: str, iterator: Iterator, expected: int) -> tuple | None:
    """Consume the next item and require its index to be ``expected``."""
    index, payload = _pull(name, iterator)
    index = _index(f"{name} frame_index", index, 0)
    if index != expected:
        if index < expected:
            raise SequenceError(
                f"{name} stream repeated or decreased to frame {index}, "
                f"expected {expected}"
            )
        raise SequenceError(
            f"{name} stream skipped frame {expected} and jumped to {index}"
        )
    return _frame(name, index, payload)


def _next_optional(name: str, iterator: Iterator) -> tuple | None:
    """Return the next validated pair or ``None`` at a clean end of stream."""
    try:
        item = next(iterator)
    except StopIteration:
        return None
    index, payload = _pair(name, item)
    index = _index(f"{name} frame_index", index, 0)
    return (index, _frame(name, index, payload))


def iter_comparisons(
    reference: Iterator,
    candidate: Iterator,
    *,
    first: int,
    last: int,
) -> Iterator[FrameComparison]:
    """Yield one :class:`FrameComparison` per declared frame, then stop.

    Both iterators are consumed in lockstep from ``first`` through ``last``.
    Any contract violation raises :class:`SequenceError` immediately; a
    partially consumed iterator is not rewound. The caller may raise while
    iterating to stop early; the iterators are left as they were, so a
    diagnostic caller that abandons the range simply stops pulling.
    """
    first = _range_bound("first", first)
    last = _range_bound("last", last)
    if last < first:
        raise SequenceError(f"last {last} is before first {first}")

    for index in range(first, last + 1):
        reference_frame = _extend("reference", reference, index)
        candidate_frame = _extend("candidate", candidate, index)

        reference_size = None if reference_frame is None else reference_frame[:2]
        candidate_size = None if candidate_frame is None else candidate_frame[:2]

        aligned = (
            reference_frame is not None
            and candidate_frame is not None
            and reference_size == candidate_size
        )
        if not aligned:
            yield FrameComparison(
                frame_index=index,
                reference=reference_size,
                candidate=candidate_size,
                aligned=False,
                exact=False,
                differing_bytes=-1,
                first_byte=None,
            )
            continue

        left = reference_frame[2]
        right = candidate_frame[2]
        if left == right:
            count, first_byte = 0, None
        else:
            count, first_byte = _differ(bytes(left), bytes(right))
        yield FrameComparison(
            frame_index=index,
            reference=reference_size,
            candidate=candidate_size,
            aligned=True,
            exact=count == 0,
            differing_bytes=count,
            first_byte=first_byte,
        )

    # Both streams must stop exactly at the end of the declared range.
    extra_reference = _next_optional("reference", reference)
    if extra_reference is not None:
        raise SequenceError(
            f"reference stream has extra frame {extra_reference[0]} after "
            f"declared last frame {last}"
        )
    extra_candidate = _next_optional("candidate", candidate)
    if extra_candidate is not None:
        raise SequenceError(
            f"candidate stream has extra frame {extra_candidate[0]} after "
            f"declared last frame {last}"
        )


def summarize(comparisons) -> SequenceResult:
    """Fold :class:`FrameComparison` objects into a :class:`SequenceResult`.

    ``comparisons`` is any iterable in ascending declared-frame order. The
    fold keeps only counters, so memory does not grow with the number of
    frames.
    """
    first = None
    last = None
    total = 0
    exact_frames = 0
    mismatch_frames = 0
    unaligned_frames = 0
    differing_bytes = 0
    bytes_total = 0
    first_mismatch = None
    first_mismatch_byte = None

    for comparison in comparisons:
        index = comparison.frame_index
        if last is not None and index != last + 1:
            raise SequenceError(
                f"summary out of order: frame {index} follows frame {last}"
            )
        if first is None:
            first = index
        last = index
        total += 1
        if comparison.aligned:
            bytes_total += comparison.reference[0] * comparison.reference[1] * 3
            differing_bytes += comparison.differing_bytes
        if comparison.exact:
            exact_frames += 1
        elif not comparison.aligned:
            unaligned_frames += 1
        else:
            mismatch_frames += 1
        if not comparison.exact and first_mismatch is None:
            first_mismatch = index
            first_mismatch_byte = comparison.first_byte

    if first is None:
        raise SequenceError("cannot summarize an empty comparison stream")
    return SequenceResult(
        first=first,
        last=last,
        total_frames=total,
        exact_frames=exact_frames,
        mismatch_frames=mismatch_frames,
        unaligned_frames=unaligned_frames,
        differing_bytes=differing_bytes,
        bytes_total=bytes_total,
        first_mismatch=first_mismatch,
        first_mismatch_byte=first_mismatch_byte,
    )


def compare_sequence(
    reference: Iterator,
    candidate: Iterator,
    *,
    first: int,
    last: int,
    on_frame: Callable[[FrameComparison], None] | None = None,
) -> SequenceResult:
    """Score one inclusive frame range and return its exact summary.

    ``on_frame``, when supplied, is called with each
    :class:`FrameComparison` in ascending frame order before the next frame is
    pulled. An exception raised by the callback propagates. Use
    :func:`iter_comparisons` directly when the caller wants to stop early on
    its own terms.
    """
    comparisons = iter_comparisons(reference, candidate, first=first, last=last)
    if on_frame is None:
        return summarize(comparisons)

    def observed():
        for comparison in comparisons:
            on_frame(comparison)
            yield comparison

    return summarize(observed())
