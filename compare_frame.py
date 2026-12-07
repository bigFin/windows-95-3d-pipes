# SPDX-License-Identifier: GPL-3.0-only
"""Compare two single-image P6 RGB8 PPM files without scaling or tolerance."""

import argparse
from pathlib import Path
import re
import sys


WHITESPACE = b" \t\r\n\v\f"
HEADER_GAP = re.compile(rb"(?:[ \t\r\n\v\f]|#[^\r\n]*)+")
DECIMAL = re.compile(rb"[0-9]+")


def read_ppm(path):
    data = path.read_bytes()
    if len(data) < 3 or data[:2] != b"P6" or data[2] not in WHITESPACE:
        raise ValueError("expected P6 magic number")

    fields = []
    pos = 2
    for name in ("width", "height", "maxval"):
        gap = HEADER_GAP.match(data, pos)
        match = DECIMAL.match(data, gap.end()) if gap else None
        if not match:
            raise ValueError(f"missing or invalid {name}")
        fields.append(int(match[0]))
        pos = match.end()
    width, height, maxval = fields
    if width <= 0 or height <= 0:
        raise ValueError("dimensions must be positive")
    if maxval != 255:
        raise ValueError("expected RGB8 (maxval 255)")
    if pos == len(data) or data[pos] not in WHITESPACE:
        raise ValueError("missing whitespace after maxval")

    # Only one separator byte follows maxval. The next byte is already RGB.
    raster = data[pos + 1:]
    expected = width * height * 3
    if len(raster) < expected:
        raise ValueError("truncated RGB raster")
    if len(raster) > expected:
        raise ValueError("extra data after RGB raster")
    return width, height, raster


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("reference", type=Path)
    ap.add_argument("candidate", type=Path)
    args = ap.parse_args(argv)
    frames = []
    for path in (args.reference, args.candidate):
        try:
            frames.append(read_ppm(path))
        except (OSError, ValueError) as error:
            ap.error(f"{path}: {error}")

    (width, height, reference), (other_width, other_height, candidate) = frames
    if (width, height) != (other_width, other_height):
        ap.error(f"dimension mismatch: {width}x{height} vs "
                 f"{other_width}x{other_height}")
    if reference == candidate:
        print(f"Exact match ({width}x{height})")
        return 0

    pixels = rgb_bytes = max_delta = 0
    first = None
    for offset in range(0, len(reference), 3):
        left = reference[offset:offset + 3]
        right = candidate[offset:offset + 3]
        if left == right:
            continue
        if first is None:
            y, x = divmod(offset // 3, width)
            first = f"({x}, {y}): {tuple(left)} vs {tuple(right)}"
        pixels += 1
        for a, b in zip(left, right):
            if a != b:
                rgb_bytes += 1
                max_delta = max(max_delta, abs(a - b))
    print(f"{pixels} differing pixels, {rgb_bytes} differing RGB bytes, "
          f"max channel delta {max_delta}")
    print(f"First mismatch (zero-based x, y) {first}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
