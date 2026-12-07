# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for offset bounds and the latest invariant event.

Every time is made up in the test; no capture, trace, or real clock is read and
no file is written. A passing result shows only that the stated interval
arithmetic and bisection rules are applied consistently under the module's
constant-rate, immediate-visibility model.

Run:
    python3 -m unittest test_fidelity_clock_bounds
"""

from __future__ import annotations

import math
import unittest

from fidelity.clock_bounds import (
    AMBIGUOUS,
    BEFORE_FIRST,
    DETERMINISTIC,
    ClockBoundsError,
    LatestEvent,
    OffsetBounds,
    latest_event,
    offset_bounds,
)


class OffsetBoundsTests(unittest.TestCase):
    def test_single_triple_is_open_lower_closed_upper(self):
        # Event at 5.0; the 4.0 capture did not show it, the 6.0 one did.
        bounds = offset_bounds([(5.0, 4.0, 6.0)])
        self.assertEqual((bounds.lo, bounds.hi), (-1.0, 1.0))
        # Open lower end: -1.0 itself is not allowed, but anything above it is.
        self.assertLess(bounds.lo, -1.0 + 1e-12)
        # Closed upper end: 1.0 is allowed exactly.
        self.assertLessEqual(1.0, bounds.hi)

    def test_open_lower_boundary_excludes_the_touching_offset(self):
        # Event 5.0, before 4.0, after 6.0 gives (-1, 1]. At the offset -1.0
        # itself the event maps exactly onto the "before" capture, which did
        # not show it, so that offset is excluded.
        bounds = offset_bounds([(5.0, 4.0, 6.0)])
        self.assertEqual(bounds.lo, -1.0)
        # For all allowed offsets, the event is later than the capture.
        self.assertEqual(
            latest_event(4.0, [5.0], OffsetBounds(-1.0, -1.0 + 1e-9)).state,
            BEFORE_FIRST,
        )

    def test_no_before_capture_is_open_at_negative_infinity(self):
        bounds = offset_bounds([(5.0, None, 6.0)])
        self.assertEqual(bounds.lo, -math.inf)
        self.assertEqual(bounds.hi, 1.0)

    def test_two_anchors_intersect(self):
        # (4, 6] around 5.0 gives (-1, 1]; (9, 11] around 10.0 gives (-1, 1].
        bounds = offset_bounds([(5.0, 4.0, 6.0), (10.0, 9.0, 11.0)])
        self.assertEqual((bounds.lo, bounds.hi), (-1.0, 1.0))
        # Tighter halves intersect.
        bounds = offset_bounds([(5.0, 4.0, 6.0), (10.0, 9.0, 9.5)])
        self.assertEqual((bounds.lo, bounds.hi), (-1.0, -0.5))

    def test_two_anchors_with_overlap(self):
        # First triple allows (-2, 0]; second allows (-1, 1]; overlap is
        # (-1, 0]: the tighter open lower and the tighter closed upper.
        bounds = offset_bounds([(5.0, 3.0, 5.0), (10.0, 9.0, 11.0)])
        self.assertEqual((bounds.lo, bounds.hi), (-1.0, 0.0))

    def test_two_anchors_only_touch_is_rejected(self):
        # (-1, 1] from event 1.0, then (1, 3] from event 2.0 (before 3.0,
        # after 5.0): they meet only at 1.0, the open lower end of the second,
        # so the intersection is empty and is rejected.
        with self.assertRaisesRegex(ClockBoundsError, "empty"):
            offset_bounds([(1.0, 0.0, 2.0), (2.0, 3.0, 5.0)])

    def test_two_anchors_are_disjoint(self):
        with self.assertRaisesRegex(ClockBoundsError, "empty"):
            offset_bounds([(1.0, 0.0, 2.0), (10.0, 50.0, 60.0)])

    def test_one_triple_can_tighten_only_the_upper_end(self):
        # (-1, 1] around 5.0 and (-2, 1] around 10.0 share (-1, 1]: the second
        # is wider, so only the first's open lower end survives. A bound is
        # never a single point here; that needs touching intervals, which the
        # rejection test above covers.
        bounds = offset_bounds([(5.0, 4.0, 6.0), (10.0, 8.0, 11.0)])
        self.assertEqual((bounds.lo, bounds.hi), (-1.0, 1.0))
        self.assertLess(bounds.lo, bounds.hi)

    def test_rejects_reversed_triple(self):
        with self.assertRaisesRegex(ClockBoundsError, r"anchors\[0\] has before"):
            offset_bounds([(5.0, 6.0, 5.0)])

    def test_rejects_empty_triple(self):
        # before == after: the open lower end equals the closed upper end, so
        # no offset satisfies both strictly-after and at-or-before.
        with self.assertRaisesRegex(ClockBoundsError, "empty"):
            offset_bounds([(5.0, 6.0, 6.0)])

    def test_rejects_empty_anchors(self):
        with self.assertRaisesRegex(ClockBoundsError, "must not be empty"):
            offset_bounds([])

    def test_rejects_malformed_anchors(self):
        cases = (
            ([(1.0, 2.0)], r"anchors\[0\] must have 3"),
            ([(1.0, 2.0, 3.0, 4.0)], r"anchors\[0\] must have 3"),
            (["1,2,3"], r"anchors\[0\] must be an"),
            ([(float("nan"), 0.0, 1.0)], r"anchors\[0\]\[0\]"),
            ([(1.0, float("inf"), 2.0)], r"anchors\[0\]\[1\]"),
            ([(1.0, 0.0, float("-inf"))], r"anchors\[0\]\[2\]"),
            ([(True, 0.0, 1.0)], r"anchors\[0\]\[0\]"),
            ([(1.0, "0", 1.0)], r"anchors\[0\]\[1\]"),
        )
        for anchors, message in cases:
            with (
                self.subTest(message=message),
                self.assertRaisesRegex(ClockBoundsError, message),
            ):
                offset_bounds(anchors)

    def test_rejects_non_sequence(self):
        with self.assertRaisesRegex(ClockBoundsError, "anchors"):
            offset_bounds(None)

    def test_accepts_tuples_and_integers(self):
        bounds = offset_bounds([(5, 4, 6)])
        self.assertEqual((bounds.lo, bounds.hi), (-1.0, 1.0))

    def test_result_is_frozen(self):
        bounds = offset_bounds([(5.0, 4.0, 6.0)])
        with self.assertRaises(AttributeError):
            bounds.lo = 0.0

    def test_bounds_object_rejects_empty_interval(self):
        with self.assertRaisesRegex(ClockBoundsError, "non-empty"):
            OffsetBounds(1.0, 1.0)
        with self.assertRaisesRegex(ClockBoundsError, "non-empty"):
            OffsetBounds(2.0, 1.0)

    def test_error_is_a_valueerror(self):
        self.assertTrue(issubclass(ClockBoundsError, ValueError))


class LatestEventTests(unittest.TestCase):
    TRIO = [10.0, 20.0, 30.0]

    def test_deterministic_between_events(self):
        # Offsets in (-1, 1] keep event 20 at 19..21, so at frame 24.0 it is
        # latest for the whole range.
        bounds = OffsetBounds(-1.0, 1.0)
        self.assertEqual(
            latest_event(24.0, self.TRIO, bounds),
            LatestEvent(DETERMINISTIC, 1, 1, 1),
        )

    def test_upper_closed_bound_includes_event_on_capture(self):
        # At offset 0 event 20 sits exactly on the capture and is included.
        bounds = OffsetBounds(-1.0, 0.0)
        self.assertEqual(
            latest_event(20.0, self.TRIO, bounds),
            LatestEvent(DETERMINISTIC, 1, 1, 1),
        )

    def test_frame_on_event_at_open_lower_end_is_before_first(self):
        # The event would reach this frame only at the excluded offset -1.0.
        bounds = offset_bounds([(5.0, 4.0, 6.0)])
        self.assertEqual(
            latest_event(4.0, [5.0], bounds),
            LatestEvent(BEFORE_FIRST, None, None, None),
        )

    def test_frame_on_event_at_closed_upper_end_is_deterministic(self):
        # At offset 1.0 the event maps onto 6.0, which is included; at every
        # smaller allowed offset it maps before 6.0. Event 0 wins throughout.
        bounds = offset_bounds([(5.0, 4.0, 6.0)])
        self.assertEqual(
            latest_event(6.0, [5.0], bounds),
            LatestEvent(DETERMINISTIC, 0, 0, 0),
        )

    def test_before_first(self):
        result = latest_event(4.0, self.TRIO, OffsetBounds(-1.0, 1.0))
        self.assertEqual(result, LatestEvent(BEFORE_FIRST, None, None, None))

    def test_empty_event_series_is_before_first(self):
        self.assertEqual(
            latest_event(4.0, [], OffsetBounds(-1.0, 1.0)),
            LatestEvent(BEFORE_FIRST, None, None, None),
        )

    def test_ambiguous_inside_range(self):
        # With offsets in (-15, 15], the frame at 25.0 can show event 10 at
        # offset 5 or event 30 at offset -10, so positions 1 and 2 are possible.
        # Lower limit 40.0 reaches event 30 (position 2); upper limit 10.0
        # reaches event 10 (position 0), so positions 0, 1 and 2 can all be
        # latest.
        result = latest_event(25.0, self.TRIO, OffsetBounds(-15.0, 15.0))
        self.assertEqual(result.state, AMBIGUOUS)
        self.assertIsNone(result.index)
        self.assertEqual((result.earliest, result.latest), (0, 2))

    def test_ambiguous_between_nothing_and_first_event(self):
        # Lower limit reaches event 0 and upper limit falls short of it, so
        # the frame can show nothing or the first event.
        bounds = offset_bounds([(10.0, 9.0, 11.0)])  # (-1.0, 1.0]
        result = latest_event(9.5, [10.0], bounds)
        self.assertEqual(result.state, AMBIGUOUS)
        self.assertEqual((result.earliest, result.latest), (None, 0))

    def test_same_time_group_last_position_wins(self):
        times = [20.0, 20.0, 20.0]
        result = latest_event(100.0, times, OffsetBounds(-1.0, 1.0))
        self.assertEqual(result, LatestEvent(DETERMINISTIC, 2, 2, 2))

    def test_same_time_group_at_open_cutoff_is_not_visible(self):
        times = [10.0, 20.0, 20.0, 30.0]
        result = latest_event(20.0, times, OffsetBounds(0.0, 1.0))
        self.assertEqual(result, LatestEvent(DETERMINISTIC, 0, 0, 0))

    def test_ambiguous_interior_with_duplicate_group_and_open_cutoff(self):
        times = [10.0, 20.0, 20.0, 30.0, 30.0]
        result = latest_event(30.0, times, OffsetBounds(0.0, 25.0))
        self.assertEqual(result, LatestEvent(AMBIGUOUS, None, None, 2))

    def test_group_at_upper_limit_is_out_of_reach(self):
        times = [10.0, 20.0, 20.0]
        result = latest_event(18.0, times, OffsetBounds(-1.0, -1.0 + 1e-9))
        # Every offset maps the 20.0 group to about 21.0, past the frame, so
        # only event 10 at about 11.0 is on screen; the group's last position
        # 2 is never latest.
        self.assertEqual(result, LatestEvent(DETERMINISTIC, 0, 0, 0))
        # One frame earlier than the group, still out of reach.
        self.assertEqual(latest_event(17.0, times, OffsetBounds(-1.0, -1.0 + 1e-9)).index, 0)

    def test_match_bisect_rule(self):
        times = [1.0, 2.5, 2.5, 3.0, 7.0]
        result = latest_event(10.0, times, OffsetBounds(-1.0, 1.0))
        self.assertEqual(result, LatestEvent(DETERMINISTIC, 4, 4, 4))

    def test_negative_infinite_lower_bound_is_accepted(self):
        bounds = OffsetBounds(-math.inf, 0.0)
        result = latest_event(100.0, self.TRIO, bounds)
        self.assertEqual(result.state, DETERMINISTIC)
        self.assertEqual(result.index, 2)

    def test_rejects_decreasing_event_times(self):
        with self.assertRaisesRegex(ClockBoundsError, r"event_times\[1\]"):
            latest_event(3.0, [2.0, 1.0], OffsetBounds(-1.0, 1.0))

    def test_rejects_bad_frame_time(self):
        with self.assertRaisesRegex(ClockBoundsError, "frame_time"):
            latest_event(float("nan"), [1.0], OffsetBounds(-1.0, 1.0))

    def test_rejects_bad_event_times(self):
        with self.assertRaisesRegex(ClockBoundsError, "event_times"):
            latest_event(1.0, "1", OffsetBounds(-1.0, 1.0))
        with self.assertRaisesRegex(ClockBoundsError, r"event_times\[0\]"):
            latest_event(1.0, [True], OffsetBounds(-1.0, 1.0))

    def test_rejects_foreign_bounds(self):
        with self.assertRaisesRegex(ClockBoundsError, "OffsetBounds"):
            latest_event(1.0, [1.0], (-1.0, 1.0))

    def test_result_is_latest_event(self):
        self.assertIsInstance(
            latest_event(1.0, [1.0], OffsetBounds(-1.0, 1.0)), LatestEvent
        )


if __name__ == "__main__":
    unittest.main()
