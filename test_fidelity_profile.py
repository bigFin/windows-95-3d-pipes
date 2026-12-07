# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for fidelity.profile scanline sampling.

No capture, trace, or private output is read. Every frame is built in memory
from a colour ramp, then either passed to :func:`fidelity.profile.profile` or
written to a temporary PPM and fed to the CLI.

Run:
    python3 -m unittest test_fidelity_profile
"""

from __future__ import annotations

import pathlib
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from fidelity.profile import FrameMismatch, main, profile


def ramp(width: int, height: int):
    """A frame where each pixel is (x, y, x + y) so orientation is visible."""
    rows = bytearray()
    for y in range(height):
        for x in range(width):
            rows += bytes((x, y, (x + y) % 256))
    return width, height, bytes(rows)


def ppm(width: int, height: int, rgb: bytes) -> bytes:
    return f"P6\n{width} {height}\n255\n".encode() + rgb


class ProfileValuesTest(unittest.TestCase):
    def test_row_returns_paired_triples_in_order(self):
        frame = ramp(5, 4)
        values = profile(frame, frame, axis="x", fixed=2, start=1, stop=4)
        self.assertEqual(
            values,
            (
                ((1, 2, 3), (1, 2, 3)),
                ((2, 2, 4), (2, 2, 4)),
                ((3, 2, 5), (3, 2, 5)),
            ),
        )

    def test_column_varies_y_and_holds_x(self):
        frame = ramp(5, 4)
        values = profile(frame, frame, axis="y", fixed=3, start=0, stop=3)
        self.assertEqual(
            tuple(ref for ref, _ in values),
            (
                (3, 0, 3),
                (3, 1, 4),
                (3, 2, 5),
            ),
        )

    def test_axis_x_does_not_change_with_y_outside_fixed_row(self):
        width, height, rgb = ramp(4, 6)
        # Paint a distinct value on every other row; sampling row 1 must ignore
        # them, proving the fixed coordinate selects exactly one row.
        pixels = bytearray(rgb)
        for y in range(height):
            if y == 1:
                continue
            for x in range(width):
                offset = (y * width + x) * 3
                pixels[offset : offset + 3] = b"\xee\xee\xee"
        frame = (width, height, bytes(pixels))
        values = profile(frame, frame, axis="x", fixed=1, start=0, stop=4)
        self.assertEqual(
            tuple(ref for ref, _ in values),
            (
                (0, 1, 1),
                (1, 1, 2),
                (2, 1, 3),
                (3, 1, 4),
            ),
        )

    def test_each_side_keeps_its_own_values(self):
        reference = ramp(3, 2)
        other_rgb = bytes(255 - byte for byte in reference[2])
        candidate = (3, 2, other_rgb)
        values = profile(reference, candidate, axis="x", fixed=0, start=0, stop=2)
        self.assertEqual(
            values,
            (
                ((0, 0, 0), (255, 255, 255)),
                ((1, 0, 1), (254, 255, 254)),
            ),
        )

    def test_full_extent_and_bytearray_raster(self):
        width, height, rgb = ramp(2, 2)
        frame = (width, height, bytearray(rgb))
        self.assertEqual(
            profile(frame, frame, axis="y", fixed=0, start=0, stop=2),
            (((0, 0, 0), (0, 0, 0)), ((0, 1, 1), (0, 1, 1))),
        )

    def test_single_pixel_window(self):
        frame = ramp(3, 3)
        self.assertEqual(
            profile(frame, frame, axis="x", fixed=2, start=2, stop=3),
            (((2, 2, 4), (2, 2, 4)),),
        )

    def test_last_pixel_round_trip(self):
        frame = ramp(4, 4)
        values = profile(frame, frame, axis="y", fixed=3, start=3, stop=4)
        self.assertEqual(values, (((3, 3, 6), (3, 3, 6)),))


class ProfileFailureTest(unittest.TestCase):
    def test_width_mismatch(self):
        with self.assertRaisesRegex(FrameMismatch, r"dimension mismatch: 3x2 vs 2x2"):
            profile(ramp(3, 2), ramp(2, 2), axis="x", fixed=0, start=0, stop=1)

    def test_height_mismatch(self):
        with self.assertRaises(FrameMismatch):
            profile(ramp(2, 3), ramp(2, 2), axis="y", fixed=0, start=0, stop=1)

    def test_bad_axis(self):
        for axis in ("z", "", None, ["x"]):
            with self.subTest(axis=axis):
                with self.assertRaises(ValueError):
                    profile(ramp(2, 2), ramp(2, 2), axis=axis, fixed=0, start=0, stop=1)

    def test_fixed_outside_frame(self):
        for axis, fixed in (("x", 2), ("x", -1), ("y", 2), ("y", -1)):
            with self.subTest(axis=axis, fixed=fixed):
                with self.assertRaisesRegex(ValueError, "fixed must be in"):
                    profile(
                        ramp(2, 2), ramp(2, 2), axis=axis, fixed=fixed, start=0, stop=1
                    )

    def test_invalid_ranges(self):
        for axis, start, stop in (
            ("x", 0, 0),
            ("x", 2, 1),
            ("x", 0, 3),
            ("x", -1, 1),
            ("y", 0, 0),
            ("y", 1, 3),
            ("y", -2, 1),
        ):
            with self.subTest(axis=axis, start=start, stop=stop):
                with self.assertRaisesRegex(ValueError, "range must satisfy"):
                    profile(
                        ramp(2, 2),
                        ramp(2, 2),
                        axis=axis,
                        fixed=0,
                        start=start,
                        stop=stop,
                    )

    def test_range_limit_follows_axis(self):
        # 4 wide by 2 tall: x may reach 4, y may not.
        frame = ramp(4, 2)
        self.assertEqual(
            len(profile(frame, frame, axis="x", fixed=0, start=0, stop=4)), 4
        )
        with self.assertRaises(ValueError):
            profile(frame, frame, axis="y", fixed=0, start=0, stop=4)

    def test_short_or_long_raster(self):
        for rgb in (b"\x00" * 11, b"\x00" * 13):
            with self.subTest(length=len(rgb)):
                with self.assertRaisesRegex(ValueError, "raster has"):
                    profile(
                        (2, 2, rgb),
                        (2, 2, b"\x00" * 12),
                        axis="x",
                        fixed=0,
                        start=0,
                        stop=1,
                    )

    def test_bad_frame_shape_and_types(self):
        good = ramp(2, 2)
        for bad in ((2, 2), (2, 2, b"\x00" * 12, 0), "frame"):
            with self.subTest(frame=bad):
                with self.assertRaisesRegex(ValueError, "triple"):
                    profile(bad, good, axis="x", fixed=0, start=0, stop=1)
        for bad in (
            (True, 2, b"\x00" * 12),
            (2, 0, b""),
            (2.0, 2, b"\x00" * 12),
            (2, 2, "\x00" * 12),
        ):
            with self.subTest(frame=bad):
                with self.assertRaises(ValueError):
                    profile(bad, good, axis="x", fixed=0, start=0, stop=1)

    def test_bool_and_float_coordinates_rejected(self):
        frame = ramp(3, 3)
        for keyword in ("fixed", "start", "stop"):
            for value in (True, 1.0):
                overrides = {"axis": "x", "fixed": 1, "start": 0, "stop": 2}
                overrides[keyword] = value
                with self.subTest(keyword=keyword, value=value):
                    with self.assertRaisesRegex(ValueError, "must be an int"):
                        profile(frame, frame, **overrides)


class ProfileCliTest(unittest.TestCase):
    def run_cli(self, reference: bytes, candidate: bytes, *options: str):
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for name, data in (("ref.ppm", reference), ("out.ppm", candidate)):
                path = pathlib.Path(directory) / name
                path.write_bytes(data)
                paths.append(str(path))
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main([*paths, *options])
        return code, out.getvalue(), err.getvalue()

    def test_row_tsv(self):
        width, height, rgb = ramp(4, 2)
        data = ppm(width, height, rgb)
        code, out, err = self.run_cli(
            data,
            data,
            "--axis",
            "x",
            "--fixed",
            "1",
            "--start",
            "1",
            "--stop",
            "3",
        )
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(
            out.splitlines(),
            [
                "1\t(1, 1, 2)\t(1, 1, 2)",
                "2\t(2, 1, 3)\t(2, 1, 3)",
            ],
        )

    def test_column_tsv_shows_candidate_difference(self):
        width, height, rgb = ramp(3, 3)
        flipped = bytes(255 - byte for byte in rgb)
        code, out, err = self.run_cli(
            ppm(width, height, rgb),
            ppm(width, height, flipped),
            "--axis",
            "y",
            "--fixed",
            "0",
            "--start",
            "1",
            "--stop",
            "3",
        )
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(
            out.splitlines(),
            [
                "1\t(0, 1, 1)\t(255, 254, 254)",
                "2\t(0, 2, 2)\t(255, 253, 253)",
            ],
        )

    def test_dimension_mismatch_is_cli_error(self):
        wide = ppm(3, 2, ramp(3, 2)[2])
        tall = ppm(2, 3, ramp(2, 3)[2])
        code, out, err = self.run_cli(
            wide,
            tall,
            "--axis",
            "x",
            "--fixed",
            "0",
            "--start",
            "0",
            "--stop",
            "1",
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("dimension mismatch: 3x2 vs 2x3", err)

    def test_invalid_ranges_are_cli_errors(self):
        data = ppm(2, 2, ramp(2, 2)[2])
        for options, message in (
            (
                ("--axis", "x", "--fixed", "0", "--start", "1", "--stop", "1"),
                "range must satisfy",
            ),
            (
                ("--axis", "x", "--fixed", "0", "--start", "0", "--stop", "8"),
                "range must satisfy",
            ),
            (
                ("--axis", "y", "--fixed", "5", "--start", "0", "--stop", "1"),
                "fixed must be in",
            ),
        ):
            with self.subTest(options=options):
                code, out, err = self.run_cli(data, data, *options)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn(message, err)

    def test_malformed_inputs_are_cli_errors(self):
        good = ppm(1, 1, b"\x01\x02\x03")
        code, out, err = self.run_cli(
            good,
            b"P3\n1 1\n255\n\x00\x00\x00",
            "--axis",
            "x",
            "--fixed",
            "0",
            "--start",
            "0",
            "--stop",
            "1",
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("expected P6", err)

        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "ref.ppm"
            path.write_bytes(good)
            out_io, err_io = StringIO(), StringIO()
            with redirect_stdout(out_io), redirect_stderr(err_io):
                code = main(
                    [
                        str(path),
                        str(pathlib.Path(directory) / "missing.ppm"),
                        "--axis",
                        "x",
                        "--fixed",
                        "0",
                        "--start",
                        "0",
                        "--stop",
                        "1",
                    ]
                )
        self.assertEqual(code, 2)
        self.assertEqual(out_io.getvalue(), "")
        self.assertIn("missing.ppm", err_io.getvalue())


if __name__ == "__main__":
    unittest.main()
