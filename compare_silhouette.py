#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Compare the non-black silhouettes of two aligned P6 RGB8 PPM frames.

A pixel is part of the silhouette when any of its R, G or B channel is
nonzero; pure black (0, 0, 0) is background. The two frames must have the same
width and height; nothing is scaled or cropped.

Metrics are reported over the whole image:
  missing       reference silhouette pixels absent from the candidate
  extra         candidate silhouette pixels absent from the reference
  intersection  pixels in both silhouettes
  union         pixels in either silhouette (intersection + missing + extra)
  IoU           intersection / union, or 1.0 when the union is empty
  bounding boxes  inclusive (x0, y0, x1, y1) pixel extents of both masks

The CLI exits 0 when the masks are identical, 1 when they differ, and 2 when
an input is unreadable, malformed or the dimensions do not match.
"""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from compare_frame import read_ppm


@dataclass(frozen=True)
class BoundingBox:
    """Inclusive pixel extent; (0, 0, -1, -1) is the empty box."""

    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def empty(self):
        return self.x1 < self.x0 or self.y1 < self.y0

    def __str__(self):
        if self.empty:
            return "none"
        return f"({self.x0}, {self.y0})-({self.x1}, {self.y1})"


@dataclass(frozen=True)
class SilhouetteResult:
    width: int
    height: int
    missing: int
    extra: int
    intersection: int
    reference_box: BoundingBox
    candidate_box: BoundingBox

    @property
    def union(self):
        return self.intersection + self.missing + self.extra

    @property
    def iou(self):
        # Two empty masks cover the same (empty) region, so they agree fully.
        return 1.0 if self.union == 0 else self.intersection / self.union

    @property
    def match(self):
        return self.missing == 0 and self.extra == 0


class SilhouetteMismatch(ValueError):
    """The two images cannot be compared as aligned silhouettes."""


def _is_nonblack(raster, width, height):
    """Return a list of row masks; each row is a list of booleans."""
    if len(raster) != width * height * 3:
        # read_ppm already enforces this; keep the helper honest if reused.
        raise SilhouetteMismatch(
            f"raster has {len(raster)} bytes for {width}x{height} RGB8"
        )
    rows = []
    for y in range(height):
        start = y * width * 3
        mask = [
            any(raster[i:i + 3]) for i in range(start, start + width * 3, 3)
        ]
        rows.append(mask)
    return rows


def _bounding_box(rows, width, height):
    x0, y0, x1, y1 = width, height, -1, -1
    for y, row in enumerate(rows):
        if not any(row):
            continue
        left = row.index(True)
        right = width - 1 - row[::-1].index(True)
        y0 = min(y0, y)
        y1 = max(y1, y)
        x0 = min(x0, left)
        x1 = max(x1, right)
    if y1 < 0:
        return BoundingBox(0, 0, -1, -1)
    return BoundingBox(x0, y0, x1, y1)


def compare_silhouette(reference, candidate):
    """Compare two (width, height, raster) frames from compare_frame.read_ppm.

    Returns a SilhouetteResult. Raises SilhouetteMismatch when the dimensions
    differ, because an unaligned pair has no defined silhouette difference.
    """
    ref_width, ref_height, ref_raster = reference
    out_width, out_height, out_raster = candidate
    if (ref_width, ref_height) != (out_width, out_height):
        raise SilhouetteMismatch(
            f"dimension mismatch: {ref_width}x{ref_height} vs "
            f"{out_width}x{out_height}"
        )

    width, height = ref_width, ref_height
    ref_rows = _is_nonblack(ref_raster, width, height)
    out_rows = _is_nonblack(out_raster, width, height)

    missing = extra = intersection = 0
    for ref_row, out_row in zip(ref_rows, out_rows):
        for ref_set, out_set in zip(ref_row, out_row):
            if ref_set:
                if out_set:
                    intersection += 1
                else:
                    missing += 1
            elif out_set:
                extra += 1

    return SilhouetteResult(
        width=width,
        height=height,
        missing=missing,
        extra=extra,
        intersection=intersection,
        reference_box=_bounding_box(ref_rows, width, height),
        candidate_box=_bounding_box(out_rows, width, height),
    )


def format_result(result):
    """Return the human-readable summary lines for one comparison."""
    verdict = "silhouettes match" if result.match else "silhouettes differ"
    total = result.width * result.height
    return [
        f"{verdict} ({result.width}x{result.height}, {total} pixels)",
        (
            f"missing {result.missing}, extra {result.extra}, "
            f"intersection {result.intersection}, union {result.union}"
        ),
        f"IoU {result.iou:.6f}",
        (
            f"reference bounds {result.reference_box}; "
            f"candidate bounds {result.candidate_box}"
        ),
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Compare non-black silhouettes of two aligned RGB8 PPM frames."
        )
    )
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args(argv)

    frames = []
    for path in (args.reference, args.candidate):
        try:
            frames.append(read_ppm(path))
        except (OSError, ValueError) as error:
            print(f"compare_silhouette: {path}: {error}", file=sys.stderr)
            return 2

    try:
        result = compare_silhouette(*frames)
    except SilhouetteMismatch as error:
        print(f"compare_silhouette: {error}", file=sys.stderr)
        return 2

    print("\n".join(format_result(result)))
    return 0 if result.match else 1


if __name__ == "__main__":
    sys.exit(main())
