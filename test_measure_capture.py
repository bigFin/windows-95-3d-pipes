# SPDX-License-Identifier: GPL-3.0-only
import csv
from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from measure_capture import count_lit_bgr0, probe_capture, sample_frames


class MeasureCaptureTest(unittest.TestCase):
    def test_counts_isolated_colors_but_not_padding(self):
        frame = bytes((
            0, 0, 0, 255,  # Black with nonzero padding.
            1, 0, 0, 0,    # Blue.
            0, 2, 0, 0,    # Green.
            0, 0, 4, 0,    # Red.
            1, 2, 4, 255,  # One pixel, not three.
        ))
        self.assertEqual(count_lit_bgr0(frame), 4)

    def test_packed_count_matches_pixelwise_reference(self):
        rng = Random(42)
        for pixels in (0, 1, 65, 640 * 480):
            frame = bytes(rng.choice((0, 0, 0, 1, 255)) for _ in range(4 * pixels))
            expected = sum(any(frame[i:i+3]) for i in range(0, len(frame), 4))
            self.assertEqual(count_lit_bgr0(frame), expected)
        with self.assertRaisesRegex(ValueError, "four bytes"):
            count_lit_bgr0(b"\0\0\0")

    def test_sampling_preserves_indices_and_timestamps(self):
        black = b"\0\0\0\xff"
        lit = b"\0\0\x01\0"
        raw = BytesIO(black + lit + lit + black)
        times = ["0.125", "0.333", "1.250", "1.500"]
        self.assertEqual(sample_frames(raw, 1, 1, times, 2),
                         [(0, "0.125", 0), (2, "1.250", 1)])

    def test_rejects_mismatched_raw_data_even_when_frames_are_skipped(self):
        for data, message in (
            (b"\0" * 4, "decoded 1, probed 2"),
            (b"\0" * 12, "extra data after 2 probed frames"),
            (b"\0" * 7, "truncated raw frame 1"),
        ):
            with self.subTest(size=len(data)):
                with self.assertRaisesRegex(ValueError, message):
                    sample_frames(BytesIO(data), 1, 1, ["0.0", "1.0"], 3)

    def test_probe_rejects_missing_or_invalid_timestamps(self):
        for fields in ({}, {"pts_time": "NaN"}, {"pts_time": "N/A"},
                       {"best_effort_timestamp_time": "0.0"}):
            with self.subTest(fields=fields):
                data = {"streams": [{"width": 2, "height": 1}],
                        "frames": [{"width": 2, "height": 1, **fields}]}
                result = subprocess.CompletedProcess([], 0, json.dumps(data), "")
                with patch("measure_capture.subprocess.run", return_value=result):
                    with self.assertRaisesRegex(ValueError, "frame 0.*timestamp"):
                        probe_capture("unused.mkv")

    def test_probe_rejects_changed_dimensions_even_at_same_pixel_count(self):
        data = {"streams": [{"width": 2, "height": 1}],
                "frames": [{"width": 1, "height": 2, "pts_time": "0.0"}]}
        result = subprocess.CompletedProcess([], 0, json.dumps(data), "")
        with patch("measure_capture.subprocess.run", return_value=result):
            with self.assertRaisesRegex(ValueError, "frame 0 dimensions differ"):
                probe_capture("unused.mkv")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                         "requires ffmpeg and ffprobe")
    def test_cli_measures_variable_frame_rate_ffv1(self):
        black, red, green, blue = b"\0\0\0", b"\xff\0\0", b"\0\xff\0", b"\0\0\xff"
        rgb = (red + black * 3 + green * 4 +
               blue + green + black * 2 + red * 4)
        with TemporaryDirectory() as directory:
            capture = Path(directory) / "synthetic.mkv"
            output = Path(directory) / "coverage.tsv"
            fixture = subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo",
                 "-pixel_format", "rgb24", "-video_size", "2x2", "-framerate", "10",
                 "-i", "pipe:0", "-vf", "setpts=N*N+3", "-fps_mode", "passthrough",
                 "-c:v", "ffv1", "-pix_fmt", "bgr0", str(capture)],
                input=rgb, capture_output=True,
            )
            self.assertEqual(fixture.returncode, 0, fixture.stderr.decode())
            result = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("measure_capture.py")),
                 str(capture), "--every", "2", "-o", str(output)],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("2x2; 2 sampled frames; peak sampled coverage: 50.000000%", result.stdout)
            self.assertIn("at frame 2", result.stdout)
            with output.open(newline="") as tsv:
                header, *rows = csv.reader(tsv, delimiter="\t")
            self.assertEqual(header, ["frame_index", "presentation_time_s", "lit_pixels", "lit_percent"])
            self.assertEqual([(i, Decimal(t), n, p) for i, t, n, p in rows],
                             [("0", Decimal("0.3"), "1", "25.000000"),
                              ("2", Decimal("0.7"), "2", "50.000000")])
            command = [sys.executable, str(Path(__file__).with_name("measure_capture.py")),
                       str(capture), "--max-gap-ms", "300", "-o", str(output)]
            continuity = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(continuity.returncode, 0, continuity.stderr)
            self.assertIn("0 black frames; 1 timestamp gaps over 300 ms; "
                          "0 equal-time pairs; 2 nonblack spans; longest: 3 frames [0, 3)",
                          continuity.stdout)
            skipped = subprocess.run(command + ["--every", "2"],
                                     capture_output=True, text=True)
            self.assertEqual(skipped.returncode, 2)
            self.assertIn("requires every frame", skipped.stderr)


if __name__ == "__main__":
    unittest.main()
