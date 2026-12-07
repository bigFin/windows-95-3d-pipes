# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for the per-channel diffuse base fit.

These tests build made-up ``(diffuse, neutral_highlight, target_rgb)`` samples
by hand with :func:`sample`, which applies the model
``target = diffuse * basis + highlight`` for a basis the test chooses. Nothing
reads captures, frames, or a renderer, and nothing is written to disk. A
passing result shows only that the stated algebra, skip rules, clamping and
error handling behave consistently; it says nothing about the real lighting of
any renderer.

Run:
    python3 -m unittest test_fidelity_material_fit
"""

from __future__ import annotations

import dataclasses
import math
import unittest

from fidelity import material_fit


def sample(diffuse, highlight, basis):
    """Return one exact model sample for the chosen ``basis``."""
    target = tuple(diffuse * channel + highlight for channel in basis)
    return (diffuse, highlight, target)


TOMATO = (0.80, 0.35, 0.30)
OLIVE = (0.40, 0.42, 0.20)
TEAL = (0.20, 0.55, 0.60)
WHITE = (1.0, 1.0, 1.0)
BLACK = (0.0, 0.0, 0.0)


class FitExactTests(unittest.TestCase):
    def test_recovers_basis_exactly_from_below_saturation_samples(self):
        # Every target channel stays below 1: 0.8*0.9 + 0.1 = 0.82 at most.
        basis = TOMATO
        samples = [sample(d, 0.1, basis) for d in (0.30, 0.50, 0.90)]
        result = material_fit.fit_base(samples, min_diffuse=0.0)
        for fitted, expected in zip(result.base, basis):
            self.assertAlmostEqual(fitted, expected, places=12)
        self.assertEqual(result.usable, (3, 3, 3))
        self.assertEqual(result.skipped_low_diffuse, 0)
        self.assertEqual(result.skipped_clipped, (0, 0, 0))
        self.assertEqual(result.total_samples, 3)
        self.assertLess(result.residual_mae, 1e-12)

    def test_recovers_basis_with_zero_highlight(self):
        samples = [sample(d, 0.0, TEAL) for d in (0.25, 0.50, 0.75)]
        result = material_fit.fit_base(samples, min_diffuse=0.0)
        self.assertEqual(result.base, TEAL)

    def test_all_black_basis_and_black_reference(self):
        samples = [sample(d, 0.0, BLACK) for d in (0.2, 0.6, 1.0)]
        result = material_fit.fit_base(samples, min_diffuse=0.0)
        self.assertEqual(result.base, BLACK)
        self.assertLess(result.residual_mae, 1e-15)

    def test_white_highlight_against_black_basis(self):
        # target == highlight everywhere, so implied base is 0.
        samples = [sample(d, 0.5, BLACK) for d in (0.2, 0.6)]
        result = material_fit.fit_base(samples, min_diffuse=0.0)
        self.assertEqual(result.base, BLACK)

    def test_even_count_median_averages_middle_pair(self):
        # Explicit implied values per channel via a known basis, then one
        # perturbed sample on red only.
        samples = [
            sample(0.5, 0.0, (0.2, 0.4, 0.6)),
            sample(0.5, 0.0, (0.6, 0.8, 1.0)),
        ]
        result = material_fit.fit_base(samples, min_diffuse=0.0)
        # Red implied 0.2 and 0.6 -> 0.4; green 0.4 and 0.8 -> 0.6.
        self.assertAlmostEqual(result.base[0], 0.4, places=12)
        self.assertAlmostEqual(result.base[1], 0.6, places=12)

    def test_median_ignores_a_minority_outlier(self):
        basis = TOMATO
        samples = [sample(d, 0.0, basis) for d in (0.3, 0.4, 0.5, 0.6, 0.7)]
        # One contaminated red sample: implied red jumps to 0.99.
        samples.append((0.5, 0.0, (0.99 * 0.5, basis[1] * 0.5, basis[2] * 0.5)))
        result = material_fit.fit_base(samples, min_diffuse=0.0)
        self.assertAlmostEqual(result.base[0], basis[0], places=12)
        self.assertEqual(result.usable, (6, 6, 6))
        self.assertGreater(result.residual_mae, 0.0)


class ClampTests(unittest.TestCase):
    def test_bases_above_one_are_clamped_and_raw_is_reported(self):
        # Implied red 1.5, green 0.5, blue -0.25. Targets stay in [0, 1].
        samples = [
            (0.4, 0.2, (0.4 * 1.5 + 0.2, 0.4 * 0.5 + 0.2, 0.4 * -0.25 + 0.2)),
            (0.4, 0.2, (0.4 * 1.5 + 0.2, 0.4 * 0.5 + 0.2, 0.4 * -0.25 + 0.2)),
        ]
        result = material_fit.fit_base(samples, min_diffuse=0.0)
        self.assertEqual(result.base[0], 1.0)
        self.assertEqual(result.base[2], 0.0)
        self.assertAlmostEqual(result.raw_base[0], 1.5, places=12)
        self.assertAlmostEqual(result.raw_base[2], -0.25, places=12)
        self.assertAlmostEqual(result.base[1], 0.5, places=12)

    def test_residual_uses_the_clamped_base(self):
        # Empty channel is impossible here since every target is in range.
        # Red implied 1.5 -> clamped 1.0, diffuse 0.4, so red error 0.2 each.
        # Green implied 0.5 matches. Blue implied (0.1 - 0.2) / 0.4 = -0.25
        # -> clamped 0.0; model 0.2, target 0.1, so blue error 0.1 each.
        samples = [
            (0.4, 0.2, (0.8, 0.4, 0.1)),
            (0.4, 0.2, (0.8, 0.4, 0.1)),
        ]
        result = material_fit.fit_base(samples, min_diffuse=0.0)
        self.assertAlmostEqual(result.base[0], 1.0)
        self.assertAlmostEqual(result.base[2], 0.0)
        # Both samples contribute to all three channels; mean red 0.2,
        # green 0.0, blue 0.1.
        self.assertAlmostEqual(result.residual_mae, (0.2 + 0.0 + 0.1) / 3, places=12)


class SkipRuleTests(unittest.TestCase):
    def test_low_diffuse_samples_are_skipped_in_every_channel(self):
        basis = TOMATO
        good = [sample(d, 0.05, basis) for d in (0.5, 0.6)]
        # Diffuse 0.05 would imply a wildly wrong base if it were used.
        bad = (0.05, 0.05, (0.99, 0.99, 0.01))
        result = material_fit.fit_base([*good, bad], min_diffuse=0.1)
        self.assertEqual(result.skipped_low_diffuse, 1)
        self.assertEqual(result.usable, (2, 2, 2))
        for fitted, expected in zip(result.base, basis):
            self.assertAlmostEqual(fitted, expected, places=12)

    def test_threshold_is_strictly_less_than(self):
        # A sample exactly at min_diffuse is usable; just below is not.
        basis = TOMATO
        at = sample(0.2, 0.0, basis)
        below = sample(0.2 - 1e-9, 0.0, (0.0, 0.0, 0.0))
        result = material_fit.fit_base([at, below], min_diffuse=0.2)
        self.assertEqual(result.skipped_low_diffuse, 1)
        self.assertEqual(result.usable, (1, 1, 1))
        for fitted, expected in zip(result.base, basis):
            self.assertAlmostEqual(fitted, expected, places=9)

    def test_zero_min_diffuse_skips_only_zero_diffuse(self):
        basis = TOMATO
        result = material_fit.fit_base(
            [sample(0.0, 0.0, basis), sample(0.5, 0.0, basis)],
            min_diffuse=0.0,
        )
        self.assertEqual(result.skipped_low_diffuse, 1)
        self.assertEqual(result.usable, (1, 1, 1))

    def test_exact_upper_saturation_is_clipped_for_that_channel(self):
        # Red target exactly 1 is skipped for red, but green/blue are used.
        # Green implied: 0.5 / 1.0 = 0.5 and (0.8 - 0.5) / 0.5 = 0.6.
        # Blue implied: 0.25 / 1.0 = 0.25 and (0.8 - 0.5) / 0.5 = 0.6.
        samples = [
            (1.0, 0.0, (1.0, 0.5, 0.25)),
            (0.5, 0.5, (0.8, 0.8, 0.8)),
        ]
        result = material_fit.fit_base(samples, min_diffuse=0.0)
        self.assertEqual(result.skipped_clipped, (1, 0, 0))
        self.assertEqual(result.usable, (1, 2, 2))
        # Only the second sample contributes to red: (0.8 - 0.5) / 0.5 = 0.6.
        self.assertAlmostEqual(result.base[0], 0.6, places=12)
        self.assertAlmostEqual(result.base[1], 0.55, places=12)
        self.assertAlmostEqual(result.base[2], 0.425, places=12)

    def test_values_just_below_saturation_are_used(self):
        result = material_fit.fit_base(
            [(1.0, 0.0, (0.999999, 0.5, 0.25))], min_diffuse=0.0
        )
        self.assertEqual(result.skipped_clipped, (0, 0, 0))
        self.assertEqual(result.usable, (1, 1, 1))

    def test_all_samples_clipped_for_one_channel_raises(self):
        samples = [
            (1.0, 0.0, (1.0, 0.4, 0.2)),
            (1.0, 0.0, (1.0, 0.6, 0.3)),
        ]
        with self.assertRaises(material_fit.MaterialFitError) as caught:
            material_fit.fit_base(samples, min_diffuse=0.0)
        self.assertIn("R", str(caught.exception))
        self.assertNotIn("G", str(caught.exception))


class NoUsableSampleTests(unittest.TestCase):
    def test_all_below_threshold_raises_not_none(self):
        basis = TOMATO
        samples = [sample(0.01, 0.0, basis) for _ in range(3)]
        with self.assertRaises(material_fit.MaterialFitError) as caught:
            material_fit.fit_base(samples, min_diffuse=0.1)
        message = str(caught.exception)
        for channel in ("R", "G", "B"):
            self.assertIn(channel, message)
        self.assertIn("3 sample(s) below", message)

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(material_fit.MaterialFitError, ValueError))


class ResultShapeTests(unittest.TestCase):
    def test_result_is_frozen(self):
        result = material_fit.fit_base([sample(0.5, 0.0, TOMATO)], min_diffuse=0.0)
        self.assertIsInstance(result, material_fit.Result)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            result.base = TOMATO

    def test_result_fields_have_expected_types(self):
        result = material_fit.fit_base(
            [sample(0.5, 0.1, TOMATO), sample(0.7, 0.1, TOMATO)], min_diffuse=0.0
        )
        for value in result.base + result.raw_base:
            self.assertIs(type(value), float)
        for value in result.usable + result.skipped_clipped:
            self.assertIs(type(value), int)
        self.assertIs(type(result.skipped_low_diffuse), int)
        self.assertIs(type(result.total_samples), int)
        self.assertIs(type(result.residual_mae), float)
        self.assertTrue(all(0.0 <= value <= 1.0 for value in result.base))

    def test_evaluate_returns_frozen_evaluation(self):
        fit = material_fit.fit_base([sample(0.5, 0.1, TOMATO)], min_diffuse=0.0)
        evaluation = material_fit.evaluate(
            fit, [sample(0.6, 0.1, TOMATO)], basis=TOMATO
        )
        self.assertIsInstance(evaluation, material_fit.Evaluation)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            evaluation.model_mae = 0.0


class HeldOutEvaluationTests(unittest.TestCase):
    def test_fitted_base_beats_a_wrong_independent_basis(self):
        basis = TOMATO
        fit = material_fit.fit_base(
            [sample(d, 0.0, basis) for d in (0.2, 0.4, 0.6)], min_diffuse=0.0
        )
        # Held-out pixels at different diffuse values, never used in the fit.
        held_out = [sample(d, 0.0, basis) for d in (0.1, 0.3, 0.5, 0.7, 0.9)]
        evaluation = material_fit.evaluate(fit, held_out, basis=WHITE)
        self.assertLess(evaluation.model_mae, 1e-12)
        self.assertGreater(evaluation.basis_mae, 0.1)

    def test_evaluation_reports_the_expected_number(self):
        # Fit a red base of 0.5; green and blue fit to 0 as well. Held-out red
        # is also 0.5, so the fitted model has no error. At an assumed basis of
        # 1.0 the red model is off by (1.0 - 0.5) * diffuse per pixel.
        fit = material_fit.fit_base(
            [(0.5, 0.0, (0.25, 0.0, 0.0)), (0.5, 0.0, (0.25, 0.0, 0.0))],
            min_diffuse=0.0,
        )
        self.assertEqual(fit.base[0], 0.5)
        held_out = [
            (0.2, 0.0, (0.1, 0.0, 0.0)),
            (0.8, 0.0, (0.4, 0.0, 0.0)),
        ]
        evaluation = material_fit.evaluate(fit, held_out, basis=(1.0, 0.0, 0.0))
        self.assertAlmostEqual(evaluation.model_mae, 0.0, places=12)
        # Red-only error 0.5*0.2 = 0.1 and 0.5*0.8 = 0.4, over 6 pairs
        # (green and blue contribute exact zeros).
        self.assertAlmostEqual(evaluation.basis_mae, 0.5 / 6, places=12)
        # Passing the true basis reproduces the fitted score of zero.
        true_basis = material_fit.evaluate(fit, held_out, basis=(0.5, 0.0, 0.0))
        self.assertAlmostEqual(true_basis.basis_mae, 0.0, places=12)

    def test_evaluate_clips_held_out_channels_at_saturation(self):
        fit = material_fit.fit_base([sample(0.5, 0.0, TOMATO)], min_diffuse=0.0)
        held_out = [
            (1.0, 0.0, (1.0, 0.5, 0.25)),
            (0.5, 0.0, (0.4, 0.175, 0.15)),
            (0.5, 0.0, (0.4, 0.175, 0.15)),
        ]
        # One clipped red pair (error 0) and two exact red pairs pull the mean
        # red error down by a third; the clamp keeps the score in range.
        evaluation = material_fit.evaluate(fit, held_out, basis=WHITE)
        self.assertGreater(evaluation.model_mae, 0.0)
        self.assertLess(evaluation.model_mae, evaluation.basis_mae)

    def test_evaluate_raises_when_a_channel_is_fully_clipped(self):
        fit = material_fit.fit_base([sample(0.5, 0.0, TOMATO)], min_diffuse=0.0)
        with self.assertRaises(material_fit.MaterialFitError) as caught:
            material_fit.evaluate(fit, [(1.0, 0.0, (1.0, 0.5, 0.25))], basis=TOMATO)
        self.assertIn("R", str(caught.exception))

    def test_evaluate_rejects_non_result(self):
        with self.assertRaises(material_fit.MaterialFitError):
            material_fit.evaluate(TOMATO, [sample(0.5, 0.0, TOMATO)], basis=TOMATO)

    def test_evaluate_requires_held_out_samples(self):
        fit = material_fit.fit_base([sample(0.5, 0.0, TOMATO)], min_diffuse=0.0)
        with self.assertRaises(material_fit.MaterialFitError):
            material_fit.evaluate(fit, [], basis=TOMATO)

    def test_evaluate_clamps_the_assumed_basis(self):
        # A black assumed basis is inside range and scores like a black fit.
        fit = material_fit.fit_base(
            [sample(0.5, 0.1, BLACK), sample(0.5, 0.1, BLACK)], min_diffuse=0.0
        )
        self.assertEqual(fit.base, BLACK)
        held_out = [sample(0.5, 0.1, BLACK)]
        # A basis of 2.0 is clamped to 1.0 before scoring, which is not the
        # fitted base; an out-of-range basis must not be trusted worse than a
        # basis just at the clamp.
        clamped = material_fit.evaluate(fit, held_out, basis=(2.0, 2.0, 2.0))
        at_one = material_fit.evaluate(fit, held_out, basis=WHITE)
        self.assertAlmostEqual(clamped.basis_mae, at_one.basis_mae, places=12)
        self.assertAlmostEqual(clamped.model_mae, 0.0, places=12)

    def test_evaluate_rejects_a_basis_outside_unit_range_for_targets(self):
        fit = material_fit.fit_base([sample(0.5, 0.0, TOMATO)], min_diffuse=0.0)
        # The basis itself is clamped, but a held-out target outside [0, 1] is
        # not a normalized linear reference and is rejected.
        with self.assertRaises(material_fit.MaterialFitError):
            material_fit.evaluate(fit, [(0.5, 0.0, (1.5, 0.5, 0.5))], basis=TOMATO)


class ValidationTests(unittest.TestCase):
    def fit(self, *samples, min_diffuse=0.0):
        material_fit.fit_base(list(samples), min_diffuse=min_diffuse)

    def test_empty_samples_rejected(self):
        with self.assertRaises(material_fit.MaterialFitError):
            material_fit.fit_base([], min_diffuse=0.0)

    def test_min_diffuse_is_required_keyword(self):
        with self.assertRaises(TypeError):
            material_fit.fit_base([sample(0.5, 0.0, TOMATO)])

    def test_negative_min_diffuse_rejected(self):
        with self.assertRaises(material_fit.MaterialFitError):
            self.fit(sample(0.5, 0.0, TOMATO), min_diffuse=-0.1)

    def test_non_finite_values_rejected(self):
        for bad in (math.nan, math.inf, -math.inf):
            with self.subTest(bad=bad):
                with self.assertRaises(material_fit.MaterialFitError):
                    self.fit((bad, 0.0, TOMATO))
                with self.assertRaises(material_fit.MaterialFitError):
                    self.fit((0.5, bad, TOMATO))
                with self.assertRaises(material_fit.MaterialFitError):
                    self.fit((0.5, 0.0, (bad, 0.0, 0.0)))

    def test_bool_rejected(self):
        with self.assertRaises(material_fit.MaterialFitError):
            self.fit((True, 0.0, TOMATO))

    def test_strings_rejected(self):
        with self.assertRaises(material_fit.MaterialFitError):
            material_fit.fit_base("abc", min_diffuse=0.0)

    def test_wrong_sample_lengths_rejected(self):
        with self.assertRaises(material_fit.MaterialFitError):
            self.fit((0.5, 0.0))
        with self.assertRaises(material_fit.MaterialFitError):
            self.fit((0.5, 0.0, (0.1, 0.2)))

    def test_target_outside_unit_range_rejected(self):
        with self.assertRaises(material_fit.MaterialFitError):
            self.fit((0.5, 0.0, (1.2, 0.0, 0.0)))
        with self.assertRaises(material_fit.MaterialFitError):
            self.fit((0.5, 0.0, (-0.1, 0.0, 0.0)))

    def test_diffuse_outside_unit_range_rejected(self):
        with self.assertRaises(material_fit.MaterialFitError):
            self.fit((1.5, 0.0, (0.5, 0.5, 0.5)))

    def test_input_samples_not_mutated(self):
        samples = [sample(0.5, 0.1, TOMATO), sample(0.7, 0.1, TOMATO)]
        snapshot = [tuple(items) for items in samples]
        material_fit.fit_base(samples, min_diffuse=0.0)
        self.assertEqual(samples, snapshot)


if __name__ == "__main__":
    unittest.main()
