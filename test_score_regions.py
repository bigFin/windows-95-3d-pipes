#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Tests for score_regions using synthetic PPM and JSON fixtures only.

No renders, no original captures, and no writes outside a temporary directory.
"""

import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from score_regions import (
    RegionError,
    load_regions,
    main,
    parse_regions,
    score_region,
    score_regions,
)

BLACK = b"\x00\x00\x00"
# Interest pixels share RED so a moved silhouette still matches in colour.
RED = b"\x10\x10\x10"
GREEN = b"\x10\x10\x10"
# FILLED_RED has the same RGB sum as RED but different channel bytes; it is
# the "same shape, different colour" fixture.
FILLED_RED = b"\x20\x10\x00"
BLUE = b"\x00\x00\x40"


def raster(rows):
    """Return (width, height, RGB raster bytes) without the PPM header."""
    height = len(rows)
    width = len(rows[0])
    return width, height, b"".join(b"".join(row) for row in rows)


def frame(rows):
    """Build a P6 RGB8 PPM. rows are lists of RGB byte triplets."""
    height = len(rows)
    width = len(rows[0])
    header = f"P6\n{width} {height}\n255\n".encode()
    return width, height, header + b"".join(b"".join(row) for row in rows)


def blank(width, height):
    return raster([[BLACK] * width for _ in range(height)])


def paint(width, height, pixels):
    """Paint {(x, y): rgb} onto a larger black canvas; return a frame tuple."""
    rows = [[BLACK] * width for _ in range(height)]
    for (x, y), rgb in pixels.items():
        rows[y][x] = rgb
    return raster(rows)


def ppm(*frames):
    """Encode frame tuples as P6 file bytes (one value per frame)."""
    return tuple(
        f"P6\n{width} {height}\n255\n".encode() + body
        for width, height, body in frames
    )


def box(label, left, top, right, bottom):
    return {"label": label, "box": [left, top, right, bottom]}


def crop(frame, left, top, right, bottom):
    """Return the half-open box of a frame as its own (w, h, raster) frame."""
    width, _height, body = frame
    rows = []
    for y in range(top, bottom):
        start = (y * width + left) * 3
        end = (y * width + right) * 3
        rows.append(body[start:end])
    return right - left, bottom - top, b"".join(rows)


def compare_frame_bytes(root, name, reference, candidate):
    """Run compare_frame's CLI on two frames and return its differing bytes."""
    (root / f"{name}-ref.ppm").write_bytes(ppm(reference)[0])
    (root / f"{name}-cand.ppm").write_bytes(ppm(candidate)[0])
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).parent / "compare_frame.py"),
            str(root / f"{name}-ref.ppm"),
            str(root / f"{name}-cand.ppm"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    # compare_frame exits 0 on an exact match and 1 on a mismatch; both are
    # valid for this check.
    if result.returncode not in (0, 1):
        raise AssertionError(
            f"compare_frame failed: {result.returncode} {result.stderr}")
    if result.returncode == 0:
        return 0
    # First line is always "<pixels> differing pixels, <n> differing RGB
    # bytes, max channel delta <d>".
    first_line = result.stdout.splitlines()[0]
    head = first_line.split(" differing RGB bytes, ")[0]
    return int(head.split()[-1])


class ParseRegionsTest(unittest.TestCase):
    def test_valid_regions_preserve_order_and_bounds(self):
        regions = parse_regions(
            {"regions": [box("a", 0, 0, 2, 2), box("b", 1, 1, 4, 3)]}
        )
        self.assertEqual([region.label for region in regions], ["a", "b"])
        self.assertEqual(
            (regions[1].left, regions[1].top, regions[1].right,
             regions[1].bottom),
            (1, 1, 4, 3),
        )

    def test_overlapping_regions_are_allowed(self):
        regions = parse_regions(
            {"regions": [box("a", 0, 0, 3, 3), box("b", 1, 1, 3, 3)]}
        )
        self.assertEqual(len(regions), 2)

    def test_zero_area_region_is_valid(self):
        regions = parse_regions(
            {"regions": [box("empty", 2, 2, 2, 5)]}
        )
        self.assertTrue(regions[0].empty)

    def assert_invalid(self, document):
        with self.assertRaises(RegionError):
            parse_regions(document)

    def test_rejects_non_object_manifest(self):
        self.assert_invalid([])

    def test_rejects_missing_and_empty_region_list(self):
        self.assert_invalid({})
        self.assert_invalid({"regions": []})
        self.assert_invalid({"regions": "a"})

    def test_rejects_non_object_entry(self):
        self.assert_invalid({"regions": [box("a", 0, 0, 1, 1), 3]})

    def test_rejects_bad_labels(self):
        self.assert_invalid({"regions": [{"box": [0, 0, 1, 1]}]})
        self.assert_invalid({"regions": [box("", 0, 0, 1, 1)]})
        self.assert_invalid({"regions": [box(7, 0, 0, 1, 1)]})

    def test_rejects_duplicate_labels(self):
        self.assert_invalid(
            {"regions": [box("a", 0, 0, 1, 1), box("a", 0, 0, 2, 2)]}
        )

    def test_rejects_malformed_boxes(self):
        for bad in ([0, 0, 1], [0, 0, 1, 1, 1], "0000", [0, 0, 1, None]):
            self.assert_invalid({"regions": [{"label": "a", "box": bad}]})
        self.assert_invalid({"regions": [{"label": "a"}]})

    def test_rejects_bool_coordinates(self):
        self.assert_invalid({"regions": [box("a", False, 0, 1, 1)]})
        self.assert_invalid({"regions": [{"label": "a", "box": [0, 0, 1, 1.0]}]})

    def test_rejects_inverted_and_negative_boxes(self):
        self.assert_invalid({"regions": [box("a", 2, 0, 1, 1)]})
        self.assert_invalid({"regions": [box("a", 0, 2, 1, 1)]})
        self.assert_invalid({"regions": [box("a", -1, 0, 1, 1)]})
        self.assert_invalid({"regions": [box("a", 0, -1, 1, 1)]})

    def test_load_regions_reads_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "regions.json"
            path.write_text(json.dumps({"regions": [box("a", 0, 0, 1, 1)]}))
            self.assertEqual(len(load_regions(path)), 1)

    def test_load_regions_reports_bad_json(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "regions.json"
            path.write_bytes(b"{not json")
            with self.assertRaises(RegionError):
                load_regions(path)


class ScoreRegionTest(unittest.TestCase):
    def test_exact_region_matches(self):
        ref = paint(2, 2, {(0, 0): RED, (1, 1): GREEN})
        got = score_region(ref, ref, parse_regions(
            {"regions": [box("all", 0, 0, 2, 2)]})[0])
        self.assertEqual(
            (got.missing, got.extra, got.shared, got.differing_bytes),
            (0, 0, 2, 0),
        )
        self.assertEqual(got.union_mae, 0.0)
        self.assertEqual(got.shared_mae, 0.0)
        self.assertTrue(got.shape_match)
        self.assertTrue(got.color_exact)
        self.assertTrue(got.exact)

    def test_pure_shape_shift_exact_bytes_and_independent_colour(self):
        # The silhouette moves one pixel right; every pixel keeps RED.
        ref = paint(2, 1, {(0, 0): RED})
        out = paint(2, 1, {(1, 0): RED})
        got = score_region(ref, out, parse_regions(
            {"regions": [box("row", 0, 0, 2, 1)]})[0])
        self.assertEqual((got.missing, got.extra, got.shared), (1, 1, 0))
        self.assertEqual(got.union, 2)
        self.assertFalse(got.shape_match)
        # Byte-exact over the union: the black counterpart of each moved
        # pixel differs from RED in all three channels.
        self.assertEqual(got.differing_bytes, 6)
        # Union MAE includes the missing/extra pixels.
        self.assertAlmostEqual(got.union_mae, 0x60 / 6)
        # No shared pixel means no colour sample, so the shape-free colour
        # metric is undefined rather than zero.
        self.assertIsNone(got.shared_mae)
        self.assertFalse(got.color_exact)
        self.assertFalse(got.exact)

    def test_missing_only(self):
        ref = paint(2, 1, {(0, 0): BLUE})
        out = blank(2, 1)
        got = score_region(ref, out, parse_regions(
            {"regions": [box("row", 0, 0, 2, 1)]})[0])
        self.assertEqual((got.missing, got.extra, got.shared), (1, 0, 0))
        self.assertFalse(got.shape_match)
        # BLUE is nonzero only in the blue channel, so the missing pixel
        # contributes exactly one differing union byte against black.
        self.assertEqual(got.differing_bytes, 1)
        self.assertAlmostEqual(got.union_mae, 0x40 / 3)
        self.assertIsNone(got.shared_mae)
        self.assertFalse(got.color_exact)

    def test_extra_only(self):
        ref = blank(1, 2)
        out = paint(1, 2, {(0, 1): GREEN})
        got = score_region(ref, out, parse_regions(
            {"regions": [box("col", 0, 0, 1, 2)]})[0])
        self.assertEqual((got.missing, got.extra, got.shared), (0, 1, 0))
        self.assertFalse(got.shape_match)
        # The extra GREEN pixel differs from black in all three channels.
        self.assertEqual(got.differing_bytes, 3)
        self.assertIsNone(got.shared_mae)
        self.assertFalse(got.color_exact)

    def test_color_only_difference_on_shared_pixels(self):
        ref = paint(2, 1, {(0, 0): RED, (1, 0): RED})
        out = paint(2, 1, {(0, 0): RED, (1, 0): FILLED_RED})
        got = score_region(ref, out, parse_regions(
            {"regions": [box("row", 0, 0, 2, 1)]})[0])
        self.assertTrue(got.shape_match)
        self.assertEqual((got.shared, got.differing_bytes), (2, 2))
        self.assertAlmostEqual(got.union_mae, 0x20 / 6)
        self.assertAlmostEqual(got.shared_mae, 0x20 / 6)
        self.assertFalse(got.color_exact)
        self.assertFalse(got.exact)

    def test_mae_uses_silhouette_union_not_whole_box(self):
        # Box is 3x1; only pixel 0 is lit in both. Union has one pixel.
        ref = paint(3, 1, {(0, 0): RED})
        out = paint(3, 1, {(0, 0): FILLED_RED})
        got = score_region(ref, out, parse_regions(
            {"regions": [box("row", 0, 0, 3, 1)]})[0])
        self.assertEqual(got.union, 1)
        self.assertEqual(got.differing_bytes, 2)
        self.assertAlmostEqual(got.union_mae, 0x20 / 3)
        # The same error spread over the whole 3-pixel box would be a ninth
        # as large; this locks in division by the union, not the box area.
        self.assertNotAlmostEqual(got.union_mae, 0x20 / 27)

    def test_missing_pixel_counts_toward_union_denominator(self):
        # Reference lit at 0 and 1, candidate lit only at 0: union is 2.
        ref = paint(2, 1, {(0, 0): RED, (1, 0): RED})
        out = paint(2, 1, {(0, 0): FILLED_RED})
        got = score_region(ref, out, parse_regions(
            {"regions": [box("row", 0, 0, 2, 1)]})[0])
        self.assertEqual((got.missing, got.extra, got.union), (1, 0, 2))
        # The missing RED pixel adds three union bytes to the two shared ones.
        self.assertEqual(got.differing_bytes, 5)
        self.assertAlmostEqual(got.union_mae, 0x50 / 6)
        # Dividing by shared only keeps the shape penalty out of this number.
        self.assertAlmostEqual(got.shared_mae, 0x20 / 3)

    def test_shared_black_background_colour_is_ignored(self):
        # The short box sits entirely on black in both frames.
        ref = paint(2, 1, {(1, 0): RED})
        out = paint(2, 1, {(1, 0): RED})
        got = score_region(ref, out, parse_regions(
            {"regions": [box("row", 0, 0, 1, 1)]})[0])
        self.assertEqual(got.union, 0)
        self.assertEqual(got.union_mae, 0.0)
        self.assertIsNone(got.shared_mae)

    def test_empty_union_convention(self):
        ref = blank(2, 2)
        out = blank(2, 2)
        got = score_region(ref, out, parse_regions(
            {"regions": [box("all", 0, 0, 2, 2)]})[0])
        self.assertEqual(got.union, 0)
        self.assertEqual(got.differing_bytes, 0)
        self.assertEqual(got.union_mae, 0.0)
        self.assertIsNone(got.shared_mae)
        self.assertEqual(got.shared_mae_text, "N/A")
        self.assertTrue(got.shape_match)
        self.assertTrue(got.color_exact)
        self.assertTrue(got.exact)

    def test_zero_area_region_is_exact(self):
        ref = paint(2, 1, {(0, 0): RED})
        out = paint(2, 1, {(1, 0): FILLED_RED})
        got = score_region(ref, out, parse_regions(
            {"regions": [box("pt", 1, 0, 1, 1)]})[0])
        self.assertEqual(got.union, 0)
        self.assertTrue(got.exact)

    def test_mixed_region_shape_and_colour_errors(self):
        # One region holding three cases at once:
        #   0: lit in both, same colour        -> shared, no bytes
        #   1: lit in both, different colour   -> shared, 2 bytes
        #   2: lit only in the reference       -> missing, 3 bytes
        #   3: lit only in the candidate       -> extra, 3 bytes
        #   4: black in both                   -> outside the union
        ref = paint(5, 1, {
            (0, 0): RED,
            (1, 0): RED,
            (2, 0): RED,
        })
        out = paint(5, 1, {
            (0, 0): RED,
            (1, 0): FILLED_RED,
            (3, 0): RED,
        })
        got = score_region(ref, out, parse_regions(
            {"regions": [box("mixed", 0, 0, 5, 1)]})[0])
        self.assertEqual((got.missing, got.extra, got.shared), (1, 1, 2))
        self.assertEqual(got.union, 4)
        self.assertFalse(got.shape_match)
        self.assertEqual(got.differing_bytes, 2 + 3 + 3)
        # Union MAE divides shared plus missing plus extra pixels by union*3.
        self.assertAlmostEqual(got.union_mae, (0x20 + 0x30 + 0x30) / 12)
        # Shared MAE sees only the two pixels lit in both frames, so the
        # pure shape error at columns 2 and 3 does not dilute it.
        self.assertAlmostEqual(got.shared_mae, 0x20 / 6)
        self.assertFalse(got.color_exact)
        self.assertFalse(got.exact)

    def test_differing_bytes_agree_with_compare_frame_on_crop(self):
        ref = paint(4, 3, {
            (0, 0): RED, (1, 0): RED, (2, 1): BLUE, (3, 2): BLUE,
        })
        out = paint(4, 3, {
            (0, 0): RED, (1, 0): FILLED_RED, (1, 1): BLUE, (3, 2): RED,
        })
        # Whole frame: FILLED_RED costs 2 bytes, the vanished BLUE differs
        # from black in 1 byte, and the appearing RED differs from black in
        # 3. Each missing/extra pixel is paired with black, not with the
        # other frame's pixel at that address.
        full = parse_regions({"regions": [box("crop", 0, 0, 4, 3)]})[0]
        inner = parse_regions({"regions": [box("inner", 1, 0, 2, 1)]})[0]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, region, expected in (
                ("full", full, 7),
                ("inner", inner, 2),
            ):
                got = score_region(ref, out, region)
                self.assertEqual(got.differing_bytes, expected)
                self.assertEqual(
                    got.differing_bytes,
                    compare_frame_bytes(
                        root,
                        name,
                        crop(ref, region.left, region.top,
                             region.right, region.bottom),
                        crop(out, region.left, region.top,
                             region.right, region.bottom),
                    ),
                )

    def test_half_open_bounds_exclude_right_and_bottom(self):
        # Pixel (1, 1) is lit but outside [0, 0, 1, 1).
        ref = paint(2, 2, {(1, 1): RED})
        out = blank(2, 2)
        got = score_region(ref, out, parse_regions(
            {"regions": [box("corner", 0, 0, 1, 1)]})[0])
        self.assertEqual(got.union, 0)
        self.assertTrue(got.exact)


class ScoreRegionsTest(unittest.TestCase):
    def test_regions_are_independent_and_not_summed(self):
        ref = paint(3, 1, {(0, 0): RED, (1, 0): RED, (2, 0): RED})
        out = paint(
            3, 1, {(0, 0): RED, (1, 0): FILLED_RED, (2, 0): FILLED_RED})
        regions = parse_regions({"regions": [
            box("first", 0, 0, 1, 1),
            box("last", 2, 0, 3, 1),
            box("wide", 0, 0, 3, 1),
        ]})
        first, last, wide = score_regions(ref, out, regions)
        # Each region reports its own counts; overlapping pixels are not
        # summed into a shared total.
        self.assertTrue(first.exact)
        self.assertEqual(last.differing_bytes, 2)
        self.assertEqual(wide.shared, 3)
        self.assertEqual((wide.missing, wide.extra), (0, 0))
        self.assertEqual(wide.differing_bytes, 4)
        self.assertEqual(
            sum(score.differing_bytes for score in (first, last)), 2)

    def test_dimension_mismatch_rejected(self):
        with self.assertRaises(RegionError):
            score_regions(blank(1, 1), blank(2, 1), [])

    def test_out_of_bounds_box_rejected(self):
        regions = parse_regions({"regions": [box("big", 0, 0, 3, 1)]})
        with self.assertRaises(RegionError):
            score_regions(blank(2, 1), blank(2, 1), regions)
        with self.assertRaises(RegionError):
            score_regions(
                blank(4, 4), blank(4, 4),
                parse_regions({"regions": [box("tall", 0, 0, 1, 5)]}),
            )

    def test_edge_exact_box_is_in_bounds(self):
        regions = parse_regions({"regions": [box("edge", 1, 1, 2, 2)]})
        scores = score_regions(blank(2, 2), blank(2, 2), regions)
        self.assertTrue(scores[0].exact)


class ScoreRegionsCliTest(unittest.TestCase):
    def run_cli(self, reference, candidate, regions, raw_manifest=None):
        """Run the CLI in-process on frames and a manifest in a temp dir."""
        ref_bytes, cand_bytes = ppm(reference, candidate)
        return self.run_files(
            ref_bytes, cand_bytes, regions, raw_manifest=raw_manifest)

    def run_files(self, reference_bytes, candidate_bytes, regions,
                  raw_manifest=None):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "ref.ppm").write_bytes(reference_bytes)
            (root / "cand.ppm").write_bytes(candidate_bytes)
            if raw_manifest is None:
                raw_manifest = json.dumps(regions)
            (root / "regions.json").write_text(raw_manifest)
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main([
                    str(root / "ref.ppm"),
                    str(root / "cand.ppm"),
                    str(root / "regions.json"),
                ])
        return code, out.getvalue(), err.getvalue()

    def test_exact_everywhere_returns_zero(self):
        ref = paint(2, 2, {(0, 0): RED, (1, 1): GREEN})
        manifest = {"regions": [box("a", 0, 0, 2, 2), box("b", 1, 1, 2, 2)]}
        code, out, err = self.run_cli(ref, ref, manifest)
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("2 region(s) scored on 2x2 frames", out)
        self.assertIn("a [0, 0, 2, 2) shape MATCH    color MATCH", out)
        self.assertIn("b [1, 1, 2, 2) shape MATCH    color MATCH", out)
        self.assertIn("RGB MAE 0.000000", out)

    def test_empty_frames_return_zero(self):
        manifest = {"regions": [box("all", 0, 0, 2, 1)]}
        code, out, err = self.run_cli(
            blank(2, 1), blank(2, 1), manifest)
        self.assertEqual(code, 0, err)
        self.assertIn("shared 0, union 0", out)
        self.assertIn("RGB MAE 0.000000", out)

    def test_shape_mismatch_returns_one(self):
        ref = paint(2, 1, {(0, 0): RED})
        cand = paint(2, 1, {(1, 0): RED})
        code, out, err = self.run_cli(
            ref, cand, {"regions": [box("row", 0, 0, 2, 1)]})
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        self.assertIn("shape MISMATCH color MISMATCH", out)
        self.assertIn("missing 1, extra 1, shared 0, union 2", out)
        # Pure shift: byte-exact count against black on the moved pixels.
        self.assertIn("differing RGB bytes 6", out)
        self.assertIn("shared-pixel RGB MAE N/A", out)

    def test_report_labels_both_mae_values(self):
        ref = paint(3, 1, {(0, 0): RED, (1, 0): RED, (2, 0): RED})
        cand = paint(3, 1, {(0, 0): RED, (1, 0): RED})
        code, out, err = self.run_cli(
            ref, cand, {"regions": [box("gap", 0, 0, 3, 1)]})
        self.assertEqual(code, 1, err)
        self.assertIn("differing RGB bytes 3", out)
        # Union includes the missing column; shared only the two both-lit.
        self.assertIn("union RGB MAE 5.333333", out)
        self.assertIn("shared-pixel RGB MAE 0.000000", out)

    def test_shift_report_prints_na_for_shared_mae(self):
        ref = paint(2, 1, {(0, 0): RED})
        cand = paint(2, 1, {(1, 0): RED})
        code, out, _err = self.run_cli(
            ref, cand, {"regions": [box("row", 0, 0, 2, 1)]})
        self.assertEqual(code, 1)
        self.assertIn("shared-pixel RGB MAE N/A", out)

    def test_colour_mismatch_returns_one(self):
        ref = paint(1, 1, {(0, 0): RED})
        cand = paint(1, 1, {(0, 0): FILLED_RED})
        code, out, _err = self.run_cli(
            ref, cand, {"regions": [box("dot", 0, 0, 1, 1)]})
        self.assertEqual(code, 1)
        self.assertIn("shape MATCH    color MISMATCH", out)
        self.assertIn("differing RGB bytes 2", out)

    def test_invalid_json_returns_two(self):
        code, out, err = self.run_cli(
            blank(1, 1), blank(1, 1), None, raw_manifest="{oops")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("invalid JSON", err)

    def test_bad_manifest_returns_two(self):
        for manifest in (
            {"regions": []},
            {"regions": [box("a", 0, 0, 1, 1), box("a", 0, 0, 1, 1)]},
            {"regions": [{"label": "a", "box": [0, 0, 1]}]},
            {"regions": [box("a", 2, 0, 1, 1)]},
            {"regions": [box("a", 0, 0, 5, 5)]},
        ):
            code, _out, err = self.run_cli(
                blank(1, 1), blank(1, 1), manifest)
            self.assertEqual(code, 2, manifest)
            self.assertIn("score_regions:", err)

    def test_dimension_mismatch_returns_two(self):
        code, _out, err = self.run_cli(
            blank(1, 1), blank(2, 1), {"regions": [box("a", 0, 0, 1, 1)]})
        self.assertEqual(code, 2)
        self.assertIn("dimension mismatch", err)

    def test_malformed_ppm_returns_two(self):
        code, out, err = self.run_files(
            b"P6\n1 1\n255\n\x00\x00",
            ppm(blank(1, 1))[0],
            {"regions": [box("a", 0, 0, 1, 1)]},
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("truncated RGB raster", err)

    def test_missing_files_return_two(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "regions.json").write_text(
                json.dumps({"regions": [box("a", 0, 0, 1, 1)]}))
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main([
                    str(root / "ref.ppm"),
                    str(root / "cand.ppm"),
                    str(root / "regions.json"),
                ])
        self.assertEqual(code, 2)
        stderr_text = err.getvalue()
        self.assertIn("score_regions:", stderr_text)


if __name__ == "__main__":
    unittest.main()
