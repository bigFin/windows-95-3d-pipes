# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the procedural tile clear in ``fidelity.generated_clear``.

These tests use synthetic displays only. They pin the promises the module
makes: same seed reproduces the order, another seed changes it, tiles cover
the display exactly once with edge clipping, each frame adds a fresh
append-only batch, intermediate frames keep untouched pixels, and the last
frame leaves a fully black image. The module is an independent preview
approximation; nothing here reads a capture or claims the original cadence.

Run:
    python3 -m unittest test_fidelity_generated_clear
"""

from __future__ import annotations

import unittest

from fidelity import generated_clear as clear
from replay_clear import replay


def _covered(width, height, rectangles):
    """Return a per-pixel hit count for ``rectangles`` in OpenGL coordinates."""
    counts = [[0] * width for _ in range(height)]
    for x, y, box_width, box_height in rectangles:
        for py in range(y, y + box_height):
            for px in range(x, x + box_width):
                counts[py][px] += 1
    return counts


class GridTests(unittest.TestCase):
    def test_even_grid_is_row_major_from_bottom_left(self):
        self.assertEqual(clear.tile_grid(4, 4, 2),
                         [[0, 0, 2, 2], [2, 0, 2, 2],
                          [0, 2, 2, 2], [2, 2, 2, 2]])

    def test_uneven_display_clips_last_column_and_row(self):
        self.assertEqual(clear.tile_grid(5, 3, 2),
                         [[0, 0, 2, 2], [2, 0, 2, 2], [4, 0, 1, 2],
                          [0, 2, 2, 1], [2, 2, 2, 1], [4, 2, 1, 1]])
        for tile in clear.tile_grid(5, 3, 2):
            self.assertGreater(tile[2], 0)
            self.assertGreater(tile[3], 0)
            self.assertLessEqual(tile[0] + tile[2], 5)
            self.assertLessEqual(tile[1] + tile[3], 3)

    def test_tiny_display_and_oversized_tile(self):
        self.assertEqual(clear.tile_grid(1, 1, 6), [[0, 0, 1, 1]])
        self.assertEqual(clear.tile_grid(7, 2, 100),
                         [[0, 0, 7, 2]])

    def test_grid_covers_every_pixel_exactly_once(self):
        for width, height, size in ((8, 6, 3), (7, 5, 3), (13, 11, 4), (1, 9, 2)):
            with self.subTest(width=width, height=height, size=size):
                counts = _covered(width, height,
                                  clear.tile_grid(width, height, size))
                self.assertTrue(all(value == 1 for row in counts for value in row))


class OrderTests(unittest.TestCase):
    def test_same_seed_is_deterministic(self):
        first = clear.tile_order(37, 23, seed=11, tile_size=5)
        second = clear.tile_order(37, 23, seed=11, tile_size=5)
        self.assertEqual(first, second)

    def test_alternate_seed_changes_order_but_not_membership(self):
        one = clear.tile_order(37, 23, seed=11, tile_size=5)
        two = clear.tile_order(37, 23, seed=12, tile_size=5)
        self.assertNotEqual(one, two)
        self.assertEqual(sorted(map(tuple, one)), sorted(map(tuple, two)))

    def test_order_is_a_permutation_distinct_from_grid_order(self):
        grid = clear.tile_grid(20, 20, 4)
        order = clear.tile_order(20, 20, seed=3, tile_size=4)
        self.assertEqual(sorted(map(tuple, order)), sorted(map(tuple, grid)))
        # A non-trivially sized grid should not come back in raster order.
        self.assertNotEqual(order, grid)


class BatchTests(unittest.TestCase):
    def test_batches_are_append_only_and_end_with_an_empty_frame(self):
        result = clear.batches(23, 17, seed=4, tiles_per_frame=5, tile_size=3)
        self.assertEqual(result[-1], [])
        self.assertTrue(all(len(batch) in (5, len(result[-2])) for batch in result[:-1]))
        flat = [tuple(rect) for batch in result[:-1] for rect in batch]
        self.assertEqual(len(flat), len(set(flat)))       # every tile once
        self.assertEqual(sorted(flat), sorted(map(tuple, clear.tile_grid(23, 17, 3))))

    def test_tiles_per_frame_sets_painting_frame_count(self):
        result = clear.batches(12, 12, seed=0, tiles_per_frame=4, tile_size=3)
        self.assertEqual(len(result), 4 + 1)             # 16 tiles / 4, plus empty
        self.assertEqual([len(batch) for batch in result], [4, 4, 4, 4, 0])

    def test_uneven_grid_last_painting_frame_is_partial(self):
        # 5x3 at tile size 2 gives 6 tiles; 4 per frame -> [4, 2, 0].
        result = clear.batches(5, 3, seed=1, tiles_per_frame=4, tile_size=2)
        self.assertEqual([len(batch) for batch in result], [4, 2, 0])

    def test_streaming_form_matches_the_list_form(self):
        listed = clear.batches(19, 11, seed=2, tiles_per_frame=3, tile_size=4)
        streamed = list(clear.clear_batches(19, 11, seed=2,
                                            tiles_per_frame=3, tile_size=4))
        self.assertEqual(streamed, listed)
        self.assertEqual(streamed, clear.batches(19, 11, seed=2,
                                                 tiles_per_frame=3, tile_size=4))

    def test_batches_are_fresh_lists_not_shared(self):
        result = clear.batches(8, 8, seed=1, tiles_per_frame=4, tile_size=4)
        result[0].append(["mutated"])
        fresh = clear.batches(8, 8, seed=1, tiles_per_frame=4, tile_size=4)
        self.assertNotIn(["mutated"], fresh[0])


class ApplyTests(unittest.TestCase):
    def _rgb(self, width, height):
        # A recognisable per-pixel-byte pattern so leftover pixels are visible.
        return bytes((x + y + c) % 251 + 1
                     for y in range(height) for x in range(width) for c in range(3))

    def test_apply_matches_replay_clear_for_one_batch(self):
        width, height = 9, 7
        rgb = self._rgb(width, height)
        rects = clear.batches(width, height, seed=5, tiles_per_frame=4,
                              tile_size=3)[0]
        self.assertEqual(clear.apply(width, height, rgb, rects),
                         replay(width, height, rgb, rects))

    def test_final_frame_is_fully_black_and_intermediates_keep_untouched(self):
        width, height = 13, 10
        rgb = self._rgb(width, height)
        schedule = clear.batches(width, height, seed=8, tiles_per_frame=3,
                                 tile_size=4)
        current = rgb
        touched = [[False] * width for _ in range(height)]
        for batch in schedule:
            before = current
            current = clear.apply(width, height, before, batch)
            for x, y, box_width, box_height in batch:
                for py in range(y, y + box_height):
                    row = height - 1 - py  # OpenGL y up -> buffer row down
                    for px in range(x, x + box_width):
                        touched[row][px] = True
            # Pixels not yet painted must be byte-identical to the input.
            for py in range(height):
                row = height - 1 - py
                for px in range(width):
                    if not touched[row][px]:
                        start = (row * width + px) * 3
                        self.assertEqual(current[start:start + 3],
                                         before[start:start + 3],
                                         f"untouched pixel ({px}, {py}) changed")
        self.assertEqual(current, bytes(width * height * 3))

    def test_rectangles_clip_outside_the_display(self):
        rgb = self._rgb(3, 2)
        clipped = clear.apply(3, 2, rgb, [(-5, -5, 100, 100)])
        self.assertEqual(clipped, bytes(3 * 2 * 3))

    def test_bad_rgb_length_and_type(self):
        with self.assertRaises(ValueError):
            clear.apply(2, 2, b"\0" * 11, [])
        with self.assertRaises(TypeError):
            clear.apply(2, 2, "not bytes", [])
        with self.assertRaises(TypeError):
            clear.apply(2, 2, b"\0" * 12, [("a", 0, 1, 1)])
        with self.assertRaises(ValueError):
            clear.apply(2, 2, b"\0" * 12, [(0, 0, 0, 1)])
        with self.assertRaises(ValueError):
            clear.apply(2, 2, b"\0" * 12, [(0, 0, 1)])


class ValidationTests(unittest.TestCase):
    def test_nonpositive_or_fractional_dimensions_rejected(self):
        for width, height in ((0, 4), (4, 0), (-1, 4), (4, -2)):
            with self.subTest(width=width, height=height):
                with self.assertRaises(ValueError):
                    clear.batches(width, height, seed=0)
        with self.assertRaises(TypeError):
            clear.batches(4.5, 4, seed=0)
        with self.assertRaises(TypeError):
            clear.batches(True, 4, seed=0)

    def test_bad_tiles_per_frame_and_tile_size(self):
        with self.assertRaises(ValueError):
            clear.batches(8, 8, seed=0, tiles_per_frame=0)
        with self.assertRaises(TypeError):
            clear.batches(8, 8, seed=0, tiles_per_frame=2.0)
        with self.assertRaises(ValueError):
            clear.tile_grid(8, 8, tile_size=0)

    def test_negative_or_noninteger_seed_rejected(self):
        with self.assertRaises(ValueError):
            clear.batches(8, 8, seed=-1)
        with self.assertRaises(TypeError):
            clear.batches(8, 8, seed=1.5)
        with self.assertRaises(TypeError):
            clear.batches(8, 8, seed="7")


if __name__ == "__main__":
    unittest.main()
