# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for the single-root presentation pairing.

Every write list here is written by hand. Nothing reads a capture, a trace,
a clock, or any file on the host, so a passing result shows only that the
documented conservative rules are applied consistently.

Run:
    python3 -m unittest test_fidelity_presentation_pairing
"""

from __future__ import annotations

import unittest

from fidelity.presentation_pairing import (
    AMBIGUOUS_ORDER,
    NO_WITNESS,
    OUTSIDE_COVERAGE,
    POISONED_CLUSTER,
    UNKNOWN_WRITER,
    UNPROVEN_COMPLETION,
    Pairing,
    Write,
    pair,
)
from fidelity.visibility import Bracket

COVERAGE = Bracket(0, 1000)


def pair_at(start, end, writes, coverage=COVERAGE):
    return pair(Bracket(start, end), writes, coverage)


class TwoSourcesTest(unittest.TestCase):
    def setUp(self):
        self.a = Write("A", 10, 20, True)
        self.b = Write("B", 30, 40, True)

    def test_strict_gap_names_the_earlier_source(self):
        self.assertEqual(pair_at(21, 29, [self.a, self.b]), Pairing(True, "A", None))

    def test_strict_gap_names_the_later_source(self):
        self.assertEqual(pair_at(41, 60, [self.a, self.b]), Pairing(True, "B", None))

    def test_order_of_the_write_list_does_not_matter(self):
        self.assertEqual(pair_at(21, 29, [self.b, self.a]), Pairing(True, "A", None))

    def test_read_before_every_write_has_no_witness(self):
        self.assertEqual(pair_at(1, 9, [self.a, self.b]),
                         Pairing(False, None, NO_WITNESS))

    def test_empty_write_list_does_not_prove_initial_pixels(self):
        self.assertEqual(pair_at(1, 999, []), Pairing(False, None, NO_WITNESS))


class StrictEdgeTest(unittest.TestCase):
    def setUp(self):
        self.a = Write("A", 10, 20, True)

    def test_read_starting_at_the_completion_is_not_strictly_after(self):
        # `start > completion` is strict: resting on the completion is unscored.
        b = Write("B", 30, 40, True)
        self.assertEqual(pair_at(20, 29, [self.a, b]),
                         Pairing(False, None, UNKNOWN_WRITER))

    def test_read_ending_at_a_later_write_start_is_unscored(self):
        b = Write("B", 30, 40, True)
        self.assertEqual(pair_at(21, 30, [self.a, b]),
                         Pairing(False, None, AMBIGUOUS_ORDER))

    def test_one_nanosecond_inside_both_edges_is_scored(self):
        b = Write("B", 30, 40, True)
        self.assertEqual(pair_at(21, 29, [self.a, b]),
                         Pairing(True, "A", None))

    def test_read_wholly_inside_a_write_is_unscored(self):
        # A read inside a write never sees one whole proved state.
        wide = Write("A", 10, 30, True)
        self.assertEqual(pair_at(25, 28, [wide]),
                         Pairing(False, None, UNKNOWN_WRITER))

    def test_read_starting_inside_a_write_cannot_name_the_prior_state(self):
        self.assertEqual(pair_at(15, 18, [self.a]),
                         Pairing(False, None, UNKNOWN_WRITER))

    def test_read_spanning_two_disjoint_writes_is_ambiguous(self):
        b = Write("B", 40, 50, True)
        self.assertEqual(pair_at(21, 45, [self.a, b]),
                         Pairing(False, None, AMBIGUOUS_ORDER))

    def test_long_gap_with_no_later_write_stays_scored(self):
        self.assertEqual(pair_at(21, 90, [self.a]), Pairing(True, "A", None))


class OverlapAndTieTest(unittest.TestCase):
    def test_overlapping_writes_poison_a_nearby_read(self):
        a = Write("A", 10, 30, True)
        b = Write("B", 20, 40, True)
        self.assertEqual(pair_at(41, 50, [a, b]),
                         Pairing(False, None, POISONED_CLUSTER))

    def test_touching_brackets_are_a_tie_and_poison(self):
        a = Write("A", 10, 20, True)
        b = Write("B", 20, 30, True)
        self.assertEqual(pair_at(31, 40, [a, b]),
                         Pairing(False, None, POISONED_CLUSTER))

    def test_read_inside_the_poisoned_cluster_is_unscored(self):
        a = Write("A", 10, 30, True)
        b = Write("B", 20, 40, True)
        self.assertEqual(pair_at(21, 29, [a, b]),
                         Pairing(False, None, POISONED_CLUSTER))

    def test_poison_survives_a_later_unqualified_write(self):
        a = Write("A", 10, 30, True)
        b = Write("B", 20, 40, True)
        silent = Write(None, 50, 60, False)
        self.assertEqual(pair_at(61, 70, [a, b, silent]),
                         Pairing(False, None, POISONED_CLUSTER))

    def test_disjoint_qualified_write_clears_the_poison(self):
        a = Write("A", 10, 30, True)
        b = Write("B", 20, 40, True)
        c = Write("C", 50, 60, True)
        self.assertEqual(pair_at(61, 70, [a, b, c]),
                         Pairing(True, "C", None))

    def test_poison_is_not_cleared_by_a_write_that_merely_ends_later(self):
        a = Write("A", 10, 30, True)
        b = Write("B", 20, 40, True)
        c = Write("C", 35, 45, True)  # starts inside the cluster
        self.assertEqual(pair_at(46, 49, [a, b, c]),
                         Pairing(False, None, POISONED_CLUSTER))


    def test_poison_persists_across_reads_that_never_touch_it(self):
        a = Write("A", 10, 30, True)
        b = Write("B", 20, 40, True)
        c = Write("C", 50, 60, True)
        # Clusters: [10,30] and [20,40] tie into one cluster; [50,60] is a
        # later disjoint qualified write.
        self.assertEqual(pair_at(61, 70, [a, b, c]), Pairing(True, "C", None))
        # Remove the recovery write: a clean-looking gap still inherits poison.
        self.assertEqual(pair_at(61, 90, [a, b]),
                         Pairing(False, None, POISONED_CLUSTER))

    def test_tie_still_poisons_a_read_that_reaches_a_separate_later_write(self):
        a = Write("A", 10, 30, True)
        b = Write("B", 20, 40, True)
        c = Write("C", 60, 70, True)
        # The tie folds, then the read [41, 65] starts after it but reaches C.
        self.assertEqual(pair_at(41, 65, [a, b, c]),
                         Pairing(False, None, POISONED_CLUSTER))

    def test_overlap_sample_inside_one_of_two_tied_writes_is_unscored(self):
        a = Write("A", 10, 30, True)
        b = Write("B", 20, 40, True)
        self.assertEqual(pair_at(25, 29, [a, b]),
                         Pairing(False, None, POISONED_CLUSTER))


class UnknownWriterTest(unittest.TestCase):
    def test_unqualified_write_leaves_a_state_no_label_can_name(self):
        unknown = Write(None, 10, 20, False)
        self.assertEqual(pair_at(21, 30, [unknown]),
                         Pairing(False, None, UNKNOWN_WRITER))

    def test_later_disjoint_qualified_write_recovers(self):
        unknown = Write(None, 10, 20, False)
        known = Write("B", 30, 40, True)
        self.assertEqual(pair_at(41, 50, [unknown, known]),
                         Pairing(True, "B", None))

    def test_unqualified_write_before_a_scored_read_still_hides_the_prior_label(self):
        a = Write("A", 10, 20, True)
        unknown = Write(None, 30, 40, False)
        self.assertEqual(pair_at(41, 50, [a, unknown]),
                         Pairing(False, None, UNKNOWN_WRITER))

    def test_unknown_completion_spooks_later_reads(self):
        a = Write("A", 10, 20, True)
        open_ended = Write("B", 30, None, True)
        self.assertEqual(pair_at(41, 50, [a, open_ended]),
                         Pairing(False, None, UNPROVEN_COMPLETION))

    def test_unknown_completion_covers_a_read_inside_the_write(self):
        open_ended = Write("B", 30, None, True)
        self.assertEqual(pair_at(31, 35, [open_ended]),
                         Pairing(False, None, UNPROVEN_COMPLETION))

    def test_unknown_completion_cannot_be_replaced_by_a_later_write(self):
        open_ended = Write("B", 30, None, True)
        later = Write("C", 60, 70, True)
        self.assertEqual(pair_at(71, 80, [open_ended, later]),
                         Pairing(False, None, UNPROVEN_COMPLETION))

    def test_reversed_unqualified_completion_is_treated_as_unproved(self):
        # The reversed end is unusable, so the write is treated as unfinished.
        # A read before it starts has no witness; a later read is unproved.
        weird = Write(None, 30, 20, False)
        self.assertEqual(pair_at(21, 25, [weird]), Pairing(False, None, NO_WITNESS))
        self.assertEqual(pair_at(31, 35, [weird]),
                         Pairing(False, None, UNPROVEN_COMPLETION))

    def test_qualified_write_needs_a_label(self):
        with self.assertRaises(ValueError):
            pair_at(0, 1000, [Write(None, 10, 20, True)])

    def test_qualified_write_must_complete_after_it_starts(self):
        with self.assertRaises(ValueError):
            pair_at(0, 1000, [Write("A", 20, 10, True)])


class CoverageTest(unittest.TestCase):
    def test_read_outside_coverage_is_refused(self):
        coverage = Bracket(100, 200)
        for start, end in ((90, 110), (100, 110), (150, 200), (150, 210), (0, 50)):
            with self.subTest(start=start, end=end):
                self.assertEqual(pair(Bracket(start, end), [], coverage),
                                 Pairing(False, None, OUTSIDE_COVERAGE))

    def test_truncated_coverage_refuses_a_read_that_starts_at_the_edge(self):
        coverage = Bracket(10, 20)
        self.assertEqual(pair(Bracket(10, 15), [], Bracket(11, 20)),
                         Pairing(False, None, OUTSIDE_COVERAGE))

    def test_read_inside_coverage_with_no_listed_write_has_no_witness(self):
        self.assertEqual(pair(Bracket(11, 15), [], Bracket(10, 20)),
                         Pairing(False, None, NO_WITNESS))

    def test_write_after_coverage_is_a_caller_error(self):
        with self.assertRaises(ValueError):
            pair_at(0, 10, [Write("A", 900, 950, True)], Bracket(0, 100))

    def test_write_before_coverage_start_cannot_be_a_witness(self):
        coverage = Bracket(50, 100)
        before = Write("A", 10, 20, True)
        self.assertEqual(pair(Bracket(51, 60), [before], coverage),
                         Pairing(False, None, UNKNOWN_WRITER))


    def test_read_starting_before_coverage_is_refused(self):
        self.assertEqual(pair(Bracket(5, 15), [], Bracket(10, 20)),
                         Pairing(False, None, OUTSIDE_COVERAGE))

    def test_read_ending_after_coverage_is_refused(self):
        self.assertEqual(pair(Bracket(10, 25), [], Bracket(10, 20)),
                         Pairing(False, None, OUTSIDE_COVERAGE))


class EdgeCaseTest(unittest.TestCase):
    def test_empty_read_is_rejected(self):
        with self.assertRaises(ValueError):
            pair_at(5, 5, [])

    def test_wrong_argument_types_are_rejected(self):
        with self.assertRaises(TypeError):
            pair((0, 1), [], COVERAGE)
        with self.assertRaises(TypeError):
            pair(Bracket(0, 1), [], (0, 1))
        with self.assertRaises(TypeError):
            pair_at(0, 10, [(0, 1)])
        with self.assertRaises(TypeError):
            pair_at(0, 10, "writes")
        with self.assertRaises(TypeError):
            pair_at(0, 10, [Write("A", 0.5, 1, True)])
        with self.assertRaises(TypeError):
            pair_at(0, 10, [Write("A", 0, 1, "yes")])

    def test_bracket_already_rejects_bad_times(self):
        for start, end, error in ((4, 3, ValueError), (-1, 3, ValueError),
                                  (False, 3, TypeError)):
            with self.subTest(start=start), self.assertRaises(error):
                Bracket(start, end)

    def test_negative_write_times_are_rejected(self):
        for write in (Write("A", -1, 20, True), Write(None, 10, -1, False)):
            with self.subTest(write=write), self.assertRaises(ValueError):
                pair_at(21, 29, [write])

    def test_large_integer_clock_keeps_one_nanosecond_resolution(self):
        epoch = 2**54
        timeline = [Write("A", epoch, epoch + 5, True)]
        coverage = Bracket(epoch - 1, epoch + 100)
        self.assertEqual(pair(Bracket(epoch + 6, epoch + 7), timeline, coverage),
                         Pairing(True, "A", None))
        self.assertEqual(pair(Bracket(epoch + 4, epoch + 7), timeline, coverage),
                         Pairing(False, None, UNKNOWN_WRITER))

    def test_witness_is_returned_verbatim(self):
        # Labels are opaque to the module; an integer label is a valid witness.
        self.assertEqual(pair_at(21, 29, [Write(7, 10, 20, True)]),
                         Pairing(True, 7, None))


if __name__ == "__main__":
    unittest.main()
