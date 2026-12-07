# SPDX-License-Identifier: GPL-3.0-only
"""Tests for :mod:`tools.dev_smoke`, the fast repo-local smoke check.

Two layers, both without Wine, X, FFmpeg or private evidence:

* **Data checks** need no GL. They prove the same-seed build is identical, that
  the checkpoint frames are well placed inside a two-scene replay, and that the
  coverage maths a checkpoint relies on behaves on synthetic bytes.
* **GL checks** render the real checkpoints through the offscreen software
  path. They are skipped with a clear message when GL is unavailable, and a
  ``--help``/usage test still exercises the failure path by mocking
  ``NoGLPath`` so the readable exit-2 message is always covered.

The tests never read ``out/osr2-private`` or any capture, and write no files.
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

from fidelity import offscreen
from tools import dev_smoke

_here = Path(__file__).resolve().parent
if str(_here) not in sys.path:
    sys.path.insert(0, str(_here))


class CoverageTest(unittest.TestCase):
    """The tiny coverage metric that every checkpoint is scored with."""

    def test_black_frame_is_zero(self):
        self.assertEqual(dev_smoke._coverage(bytes(3 * 4 * 4)), 0.0)

    def test_half_the_pixels_lit(self):
        rgb = bytes([255, 0, 0] * 8 + [0, 0, 0] * 8)
        self.assertEqual(dev_smoke._coverage(rgb), 0.5)

    def test_any_single_channel_counts(self):
        rgb = bytes([0, 0, 0, 0, 7, 0, 0, 0, 0])
        self.assertAlmostEqual(dev_smoke._coverage(rgb), 1 / 3)


class OrderTest(unittest.TestCase):
    """``_check_order`` rejects a reset or a frame that moves backwards."""

    def events(self, *frames_kinds):
        return [{"frame": frame, "kind": kind} for frame, kind in frames_kinds]

    def test_growing_then_reset_then_growing_is_fine(self):
        dev_smoke._check_order(
            self.events((0, "piece"), (0, "piece"), (2, "piece"),
                        (3, "clear"), (4, "piece")), 3)

    def test_a_second_clear_is_refused(self):
        with self.assertRaises(dev_smoke.SmokeError):
            dev_smoke._check_order(
                self.events((0, "piece"), (1, "clear"), (2, "clear")), 1)

    def test_a_moved_clear_is_refused(self):
        with self.assertRaises(dev_smoke.SmokeError):
            dev_smoke._check_order(self.events((0, "piece"), (2, "clear")), 3)

    def test_a_backwards_frame_is_refused(self):
        with self.assertRaises(dev_smoke.SmokeError):
            dev_smoke._check_order(
                self.events((2, "piece"), (1, "piece"), (3, "clear")), 3)

    def test_clear_while_blank_is_refused(self):
        with self.assertRaises(dev_smoke.SmokeError):
            dev_smoke._check_order(self.events((0, "clear"), (1, "piece")), 0)


def _checkpoint_frames(events):
    reset = next(e["frame"] for e in events if e["kind"] == "clear")
    return min(reset // 4, reset - 1), reset - 1, reset, reset + 1


class SeedTest(unittest.TestCase):
    """The build half runs without GL and is byte-identical for one seed."""

    def build(self, seed=dev_smoke.DEFAULT_SEED):
        from fidelity import generator
        from fidelity.generated_replay import build_events
        gen = generator.Generator(
            seed, config=generator.LatticeConfig(
                size=dev_smoke.DEFAULT_LATTICE,
                max_pipes=dev_smoke.DEFAULT_MAX_PIPES))
        return build_events(gen, scenes=2, frames=dev_smoke.DEFAULT_FRAMES)

    def test_same_seed_same_events(self):
        self.assertEqual(self.build(), self.build())

    def test_different_seed_differs(self):
        self.assertNotEqual(self.build(seed=1), self.build(seed=2))

    def test_checkpoints_sit_inside_the_replay(self):
        events = self.build()
        early, finished, reset, restart = _checkpoint_frames(events)
        self.assertEqual([e["frame"] for e in events if e["kind"] == "clear"],
                         [reset])
        self.assertLess(early, finished)
        self.assertLess(finished, reset)
        self.assertLessEqual(restart, max(e["frame"] for e in events))


def _gl_available() -> str | None:
    try:
        offscreen._Session.get()
    except offscreen.NoGLPath as error:
        return f"no offscreen software GL path: {error}"
    return None


class GLSmokeTest(unittest.TestCase):
    """The real checkpoints render, clear and restart through llvmpipe."""

    @classmethod
    def setUpClass(cls):
        reason = _gl_available()
        if reason is not None:
            raise unittest.SkipTest(reason)

    def test_check_reports_a_clean_four_checkpoint_summary(self):
        summary = dev_smoke.check()
        self.assertGreater(summary["elapsed"], 0.0)
        self.assertEqual(summary["seed"], dev_smoke.DEFAULT_SEED)
        self.assertTrue(summary["renderer"])
        checkpoints = summary["checkpoints"]
        self.assertEqual(list(checkpoints),
                         ["early_growth", "finished_scene",
                          "blank_clear", "distinct_restart"])
        self.assertGreater(checkpoints["early_growth"], 0.0)
        self.assertGreater(checkpoints["finished_scene"],
                           checkpoints["early_growth"])
        self.assertEqual(checkpoints["blank_clear"], 0.0)
        self.assertGreater(checkpoints["distinct_restart"], 0.0)
        self.assertIn("seed", summary["message"])
        self.assertIn("reset frame", summary["message"])

    def test_context_is_released_after_a_run(self):
        dev_smoke.check()
        self.assertFalse(offscreen._Session._busy)

    def test_multiple_shows_both_routes_before_clear(self):
        summary = dev_smoke.check(mode="multiple")
        self.assertEqual(summary["mode"], "multiple")
        self.assertEqual(summary["checkpoints"]["blank_clear"], 0.0)
        self.assertGreater(summary["checkpoints"]["distinct_restart"], 0.0)

    def test_cli_prints_one_line_and_returns_zero(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = dev_smoke.main([])
        self.assertEqual(status, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(len(out.getvalue().strip().splitlines()), 1)
        self.assertIn("dev_smoke OK", out.getvalue())

    def test_cli_quiet_prints_nothing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(dev_smoke.main(["--quiet"]), 0)
        self.assertEqual(out.getvalue(), "")


class NoGLTest(unittest.TestCase):
    """A missing GL path fails loudly, whether via the CLI or ``check``."""

    def test_cli_reports_no_gl_path_with_exit_two(self):
        stderr = io.StringIO()
        boom = offscreen.NoGLPath("simulated: no libEGL.so.1")
        with mock.patch.object(offscreen._Session, "get", side_effect=boom), \
                contextlib.redirect_stderr(stderr), \
                self.assertRaises(SystemExit) as caught:
            dev_smoke.main([])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("no offscreen software GL path", stderr.getvalue())
        self.assertIn("libEGL", stderr.getvalue())

    def test_check_lets_noglpath_propagate(self):
        boom = offscreen.NoGLPath("simulated")
        with mock.patch.object(offscreen._Session, "get", side_effect=boom), \
                self.assertRaises(offscreen.NoGLPath):
            dev_smoke.check()


class GuardTest(unittest.TestCase):
    """The checkpoint guards reject a frame that is blank or too small."""

    @classmethod
    def setUpClass(cls):
        reason = _gl_available()
        if reason is not None:
            raise unittest.SkipTest(reason)

    def test_blank_early_growth_is_refused(self):
        with mock.patch.object(dev_smoke, "_coverage", return_value=0.0), \
                self.assertRaises(dev_smoke.SmokeError):
            dev_smoke.check()
        self.assertFalse(offscreen._Session._busy)

    def test_finished_scene_must_be_clearly_larger(self):
        # The first two frames are lit the same; the clear stays black. Only
        # the growth-ratio guard can be the one that trips.
        real = dev_smoke._coverage
        seen = iter([0.05, 0.05, 0.0, 0.05])
        with mock.patch.object(dev_smoke, "_coverage",
                               side_effect=lambda rgb: next(seen, real(rgb))), \
                self.assertRaises(dev_smoke.SmokeError) as caught:
            dev_smoke.check()
        self.assertIn("clearly larger", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
