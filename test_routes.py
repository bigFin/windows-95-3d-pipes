# SPDX-License-Identifier: GPL-3.0-only
import unittest

from src.gen_routes import simulate
from validate_routes import check_scene, growth_stats


class RoutesTest(unittest.TestCase):
    def test_seed_sweep(self):
        for seed in range(128):
            with self.subTest(seed=seed):
                scene = simulate(seed)
                self.assertEqual(check_scene(scene, 5), [])
                self.assertGreaterEqual(growth_stats(scene)["early_pipes"], 2)

    def test_early_turn_checked_before_later_cells_are_occupied(self):
        scene = {
            "paths": [[(0, 0, 0), (1, 0, 0), (1, 1, 0)], [(2, 0, 0)]],
            "events": [(0, 1, 0), (0, 2, 0), (0, 3, 1), (1, 1, 0)],
        }
        self.assertTrue(any("turns early" in error for error in check_scene(scene, 3)))

    def test_elbow_flag_checked_on_first_link(self):
        scene = {"paths": [[(0, 0, 0), (1, 0, 0)]], "events": [(0, 1, 0), (0, 2, 1)]}
        self.assertTrue(any("elbow flag" in error for error in check_scene(scene, 2)))


if __name__ == "__main__":
    unittest.main()
