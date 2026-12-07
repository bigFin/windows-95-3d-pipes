# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for the manual tip-overlap witness checker.

Every mark list here is written by hand to exercise one rule: real overlap,
sequential handoff, equal time, the exact inclusive window and one nanosecond
past it, three tips, and invalid input. Nothing reads a capture, footage, or
any file on the host, so a passing result shows only that the documented rules
are applied consistently.

Run:
    python3 -m unittest test_fidelity_tip_overlap
"""

from __future__ import annotations

import unittest

from fidelity import tip_overlap

MS = 1_000_000
WINDOW = 250 * MS  # 250_000_000 ns


def marks(*pairs):
    """Make a mark list from ``(timestamp_ns, tip_id)`` pairs."""
    return list(pairs)


class TrueOverlapTests(unittest.TestCase):
    def test_interleaved_aba_b_is_a_witness(self):
        found = tip_overlap.find_overlap(
            marks((0, "A"), (50 * MS, "B"), (120 * MS, "A"), (180 * MS, "B"))
        )
        self.assertIsNotNone(found)
        self.assertEqual(found.first_id, "A")
        self.assertEqual(found.second_id, "B")
        self.assertEqual(found.indices, (0, 1, 2, 3))
        self.assertEqual(found.times_ns, (0, 50 * MS, 120 * MS, 180 * MS))
        self.assertEqual(found.span_ns, 180 * MS)

    def test_witness_can_start_at_b_and_report_b_first(self):
        found = tip_overlap.find_overlap(
            marks((0, "B"), (10 * MS, "A"), (20 * MS, "B"), (30 * MS, "A"))
        )
        self.assertEqual((found.first_id, found.second_id), ("B", "A"))
        self.assertEqual(found.indices, (0, 1, 2, 3))

    def test_other_tips_between_are_ignored(self):
        # A-C-A cannot finish with C. That failed candidate must not consume
        # the A needed by the later A-D-A-D candidate.
        found = tip_overlap.find_overlap(
            marks(
                (0, "A"),
                (20 * MS, "C"),
                (40 * MS, "D"),
                (60 * MS, "B"),
                (90 * MS, "C"),
                (120 * MS, "A"),
                (150 * MS, "D"),
                (180 * MS, "B"),
            )
        )
        self.assertEqual((found.first_id, found.second_id), ("A", "D"))
        self.assertEqual(found.indices, (0, 2, 5, 6))
        self.assertLessEqual(found.span_ns, WINDOW)

    def test_repeated_marks_of_the_same_tip_do_not_break_the_crossing(self):
        found = tip_overlap.find_overlap(
            marks(
                (0, "A"),
                (10 * MS, "A"),
                (50 * MS, "B"),
                (60 * MS, "B"),
                (100 * MS, "A"),
                (150 * MS, "B"),
            )
        )
        self.assertEqual(found.indices, (0, 2, 4, 5))

    def test_report_names_the_witness_span(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (50 * MS, "B"), (120 * MS, "A"), (180 * MS, "B"))
        )
        self.assertIsNotNone(report.witness)
        self.assertIn("Overlap observed", report.reason())
        self.assertIn("A", report.reason())
        self.assertIn("B", report.reason())


class SequentialHandoffTests(unittest.TestCase):
    def test_tip_a_finishes_before_b_starts(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (40 * MS, "A"), (300 * MS, "B"), (340 * MS, "B"))
        )
        self.assertIsNone(report.witness)
        self.assertEqual(report.marks, 4)
        self.assertEqual(report.tips, 2)

    def test_single_abab_outside_window_is_not_a_witness(self):
        # The right shape, but the span is 260 ms against a 250 ms window.
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (50 * MS, "B"), (170 * MS, "A"), (260 * MS, "B"))
        )
        self.assertIsNone(report.witness)

    def test_aba_only_is_not_a_witness(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (50 * MS, "B"), (120 * MS, "A"))
        )
        self.assertIsNone(report.witness)

    def test_abab_with_a_shared_tip_is_not_a_witness(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (50 * MS, "A"), (120 * MS, "B"), (180 * MS, "A"))
        )
        self.assertIsNone(report.witness)

    def test_one_tip_only_is_not_a_witness(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (50 * MS, "A"), (120 * MS, "A"), (180 * MS, "A"))
        )
        self.assertIsNone(report.witness)

    def test_empty_marks_are_not_a_witness(self):
        report = tip_overlap.verify_overlap([])
        self.assertIsNone(report.witness)
        self.assertEqual(report.marks, 0)
        self.assertEqual(report.time_groups, 0)

    def test_negative_result_says_not_observed_not_sequential(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (40 * MS, "A"), (300 * MS, "B"))
        )
        self.assertIsNone(report.witness)
        self.assertIn("No overlapping-tip witness observed in these marks", report.reason())
        self.assertIn("does not show the tips were sequential", report.reason())


class EqualTimeTests(unittest.TestCase):
    def test_same_time_pair_cannot_establish_a_b(self):
        # A and B both marked at 0, then only A again: no ordered B.
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (0, "B"), (100 * MS, "A"))
        )
        self.assertIsNone(report.witness)

    def test_same_time_marks_are_never_successive_in_a_witness(self):
        # A-B-A-B at 0/50/100/150 exists only if the two 50 ms marks are split
        # by list position, which nothing in the marks justifies.
        report = tip_overlap.verify_overlap(
            marks(
                (0, "A"),
                (50 * MS, "B"),
                (50 * MS, "A"),
                (100 * MS, "B"),
                (150 * MS, "A"),
            )
        )
        self.assertIsNone(report.witness)

    def test_equal_time_tip_after_a_real_crossing_does_not_erase_it(self):
        found = tip_overlap.find_overlap(
            marks(
                (0, "A"),
                (50 * MS, "B"),
                (100 * MS, "A"),
                (150 * MS, "B"),
                (150 * MS, "C"),
            )
        )
        self.assertEqual(found.indices, (0, 1, 2, 3))

    def test_counts_group_equal_times_and_ordered_marks(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (0, "B"), (0, "C"), (10 * MS, "A"), (10 * MS, "B"))
        )
        self.assertEqual(report.marks, 5)
        self.assertEqual(report.time_groups, 2)
        # Only 10 ms "A" strictly follows its predecessor; 10 ms "B" ties it.
        self.assertEqual(report.ordered_marks, 1)
        self.assertEqual(report.tips, 3)


class WindowBoundaryTests(unittest.TestCase):
    def test_span_exactly_the_window_is_accepted(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (50 * MS, "B"), (100 * MS, "A"), (250 * MS, "B")),
            window_ns=WINDOW,
        )
        self.assertIsNotNone(report.witness)
        self.assertEqual(report.witness.span_ns, WINDOW)
        self.assertEqual(report.window_ns, WINDOW)

    def test_span_one_nanosecond_past_the_window_is_rejected(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (50 * MS, "B"), (100 * MS, "A"), (250 * MS + 1, "B")),
            window_ns=WINDOW,
        )
        self.assertIsNone(report.witness)

    def test_tighter_window_can_cut_off_an_otherwise_valid_crossing(self):
        # 120 ms span: accepted at 120 ms, rejected at 119 ms.
        pairs = marks((0, "A"), (30 * MS, "B"), (80 * MS, "A"), (120 * MS, "B"))
        self.assertIsNotNone(
            tip_overlap.find_overlap(pairs, window_ns=120 * MS)
        )
        self.assertIsNone(tip_overlap.find_overlap(pairs, window_ns=120 * MS - 1))

    def test_zero_window_never_has_a_strictly_increasing_witness(self):
        report = tip_overlap.verify_overlap(
            marks((0, "A"), (0, "B"), (0, "A"), (0, "B")), window_ns=0
        )
        self.assertIsNone(report.witness)

    def test_a_later_fitting_crossing_is_found_when_span_is_a_bound(self):
        # A single 300 ms A-B-A-B exceeds the window; a later one fits.
        found = tip_overlap.find_overlap(
            marks(
                (0, "A"),
                (100 * MS, "B"),
                (200 * MS, "A"),
                (300 * MS, "B"),
                (310 * MS, "A"),
                (320 * MS, "B"),
                (330 * MS, "A"),
                (340 * MS, "B"),
            ),
            window_ns=50 * MS,
        )
        # The algorithm returns the first fitting crossing by (i, j, k, m),
        # which starts at the 300 ms B: B-A-B-A spans 40 ms.
        self.assertEqual(found.indices, (3, 4, 5, 6))
        self.assertLessEqual(found.span_ns, 50 * MS)
        self.assertEqual(found.first_id, "B")
        self.assertEqual(found.second_id, "A")


class ThreeTipTests(unittest.TestCase):
    def test_three_tips_crossing_reports_two_distinct_ids(self):
        found = tip_overlap.find_overlap(
            marks(
                (0, "A"),
                (20 * MS, "B"),
                (40 * MS, "C"),
                (60 * MS, "A"),
                (80 * MS, "C"),
                (100 * MS, "B"),
            )
        )
        self.assertIsNotNone(found)
        self.assertNotEqual(found.first_id, found.second_id)
        self.assertIn(found.first_id, {"A", "B", "C"})
        self.assertIn(found.second_id, {"A", "B", "C"})
        # The four reported times strictly increase.
        times = found.times_ns
        self.assertEqual(times, tuple(sorted(set(times))))
        self.assertEqual(len(set(times)), 4)

    def test_three_tips_without_a_crossing_is_not_a_witness(self):
        report = tip_overlap.verify_overlap(
            marks(
                (0, "A"),
                (60 * MS, "A"),
                (300 * MS, "B"),
                (360 * MS, "B"),
                (600 * MS, "C"),
            )
        )
        self.assertIsNone(report.witness)
        self.assertEqual(report.tips, 3)

    def test_integer_ids_are_distinct_tips(self):
        found = tip_overlap.find_overlap(
            marks((0, 1), (10 * MS, 2), (20 * MS, 1), (30 * MS, 2))
        )
        self.assertEqual((found.first_id, found.second_id), (1, 2))


class InvalidInputTests(unittest.TestCase):
    def assertRejected(self, value, message):
        with self.assertRaisesRegex(tip_overlap.TipOverlapError, message):
            tip_overlap.verify_overlap(value)

    def test_descending_time_is_rejected(self):
        self.assertRejected(marks((10, "A"), (5, "B")), "nondecreasing")

    def test_negative_time_is_rejected(self):
        self.assertRejected(marks((-1, "A")), "non-negative")

    def test_non_integer_time_is_rejected(self):
        self.assertRejected(marks((1.5, "A")), "must be an integer")
        self.assertRejected(marks((True, "A")), "must be an integer")

    def test_boolean_tip_id_is_rejected(self):
        self.assertRejected(marks((0, True)), "bool")

    def test_unhashable_tip_id_is_rejected(self):
        self.assertRejected(marks((0, ["A"])), "hashable")

    def test_malformed_mark_is_rejected(self):
        self.assertRejected(["not a pair"], "must be a")
        self.assertRejected(marks((0, "A", "extra")), "2 items")

    def test_non_iterable_marks_are_rejected(self):
        self.assertRejected(42, "iterable")

    def test_bad_window_is_rejected(self):
        for bad, message in (
            (-1, "non-negative"),
            (1.5, "integer"),
            (True, "integer"),
            ("250", "integer"),
        ):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(tip_overlap.TipOverlapError, message),
            ):
                tip_overlap.verify_overlap([], window_ns=bad)

    def test_default_window_constant(self):
        self.assertEqual(tip_overlap.DEFAULT_WINDOW_NS, 250_000_000)
        report = tip_overlap.verify_overlap([])
        self.assertEqual(report.window_ns, 250_000_000)


if __name__ == "__main__":
    unittest.main()
