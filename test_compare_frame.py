# SPDX-License-Identifier: GPL-3.0-only
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from compare_frame import main


HEADER = b"P6\n1 1\n255\n"


class CompareFrameTest(unittest.TestCase):
    def compare(self, reference, candidate):
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("ref.ppm", "out.ppm")]
            for path, data in zip(paths, (reference, candidate)):
                path.write_bytes(data)
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                try:
                    code = main([str(path) for path in paths])
                except SystemExit as error:
                    code = error.code
        return code, out.getvalue(), err.getvalue()

    def test_exact_match(self):
        code, out, err = self.compare(HEADER + b"RGB", HEADER + b"RGB")
        self.assertEqual(code, 0)
        self.assertIn("Exact match (1x1)", out)
        self.assertEqual(err, "")

    def test_differences(self):
        header = b"P6\n2 2\n255\n"
        reference = header + b"\x00" * 12
        candidate = header + b"\x00" * 6 + b"\xff\x00\x08\x00\x01\x00"
        code, out, err = self.compare(reference, candidate)
        self.assertEqual(code, 1)
        self.assertIn("2 differing pixels, 3 differing RGB bytes", out)
        self.assertIn("max channel delta 255", out)
        self.assertIn("(0, 1): (0, 0, 0) vs (255, 0, 8)", out)
        self.assertEqual(err, "")

    def test_raster_starts_with_whitespace_or_comment_marker(self):
        for first in (b" ", b"\t", b"\n", b"\r", b"\v", b"\f", b"#"):
            with self.subTest(first=first):
                raster = first + b"GB"
                commented = b"P6\r\n# frame\r\n1\t1 # max next\n255 "
                code, out, err = self.compare(HEADER + raster, commented + raster)
                self.assertEqual(code, 0, err)
                self.assertIn("Exact match", out)

    def test_invalid_input(self):
        for candidate, message in (
            (b"P3\n1 1\n255\nRGB", "expected P6"),
            (b"P6\n1x 1\n255\nRGB", "invalid height"),
            (b"P6\n0 1\n255\n", "dimensions must be positive"),
            (b"P6\n1 1\n256\nRGBRGB", "expected RGB8"),
            (b"P6\n1 1\n15\nRGB", "expected RGB8"),
            (b"P6\n1 1\n255RGB", "missing whitespace"),
            (HEADER + b"RG", "truncated RGB raster"),
            (HEADER + b"RGB\n", "extra data after RGB raster"),
        ):
            with self.subTest(candidate=candidate):
                code, out, err = self.compare(HEADER + b"RGB", candidate)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn(message, err)

    def test_dimension_mismatch_with_equal_byte_counts(self):
        code, out, err = self.compare(b"P6\n1 2\n255\nRGBRGB",
                                      b"P6\n2 1\n255\nRGBRGB")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("dimension mismatch: 1x2 vs 2x1", err)


if __name__ == "__main__":
    unittest.main()
