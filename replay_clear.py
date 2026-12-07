# SPDX-License-Identifier: GPL-3.0-only
"""Replay observed OpenGL clear rectangles on an RGB8 checkpoint."""

import argparse
from itertools import islice
from pathlib import Path

from compare_frame import read_ppm


def rectangles(lines):
    for number, line in enumerate(lines, 1):
        fields = line.split("#", 1)[0].split()
        if not fields:
            continue
        try:
            x, y, width, height = map(int, fields)
            if width <= 0 or height <= 0:
                raise ValueError()
        except ValueError:
            raise ValueError(
                f"line {number}: expected x y width height with positive size"
            ) from None
        yield x, y, width, height


def replay(width, height, rgb, events):
    """Apply clears in OpenGL's bottom-left coordinates to top-down RGB8."""
    if width <= 0 or height <= 0 or len(rgb) != width * height * 3:
        raise ValueError("invalid RGB8 frame size")
    out = bytearray(rgb)
    for x, y, box_width, box_height in events:
        left, right = max(0, x), min(width, x + box_width)
        low, high = max(0, y), min(height, y + box_height)
        if right <= left or high <= low:
            continue
        black = bytes((right - left) * 3)
        for row in range(height - high, height - low):
            start = (row * width + left) * 3
            out[start:start + len(black)] = black
    return bytes(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path, help="unscaled RGB8 PPM before clear")
    ap.add_argument("events", type=Path, help="x y width height per line, in GL coordinates")
    ap.add_argument("output", type=Path)
    ap.add_argument("--prefix", type=int, help="use only this many clear rectangles")
    args = ap.parse_args(argv)
    if args.prefix is not None and args.prefix < 0:
        ap.error("--prefix must be nonnegative")
    try:
        width, height, rgb = read_ppm(args.source)
        events = list(rectangles(args.events.read_text().splitlines()))
        if args.prefix is not None and args.prefix > len(events):
            raise ValueError(f"only {len(events)} clear rectangles")
        rgb = replay(width, height, rgb, islice(events, args.prefix))
        with args.output.open("xb") as output:
            output.write(f"P6\n{width} {height}\n255\n".encode() + rgb)
    except (OSError, ValueError) as error:
        ap.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
