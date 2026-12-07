# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for the stock-capture continuity diagnostic.

Every sequence here is a small hand-written list of
``(timestamp_ns, lit_pixel_count)`` pairs. Nothing reads a capture, decodes
video, or writes a file, so a passing result shows only that the stated
black-frame and gap-splitting rules are applied consistently.

Run:
    python3 -m unittest test_fidelity_capture_continuity
"""

from __future__ import annotations

import unittest

from fidelity.capture_continuity import (
    CaptureContinuityError,
    ContinuityReport,
    Run,
    analyze,
)

# Ten milliseconds, a stand-in for a typical frame interval in these tests.
FRAME = 10_000_000


def lit(n):
    """A nonblack count of ``n`` pixels; any positive value behaves the same."""
    return n


def records(*pairs):
    return list(pairs)


class SingleFrameTests(unittest.TestCase):
    def test_isolated_dense_frame_is_one_run_of_one_sample(self):
        report = analyze(records((0, lit(500))), max_gap_ns=FRAME)
        self.assertEqual(report.count, 1)
        self.assertEqual(report.black_samples, 0)
        self.assertEqual(report.timestamp_gaps, 0)
        self.assertEqual(report.runs, (Run(0, 1),))
        self.assertEqual(report.longest, Run(0, 1))
        self.assertEqual(report.lit_samples, 1)

    def test_two_close_nonblack_samples_form_one_run(self):
        report = analyze(
            records((0, lit(1)), (FRAME, lit(2))),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.runs, (Run(0, 2),))
        self.assertEqual(report.longest, Run(0, 2))

    def test_single_nonblack_frame_among_black_neighbours(self):
        report = analyze(
            records((0, 0), (FRAME, lit(7)), (2 * FRAME, 0)),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.count, 3)
        self.assertEqual(report.black_samples, 2)
        self.assertEqual(report.timestamp_gaps, 0)
        self.assertEqual(report.runs, (Run(1, 2),))


class GapSplitTests(unittest.TestCase):
    def test_gap_above_limit_splits_one_run_into_two(self):
        # Samples 0 and 1 close together, a long pause, then samples 2 and 3.
        report = analyze(
            records(
                (0, lit(10)),
                (FRAME, lit(20)),
                (10 * FRAME, lit(30)),
                (11 * FRAME, lit(40)),
            ),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.timestamp_gaps, 1)
        self.assertEqual(report.runs, (Run(0, 2), Run(2, 4)))
        self.assertEqual(report.black_samples, 0)

    def test_gap_exactly_at_limit_does_not_split(self):
        # A difference equal to the limit is allowed: one run of two samples.
        report = analyze(
            records((0, lit(1)), (FRAME, lit(1))),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.timestamp_gaps, 0)
        self.assertEqual(report.runs, (Run(0, 2),))

    def test_gap_one_nanosecond_over_limit_splits(self):
        report = analyze(
            records((0, lit(1)), (FRAME + 1, lit(1))),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.timestamp_gaps, 1)
        self.assertEqual(report.runs, (Run(0, 1), Run(1, 2)))

    def test_gap_between_black_samples_counts_but_does_not_create_runs(self):
        report = analyze(
            records((0, 0), (5 * FRAME, 0)),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.timestamp_gaps, 1)
        self.assertEqual(report.black_samples, 2)
        self.assertEqual(report.runs, ())
        self.assertIsNone(report.longest)

    def test_gap_at_the_start_does_not_split_a_fresh_run(self):
        # The pause precedes the first nonblack sample, so no run is broken.
        report = analyze(
            records((0, 0), (5 * FRAME, lit(3))),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.timestamp_gaps, 1)
        self.assertEqual(report.runs, (Run(1, 2),))

    def test_zero_limit_splits_every_positive_gap(self):
        # A zero limit is allowed. Because strictly increasing timestamps imply
        # every adjacent difference is at least one, each nonblack sample after
        # the first starts its own run under this limit.
        report = analyze(
            records((0, lit(1)), (FRAME, lit(1)), (2 * FRAME, lit(1))),
            max_gap_ns=0,
        )
        self.assertEqual(report.timestamp_gaps, 2)
        self.assertEqual(report.runs, (Run(0, 1), Run(1, 2), Run(2, 3)))


class LongestTests(unittest.TestCase):
    def test_longest_picks_the_longest_run(self):
        report = analyze(
            records(
                (0, lit(1)),
                (FRAME, 0),
                (2 * FRAME, lit(1)),
                (3 * FRAME, lit(1)),
                (4 * FRAME, lit(1)),
            ),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.runs, (Run(0, 1), Run(2, 5)))
        self.assertEqual(report.longest, Run(2, 5))

    def test_title_of_earliest_run_on_tie(self):
        report = analyze(
            records(
                (0, lit(1)),
                (FRAME, lit(1)),
                (2 * FRAME, 0),
                (3 * FRAME, lit(1)),
                (4 * FRAME, lit(1)),
            ),
            max_gap_ns=FRAME,
        )
        self.assertEqual([run.length for run in report.runs], [2, 2])
        self.assertEqual(report.longest, Run(0, 2))


class EmptyAndBlackTests(unittest.TestCase):
    def test_empty_sequence_is_a_zero_report(self):
        report = analyze([], max_gap_ns=FRAME)
        self.assertEqual(
            report,
            ContinuityReport(
                count=0, black_samples=0, timestamp_gaps=0, runs=()
            ),
        )
        self.assertIsNone(report.longest)
        self.assertEqual(report.lit_samples, 0)

    def test_all_black_has_no_runs(self):
        report = analyze(
            records((0, 0), (FRAME, 0), (2 * FRAME, 0)),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.count, 3)
        self.assertEqual(report.black_samples, 3)
        self.assertEqual(report.timestamp_gaps, 0)
        self.assertEqual(report.runs, ())
        self.assertIsNone(report.longest)

    def test_run_reaching_the_last_sample_is_closed_at_count(self):
        report = analyze(
            records((0, 0), (FRAME, lit(1)), (2 * FRAME, lit(1))),
            max_gap_ns=FRAME,
        )
        self.assertEqual(report.count, 3)
        self.assertEqual(report.runs, (Run(1, 3),))


class AcceptanceTests(unittest.TestCase):
    def test_accepts_any_iterable_not_just_a_list(self):
        def generator():
            yield 0, lit(1)
            yield FRAME, lit(2)

        report = analyze(generator(), max_gap_ns=FRAME)
        self.assertEqual(report.runs, (Run(0, 2),))

    def test_accepts_tuple_records(self):
        report = analyze(iter([(0, 1), (FRAME, 1)]), max_gap_ns=FRAME)
        self.assertEqual(report.count, 2)


class InvalidRecordTests(unittest.TestCase):
    def test_rejects_bool_timestamp(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([(True, 1)], max_gap_ns=FRAME)

    def test_rejects_bool_lit_count(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([(0, True)], max_gap_ns=FRAME)

    def test_rejects_float_timestamp(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([(0.0, 1)], max_gap_ns=FRAME)

    def test_rejects_float_lit_count(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([(0, 1.0)], max_gap_ns=FRAME)

    def test_rejects_negative_lit_count(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([(0, -1)], max_gap_ns=FRAME)

    def test_duplicate_timestamp_splits_nonblack_span(self):
        report = analyze([(0, 1), (FRAME, 1), (FRAME, 1), (2 * FRAME, 1)],
                         max_gap_ns=FRAME)
        self.assertEqual(report.runs, (Run(0, 2), Run(2, 4)))
        self.assertEqual(report.equal_time_pairs, 1)
        self.assertEqual(report.timestamp_gaps, 0)

    def test_rejects_decreasing_timestamp(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([(FRAME, 1), (0, 1)], max_gap_ns=FRAME)

    def test_rejects_wrong_record_length(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([(0, 1, 2)], max_gap_ns=FRAME)
        with self.assertRaises(CaptureContinuityError):
            analyze([(0,)], max_gap_ns=FRAME)

    def test_rejects_non_pair_record(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([5], max_gap_ns=FRAME)

    def test_error_after_valid_prefix_reports_later_sample(self):
        with self.assertRaises(CaptureContinuityError) as caught:
            analyze([(0, 1), (FRAME, 1), (2 * FRAME, -1)], max_gap_ns=FRAME)
        self.assertIn("sample 2", str(caught.exception))


class GapLimitValidationTests(unittest.TestCase):
    def test_rejects_negative_limit(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([], max_gap_ns=-1)

    def test_rejects_bool_limit(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([], max_gap_ns=True)

    def test_rejects_float_limit(self):
        with self.assertRaises(CaptureContinuityError):
            analyze([], max_gap_ns=1.0)

    def test_invalid_limit_checked_before_consuming_records(self):
        consumed = []

        def generator():
            consumed.append(True)
            yield (0, 1)

        with self.assertRaises(CaptureContinuityError):
            analyze(generator(), max_gap_ns=-5)
        self.assertEqual(consumed, [])


if __name__ == "__main__":
    unittest.main()
