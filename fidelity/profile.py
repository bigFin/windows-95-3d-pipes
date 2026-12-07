# SPDX-License-Identifier: GPL-3.0-only
"""Read one scanline of RGB values from two aligned RGB8 frames.

This tool exists to compare shading between a reference frame and a candidate
frame along a single straight line through a visible pipe. It samples exactly
the pixels at integer coordinates; it never resizes, crops, shifts, or aligns
the inputs, and it applies no tolerance or colour correction. If the two frames
are even one pixel apart in size, the comparison is refused rather than guessed
at.

Frame format
------------
A frame is ``(width, height, rgb)``: two positive ints and a ``bytes`` object
holding ``width * height * 3`` channel values in row-major order with row 0 at
the top, the same shape :func:`compare_frame.read_ppm` returns. Callers that
have a PPM file can pass ``read_ppm(path)`` directly.

Sampling
--------
:func:`profile` takes:

* ``axis="x"``: walk along row ``y = fixed`` and vary ``x``.
* ``axis="y"``: walk down column ``x = fixed`` and vary ``y``.

``start`` is inclusive and ``stop`` is exclusive, like a Python slice. Each
sampled coordinate must lie inside the frame, so for ``axis="x"`` the row is
``0 <= fixed < height`` and the columns are ``0 <= start < stop <= width``.
Returns a tuple of ``(r, g, b)`` integer triples in coordinate order.

The CLI prints one tab-separated row per sampled coordinate: the coordinate,
then the reference triple, then the candidate triple, for example
``12\t(255, 128, 0)\t(250, 130, 2)``. It exits 0 on success and 2 when an
input is unreadable or malformed, the frame sizes disagree, or the requested
range is invalid.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from compare_frame import read_ppm

__all__ = ["FrameMismatch", "main", "profile"]

AXES = ("x", "y")


class FrameMismatch(ValueError):
    """The two frames cannot be compared because their sizes disagree."""


def _check_frame(name: str, frame) -> tuple[int, int, bytes]:
    """Validate one ``(width, height, rgb)`` frame and return its parts."""
    try:
        width, height, rgb = frame
    except (TypeError, ValueError):
        raise ValueError(
            f"{name} frame must be a (width, height, rgb) triple"
        ) from None
    for label, value in (("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(
                f"{name} {label} must be an int, got {type(value).__name__}"
            )
        if value <= 0:
            raise ValueError(f"{name} {label} must be positive, got {value}")
    if not isinstance(rgb, (bytes, bytearray)):
        raise ValueError(f"{name} raster must be bytes, got {type(rgb).__name__}")
    expected = width * height * 3
    if len(rgb) != expected:
        raise ValueError(
            f"{name} raster has {len(rgb)} bytes, expected {expected} "
            f"for {width}x{height} RGB8"
        )
    return width, height, bytes(rgb)


def _check_int(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {type(value).__name__}")
    return value


def profile(reference, candidate, *, axis, fixed, start, stop) -> tuple:
    """Return ``((ref_rgb, cand_rgb), ...)`` for each sampled coordinate.

    ``reference`` and ``candidate`` are ``(width, height, rgb)`` frames of the
    same size. Each item pairs an int triple from the reference with the int
    triple at the same coordinate in the candidate, in ``start`` to ``stop``
    order. See the module docstring for the meaning of ``axis``, ``fixed``,
    ``start`` and ``stop``. Raises :class:`FrameMismatch` for a size
    disagreement and ``ValueError`` for a malformed frame or an invalid range.
    """
    # Accept a non-string value here rather than an unhashable one crashing.
    if not isinstance(axis, str) or axis not in AXES:
        raise ValueError(f"axis must be 'x' or 'y', got {axis!r}")
    width, height, ref_rgb = _check_frame("reference", reference)
    other_width, other_height, out_rgb = _check_frame("candidate", candidate)
    if (width, height) != (other_width, other_height):
        raise FrameMismatch(
            f"dimension mismatch: {width}x{height} vs {other_width}x{other_height}"
        )

    fixed = _check_int("fixed", fixed)
    start = _check_int("start", start)
    stop = _check_int("stop", stop)
    line_length = width if axis == "x" else height
    across_length = height if axis == "x" else width
    if not 0 <= fixed < across_length:
        raise ValueError(
            f"fixed must be in [0, {across_length}) for axis {axis!r}, got {fixed}"
        )
    if not 0 <= start < stop <= line_length:
        raise ValueError(
            f"range must satisfy 0 <= start < stop <= {line_length} for "
            f"axis {axis!r}, got start {start}, stop {stop}"
        )

    values = []
    for position in range(start, stop):
        x, y = (position, fixed) if axis == "x" else (fixed, position)
        offset = (y * width + x) * 3
        values.append(
            (
                tuple(ref_rgb[offset : offset + 3]),
                tuple(out_rgb[offset : offset + 3]),
            )
        )
    return tuple(values)


def format_rows(start: int, values) -> list[str]:
    """Return one TSV line per sample: coordinate, reference, candidate."""
    return [
        f"{coordinate}\t{reference}\t{candidate}"
        for coordinate, (reference, candidate) in zip(
            range(start, start + len(values)), values
        )
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Print paired reference/candidate RGB values along one row or "
            "column of two same-size RGB8 PPM frames, without alignment."
        )
    )
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument(
        "--axis",
        choices=AXES,
        required=True,
        help="'x' walks row y=fixed, 'y' walks column x=fixed",
    )
    parser.add_argument(
        "--fixed", type=int, required=True, help="the constant coordinate"
    )
    parser.add_argument(
        "--start", type=int, required=True, help="first coordinate, inclusive"
    )
    parser.add_argument(
        "--stop", type=int, required=True, help="last coordinate, exclusive"
    )
    args = parser.parse_args(argv)

    frames = []
    for path in (args.reference, args.candidate):
        try:
            frames.append(read_ppm(path))
        except (OSError, ValueError) as error:
            print(f"fidelity.profile: {path}: {error}", file=sys.stderr)
            return 2

    try:
        values = profile(
            *frames,
            axis=args.axis,
            fixed=args.fixed,
            start=args.start,
            stop=args.stop,
        )
    except ValueError as error:
        print(f"fidelity.profile: {error}", file=sys.stderr)
        return 2

    for row in format_rows(args.start, values):
        print(row)
    return 0


if __name__ == "__main__":
    sys.exit(main())
