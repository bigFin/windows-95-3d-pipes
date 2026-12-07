#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Tests for score_checkpoints using synthetic PPM and JSON fixtures only.

No renders, no original captures, and no writes outside a temporary directory.
"""

import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from score_checkpoints import main

BLACK = b"\x00\x00\x00"


def frame(rows):
    """Build a P6 RGB8 PPM. rows are lists of RGB byte triplets."""
    height = len(rows)
    width = len(rows[0])
    header = f"P6\n{width} {height}\n255\n".encode()
    return header + b"".join(b"".join(row) for row in rows)


def solid(width, height, rgb):
    return frame([[rgb] * width for _ in range(height)])


def block(width, height, box, rgb=b"\x01\x02\x03"):
    """A lit inclusive rectangle on a black background."""
    x0, y0, x1, y1 = box
    return frame([
        [rgb if x0 <= x <= x1 and y0 <= y <= y1 else BLACK
         for x in range(width)]
        for y in range(height)
    ])


class ScoreCheckpointsTest(unittest.TestCase):
    def run_cli(self, manifest, images=None):
        """Write images and a manifest to a temp dir, then run the CLI.

        ``manifest`` is a dict (serialised as-is) or raw ``bytes`` (written
        verbatim to exercise malformed JSON). ``images`` maps relative paths
        to file bytes; missing directories are created.
        """
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, data in (images or {}).items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            manifest_path = root / "manifest.json"
            if isinstance(manifest, bytes):
                manifest_path.write_bytes(manifest)
            else:
                manifest_path.write_text(json.dumps(manifest))
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main([str(manifest_path)])
        return code, out.getvalue(), err.getvalue()

    def manifest(self, *entries):
        return {"checkpoints": list(entries)}

    def entry(self, label, group, reference, candidate):
        return {"label": label, "group": group,
                "reference": reference, "candidate": candidate}

    def test_exact_everywhere_returns_zero(self):
        ppm = block(2, 2, (0, 0, 1, 1))
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("t1", "tuning", "ref/t1.ppm", "out/t1.ppm"),
                self.entry("h1", "held-out", "ref/h1.ppm", "out/h1.ppm"),
            ),
            {"ref/t1.ppm": ppm, "out/t1.ppm": ppm,
             "ref/h1.ppm": ppm, "out/h1.ppm": ppm},
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("MATCH   t1: IoU 1.000000", out)
        self.assertIn("MATCH   h1: IoU 1.000000", out)
        self.assertIn("tuning total: 1/1 exact", out)
        self.assertIn("held-out total: 1/1 exact", out)

    def test_mismatch_returns_one_with_metrics(self):
        reference = block(3, 3, (0, 0, 0, 0))
        candidate = block(3, 3, (1, 1, 1, 1))
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("t1", "tuning", "ref/t1.ppm", "out/t1.ppm"),
            ),
            {"ref/t1.ppm": reference, "out/t1.ppm": candidate},
        )
        self.assertEqual(code, 1, err)
        self.assertEqual(err, "")
        self.assertIn("MISMATCH t1:", out)
        self.assertIn("IoU 0.000000", out)
        self.assertIn("missing 1, extra 1", out)
        # Two differing pixels (one in each silhouette), all three channels each.
        self.assertIn("differing RGB bytes 6", out)
        self.assertIn("tuning total: 0/1 exact", out)

    def test_differing_bytes_counted_per_channel(self):
        reference = frame([[b"\x10\x20\x30", b"\x01\x01\x01"]])
        candidate = frame([[b"\x10\x99\x30", b"\x01\x02\x01"]])
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("t1", "tuning", "ref.ppm", "out.ppm"),
            ),
            {"ref.ppm": reference, "out.ppm": candidate},
        )
        self.assertEqual(code, 1, err)
        # Two pixels differ, but only one channel each: two bytes, not six.
        self.assertIn("differing RGB bytes 2", out)
        # Same silhouette mask: both lit in the same places.
        self.assertIn("IoU 1.000000", out)
        self.assertIn("missing 0, extra 0", out)

    def test_groups_reported_separately_and_not_mingled(self):
        ppm = solid(2, 1, b"\x05\x06\x07")
        different = solid(2, 1, b"\xff\x00\x00")
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("t1", "tuning", "ref/t1.ppm", "out/t1.ppm"),
                self.entry("t2", "tuning", "ref/t2.ppm", "out/t2.ppm"),
                self.entry("h1", "held-out", "ref/h1.ppm", "out/h1.ppm"),
            ),
            {"ref/t1.ppm": ppm, "out/t1.ppm": ppm,
             "ref/t2.ppm": ppm, "out/t2.ppm": ppm,
             "ref/h1.ppm": ppm, "out/h1.ppm": different},
        )
        self.assertEqual(code, 1, err)
        self.assertIn("tuning total: 2/2 exact", out)
        self.assertIn("held-out total: 0/1 exact", out)
        # Tuning group appears before held-out and has no mixed total line.
        self.assertLess(out.index("[tuning]"), out.index("[held-out]"))
        self.assertNotIn("total: 2/3", out)

    def test_tuning_and_held_out_alone_are_both_reported(self):
        ppm = solid(1, 1, b"\x01\x00\x00")
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("h1", "held-out", "ref/h1.ppm", "out/h1.ppm"),
            ),
            {"ref/h1.ppm": ppm, "out/h1.ppm": ppm},
        )
        self.assertEqual(code, 0, err)
        self.assertIn("[held-out] 1 checkpoint(s)", out)
        self.assertNotIn("[tuning]", out)

    def test_absolute_paths_are_used_as_given(self):
        with TemporaryDirectory() as outside:
            reference = Path(outside) / "ref.ppm"
            candidate = Path(outside) / "out.ppm"
            ppm = solid(1, 1, b"\x09\x08\x07")
            reference.write_bytes(ppm)
            candidate.write_bytes(ppm)
            code, out, err = self.run_cli(
                self.manifest(
                    self.entry("t1", "tuning", str(reference), str(candidate)),
                )
            )
        self.assertEqual(code, 0, err)
        self.assertIn("MATCH   t1", out)

    def test_empty_groups_and_empty_frames(self):
        empty = solid(2, 2, BLACK)
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("t1", "tuning", "ref.ppm", "out.ppm"),
            ),
            {"ref.ppm": empty, "out.ppm": empty},
        )
        self.assertEqual(code, 0, err)
        self.assertIn("IoU 1.000000", out)

    def test_no_checkpoints_returns_two(self):
        for document in ({"checkpoints": []}, {"checkpoints": {}}, {}):
            with self.subTest(document=document):
                code, out, err = self.run_cli(document)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("score_checkpoints:", err)

    def test_missing_manifest_returns_two(self):
        with TemporaryDirectory() as directory:
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main([str(Path(directory) / "nope.json")])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("nope.json", err.getvalue())

    def test_invalid_json_returns_two(self):
        code, out, err = self.run_cli(b"{not json")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("invalid JSON", err)

    def test_duplicate_labels_return_two(self):
        ppm = solid(1, 1, b"\x01\x01\x01")
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("dup", "tuning", "ref.ppm", "out.ppm"),
                self.entry("dup", "held-out", "ref.ppm", "out.ppm"),
            ),
            {"ref.ppm": ppm, "out.ppm": ppm},
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("duplicate label 'dup'", err)

    def test_unknown_group_returns_two(self):
        ppm = solid(1, 1, b"\x01\x01\x01")
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("t1", "training", "ref.ppm", "out.ppm"),
            ),
            {"ref.ppm": ppm, "out.ppm": ppm},
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("'group' must be one of", err)

    def test_malformed_entries_return_two(self):
        for bad, message in (
            (["not a dict"], "expected an object"),
            ({"label": "", "group": "tuning",
              "reference": "r", "candidate": "c"}, "'label'"),
            ({"label": "x", "group": "tuning",
              "reference": "", "candidate": "c"}, "'reference'"),
            ({"label": "x", "group": "tuning",
              "reference": "r", "candidate": 7}, "'candidate'"),
        ):
            with self.subTest(message=message):
                code, out, err = self.run_cli({"checkpoints": [bad]})
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn(message, err)

    def test_dimension_mismatch_returns_two(self):
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("t1", "tuning", "ref.ppm", "out.ppm"),
            ),
            {"ref.ppm": solid(2, 1, BLACK), "out.ppm": solid(1, 2, BLACK)},
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("t1: dimension mismatch: 2x1 vs 1x2", err)

    def test_missing_or_invalid_image_returns_two(self):
        ppm = solid(1, 1, BLACK)
        for image, message in (
            (None, "No such file"),
            (b"P3\n1 1\n255\n\x00\x00\x00", "expected P6"),
            (b"P6\n1 1\n255\n\x00", "truncated RGB raster"),
        ):
            with self.subTest(message=message):
                images = {"ref.ppm": ppm}
                if image is not None:
                    images["out.ppm"] = image
                code, out, err = self.run_cli(
                    self.manifest(
                        self.entry("t1", "tuning", "ref.ppm", "out.ppm"),
                    ),
                    images,
                )
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("t1: candidate", err)
                self.assertIn(message, err)

    def test_relative_paths_resolve_against_manifest_directory(self):
        # Run from a different cwd: relative paths must follow the manifest,
        # not the process working directory.
        ppm = solid(1, 1, b"\x22\x33\x44")
        code, _out, err = self.run_cli(
            self.manifest(
                self.entry("t1", "tuning", "images/ref.ppm",
                           "images/out.ppm"),
            ),
            {"images/ref.ppm": ppm, "images/out.ppm": ppm},
        )
        self.assertEqual(code, 0, err)

    def test_read_only_leaves_files_untouched(self):
        ppm = block(2, 2, (1, 1, 1, 1))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            reference, candidate = root / "ref.ppm", root / "out.ppm"
            reference.write_bytes(ppm)
            candidate.write_bytes(ppm)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps(self.manifest(
                self.entry("t1", "tuning", "ref.ppm", "out.ppm"))))
            before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                      for p in (reference, candidate, manifest)}
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(main([str(manifest)]), 0)
            after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                     for p in (reference, candidate, manifest)}
            self.assertEqual(before, after)

    def test_duplicate_reference_and_candidate_path(self):
        # The same file in both roles is trivially exact.
        ppm = solid(1, 1, b"\x40\x41\x42")
        code, out, err = self.run_cli(
            self.manifest(
                self.entry("t1", "tuning", "same.ppm", "same.ppm"),
            ),
            {"same.ppm": ppm},
        )
        self.assertEqual(code, 0, err)
        self.assertIn("identical reference and candidate", out)


if __name__ == "__main__":
    unittest.main()
