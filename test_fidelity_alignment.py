# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for the recorder-to-replay time pairing diagnostic.

These tests build small made-up time series by hand. They do not read
captures, traces, or recordings, and they write no files. Every offset,
tolerance and anchor is chosen inside the test, so a passing result shows
only that the stated rules are applied consistently.

Run:
    python3 -m unittest test_fidelity_alignment
"""

from __future__ import annotations

import math
import unittest

from fidelity import alignment


class AlignTests(unittest.TestCase):
    def test_frame_before_first_mapped_event_returns_none(self):
        # Events at capture 10.0 and 11.0; the frame is strictly earlier.
        self.assertEqual(
            alignment.align([9.99], [1.0, 2.0], offset=9.0, tolerance=1.0), (None,)
        )

    def test_frame_exactly_on_first_event_pairs(self):
        self.assertEqual(
            alignment.align([10.0], [1.0, 2.0], offset=9.0, tolerance=0.0), (0,)
        )

    def test_event_exactly_on_frame_is_included(self):
        # Mapped event 10.0 is at-least-sooner-than-or-equal to the frame.
        pairs = alignment.align([10.0], [0.5, 1.0], offset=9.0, tolerance=0.0)
        self.assertEqual(pairs, (1,))

    def test_most_recent_event_is_chosen(self):
        events = [0.0, 1.0, 2.0]
        frames = [9.5, 10.5, 11.5]
        self.assertEqual(
            alignment.align(frames, events, offset=9.0, tolerance=1.0), (0, 1, 2)
        )

    def test_elapsed_equal_to_tolerance_still_pairs(self):
        # Event maps to 10.0, frame is 11.5, tolerance is 1.5: exactly at the edge.
        self.assertEqual(
            alignment.align([11.5], [1.0], offset=9.0, tolerance=1.5), (0,)
        )

    def test_elapsed_beyond_tolerance_returns_none(self):
        self.assertEqual(
            alignment.align([11.51], [1.0], offset=9.0, tolerance=1.5), (None,)
        )
        # The very first second after the first event is stale too.
        self.assertEqual(
            alignment.align([10.01], [1.0], offset=9.0, tolerance=0.0), (None,)
        )

    def test_zero_tolerance_only_pairs_exact_instants(self):
        self.assertEqual(
            alignment.align([10.0, 10.1], [1.0], offset=9.0, tolerance=0.0), (0, None)
        )

    def test_stale_events_become_live_again_on_the_next_event(self):
        # Events at capture 10.0 and 12.0, tolerance 0.5. Frame 10.6 is stale
        # after the first event; frame 11.0 is still stale; frame 12.1 pairs
        # with the second event.
        pairs = alignment.align(
            [10.6, 11.0, 12.1], [1.0, 3.0], offset=9.0, tolerance=0.5
        )
        self.assertEqual(pairs, (None, None, 1))

    def test_negative_offset(self):
        # Replay clock runs ahead of the recorder clock.
        pairs = alignment.align([10.0], [11.0], offset=-1.0, tolerance=0.0)
        self.assertEqual(pairs, (0,))

    def test_unsorted_frames_are_allowed_and_keep_input_order(self):
        frames = [10.5, 9.5, 11.5]
        pairs = alignment.align(frames, [0.0, 1.0, 2.0], offset=9.0, tolerance=1.0)
        self.assertEqual(pairs, (1, 0, 2))

    def test_same_time_events_choose_last(self):
        events = [1.0, 1.0, 1.0]
        self.assertEqual(
            alignment.align([10.0], events, offset=9.0, tolerance=0.0), (2,)
        )

    def test_same_time_events_choose_last_with_later_events(self):
        events = [1.0, 2.0, 2.0, 3.0]
        pairs = alignment.align([10.9, 11.9, 12.0], events, offset=9.0, tolerance=1.0)
        self.assertEqual(pairs, (0, 2, 3))

    def test_same_time_group_choose_last_then_apply_tolerance(self):
        # All three events map to 10.0. The last is chosen, so staleness is
        # measured from 10.0: 0.25 s away pairs, 0.75 s away is stale.
        events = [0.5, 1.0, 1.0]
        pairs = alignment.align([10.25, 10.75], events, offset=9.0, tolerance=0.5)
        self.assertEqual(pairs, (2, None))

    def test_result_is_a_tuple_of_ints_and_none(self):
        pairs = alignment.align([10.0, 20.0], [1.0], offset=9.0, tolerance=1.0)
        self.assertIsInstance(pairs, tuple)
        self.assertEqual(pairs, (0, None))
        self.assertTrue(all(item is None or type(item) is int for item in pairs))

    def test_indices_never_decrease_across_sorted_frames(self):
        events = [0.0, 0.5, 0.5, 1.0, 2.5]
        frames = [9.0 + step * 0.25 for step in range(17)]
        pairs = alignment.align(frames, events, offset=9.0, tolerance=1.0)
        present = [item for item in pairs if item is not None]
        self.assertEqual(present, sorted(present))

    def test_empty_frames_return_empty_tuple(self):
        self.assertEqual(alignment.align([], [1.0], offset=0.0, tolerance=1.0), ())

    def test_inputs_are_not_mutated(self):
        frames = [10.5, 11.5]
        events = [0.0, 1.0]
        alignment.align(frames, events, offset=9.0, tolerance=1.0)
        self.assertEqual(frames, [10.5, 11.5])
        self.assertEqual(events, [0.0, 1.0])

    def test_integer_inputs_are_accepted(self):
        self.assertEqual(alignment.align([10], [1], offset=9, tolerance=0), (0,))

    def test_rejects_empty_event_times(self):
        with self.assertRaisesRegex(
            alignment.AlignmentError, "event_times must not be empty"
        ):
            alignment.align([1.0], [], offset=0.0, tolerance=1.0)

    def test_rejects_decreasing_event_times(self):
        with self.assertRaisesRegex(alignment.AlignmentError, r"event_times\[1\]"):
            alignment.align([1.0], [1.0, 0.5], offset=0.0, tolerance=1.0)

    def test_allows_repeated_event_times(self):
        alignment.align([1.0], [0.5, 0.5], offset=0.0, tolerance=1.0)

    def test_rejects_negative_tolerance(self):
        with self.assertRaisesRegex(alignment.AlignmentError, "tolerance"):
            alignment.align([1.0], [0.0], offset=0.0, tolerance=-0.1)

    def test_rejects_bad_numbers(self):
        cases = (
            (
                {"frame_times": [float("nan")], "event_times": [0.0]},
                r"frame_times\[0\]",
            ),
            (
                {"frame_times": [1.0], "event_times": [float("inf")]},
                r"event_times\[0\]",
            ),
            ({"frame_times": [True], "event_times": [0.0]}, r"frame_times\[0\]"),
            ({"frame_times": ["1.0"], "event_times": [0.0]}, r"frame_times\[0\]"),
        )
        for kwargs, message in cases:
            with (
                self.subTest(message=message),
                self.assertRaisesRegex(alignment.AlignmentError, message),
            ):
                alignment.align(offset=0.0, tolerance=1.0, **kwargs)

    def test_rejects_bad_offset(self):
        for bad in (float("nan"), float("-inf"), True, "0"):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(alignment.AlignmentError, "offset"),
            ):
                alignment.align([1.0], [0.0], offset=bad, tolerance=1.0)

    def test_rejects_non_sequences(self):
        with self.assertRaisesRegex(alignment.AlignmentError, "frame_times"):
            alignment.align(1.0, [0.0], offset=0.0, tolerance=1.0)
        with self.assertRaisesRegex(alignment.AlignmentError, "event_times"):
            alignment.align([1.0], "0.0", offset=0.0, tolerance=1.0)

    def test_accepts_tuples_and_ranges(self):
        self.assertEqual(
            alignment.align((10, 11), (1, 2), offset=9, tolerance=0), (0, 1)
        )
        self.assertEqual(
            alignment.align(range(10, 12), range(1, 3), offset=9, tolerance=0), (0, 1)
        )

    def test_required_keyword_arguments(self):
        with self.assertRaises(TypeError):
            alignment.align([1.0], [0.0])  # noqa: E1120 - missing keywords on purpose

    def test_error_is_a_valueerror(self):
        self.assertTrue(issubclass(alignment.AlignmentError, ValueError))


class EstimateOffsetTests(unittest.TestCase):
    def test_exact_anchors_have_zero_residuals(self):
        estimate = alignment.estimate_offset([(10.0, 1.0), (12.0, 3.0), (20.0, 11.0)])
        self.assertEqual(estimate.offset, -9.0)
        self.assertEqual(estimate.residuals, (0.0, 0.0, 0.0))
        self.assertEqual(estimate.worst_residual, 0.0)

    def test_median_ignores_one_bad_anchor(self):
        estimate = alignment.estimate_offset([(10.0, 1.0), (20.0, 9.0), (30.0, 21.0)])
        # Differences are -9, -11, -9; the median is -9.
        self.assertEqual(estimate.offset, -9.0)
        self.assertEqual(estimate.residuals, (0.0, -2.0, 0.0))
        self.assertEqual(estimate.worst_residual, 2.0)

    def test_even_count_averages_two_middle_values(self):
        estimate = alignment.estimate_offset([(10.0, 1.0), (20.0, 10.0)])
        self.assertEqual(estimate.offset, -9.5)
        self.assertEqual(estimate.residuals, (0.5, -0.5))

    def test_residuals_follow_input_order(self):
        estimate = alignment.estimate_offset([(20.0, 10.0), (10.0, 1.0), (15.0, 6.0)])
        self.assertEqual(estimate.offset, -9.0)
        self.assertEqual(estimate.residuals, (-1.0, 0.0, 0.0))

    def test_negative_offset(self):
        estimate = alignment.estimate_offset([(11.0, 10.0), (21.0, 20.0)])
        self.assertEqual(estimate.offset, -1.0)

    def test_single_anchor(self):
        estimate = alignment.estimate_offset([(4.5, 1.0)])
        self.assertEqual(estimate.offset, -3.5)
        self.assertEqual(estimate.residuals, (0.0,))

    def test_estimate_is_frozen(self):
        estimate = alignment.estimate_offset([(1.0, 0.0)])
        with self.assertRaises(AttributeError):
            estimate.offset = 5.0

    def test_rejects_empty_anchors(self):
        with self.assertRaisesRegex(alignment.AlignmentError, "must not be empty"):
            alignment.estimate_offset([])

    def test_rejects_malformed_anchors(self):
        cases = (
            ([(1.0, 2.0, 3.0)], r"anchors\[0\] must have 2 times"),
            ([(1.0,)], r"anchors\[0\] must have 2 times"),
            (["1,2"], r"anchors\[0\] must be a"),
            ([(1.0, float("nan"))], r"anchors\[0\]\[1\]"),
            ([(True, 0.0)], r"anchors\[0\]\[0\]"),
            ([(0.0, "1")], r"anchors\[0\]\[1\]"),
        )
        for anchors, message in cases:
            with (
                self.subTest(message=message),
                self.assertRaisesRegex(alignment.AlignmentError, message),
            ):
                alignment.estimate_offset(anchors)

    def test_rejects_non_sequence(self):
        with self.assertRaisesRegex(alignment.AlignmentError, "anchors"):
            alignment.estimate_offset(None)

    def test_offset_from_anchors_drives_alignment(self):
        # Anchors come from two named moments, not from the aligned frames.
        # The replay clock is 0.5 s ahead of the recorder clock, so an event
        # at replay time 0.0 maps to capture time -0.5.
        estimate = alignment.estimate_offset([(0.0, -0.5), (4.0, 3.5)])
        pairs = alignment.align(
            [0.0, 4.0], [0.0, 4.0], offset=estimate.offset, tolerance=0.5
        )
        self.assertEqual(estimate.offset, -0.5)
        self.assertEqual(pairs, (0, 1))

    def test_no_fitting_on_aligned_frames(self):
        # A deliberately wrong anchor still yields a fixed offset: the
        # function has no access to frames, so frames cannot shift the offset.
        estimate = alignment.estimate_offset([(2.0, 0.0)])
        self.assertEqual(estimate.offset, -2.0)
        self.assertFalse(any(math.isnan(value) for value in estimate.residuals))


if __name__ == "__main__":
    unittest.main()
