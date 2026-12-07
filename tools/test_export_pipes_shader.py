# SPDX-License-Identifier: GPL-3.0-only
"""Check generated shader packing, determinism, and destination handling."""

from pathlib import Path
import tempfile
import unittest

from tools.export_pipes_shader import build_shader, export, pack_piece


class PackingTest(unittest.TestCase):
    def piece(self, **options):
        piece = dict(shape="elbow", origin=(-7.0, 14.0, -21.0),
                     forward=(0, 0, 1), up=(0, 1, 0), radius=1.0,
                     span=1.00001, frame=100)
        piece.update(options)
        return pack_piece(piece, 2)

    def test_elbow_packing_and_bounds_keep_both_endpoints(self):
        record = self.piece()
        origin, meta, lengths, reserved = record.words
        self.assertEqual([(origin >> (i * 10) & 1023) - 512 for i in range(3)],
                         [-56, 112, -168])
        self.assertEqual((meta & 7, meta >> 3 & 7, meta >> 6 & 3,
                          meta >> 8 & 255, meta >> 16),
                         (4, 2, 1, 2, 100))
        self.assertEqual((lengths & 65535, lengths >> 16, reserved), (1024, 1024, 0))
        lo, hi = record.bounds
        for endpoint in ((-7, 14, -21), (-6, 14, -20)):
            self.assertTrue(all(a < v < b for a, v, b in zip(lo, endpoint, hi)))

    def test_unrepresentable_coordinates_and_frame_are_refused(self):
        for options in ({"origin": (-70, 0, 0)}, {"origin": (0.03, 0, 0)},
                        {"frame": 65536}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.piece(**options)


class ExportTest(unittest.TestCase):
    def test_real_single_and_multiple_exports_are_distinct_and_repeatable(self):
        single, single_info = build_shader()
        multi, multi_info = build_shader(mode="multiple")
        self.assertEqual((multi, multi_info), build_shader(mode="multiple"))
        self.assertNotEqual(single, multi)
        self.assertIn("mode single", single)
        self.assertIn("mode multiple", multi)
        for source, info in ((single, single_info), (multi, multi_info)):
            self.assertGreater(info["pieces"], 1000)
            self.assertLess(info["max_tile_candidates"], info["pieces"])
            self.assertEqual(source.count("void mainImage("), 1)
            self.assertNotIn("#version", source)
            self.assertNotIn("iChannel0", source)

    def test_existing_shader_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "new" / "pipes.glsl"
            export(path)
            existing = path.read_bytes()
            with self.assertRaises(FileExistsError):
                export(path, seed=1)
            self.assertEqual(path.read_bytes(), existing)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_non_shader_destination_is_refused(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "preview.mkv"
            with self.assertRaisesRegex(ValueError, r"\.glsl"):
                export(path)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
