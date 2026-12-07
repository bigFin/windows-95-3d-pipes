# SPDX-License-Identifier: GPL-3.0-only
import unittest

from replay_clear import rectangles, replay


class ReplayClearTest(unittest.TestCase):
    def test_opengl_origin_and_right_clipping(self):
        rgb = b"RGB" * 9
        self.assertEqual(replay(3, 3, rgb, [(1, 0, 3, 1)]),
                         b"RGB" * 7 + b"\0" * 6)

    def test_overlap_and_top_clipping(self):
        rgb = b"RGB" * 4
        self.assertEqual(replay(2, 2, rgb, [(-2, 1, 3, 2), (0, 1, 2, 1)]),
                         b"\0" * 6 + b"RGB" * 2)

    def test_empty_and_offscreen_events_leave_source_alone(self):
        rgb = b"RGB"
        self.assertEqual(replay(1, 1, rgb, []), rgb)
        self.assertEqual(replay(1, 1, rgb, [(2, 0, 1, 1)]), rgb)

    def test_rectangle_input(self):
        self.assertEqual(list(rectangles(["# comment", "", "0 10 15 15 # clear"])),
                         [(0, 10, 15, 15)])
        for row in ("0 1 2", "bad 1 2 3", "0 1 0 3"):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "line 1"):
                list(rectangles([row]))
