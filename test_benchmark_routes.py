# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for :mod:`tools.benchmark_routes`.

Every check uses a tiny lattice and a handful of seeds, so runs stay fast and
nothing reads a capture, a trace, or the original program. The tests pin:

* the aggregate statistics against values counted by hand from two mocked
  scenes, including min/median/max, the pooled turn ratio, and the undefined
  cases that must report ``None``;
* that every weight in one call sees the same seed list and the same lattice;
* that the default weight is the generator's own default and an explicit
  weight is passed through unchanged;
* deterministic, valid JSON from the CLI, and clear validation errors.

Run:
    python3 -m unittest test_benchmark_routes
"""

from __future__ import annotations

import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest import mock

from fidelity.generator import Generator, LatticeConfig, TurnPolicy
from fidelity.scene_metrics import measure_scene
from tools import benchmark_routes
from tools.benchmark_routes import benchmark, main

TINY = (5, 5, 5)


def _run_cli(argv):
    """Run ``main`` and return ``(code, stdout, stderr)``."""
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class OrderHelperTest(unittest.TestCase):
    def test_empty_order_is_all_none(self):
        self.assertEqual(benchmark_routes._order([]),
                         {"min": None, "median": None, "max": None})

    def test_odd_and_even_medians(self):
        self.assertEqual(benchmark_routes._order([3]),
                         {"min": 3, "median": 3.0, "max": 3})
        self.assertEqual(benchmark_routes._order([4, 1, 3, 2]),
                         {"min": 1, "median": 2.5, "max": 4})

    def test_rounding_is_six_places(self):
        ordered = benchmark_routes._order([1 / 3])
        self.assertEqual(ordered["min"], 0.333333)
        self.assertEqual(ordered["median"], 0.333333)


# --- hand-counted aggregates from two synthetic scenes ---------------------

def _metrics(**values):
    """A complete ``SceneMetrics`` with chosen values for the mocked scenes."""
    fields = {
        "route_count": 1,
        "link_count": 0,
        "route_lengths": (1,),
        "occupied_nodes": 1,
        "cells": 25,
        "occupied_fraction": 0.0,
        "first_route_share": None,
        "first_route_share_nodes": None,
        "boundary_nodes": 0,
        "boundary_fraction": None,
        "blocked_tips": 0,
        "conditional_turn_numerator": 0,
        "conditional_turn_denominator": 0,
        "conditional_turn": None,
    }
    fields.update(values)
    from fidelity.scene_metrics import SceneMetrics
    return SceneMetrics(**fields)


class PooledAggregateTest(unittest.TestCase):
    """Two mocked scenes pin every weight-level number by hand.

    Scene A (seed 0): links 10, occupancy 0.4, first share 0.5, boundary 0.25,
    four blocked tips, turns 3 of 5 choices.
    Scene B (seed 1): links 20, occupancy 0.6, first share 0.9, no boundary
    reading (nothing occupied in the mock), two blocked tips, turns 1 of 5.
    With ``straight_weights=(2,)`` the report must show:

    * links min 10, median 15.0, max 20;
    * occupied fraction median 0.5;
    * first-route share median 0.7 over two scenes;
    * boundary fraction only over scene A: min = median = max = 0.25 and
      ``boundary_fraction_scenes == 1``;
    * pooled turn 4 / 10 = 0.4, not the average of 0.6 and 0.2;
    * blocked tips total 6, median 3.0.
    """

    def test_hand_counted_pool(self):
        scene_a = mock.Mock(config=mock.Mock(size=TINY), routes=())
        scene_b = mock.Mock(config=mock.Mock(size=TINY), routes=())
        scenes = [scene_a, scene_b]
        metrics = [
            _metrics(link_count=10, occupied_fraction=0.4, first_route_share=0.5,
                     boundary_fraction=0.25, blocked_tips=4,
                     conditional_turn_numerator=3, conditional_turn_denominator=5),
            _metrics(link_count=20, occupied_fraction=0.6, first_route_share=0.9,
                     boundary_fraction=None, blocked_tips=2,
                     conditional_turn_numerator=1, conditional_turn_denominator=5),
        ]
        generators = []

        class FakeGenerator:
            def __init__(self, seed, config=None, policy=None):
                generators.append((seed, config, policy))
                self._scene = scenes[seed - 7]

            def scene(self):
                return self._scene

        with mock.patch.object(benchmark_routes, "Generator", FakeGenerator), \
                mock.patch.object(benchmark_routes, "measure_scene",
                                  side_effect=metrics):
            report = benchmark(seed_start=7, seeds=2, straight_weights=[2],
                               size=TINY)

        self.assertEqual(report["seed_start"], 7)
        self.assertEqual(report["seed_end"], 8)
        self.assertEqual(report["seeds"], 2)
        result = report["results"][0]
        self.assertEqual(result["straight_weight"], 2.0)
        self.assertEqual(result["scenes"], 2)
        self.assertEqual(result["links"], {"min": 10, "median": 15.0, "max": 20})
        self.assertEqual(result["occupied_fraction"],
                         {"min": 0.4, "median": 0.5, "max": 0.6})
        self.assertEqual(result["first_route_share"],
                         {"min": 0.5, "median": 0.7, "max": 0.9})
        self.assertEqual(result["first_route_share_scenes"], 2)
        self.assertEqual(result["boundary_fraction"],
                         {"min": 0.25, "median": 0.25, "max": 0.25})
        self.assertEqual(result["boundary_fraction_scenes"], 1)
        self.assertEqual(result["blocked_tips_total"], 6)
        self.assertEqual(result["blocked_tips"], {"min": 2, "median": 3.0, "max": 4})
        self.assertEqual(result["conditional_turn"],
                         {"numerator": 4, "denominator": 10, "value": 0.4})
        # The seeds actually requested, in order, were 7 then 8.
        self.assertEqual([entry[0] for entry in generators], [7, 8])

    def test_zero_denominator_reports_null(self):
        scene = mock.Mock(config=mock.Mock(size=TINY), routes=())

        class FakeGenerator:
            def __init__(self, seed, config=None, policy=None):
                pass

            def scene(self):
                return scene

        with mock.patch.object(benchmark_routes, "Generator", FakeGenerator), \
                mock.patch.object(benchmark_routes, "measure_scene",
                                  return_value=_metrics()):
            report = benchmark(seeds=1, straight_weights=[1])
        turn = report["results"][0]["conditional_turn"]
        self.assertEqual(turn, {"numerator": 0, "denominator": 0, "value": None})
        links = report["results"][0]["links"]
        self.assertEqual(links, {"min": 0, "median": 0.0, "max": 0})


class SeedAndWeightTest(unittest.TestCase):
    def test_same_seeds_and_lattice_for_every_weight(self):
        seen = {}

        class Recorder:
            def __init__(self, seed, config=None, policy=None):
                self._config = config
                self._policy = policy
                seen.setdefault(policy.straight_weight, []).append(seed)

            def scene(self):
                return mock.Mock(config=mock.Mock(size=TINY), routes=[])

        with mock.patch.object(benchmark_routes, "Generator", Recorder), \
                mock.patch.object(benchmark_routes, "measure_scene",
                                  return_value=_metrics()):
            report = benchmark(seed_start=3, seeds=3,
                               straight_weights=[1, 0.5, 9], size=TINY,
                               max_pipes=2)

        self.assertEqual(sorted(seen), [0.5, 1.0, 9.0])
        for seeds in seen.values():
            self.assertEqual(seeds, [3, 4, 5])
        self.assertEqual(report["lattice"]["size"], list(TINY))
        self.assertEqual(report["lattice"]["max_pipes"], 2)
        self.assertEqual([r["straight_weight"] for r in report["results"]],
                         [1.0, 0.5, 9.0])

    def test_default_weight_is_generator_default(self):
        report = benchmark(seeds=1, size=(2, 1, 1))
        self.assertEqual(report["straight_weights"], [TurnPolicy().straight_weight])
        self.assertEqual(report["results"][0]["straight_weight"],
                         TurnPolicy().straight_weight)

    def test_default_lattice_matches_lattice_config(self):
        report = benchmark(seeds=1)
        self.assertEqual(report["lattice"]["size"],
                         list(LatticeConfig().size))
        self.assertEqual(report["lattice"]["max_pipes"], LatticeConfig().max_pipes)


# --- validation ------------------------------------------------------------

class ValidationTest(unittest.TestCase):
    def test_seed_and_scene_bounds(self):
        for kwargs, error in [
            ({"seed_start": -1, "seeds": 1}, ValueError),
            ({"seeds": 0}, ValueError),
            ({"seeds": True}, TypeError),
            ({"seed_start": 1.5, "seeds": 1}, TypeError),
            ({"seeds": 1, "scene": -1}, ValueError),
            ({"seeds": 1, "max_pipes": 0}, ValueError),
            ({"seeds": 1, "size": (0, 5, 5)}, ValueError),
            ({"seeds": 1, "size": (5, 5)}, ValueError),
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaises(error):
                benchmark(**kwargs)

    def test_weights(self):
        for weights, error in [
            ([], ValueError),
            ([-1.0], ValueError),
            ([float("nan")], ValueError),
            ([True], TypeError),
            ("4", TypeError),
        ]:
            with self.subTest(weights=weights), self.assertRaises(error):
                benchmark(seeds=1, straight_weights=weights)

    def test_zero_straight_weight_is_a_valid_policy(self):
        # Zero straight weight keeps the default turn weight, so it is a legal
        # "always turn" policy and must run rather than be refused.
        report = benchmark(seeds=1, straight_weights=[0.0], size=(2, 1, 1))
        self.assertEqual(report["results"][0]["straight_weight"], 0.0)


# --- command line ----------------------------------------------------------

class CliTest(unittest.TestCase):
    ARGS = ["--seed-start", "11", "--seeds", "3", "--size", "4", "4", "4",
            "--max-pipes", "2", "--straight-weight", "4",
            "--straight-weight", "0.5"]

    def test_cli_prints_json_and_is_deterministic(self):
        code, first, err = _run_cli(self.ARGS)
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        code2, second, _ = _run_cli(self.ARGS)
        self.assertEqual(code2, 0)
        self.assertEqual(first, second)
        report = json.loads(first)
        self.assertEqual(report["seed_start"], 11)
        self.assertEqual(report["seed_end"], 13)
        self.assertEqual(report["seeds"], 3)
        self.assertEqual([r["straight_weight"] for r in report["results"]],
                         [4.0, 0.5])
        self.assertEqual(report["lattice"]["size"], [4, 4, 4])
        for result in report["results"]:
            self.assertEqual(result["scenes"], 3)

    def test_cli_matches_callable(self):
        code, output, _ = _run_cli(self.ARGS)
        self.assertEqual(code, 0)
        expected = benchmark(11, 3, straight_weights=[4, 0.5],
                             size=(4, 4, 4), max_pipes=2)
        self.assertEqual(json.loads(output), expected)

    def test_cli_reports_validation_error(self):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err), \
                self.assertRaises(SystemExit) as caught:
            main(["--seeds", "0"])
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("seeds must be at least 1", err.getvalue())

    def test_cli_default_weight_matches_generator(self):
        report = json.loads(_run_cli(["--seeds", "2", "--size", "3", "3", "3"])[1])
        self.assertEqual(report["straight_weights"], [TurnPolicy().straight_weight])


# --- real generator, small seeds ------------------------------------------

class RealGeneratorTest(unittest.TestCase):
    def test_tiny_lattice_is_consistent(self):
        report = benchmark(seed_start=0, seeds=2, straight_weights=[4],
                           size=(2, 2, 2), max_pipes=1)
        result = report["results"][0]
        self.assertEqual(result["scenes"], 2)
        # A 2x2x2 box holds 8 nodes, so one route's links stay below that.
        self.assertLessEqual(result["links"]["max"], 7)
        self.assertLessEqual(result["occupied_fraction"]["max"], 1.0)
        if result["conditional_turn"]["denominator"]:
            value = result["conditional_turn"]["value"]
            self.assertTrue(0.0 <= value <= 1.0)
        else:
            self.assertIsNone(result["conditional_turn"]["value"])

    def test_matches_direct_measurement(self):
        report = benchmark(seed_start=5, seeds=1, straight_weights=[4],
                           size=TINY, max_pipes=2)
        scene = Generator(5, config=LatticeConfig(size=TINY, max_pipes=2),
                          policy=TurnPolicy(straight_weight=4)).scene()
        metrics = measure_scene(scene.config.size,
                                [route.nodes for route in scene.routes])
        result = report["results"][0]
        self.assertEqual(result["links"]["min"], metrics.link_count)
        self.assertEqual(result["links"]["max"], metrics.link_count)
        self.assertEqual(result["blocked_tips_total"], metrics.blocked_tips)
        self.assertEqual(result["conditional_turn"]["numerator"],
                         metrics.conditional_turn_numerator)
        self.assertEqual(result["conditional_turn"]["denominator"],
                         metrics.conditional_turn_denominator)


if __name__ == "__main__":
    unittest.main()
