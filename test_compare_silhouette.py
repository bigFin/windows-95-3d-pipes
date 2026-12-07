#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Tests for compare_silhouette using synthetic RGB8 PPM fixtures only."""

import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from compare_frame import read_ppm
from compare_silhouette import (
    BoundingBox,
    SilhouetteMismatch,
    compare_silhouette,
    main,
)

BLACK = b"\x00\x00\x00"


def frame(rows, width=None):
    """Build a P6 RGB8 PPM. rows are lists of RGB byte triplets."""
    height = len(rows)
    width = len(rows[0]) if width is None else width
    header = f"P6\n{width} {height}\n255\n".encode()
    raster = b"".join(b"".join(row) for row in rows)
    return header + raster


def block(width, height, box):
    """Synthetic fixture: a lit inclusive rectangle, black everywhere else."""
    x0, y0, x1, y1 = box
    return [
        [b"\x01\x02\x03" if x0 <= x <= x1 and y0 <= y <= y1 else BLACK
         for x in range(width)]
        for y in range(height)
    ]


class CompareSilhouetteApiTest(unittest.TestCase):
    def compare_rasters(self, reference, candidate):
        """Write PPM bytes to a temp dir, read them back, compare."""
        with TemporaryDirectory() as directory:
            paths = []
            for name, data in (("ref.ppm", reference), ("out.ppm", candidate)):
                path = Path(directory) / name
                path.write_bytes(data)
                paths.append(path)
            return compare_silhouette(*(read_ppm(path) for path in paths))

    def test_identical_nonempty(self):
        # 2x2 inclusive box is 4 pixels.
        ppm = frame(block(3, 2, (1, 0, 2, 1)))
        result = self.compare_rasters(ppm, ppm)
        self.assertTrue(result.match)
        self.assertEqual((result.missing, result.extra), (0, 0))
        self.assertEqual(result.intersection, 4)
        self.assertEqual(result.union, 4)
        self.assertEqual(result.iou, 1.0)
        self.assertEqual(result.reference_box, BoundingBox(1, 0, 2, 1))
        self.assertEqual(result.candidate_box, BoundingBox(1, 0, 2, 1))

    def test_identical_empty(self):
        ppm = frame([[BLACK] * 2, [BLACK] * 2])
        result = self.compare_rasters(ppm, ppm)
        self.assertTrue(result.match)
        self.assertEqual(result.union, 0)
        self.assertEqual(result.iou, 1.0)
        self.assertEqual(str(result.reference_box), "none")
        self.assertTrue(result.reference_box.empty)

    def test_empty_versus_nonempty(self):
        empty = frame([[BLACK] * 2, [BLACK] * 2])
        lit = frame(block(2, 2, (0, 1, 1, 1)))
        result = self.compare_rasters(empty, lit)
        self.assertFalse(result.match)
        self.assertEqual((result.missing, result.extra, result.intersection),
                         (0, 2, 0))
        self.assertEqual(result.union, 2)
        self.assertEqual(result.iou, 0.0)
        self.assertEqual(str(result.reference_box), "none")
        self.assertEqual(result.candidate_box, BoundingBox(0, 1, 1, 1))

    def test_missing_and_extra_are_separate(self):
        ref = frame(block(4, 3, (0, 0, 1, 1)))
        out = frame(block(4, 3, (2, 1, 3, 2)))
        result = self.compare_rasters(ref, out)
        self.assertEqual((result.missing, result.extra, result.intersection),
                         (4, 4, 0))
        self.assertEqual(result.union, 8)
        self.assertEqual(result.iou, 0.0)
        self.assertEqual(result.reference_box, BoundingBox(0, 0, 1, 1))
        self.assertEqual(result.candidate_box, BoundingBox(2, 1, 3, 2))

    def test_partial_overlap_iou(self):
        # Two 2x2 blocks offset so one pixel lands in both.
        ref = frame(block(3, 3, (0, 0, 1, 1)))
        out = frame(block(3, 3, (1, 1, 2, 2)))
        result = self.compare_rasters(ref, out)
        self.assertEqual((result.missing, result.extra, result.intersection),
                         (3, 3, 1))
        self.assertAlmostEqual(result.iou, 1 / 7)

    def test_containment_iou(self):
        ref = frame(block(5, 5, (0, 0, 4, 4)))
        out = frame(block(5, 5, (1, 1, 3, 3)))
        result = self.compare_rasters(ref, out)
        self.assertEqual(result.missing, 25 - 9)
        self.assertEqual(result.extra, 0)
        self.assertAlmostEqual(result.iou, 9 / 25)
        self.assertFalse(result.match)

    def test_any_nonzero_channel_counts(self):
        bright_blue = b"\x00\x00\xff"
        bright_red = b"\xff\x00\x00"
        result = self.compare_rasters(frame([[bright_blue]]),
                                      frame([[bright_red]]))
        self.assertTrue(result.match)
        self.assertEqual(result.intersection, 1)

    def test_full_brightness_single_channel_still_nonblack(self):
        result = self.compare_rasters(frame([[b"\x00\x01\x00"]]),
                                      frame([[b"\x80\x00\x00"]]))
        self.assertTrue(result.match)

    def test_dimension_mismatch_raises(self):
        with self.assertRaises(SilhouetteMismatch):
            compare_silhouette(
                read_ppm_bytes(frame(block(2, 1, (0, 0, 1, 0)))),
                read_ppm_bytes(frame(block(1, 2, (0, 0, 0, 1)))),
            )

    def test_bounding_box_scans_all_extents(self):
        rows = [
            [BLACK, BLACK, BLACK],
            [BLACK, b"\x10\x20\x30", BLACK],
            [BLACK, b"\x10\x20\x30", b"\x00\x00\x01"],
        ]
        result = compare_silhouette_frame(rows)
        self.assertEqual(result.reference_box, BoundingBox(1, 1, 2, 2))

    def test_bounding_box_single_pixel_locations(self):
        for x, y in ((0, 0), (2, 0), (0, 2), (2, 2), (1, 1)):
            rows = [[BLACK] * 3 for _ in range(3)]
            rows[y][x] = b"\x01\x00\x00"
            result = compare_silhouette_frame(rows)
            with self.subTest(x=x, y=y):
                self.assertEqual(result.reference_box, BoundingBox(x, y, x, y))

    def test_bounding_box_spans_around_lit_pixels(self):
        # Bounds come from lit pixels only; dark columns between them stay out.
        # (Guards against a bounds computed from the raw bytes' first/last lit byte.)
        result = compare_silhouette_frame([
            [b"\x01\x00\x00", BLACK, b"\x01\x00\x00"],
        ])
        self.assertEqual(result.reference_box, BoundingBox(0, 0, 2, 0))


def read_ppm_bytes(data):
    """Parse PPM bytes through the real compare_frame reader."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / "frame.ppm"
        path.write_bytes(data)
        return read_ppm(path)


def compare_silhouette_frame(rows):
    ppm = frame(rows)
    return compare_silhouette(read_ppm_bytes(ppm), read_ppm_bytes(ppm))


class CompareSilhouetteCliTest(unittest.TestCase):
    def cli(self, reference, candidate):
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("ref.ppm", "out.ppm")]
            for path, data in zip(paths, (reference, candidate)):
                path.write_bytes(data)
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main([str(path) for path in paths])
        return code, out.getvalue(), err.getvalue()

    def test_cli_match_returns_zero(self):
        ppm = frame(block(2, 2, (0, 0, 1, 1)))
        code, out, err = self.cli(ppm, ppm)
        self.assertEqual(code, 0)
        self.assertIn("silhouettes match", out)
        self.assertIn("IoU 1.000000", out)
        self.assertEqual(err, "")

    def test_cli_diff_returns_one(self):
        ref = frame(block(2, 2, (0, 0, 0, 0)))
        out_ppm = frame(block(2, 2, (1, 1, 1, 1)))
        code, out, err = self.cli(ref, out_ppm)
        self.assertEqual(code, 1)
        self.assertIn("silhouettes differ", out)
        self.assertIn("missing 1, extra 1, intersection 0, union 2", out)
        self.assertIn("IoU 0.000000", out)
        self.assertIn("reference bounds (0, 0)-(0, 0)", out)
        self.assertIn("candidate bounds (1, 1)-(1, 1)", out)
        self.assertEqual(err, "")

    def test_cli_empty_prints_none_bounds(self):
        ppm = frame([[BLACK]])
        code, out, err = self.cli(ppm, ppm)
        self.assertEqual(code, 0)
        self.assertIn("reference bounds none", out)
        self.assertEqual(err, "")

    def test_cli_dimension_mismatch_returns_two(self):
        code, out, err = self.cli(b"P6\n1 2\n255\n" + b"\x00" * 6,
                                  b"P6\n2 1\n255\n" + b"\x00" * 6)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("dimension mismatch: 1x2 vs 2x1", err)

    def test_cli_invalid_ppm_returns_two(self):
        good = frame([[BLACK]])
        for bad, message in (
            (b"P3\n1 1\n255\n\x00\x00\x00", "expected P6"),
            (b"P6\n1 1\n255\n\x00", "truncated RGB raster"),
            (b"P6\n1 1\n255\n\x00\x00\x00\x00", "extra data"),
            (b"P6\n1 1\n127\n\x00\x00\x00", "expected RGB8"),
        ):
            with self.subTest(message=message):
                code, out, err = self.cli(good, bad)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn(message, err)

    def test_cli_missing_file_returns_two(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ref.ppm"
            path.write_bytes(frame([[BLACK]]))
            output, error = StringIO(), StringIO()
            with redirect_stdout(output), redirect_stderr(error):
                code = main([str(path), str(Path(directory) / "nope.ppm")])
            out, err = output.getvalue(), error.getvalue()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("compare_silhouette:", err)
        self.assertIn("nope.ppm", err)


if __name__ == "__main__":
    unittest.main()
