# SPDX-License-Identifier: GPL-3.0-only
"""Check generated shader packing, determinism, and destination handling."""

from pathlib import Path
import tempfile
import unittest

from tools.export_pipes_shader import (
    MAX_SOURCE_BYTES, _compact_pieces, _pair_words, _scene_pieces, _tile_stream,
    build_shader, export, pack_piece,
)


class PackingTest(unittest.TestCase):
    def piece(self, **options):
        piece = dict(shape="elbow", origin=(-7.0, 14.0, -21.0),
                     forward=(0, 0, 1), up=(0, 1, 0), radius=1.0,
                     span=1.00001, frame=100)
        piece.update(options)
        return pack_piece(piece, 2)

    def test_elbow_packing_and_bounds_keep_both_endpoints(self):
        record = self.piece()
        origin, meta, lengths = record.words
        self.assertEqual([(origin >> (i * 10) & 1023) - 512 for i in range(3)],
                         [-56, 112, -168])
        self.assertEqual((meta & 7, meta >> 3 & 7, meta >> 6 & 3,
                          meta >> 8 & 255, meta >> 16),
                         (4, 2, 1, 2, 100))
        self.assertEqual((lengths & 65535, lengths >> 16), (1024, 1024))
        lo, hi = record.bounds
        for endpoint in ((-7, 14, -21), (-6, 14, -20)):
            self.assertTrue(all(a < v < b for a, v, b in zip(lo, endpoint, hi)))

    def test_unrepresentable_coordinates_and_frame_are_refused(self):
        for options in ({"origin": (-70, 0, 0)}, {"origin": (0.03, 0, 0)},
                        {"frame": 65536}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.piece(**options)


class ExportTest(unittest.TestCase):
    def test_one_file_contains_both_modes_and_three_repeatable_layouts(self):
        single, single_info = build_shader()
        multi, multi_info = build_shader(mode="multiple")
        self.assertEqual(single.count("#define PIPES_MULTIPLE 0"), 1)
        self.assertEqual(single.replace("#define PIPES_MULTIPLE 0", "#define PIPES_MULTIPLE 1"),
                         multi)
        self.assertEqual(single_info, multi_info)
        self.assertEqual(single_info["scenes"], 3)
        self.assertIn("#if PIPES_MULTIPLE", single)
        self.assertEqual(single.count("void mainImage("), 1)
        self.assertNotIn("#version", single)
        self.assertNotIn("iChannel0", single)
        self.assertLessEqual(len(single.encode()), MAX_SOURCE_BYTES)
        for mode in ("single", "multiple"):
            info = single_info[mode]
            self.assertGreater(info["pieces"], 3000)
            self.assertLess(info["max_tile_candidates"], info["pieces"])
            self.assertEqual(len(info["last_frames"]), 3)
            self.assertEqual(info["scene_ends"], sorted(set(info["scene_ends"])))

    def test_scene_boundaries_reset_activation_frames_without_mutating_events(self):
        replay = [{"kind": "piece", "frame": 0}, {"kind": "piece", "frame": 4},
                  {"kind": "clear", "frame": 5}, {"kind": "piece", "frame": 6},
                  {"kind": "piece", "frame": 8}]
        self.assertEqual([[event["frame"] for event in scene]
                          for scene in _scene_pieces(replay)], [[0, 4], [0, 2]])
        self.assertEqual(replay[-1]["frame"], 8)
        with self.assertRaisesRegex(ValueError, "draw order"):
            _scene_pieces([replay[1], replay[0]])

    def test_pairs_keep_full_unsigned_sentinel_and_odd_last_index(self):
        self.assertEqual(_pair_words([1, 65535, 123]), [0xffff0001, 123])

    def test_tile_stream_handles_empty_tiles_and_large_id_gaps(self):
        stream = bytearray([99])
        offsets = _tile_stream([0, 3, 3, 4], [0, 255, 511, 4], 800, stream)
        self.assertEqual(offsets, [1, 8, 8, 11])
        self.assertEqual(list(stream), [99, 0, 33, 3, 255, 0, 0, 1, 0, 37, 3])

    def test_compact_piece_records_preserve_frame_and_size(self):
        pieces = [(13, 0x0fff3456, 89), (17, 0x00017890, 41)]
        self.assertEqual(_compact_pieces(pieces),
                         ([89, 41], [(13, 0x0fff3456, 17, 0x10017890)]))
        with self.assertRaisesRegex(ValueError, "activation"):
            _compact_pieces([(13, 0x10000000, 89)])

    def test_optional_one_scene_still_embeds_both_modes(self):
        source, info = build_shader(seed=17, scenes=1)
        self.assertIn("const int PIPE_SCENES = 1;", source)
        self.assertEqual(info["scenes"], 1)
        with self.assertRaisesRegex(ValueError, "scenes"):
            build_shader(scenes=4)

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
