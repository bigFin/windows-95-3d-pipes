# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic projection and table checks for the offline shader."""

import itertools
import math
import random
import struct
import sys
import unittest

from fidelity.shader_tiles import build_tile_table


def _tiles(table):
    offsets, indices = table
    return [indices[start:stop] for start, stop in zip(offsets, offsets[1:])]


class ShaderTileTests(unittest.TestCase):
    def test_empty_default_table(self):
        self.assertEqual(build_tile_table(iter(())), ([0] * (64 * 32 + 1), []))

    def test_bottom_up_order_and_original_indices(self):
        boxes = [
            ((-75, -75, 0), (75, 75, 0)),  # all tiles
            ((0, 76, 0), (0, 77, 0)),     # offscreen, retains its input index
            ((-50, -50, 0), (-50, -50, 0)),
            ((50, 50, 0), (50, 50, 0)),
            ((-50, -50, 0), (-50, -50, 0)),
        ]
        offsets, indices = build_tile_table(iter(boxes), columns=2, rows=2, x_extent=1)
        self.assertEqual(offsets, [0, 3, 4, 5, 7])
        self.assertEqual(indices, [0, 2, 4, 0, 0, 0, 3])

    def test_fully_offscreen_in_each_direction(self):
        boxes = [
            ((-200, -1, 0), (-190, 1, 0)),
            ((190, -1, 0), (200, 1, 0)),
            ((-1, -80, 0), (1, -76, 0)),
            ((-1, 76, 0), (1, 80, 0)),
        ]
        self.assertEqual(build_tile_table(boxes, columns=3, rows=2), ([0] * 7, []))

    def test_off_axis_near_box_uses_both_depth_endpoints(self):
        boxes = [((10, -10, 55), (12, -8, 70))]
        tiles = _tiles(build_tile_table(boxes, columns=10, rows=10))
        # Projection is [0.5, 2.4] x [-2, -0.4]. Its low X and high Y
        # touch tile edges; its low Y clips at the viewport.
        self.assertEqual(
            [divmod(i, 10) for i, tile in enumerate(tiles) if tile],
            list(itertools.product(range(4), range(5, 10))),
        )

    def test_internal_corner_and_viewport_edges_are_inclusive(self):
        points = [(0, 0, 0), (-75, -75, 0), (75, 75, 0)]
        table = build_tile_table(((p, p) for p in points), columns=2, rows=2, x_extent=1)
        self.assertEqual(_tiles(table), [[0, 1], [0], [0], [0, 2]])

    def test_guard_covers_shader_rounding_across_tile_step(self):
        x = 1.25 - 1e-8
        shader_x = struct.unpack("f", struct.pack("f", x))[0]
        self.assertLess(x, 1.25)
        self.assertEqual(shader_x, 1.25)
        p = (x, 0.0, 74)
        tiles = _tiles(build_tile_table([(p, p)], columns=4, rows=1))
        self.assertEqual(tiles, [[], [], [0], [0]])

    def test_extreme_finite_extent_does_not_lose_intermediate_precision(self):
        tiny = math.ulp(0.0)
        p = (tiny, 0, 73)
        self.assertEqual(
            _tiles(build_tile_table([(p, p)], columns=4, rows=1, x_extent=tiny)),
            [[], [], [0], [0]],
        )
        extent = sys.float_info.max
        p = (math.nextafter(extent / 2, math.inf), 0, 74.5)
        self.assertEqual(
            _tiles(build_tile_table([(p, p)], columns=4, rows=1, x_extent=extent)),
            [[], [], [], [0]],
        )

    def test_sampled_projected_points_stay_in_candidate_tiles(self):
        rng = random.Random(381)
        columns, rows, extent = 17, 9, 1.7
        boxes = []
        for _ in range(100):
            near_z = rng.uniform(-30, 74.5)
            lo = (rng.uniform(-120, 120), rng.uniform(-100, 100), near_z - rng.uniform(0, 40))
            hi = (lo[0] + rng.uniform(0, 28), lo[1] + rng.uniform(0, 28), near_z)
            boxes.append((lo, hi))
        tiles = _tiles(build_tile_table(boxes, columns=columns, rows=rows, x_extent=extent))
        checked = 0
        for i, (lo, hi) in enumerate(boxes):
            values = [(a, (a + b) / 2, b) for a, b in zip(lo, hi)]
            for x, y, z in itertools.product(*values):
                u, v = x / (75 - z), y / (75 - z)
                if not (-extent <= u <= extent and -1 <= v <= 1):
                    continue
                col = min(columns - 1, int((u + extent) * columns / (2 * extent)))
                row = min(rows - 1, int((v + 1) * rows / 2))
                self.assertIn(i, tiles[row * columns + col], (i, x, y, z))
                checked += 1
        self.assertGreater(checked, 100)

    def test_invalid_grid(self):
        for name in ("columns", "rows"):
            for value in (True, 0, -1, 2.5, math.inf, math.nan, "2"):
                with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, name):
                    build_tile_table([], **{name: value})
        for value in (True, 0, -1, math.inf, -math.inf, math.nan, "2", 10**400):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "x_extent"):
                build_tile_table([], x_extent=value)

    def test_invalid_boxes_are_not_silently_discarded(self):
        valid = ((0, 0, 0), (1, 1, 1))
        for bad in (
            None,
            ((0, 0, 0),),
            ((0, 0), (0, 0, 0)),
            ((0, 0, 0), (0, 0, 0, 0)),
            ((1, 0, 0), (0, 1, 1)),
            ((0, 1, 0), (1, 0, 1)),
            ((0, 0, 1), (1, 1, 0)),
            ((0, 0, 0), (1, 1, math.inf)),
            ((0, math.nan, 0), (1, 1, 1)),
            ((-math.inf, 0, 0), (1, 1, 1)),
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "box 1"):
                build_tile_table([valid, bad])
        self.assertEqual(build_tile_table([valid], columns=1, rows=1), ([0, 1], [0]))

    def test_camera_plane_rejected_even_offscreen(self):
        for lo_z, hi_z in ((74, 75), (74, 76), (75, 75), (76, 77)):
            with self.subTest(lo_z=lo_z, hi_z=hi_z), self.assertRaisesRegex(ValueError, "camera plane"):
                build_tile_table([((1000, 1000, lo_z), (1001, 1001, hi_z))])
        z = math.nextafter(75, -math.inf)
        self.assertEqual(
            build_tile_table([((0, 0, z), (0, 0, z))], columns=1, rows=1),
            ([0, 1], [0]),
        )
