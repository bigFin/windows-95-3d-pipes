# SPDX-License-Identifier: GPL-3.0-only
"""Build conservative perspective tile lists for the offline Pipes shader."""

from __future__ import annotations

import math
import sys
from collections.abc import Iterable

_CAMERA_Z = 75.0
# Pad in half-viewport units before mapping to tile indices. Allow for the
# shader's binary32 ray coordinates and add/scale/floor at tile boundaries,
# including near zero where a relative error on the projected point won't help.
_TILE_GUARD = 8 * 2.0**-23


def _finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    try:
        value = float(value)
    except OverflowError:
        raise ValueError(f"{name} must be a finite real number") from None
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite real number")
    return value


def _unit_projection(value: float, depth: float, extent: float) -> float:
    projected = value / depth
    if (sys.float_info.min <= abs(projected) < math.inf) or value == 0:
        return projected / extent
    # A finite input can give a subnormal or infinite intermediate projection
    # even when the final ratio is in view. Combine exponents in that case.
    v, ve = math.frexp(value)
    d, de = math.frexp(depth)
    e, ee = math.frexp(extent)
    try:
        return math.ldexp(v / (d * e), ve - de - ee)
    except OverflowError:
        return math.copysign(math.inf, value)


def _tile_span(
    lo: float, hi: float, near: float, far: float, extent: float, count: int,
) -> range:
    # With positive depth, each quotient reaches its extrema at endpoints.
    # Which depth gives the extremum depends on the coordinate's sign.
    low = _unit_projection(lo, near if lo < 0 else far, extent) - _TILE_GUARD
    high = _unit_projection(hi, near if hi > 0 else far, extent) + _TILE_GUARD
    if low > 1.0 or high < -1.0:
        return range(0)
    start = math.ceil((max(low, -1.0) + 1.0) * 0.5 * count) - 1
    stop = math.floor((min(high, 1.0) + 1.0) * 0.5 * count) + 1
    return range(max(0, start), min(count, stop))


def build_tile_table(
    boxes: Iterable[tuple[Iterable[float], Iterable[float]]],
    *,
    columns: int = 64,
    rows: int = 32,
    x_extent: float = 2.5,
) -> tuple[list[int], list[int]]:
    """Return tile offsets and zero-based primitive indices for world AABBs.

    The camera at (0, 0, 75) looks down -Z with a 90-degree vertical FOV.
    Tile ``r * columns + c`` has candidates in ``indices[offsets[t]:
    offsets[t + 1]]`` (``t`` is that tile index). The bottom-left tile is
    first, and candidates keep their input order. Touching a tile edge
    includes both tiles; the float guard can also add nearby candidates.

    Supply bounds that enclose the geometry as decoded by the shader. The
    tile guard covers coordinate arithmetic, not geometry packing errors.
    Dimensions must be positive integers and the extent positive and finite.
    A malformed, inverted, or nonfinite box raises ``ValueError``. So does
    any box not strictly in front of the camera (``hi_z >= 75``), even if
    it would be offscreen.
    """
    for name, value in (("columns", columns), ("rows", rows)):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{name} must be a positive integer")
    x_extent = _finite(x_extent, "x_extent")
    if x_extent <= 0:
        raise ValueError("x_extent must be positive")

    tiles: list[list[int]] = [[] for _ in range(rows * columns)]
    for index, box in enumerate(boxes):
        try:
            (lx, ly, lz), (hx, hy, hz) = box
        except (TypeError, ValueError):
            raise ValueError(f"box {index} must contain two xyz triples") from None
        lx, ly, lz, hx, hy, hz = (
            _finite(v, f"box {index} bounds") for v in (lx, ly, lz, hx, hy, hz)
        )
        if lx > hx or ly > hy or lz > hz:
            raise ValueError(f"box {index} must have ordered bounds")
        if hz >= _CAMERA_Z:
            raise ValueError(f"box {index} must be strictly in front of the camera plane")
        near, far = _CAMERA_Z - hz, _CAMERA_Z - lz
        xs = _tile_span(lx, hx, near, far, x_extent, columns)
        if not xs:
            continue
        for row in _tile_span(ly, hy, near, far, 1.0, rows):
            base = row * columns
            for col in xs:
                tiles[base + col].append(index)

    offsets = [0]
    indices: list[int] = []
    for tile in tiles:
        indices.extend(tile)
        offsets.append(len(indices))
    return offsets, indices
