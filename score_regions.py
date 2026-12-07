#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Score named pixel regions of two aligned P6 RGB8 PPM frames.

This is an independent, synthetic-only companion to :mod:`score_checkpoints`.
It reads two images and a JSON manifest shaped like::

    {"regions": [
        {"label": "left-pipe", "box": [0, 0, 64, 120]},
        {"label": "right-pipe", "box": [32, 10, 96, 130]}
    ]}

Each box is ``[left, top, right, bottom]`` in half-open integer pixel
coordinates: the region contains ``left <= x < right`` and
``top <= y < bottom``. Coordinates are top-down (row 0 is the first raster row).
Regions are independent: they may overlap, and pixel counts are never summed
across regions.

For every region the tool reports two separate things:

* Shape (silhouette) agreement. A pixel is nonblack when any RGB channel is
  nonzero; pure black (0, 0, 0) is background. Reported counts are:

    - ``missing``  - reference nonblack pixels that are black in the candidate
      (the union for the region is too small, or shifted),
    - ``extra``    - candidate nonblack pixels that are black in the reference
      (the union for the region covers too much, or shifted),
    - ``shared``   - pixels nonblack in both (the intersection),
    - ``union``    - ``shared + missing + extra``.

  Empty union convention: when both silhouettes are empty, ``union`` is 0,
  ``missing`` and ``extra`` are 0, and the shape is considered to match. An
  empty region (``right == left`` or ``bottom == top``) is also allowed and
  behaves the same way.

* Colour agreement. A pixel is in the silhouette union when it is nonblack in
  either frame, so pixels black in both frames never affect colour. Three
  separately labelled metrics are reported:

    - ``differing_bytes`` - the exact number of RGB channel bytes that differ
      over every pixel in the union, including the black counterpart of a
      missing or extra pixel. This is the same count :mod:`compare_frame`
      reports when run on the region's crop, so the two agree byte for byte.
    - ``union RGB MAE``   - mean absolute per-channel error summed over every
      pixel in the union, divided by ``union * 3``. It answers "how close do
      these two regions look overall?" and is diluted by shape differences
      because missing/extra pixels also occupy union slots.
    - ``shared-pixel RGB MAE`` - mean absolute per-channel error summed over
      shared pixels only (nonblack in both), divided by ``shared * 3``. It
      isolates colour error from shape error: a pure shape shift leaves this
      at 0. When there are no shared pixels there is no colour sample, so it
      is reported as ``None`` (printed ``N/A``) rather than 0.
    - ``color_exact`` - true only when ``differing_bytes == 0``.

  When the union is empty, both MAE values are defined as 0.0 and colour is
  treated as exactly matching.

Shape matching and colour matching are reported independently. A region can
match in shape and differ in colour, or the reverse. Nothing is scaled, cropped
beyond the named box, or fitted: the two images must have identical dimensions
and every box must lie inside them.

Exit status:

* 0: every region is an exact shape and colour match (or empty on both sides),
* 1: the inputs are valid but at least one region differs in shape or colour,
* 2: the inputs are invalid (bad arguments, unreadable or malformed JSON,
  unreadable or malformed PPMs, mismatched dimensions, missing or duplicate
  labels, malformed boxes, out-of-bounds boxes, empty region list).

Read-only: this tool reads the two PPM files and the manifest and writes
nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from compare_frame import read_ppm


class RegionError(ValueError):
    """The manifest, a box, or an image is unusable for scoring."""


@dataclass(frozen=True)
class Region:
    """One validated half-open region box in top-down pixel coordinates."""

    label: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def empty(self):
        return self.right <= self.left or self.bottom <= self.top

    def __str__(self):
        return (
            f"{self.label} [{self.left}, {self.top}, {self.right}, "
            f"{self.bottom})"
        )


@dataclass(frozen=True)
class RegionScore:
    """Independent shape and colour metrics for one region."""

    region: Region
    missing: int
    extra: int
    shared: int
    differing_bytes: int
    union_mae: float
    shared_mae: float | None

    @property
    def union(self):
        return self.shared + self.missing + self.extra

    @property
    def shape_match(self):
        # An empty union covers the same (empty) area in both images.
        return self.missing == 0 and self.extra == 0

    @property
    def color_exact(self):
        return self.differing_bytes == 0

    @property
    def exact(self):
        return self.shape_match and self.color_exact

    @property
    def union_mae_text(self):
        return f"{self.union_mae:.6f}"

    @property
    def shared_mae_text(self):
        # No shared pixel means no colour sample to average.
        return "N/A" if self.shared_mae is None else f"{self.shared_mae:.6f}"


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def parse_regions(document):
    """Return validated regions from a parsed manifest, or raise RegionError."""
    if not isinstance(document, dict):
        raise RegionError("manifest: expected a JSON object")
    entries = document.get("regions")
    if not isinstance(entries, list):
        raise RegionError("manifest: missing 'regions' list")
    if not entries:
        raise RegionError("manifest: no regions to score")

    seen = set()
    regions = []
    for index, entry in enumerate(entries):
        where = f"regions[{index}]"
        if not isinstance(entry, dict):
            raise RegionError(f"{where}: expected an object")
        label = entry.get("label")
        if not isinstance(label, str) or not label:
            raise RegionError(f"{where}: 'label' must be a nonempty string")
        if label in seen:
            raise RegionError(f"{where}: duplicate label {label!r}")
        seen.add(label)
        box = entry.get("box")
        if not isinstance(box, list) or len(box) != 4:
            raise RegionError(
                f"{where}: 'box' must be [left, top, right, bottom]"
            )
        if not all(_is_int(value) for value in box):
            raise RegionError(f"{where}: box coordinates must be integers")
        left, top, right, bottom = box
        if left < 0 or top < 0:
            raise RegionError(
                f"{where}: box must not start before the origin"
            )
        if right < left or bottom < top:
            raise RegionError(
                f"{where}: box must satisfy left <= right and top <= bottom"
            )
        regions.append(Region(label, left, top, right, bottom))
    return regions


def load_regions(path):
    """Read and validate a manifest file, or raise RegionError."""
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise RegionError(f"{path}: {error}") from error
    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RegionError(f"{path}: invalid JSON: {error}") from error
    return parse_regions(document)


def _load_frame(path):
    try:
        frame = read_ppm(path)
    except OSError as error:
        raise RegionError(f"{path}: {error}") from error
    except ValueError as error:
        raise RegionError(f"{path}: {error}") from error
    width, height, raster = frame
    if len(raster) != width * height * 3:
        raise RegionError(
            f"{path}: raster has {len(raster)} bytes for "
            f"{width}x{height} RGB8"
        )
    return frame


def check_bounds(regions, width, height):
    """Raise RegionError when a region extends past the image dimensions."""
    for region in regions:
        if region.right > width or region.bottom > height:
            raise RegionError(
                f"{region}: box exceeds image bounds {width}x{height}"
            )


def score_region(reference, candidate, region):
    """Score one region of two equal-sized (width, height, raster) frames."""
    width, height, ref_raster = reference
    out_width, out_height, out_raster = candidate
    if (width, height) != (out_width, out_height):
        raise RegionError(
            f"dimension mismatch: {width}x{height} vs {out_width}x{out_height}"
        )
    check_bounds([region], width, height)

    missing = extra = shared = 0
    differing_bytes = 0
    # Byte totals over the whole silhouette union (missing, extra, shared).
    union_delta = 0
    # Byte totals over shared pixels only (nonblack in both frames).
    shared_delta = 0
    for y in range(region.top, region.bottom):
        row_start = (y * width + region.left) * 3
        row_end = (y * width + region.right) * 3
        for offset in range(row_start, row_end, 3):
            ref_pixel = ref_raster[offset:offset + 3]
            out_pixel = out_raster[offset:offset + 3]
            ref_set = any(ref_pixel)
            out_set = any(out_pixel)
            if not (ref_set or out_set):
                # Black in both frames: outside the silhouette union, so it
                # contributes no pixels and no colour samples.
                continue
            pixel_delta = 0
            for left_byte, right_byte in zip(ref_pixel, out_pixel):
                delta = left_byte - right_byte
                if delta:
                    differing_bytes += 1
                    pixel_delta += abs(delta)
            union_delta += pixel_delta
            if ref_set and out_set:
                shared += 1
                shared_delta += pixel_delta
            elif ref_set:
                missing += 1
            else:
                extra += 1

    union = shared + missing + extra
    union_mae = 0.0 if union == 0 else union_delta / (union * 3)
    shared_mae = None if shared == 0 else shared_delta / (shared * 3)
    return RegionScore(
        region=region,
        missing=missing,
        extra=extra,
        shared=shared,
        differing_bytes=differing_bytes,
        union_mae=union_mae,
        shared_mae=shared_mae,
    )


def score_regions(reference, candidate, regions):
    """Score every region independently against equal-sized frames."""
    width, height = reference[0:2]
    if (width, height) != candidate[0:2]:
        raise RegionError(
            f"dimension mismatch: {width}x{height} vs "
            f"{candidate[0]}x{candidate[1]}"
        )
    check_bounds(regions, width, height)
    return [score_region(reference, candidate, region) for region in regions]


def format_report(scores, width, height):
    """Render one block per region, with no cross-region totals."""
    lines = [f"{len(scores)} region(s) scored on {width}x{height} frames"]
    for score in scores:
        shape = "shape MATCH   " if score.shape_match else "shape MISMATCH"
        color = "color MATCH" if score.color_exact else "color MISMATCH"
        lines.append(f"{score.region} {shape} {color}")
        lines.append(
            f"  shape: missing {score.missing}, extra {score.extra}, "
            f"shared {score.shared}, union {score.union}"
        )
        lines.append(
            f"  color: differing RGB bytes {score.differing_bytes}, "
            f"union RGB MAE {score.union_mae_text}, "
            f"shared-pixel RGB MAE {score.shared_mae_text}"
        )
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Score independent pixel regions of two aligned RGB8 PPM frames."
        )
    )
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("regions", type=Path)
    args = parser.parse_args(argv)

    try:
        regions = load_regions(args.regions)
        reference = _load_frame(args.reference)
        candidate = _load_frame(args.candidate)
        scores = score_regions(reference, candidate, regions)
    except RegionError as error:
        print(f"score_regions: {error}", file=sys.stderr)
        return 2

    width, height = reference[0:2]
    print("\n".join(format_report(scores, width, height)))
    return 0 if all(score.exact for score in scores) else 1


if __name__ == "__main__":
    sys.exit(main())
