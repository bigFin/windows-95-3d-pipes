# SPDX-License-Identifier: GPL-3.0-only
import unittest

from fidelity.clock_bounds import AMBIGUOUS, BEFORE_FIRST, DETERMINISTIC, LatestEvent
from fidelity.visibility import Bracket, Visibility


class VisibilityTest(unittest.TestCase):
    def setUp(self):
        self.timeline = Visibility([Bracket(10, 20), Bracket(40, 47), Bracket(51, 60)])

    def test_prelaunch_and_stable_samples(self):
        for start, end, index in ((0, 9, None), (21, 39, 0), (48, 50, 1), (61, 100, 2)):
            with self.subTest(start=start):
                state = BEFORE_FIRST if index is None else DETERMINISTIC
                self.assertEqual(self.timeline.pair(Bracket(start, end)),
                                 LatestEvent(state, index, index, index))

    def test_touching_boundaries_is_ambiguous(self):
        for start, end in ((35, 40), (40, 47), (47, 50)):
            with self.subTest(start=start):
                self.assertEqual(self.timeline.pair(Bracket(start, end)),
                                 LatestEvent(AMBIGUOUS, None, 0, 1))

    def test_long_sample_overlaps_several_writes(self):
        self.assertEqual(self.timeline.pair(Bracket(21, 55)),
                         LatestEvent(AMBIGUOUS, None, 0, 2))
        self.assertEqual(self.timeline.pair(Bracket(1, 100)),
                         LatestEvent(AMBIGUOUS, None, None, 2))

    def test_abutting_writes_have_no_stable_state_between_them(self):
        timeline = Visibility([Bracket(10, 20), Bracket(20, 30)])
        self.assertEqual(timeline.pair(Bracket(20, 20)),
                         LatestEvent(AMBIGUOUS, None, None, 1))

    def test_empty_timeline_has_only_prelaunch_samples(self):
        self.assertEqual(Visibility([]).pair(Bracket(4, 9)),
                         LatestEvent(BEFORE_FIRST, None, None, None))

    def test_rejects_an_unordered_or_overlapping_write(self):
        for writes in ([Bracket(11, 20), Bracket(10, 20)], [Bracket(90, 100), Bracket(1, 2)]):
            with self.subTest(writes=writes), self.assertRaises(ValueError):
                Visibility(writes)

    def test_rejects_malformed_clock_readings(self):
        for start, end, error in ((4, 3, ValueError), (-1, 3, ValueError),
                                  (False, 3, TypeError), (0, 3.0, TypeError)):
            with self.subTest(start=start, end=end), self.assertRaises(error):
                Bracket(start, end)
        with self.assertRaises(TypeError):
            Visibility([(0, 1)])
        with self.assertRaises(TypeError):
            self.timeline.pair((0, 1))

    def test_integer_clock_preserves_one_nanosecond_at_large_times(self):
        epoch = 2**54
        timeline = Visibility([Bracket(epoch, epoch)])
        self.assertEqual(timeline.pair(Bracket(epoch-1, epoch-1)).state, BEFORE_FIRST)
        self.assertEqual(timeline.pair(Bracket(epoch, epoch)).state, AMBIGUOUS)
        self.assertEqual(timeline.pair(Bracket(epoch+1, epoch+1)).index, 0)


if __name__ == "__main__":
    unittest.main()
