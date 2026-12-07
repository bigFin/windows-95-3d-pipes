# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for exact RGB8 frame sequence scoring.

Every stream here is built by hand from small made-up rasters. Nothing reads
captures, PPM files, ffmpeg output, or any file on the host, so a passing
result shows only that the declared comparison rules are applied
consistently.

Run:
    python3 -m unittest test_fidelity_sequence
"""

from __future__ import annotations

import unittest

from fidelity import sequence


def frame(index, channels, width=None):
    """Build one ``(index, (width, height, rgb))`` pair from raw channel bytes."""
    width = 1 if width is None else width
    height = len(channels) // (3 * width)
    if height * 3 * width != len(channels):
        raise ValueError("test raster does not fill whole rows")
    return index, (width, height, bytes(channels))


def stream(*items):
    return iter(items)


class ExactMatchTests(unittest.TestCase):
    def test_single_exact_frame_passes(self):
        result = sequence.compare_sequence(
            stream(frame(0, b"\x00\x10\x20")),
            stream(frame(0, b"\x00\x10\x20")),
            first=0,
            last=0,
        )
        self.assertTrue(result.passed)
        self.assertEqual(result.total_frames, 1)
        self.assertEqual(result.exact_frames, 1)
        self.assertEqual(result.differing_bytes, 0)
        self.assertEqual(result.exact_bytes, 3)
        self.assertEqual(result.bytes_total, 3)
        self.assertIsNone(result.first_mismatch)

    def test_repeated_identical_frames_all_pass(self):
        white = b"\xff" * (8 * 6 * 3)
        reference = stream(*(frame(i, white, 8) for i in range(100, 110)))
        candidate = stream(*(frame(i, white, 8) for i in range(100, 110)))
        result = sequence.compare_sequence(reference, candidate, first=100, last=109)
        self.assertTrue(result.passed)
        self.assertEqual(result.total_frames, 10)
        self.assertEqual(result.bytes_total, 10 * 8 * 6 * 3)

    def test_bytearray_and_memoryview_rasters_compare_equal(self):
        reference = stream((5, (2, 1, bytearray(b"\x01\x02\x03\x04\x05\x06"))))
        candidate = stream((5, (2, 1, memoryview(b"\x01\x02\x03\x04\x05\x06"))))
        result = sequence.compare_sequence(reference, candidate, first=5, last=5)
        self.assertTrue(result.passed)

    def test_range_bounds_do_not_start_at_zero(self):
        result = sequence.compare_sequence(
            stream(frame(64, b"abc"), frame(65, b"def")),
            stream(frame(64, b"abc"), frame(65, b"def")),
            first=64,
            last=65,
        )
        self.assertTrue(result.passed)
        self.assertEqual((result.first, result.last), (64, 65))


class OneByteDifferenceTests(unittest.TestCase):
    def test_single_channel_change_fails_with_count_one(self):
        reference = stream(frame(3, b"\x00\x00\x00\x0a\x0b\x0c"))
        candidate = stream(frame(3, b"\x00\x00\x00\x0a\xff\x0c"))
        result = sequence.compare_sequence(reference, candidate, first=3, last=3)
        self.assertFalse(result.passed)
        self.assertEqual(result.mismatch_frames, 1)
        self.assertEqual(result.differing_bytes, 1)
        self.assertEqual(result.first_mismatch, 3)
        self.assertEqual(result.first_mismatch_byte, 4)

    def test_differing_bytes_counts_channels_not_pixels(self):
        # One 2x2 frame where the second pixel changes on all three channels.
        dark = bytes(12)
        reference = stream((0, (2, 2, dark)))
        candidate = stream((0, (2, 2, b"\x00\x00\x00\x01\x02\x03" + dark[6:])))
        result = sequence.compare_sequence(reference, candidate, first=0, last=0)
        self.assertEqual(result.differing_bytes, 3)
        self.assertEqual(result.exact_bytes, 12 - 3)

    def test_first_mismatch_is_lowest_failing_frame(self):
        reference = stream(frame(7, b"aaa"), frame(8, b"bbb"), frame(9, b"ccc"))
        candidate = stream(frame(7, b"aaa"), frame(8, b"bXb"), frame(9, b"ccX"))
        result = sequence.compare_sequence(reference, candidate, first=7, last=9)
        self.assertEqual(result.exact_frames, 1)
        self.assertEqual(result.mismatch_frames, 2)
        self.assertEqual(result.differing_bytes, 2)
        self.assertEqual(result.first_mismatch, 8)
        self.assertEqual(result.first_mismatch_byte, 1)


class AlignmentTests(unittest.TestCase):
    def test_mismatched_raster_size_is_unaligned_and_fails(self):
        reference = stream(frame(0, b"\x00" * 12, 2))
        candidate = stream((0, (1, 4, b"\x00" * 12)))
        result = sequence.compare_sequence(reference, candidate, first=0, last=0)
        self.assertFalse(result.passed)
        self.assertEqual(result.unaligned_frames, 1)
        self.assertEqual(result.mismatch_frames, 0)
        self.assertEqual(result.differing_bytes, 0)
        self.assertEqual(result.bytes_total, 0)
        self.assertEqual(result.first_mismatch, 0)

    def test_unaligned_frame_rejects_otherwise_passing_range(self):
        good = b"\x40\x41\x42" * 4
        reference = stream(frame(0, good), (1, None), frame(2, good))
        candidate = stream(frame(0, good), frame(1, good), frame(2, good))
        result = sequence.compare_sequence(reference, candidate, first=0, last=2)
        self.assertFalse(result.passed)
        self.assertEqual(result.unaligned_frames, 1)
        self.assertEqual(result.exact_frames, 2)
        self.assertEqual(result.total_frames, 3)
        # The unaligned frame is still scored, so the two good frames count.
        self.assertEqual(result.bytes_total, 2 * len(good))

    def test_candidate_none_on_one_frame_marks_unaligned(self):
        reference = stream(frame(0, b"xyz"), frame(1, b"xyz"))
        candidate = stream((0, None), frame(1, b"xyz"))
        result = sequence.compare_sequence(reference, candidate, first=0, last=1)
        self.assertFalse(result.passed)
        self.assertEqual(result.unaligned_frames, 1)

    def test_frame_comparison_reports_presence_and_first_pixel(self):
        reference = stream(frame(0, bytes(4 * 3 * 3), 4), (1, None))
        candidate = stream(
            (0, (4, 3, b"\x00" * 35 + b"\x07")),
            (1, (4, 3, bytes(36))),
        )
        items = list(sequence.iter_comparisons(reference, candidate, first=0, last=1))
        self.assertEqual(items[0].first_byte, 35)
        self.assertEqual(items[0].first_pixel, (3, 2))
        self.assertTrue(items[0].aligned)
        self.assertFalse(items[0].exact)
        self.assertEqual(items[0].matching_bytes, 35)
        self.assertFalse(items[1].aligned)
        self.assertEqual(items[1].reference, None)
        self.assertEqual(items[1].candidate, (4, 3))
        self.assertEqual(items[1].differing_bytes, -1)
        self.assertIsNone(items[1].matching_bytes)


class StreamContractTests(unittest.TestCase):
    def test_truncated_stream_is_rejected(self):
        reference = stream(frame(0, b"abc"), frame(1, b"abc"))
        candidate = stream(frame(0, b"abc"))
        with self.assertRaisesRegex(sequence.SequenceError, "candidate.*ended early"):
            sequence.compare_sequence(reference, candidate, first=0, last=1)

    def test_extra_frame_after_range_is_rejected(self):
        reference = stream(frame(0, b"abc"), frame(1, b"abc"))
        candidate = stream(frame(0, b"abc"), frame(1, b"abc"))
        with self.assertRaisesRegex(sequence.SequenceError, "extra frame 1"):
            sequence.compare_sequence(reference, candidate, first=0, last=0)

    def test_starting_after_first_is_a_skip(self):
        reference = stream(frame(1, b"abc"))
        candidate = stream(frame(1, b"abc"))
        with self.assertRaisesRegex(
            sequence.SequenceError, "reference.*skipped frame 0"
        ):
            sequence.compare_sequence(reference, candidate, first=0, last=1)

    def test_short_range_is_a_missing_frame(self):
        # Both streams stop one frame before the declared last index.
        reference = stream(frame(0, b"abc"))
        candidate = stream(frame(0, b"abc"))
        with self.assertRaisesRegex(sequence.SequenceError, "ended early"):
            sequence.compare_sequence(reference, candidate, first=0, last=1)

    def test_duplicate_index_is_rejected(self):
        reference = stream(frame(0, b"abc"), frame(0, b"abc"))
        candidate = stream(frame(0, b"abc"), frame(1, b"abc"))
        with self.assertRaisesRegex(sequence.SequenceError, "reference.*frame 0"):
            sequence.compare_sequence(reference, candidate, first=0, last=1)

    def test_out_of_order_index_is_rejected(self):
        reference = stream(frame(1, b"abc"), frame(0, b"abc"))
        candidate = stream(frame(0, b"abc"), frame(1, b"abc"))
        with self.assertRaisesRegex(sequence.SequenceError, "reference.*frame 0"):
            sequence.compare_sequence(reference, candidate, first=0, last=1)

    def test_unaligned_stream_gap_is_rejected(self):
        # A None payload still has to carry its index: (1, None) then (3, ...)
        # must not stand in for frame 2.
        reference = stream(frame(1, b"abc"), frame(3, b"abc"))
        candidate = stream(frame(1, b"abc"), (2, None), frame(3, b"abc"))
        with self.assertRaisesRegex(
            sequence.SequenceError, "reference.*skipped frame 2"
        ):
            sequence.compare_sequence(reference, candidate, first=1, last=3)

    def test_invalid_size_and_raster_are_rejected(self):
        bad_reference = (
            ((0, (0, 1, b"")), "width must be positive"),
            ((0, (1, -1, b"")), "height must be positive"),
            ((0, (1, 1, b"ab")), "expected 3 for 1x1"),
            ((0, (1, 1, "abc")), "must be bytes-like"),
            ((0, b"abc"), "not a bare buffer"),
            ((0, (1, 1)), r"must have 3 items"),
        )
        for item, message in bad_reference:
            with (
                self.subTest(item=item),
                self.assertRaisesRegex(sequence.SequenceError, message),
            ):
                sequence.compare_sequence(
                    stream(item), stream(frame(0, b"abc")), first=0, last=0
                )

    def test_truncated_raster_is_rejected_not_marked_unaligned(self):
        reference = stream((0, (2, 2, b"\x00" * 11)))
        candidate = stream(frame(0, bytes(12), 2))
        with self.assertRaisesRegex(sequence.SequenceError, "expected 12"):
            sequence.compare_sequence(reference, candidate, first=0, last=0)

    def test_invalid_index_types_are_rejected(self):
        for bad in (True, 1.5, "1", -1):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(sequence.SequenceError, "frame_index"),
            ):
                sequence.compare_sequence(
                    stream((bad, (1, 1, b"abc"))),
                    stream(frame(0, b"abc")),
                    first=0,
                    last=0,
                )

    def test_bad_range_is_rejected(self):
        cases = (
            ({"first": -1, "last": 0}, "first"),
            ({"first": 2, "last": 1}, "before first"),
            ({"first": True, "last": 1}, "first"),
        )
        for kwargs, message in cases:
            with (
                self.subTest(kwargs=kwargs),
                self.assertRaisesRegex(sequence.SequenceError, message),
            ):
                sequence.compare_sequence(stream(), stream(), **kwargs)

    def test_malformed_pair_is_rejected(self):
        reference = stream("not a pair")
        candidate = stream(frame(0, b"abc"))
        with self.assertRaisesRegex(
            sequence.SequenceError, "reference stream must yield"
        ):
            sequence.compare_sequence(reference, candidate, first=0, last=0)


class SummaryAndCallbackTests(unittest.TestCase):
    def test_iter_comparisons_stops_after_declared_range(self):
        reference = stream(frame(0, b"abc"), frame(1, b"abc"))
        candidate = stream(frame(0, b"abc"), frame(1, b"abc"))
        items = list(sequence.iter_comparisons(reference, candidate, first=0, last=1))
        self.assertEqual([item.frame_index for item in items], [0, 1])
        self.assertTrue(all(item.exact for item in items))

    def test_optional_callback_sees_every_frame(self):
        seen = []
        reference = stream(frame(0, b"abc"), frame(1, b"abd"), (2, None))
        candidate = stream(frame(0, b"abc"), frame(1, b"abe"), frame(2, b"abc"))
        result = sequence.compare_sequence(
            reference,
            candidate,
            first=0,
            last=2,
            on_frame=seen.append,
        )
        self.assertEqual([item.frame_index for item in seen], [0, 1, 2])
        self.assertTrue(seen[0].exact)
        self.assertFalse(seen[1].exact)
        self.assertFalse(seen[2].aligned)
        self.assertEqual(result.first_mismatch, 1)

    def test_callback_exception_propagates(self):
        class Boom(RuntimeError):
            pass

        def explode(_comparison):
            raise Boom("stop")

        with self.assertRaises(Boom):
            sequence.compare_sequence(
                stream(frame(0, b"abc")),
                stream(frame(0, b"abc")),
                first=0,
                last=0,
                on_frame=explode,
            )

    def test_summarize_rejects_empty_input(self):
        with self.assertRaisesRegex(sequence.SequenceError, "empty"):
            sequence.summarize([])

    def test_summarize_rejects_out_of_order_frames(self):
        items = [
            sequence.FrameComparison(1, (1, 1), (1, 1), True, True, 0, None),
            sequence.FrameComparison(3, (1, 1), (1, 1), True, True, 0, None),
        ]
        with self.assertRaisesRegex(sequence.SequenceError, "out of order"):
            sequence.summarize(items)

    def test_summary_frames_add_up(self):
        reference = stream(
            frame(0, b"abc"), frame(1, b"abc"), frame(2, b"abc"), (3, None)
        )
        candidate = stream(
            frame(0, b"abc"), frame(1, b"abX"), (2, None), frame(3, b"abc")
        )
        result = sequence.compare_sequence(reference, candidate, first=0, last=3)
        self.assertEqual(
            result.total_frames,
            result.exact_frames + result.mismatch_frames + result.unaligned_frames,
        )
        self.assertEqual(result.exact_frames, 1)
        self.assertEqual(result.mismatch_frames, 1)
        self.assertEqual(result.unaligned_frames, 2)
        self.assertFalse(result.passed)
        self.assertEqual(result.first_mismatch, 1)
        self.assertEqual(result.first_mismatch_byte, 2)


class SparseForensicDifferenceTests(unittest.TestCase):
    def _busy_pair(self, index, changes):
        """Return an exact-looking frame with ``changes`` spot differences.

        Both rasters go through a full-size derived pattern so the stream must
        actually compare every byte, not just the changed spots.
        """
        width, height = 5, 5
        seed = (index * 37 + 11) & 0xFF
        base = bytes((seed + i * 7) & 0xFF for i in range(width * height * 3))
        changed = bytearray(base)
        for offset, value in changes.items():
            if base[offset] == value:
                raise AssertionError(f"test change at {offset} does not differ")
            changed[offset] = value
        return (index, (width, height, base)), (index, (width, height, bytes(changed)))

    def test_sparse_forensic_diff_is_located_in_a_long_range(self):
        width, height = 5, 5
        seed = (63 * 37 + 11) & 0xFF
        base = bytes((seed + i * 7) & 0xFF for i in range(width * height * 3))
        changes = {59: base[59] ^ 0xFF, 61: base[61] ^ 0x01, 60: base[60] ^ 0x80}
        reference_frames = []
        candidate_frames = []
        for index in range(50, 70):
            left, right = self._busy_pair(index, changes if index == 63 else {})
            reference_frames.append(left)
            candidate_frames.append(right)
        result = sequence.compare_sequence(
            stream(*reference_frames), stream(*candidate_frames), first=50, last=69
        )
        self.assertEqual(result.total_frames, 20)
        self.assertEqual(result.exact_frames, 19)
        self.assertEqual(result.mismatch_frames, 1)
        self.assertEqual(result.differing_bytes, 3)
        self.assertEqual(result.first_mismatch, 63)
        self.assertEqual(result.first_mismatch_byte, 59)

    def test_forensic_iteration_reports_first_pixel(self):
        left, right = self._busy_pair(9, {8: ((9 * 37 + 11 + 8 * 7) & 0xFF) ^ 0xFF})
        items = list(
            sequence.iter_comparisons(stream(left), stream(right), first=9, last=9)
        )
        self.assertEqual(items[0].first_byte, 8)
        # Width 5 RGB pixels per row; offset 8 is pixel column 2, row 0.
        self.assertEqual(items[0].first_pixel, (2, 0))


if __name__ == "__main__":
    unittest.main()
