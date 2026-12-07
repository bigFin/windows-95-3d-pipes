# SPDX-License-Identifier: GPL-3.0-only
"""Seeded procedural tile clear for the generated replay preview.

This module makes a *preview* of the screen-clearing step in the Windows 95
3D Pipes saver: the frame is cut into a regular grid of square tiles, the
tiles are put into a seeded pseudo-random order, and a fixed number of tiles
per frame are painted black until the whole frame is empty. It does not read
a capture, does not recover the original choice or order, and does not claim
the original cadence. It is an independent approximation with a top-level
promise that is easy to check:

* **Determinism.** The same ``(width, height, seed, ...)`` gives the same
  sequence of rectangles. A different seed gives a different order.
* **Exact once-only coverage.** Every pixel inside the display belongs to
  exactly one tile, and every tile is emitted exactly once. Tiles are
  clipped to the display, so the widths and heights at the right and bottom
  edges can be smaller than the nominal tile size.
* **Append-only, non-overlapping batches.** Each frame adds a batch of
  rectangles and never repeats or moves an earlier one.
* **An explicit empty frame.** The final frame contains nothing, so a
  consumer that applies the batches in order gets a fully black frame with
  no "did I forget a tile" doubt.

The rectangles use OpenGL's bottom-left coordinates ``(x, y, width, height)``,
so they can be passed straight to :func:`replay_clear.replay`, which expects
exactly that form. The function :func:`apply` here is a small convenience for
the common case; the parent may also call ``replay_clear.replay`` directly.

Example::

    batches = clear_batches(640, 480, seed=7, tiles_per_frame=64,
                            tile_size=6)
    rgb = bytes(width * height * 3)  # or a rendered frame
    for rectangles in batches:
        rgb = apply(640, 480, rgb, rectangles)

Only pure functions live here; no file, network, or process access.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Sequence
from typing import Any, Iterator

__all__ = [
    "DEFAULT_TILE_SIZE",
    "Rect",
    "batches",
    "clear_batches",
    "tile_grid",
    "tile_order",
]

# A square side in display pixels. The saver's 6x6 write size was observed in
# one Wine capture (see docs/fidelity-plan.md); it is a useful default shape,
# not a recovered original constant.
DEFAULT_TILE_SIZE = 6

# Either a list or tuple; kept as an alias for the documented return shape.
Rect = list


# --- validation -------------------------------------------------------------

def _integer(name: str, value: Any, *, minimum: int) -> int:
    """Accept a real ``int`` (not a ``bool``) of at least ``minimum``."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    return value


# --- grid and order ---------------------------------------------------------

def tile_grid(width: int, height: int,
              tile_size: int = DEFAULT_TILE_SIZE) -> list:
    """Return the clipped tiles of a ``width`` x ``height`` display in order.

    Tiles are listed row by row from the bottom of the display upward, and
    left to right within a row. Each tile is ``(x, y, tile_width,
    tile_height)`` in OpenGL bottom-left coordinates. Only the last column
    and last row are clipped when the size does not divide evenly; every tile
    has a positive width and height, and the tiles never overlap.
    """
    width = _integer("width", width, minimum=1)
    height = _integer("height", height, minimum=1)
    tile_size = _integer("tile_size", tile_size, minimum=1)
    tiles = []
    for y in range(0, height, tile_size):
        low = min(tile_size, height - y)
        for x in range(0, width, tile_size):
            tiles.append([x, y, min(tile_size, width - x), low])
    return tiles


def tile_order(width: int, height: int, seed: int,
               tile_size: int = DEFAULT_TILE_SIZE) -> list:
    """Return the grid tiles in the seeded order the clear will paint them.

    The order is a full permutation produced by
    ``random.Random(seed).shuffle`` over the tiles from :func:`tile_grid`.
    It is deterministic for a given Python version (the standard library
    documents that ``random``'s sequence may change between versions, so pin
    the version if the order must survive an upgrade).
    """
    seed = _integer("seed", seed, minimum=0)
    tiles = tile_grid(width, height, tile_size)
    random.Random(seed).shuffle(tiles)
    return tiles


# --- batches ----------------------------------------------------------------

def batches(width: int, height: int, seed: int, *,
            tiles_per_frame: int = 1,
            tile_size: int = DEFAULT_TILE_SIZE) -> list:
    """Return the per-frame rectangle lists, ending with one empty frame.

    Each frame is a list of clipped rectangles in painter order. Every
    rectangle appears in exactly one frame, and no frame repeats an earlier
    one. The last frame is always an empty list, so ``len(result) - 1`` is
    the number of frames that paint at least one tile.

    ``tiles_per_frame`` is the number of tiles painted in each painting
    frame; the last painting frame may hold fewer when the grid is not an
    exact multiple. Calling :func:`apply` once per frame in order leaves an
    all-black ``width`` x ``height`` RGB8 frame.
    """
    tiles_per_frame = _integer("tiles_per_frame", tiles_per_frame, minimum=1)
    order = tile_order(width, height, seed, tile_size)
    result = [order[index:index + tiles_per_frame]
              for index in range(0, len(order), tiles_per_frame)]
    result.append([])
    return result


def clear_batches(width: int, height: int, seed: int, *,
                  tiles_per_frame: int = 1,
                  tile_size: int = DEFAULT_TILE_SIZE) -> Iterator[list]:
    """Yield :func:`batches` lazily, one rectangle list per frame.

    Same contract as :func:`batches`; this form suits a streaming consumer
    that does not want to hold the whole schedule. It still performs the
    full input validation before the first item is produced.
    """
    return iter(batches(width, height, seed, tiles_per_frame=tiles_per_frame,
                        tile_size=tile_size))


# --- apply helper -----------------------------------------------------------

def apply(width: int, height: int, rgb: bytes,
          rectangles: Iterable[Sequence[int]]) -> bytes:
    """Return a copy of top-down RGB8 ``rgb`` with each rectangle set black.

    Coordinates are OpenGL bottom-left ``(x, y, width, height)``. Rectangles
    are clipped to the display, so an offscreen or partly offscreen rectangle
    is harmless. ``rgb`` must be exactly ``width * height * 3`` bytes. This
    is the same rule as :func:`replay_clear.replay`; using that function
    instead is equally supported.
    """
    width = _integer("width", width, minimum=1)
    height = _integer("height", height, minimum=1)
    if not isinstance(rgb, (bytes, bytearray, memoryview)):
        raise TypeError(
            f"rgb must be bytes-like, got {type(rgb).__name__}")
    if len(rgb) != width * height * 3:
        raise ValueError(
            f"rgb length {len(rgb)} does not match {width}x{height}x3 = "
            f"{width * height * 3}")
    out = bytearray(rgb)
    for rectangle in rectangles:
        rect = _rect(rectangle)
        left, right = max(0, rect[0]), min(width, rect[0] + rect[2])
        low, high = max(0, rect[1]), min(height, rect[1] + rect[3])
        if right <= left or high <= low:
            continue
        black = bytes((right - left) * 3)
        # OpenGL y grows upward; the RGB8 buffer's rows grow downward.
        for row in range(height - high, height - low):
            start = (row * width + left) * 3
            out[start:start + len(black)] = black
    return bytes(out)


def _rect(rectangle: Any) -> tuple:
    """Validate one ``(x, y, width, height)`` rectangle."""
    if isinstance(rectangle, (str, bytes)) or not isinstance(
            rectangle, (list, tuple)):
        raise TypeError(
            f"rectangle must be a sequence, got {type(rectangle).__name__}")
    if len(rectangle) != 4:
        raise ValueError(
            f"rectangle must have 4 fields, got {len(rectangle)}: "
            f"{list(rectangle)!r}")
    for name, value in zip(("x", "y", "width", "height"), rectangle):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(
                f"rectangle {name} must be an integer, got "
                f"{type(value).__name__}")
    if rectangle[2] <= 0 or rectangle[3] <= 0:
        raise ValueError(
            f"rectangle width and height must be positive, got "
            f"{list(rectangle)!r}")
    return tuple(int(value) for value in rectangle)
