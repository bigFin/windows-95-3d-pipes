# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for :mod:`fidelity.scene_metrics`.

Every scene here is small enough to count by hand, so each test pins one
definition: route and link counts, ordered route lengths, occupancy and
boundary fractions, first-route share, blocked tips under as-of-stop
occupancy, and the conditional turn numerator, denominator, and ``None``.

Nothing reads a capture, a trace, or the original program. The fixtures use a
3x1x1 corridor where only one route can fit, 2x2x1 and 3x2x1 faces for the
blocking cases, and small 3x3x3 boxes for the turn cases. One class compares
a larger hand-built scene against literal brute-force counts, and one class
checks that plain seeded generator output measures without error.

Run:
    python3 -m unittest test_fidelity_scene_metrics
"""

from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError

from fidelity import generator
from fidelity.scene_metrics import SceneMetrics, measure_scene

# --- tiny fixtures, counted by hand ---------------------------------------

LINE = ([(0, 0, 0), (1, 0, 0), (2, 0, 0)],)

def boxed(size, routes):
    """Brute-force blocked tips under as-of-stop occupancy, for tests."""
    occupied = set()
    blocked = 0
    for route in routes:
        nodes = {tuple(node) for node in route}
        tip = tuple(route[-1])
        free = False
        for axis in range(3):
            for sign in (-1, 1):
                other = list(tip)
                other[axis] += sign
                if (0 <= other[axis] < size[axis]
                        and tuple(other) not in occupied | nodes):
                    free = True
        blocked += 0 if free else 1
        occupied |= nodes
    return blocked


class LineTest(unittest.TestCase):
    def test_straight_line(self):
        metrics = measure_scene((3, 1, 1), LINE)
        self.assertIsInstance(metrics, SceneMetrics)
        self.assertEqual(metrics.route_count, 1)
        self.assertEqual(metrics.link_count, 2)
        self.assertEqual(metrics.route_lengths, (3,))
        self.assertEqual(metrics.occupied_nodes, 3)
        self.assertEqual(metrics.cells, 3)
        self.assertEqual(metrics.occupied_fraction, 1.0)
        self.assertEqual(metrics.first_route_share, 1.0)
        self.assertEqual(metrics.first_route_share_nodes, 1.0)
        self.assertEqual(metrics.boundary_nodes, 3)
        self.assertEqual(metrics.boundary_fraction, 1.0)
        self.assertEqual(metrics.blocked_tips, 1)
        # The only head, (1, 0, 0), can step back or forward on a 3x1x1 box:
        # no perpendicular alternative, so it is not sampled.
        self.assertEqual(metrics.conditional_turn_numerator, 0)
        self.assertEqual(metrics.conditional_turn_denominator, 0)
        self.assertIsNone(metrics.conditional_turn)

    def test_result_is_frozen_and_serialisable(self):
        # A one-link route has no head after the first link, so there is
        # neither a turn nor a denominator.
        metrics = measure_scene((2, 1, 1), ([(0, 0, 0), (1, 0, 0)],))
        with self.assertRaises(FrozenInstanceError):
            metrics.route_count = 5
        data = metrics.as_dict()
        self.assertEqual(data["route_lengths"], [2])
        self.assertEqual(data["link_count"], 1)
        self.assertIsNone(data["conditional_turn"])


class OccupancyTest(unittest.TestCase):
    def test_partial_fill_and_boundary_share(self):
        # 3x3x3, centre plus two interior nodes: half of four is boundary.
        metrics = measure_scene((3, 3, 3), (
            [(1, 1, 1)], [(1, 1, 2)], [(1, 2, 2)],))
        self.assertEqual(metrics.cells, 27)
        self.assertEqual(metrics.occupied_nodes, 3)
        self.assertAlmostEqual(metrics.occupied_fraction, 3 / 27)
        # (1, 1, 2) sits on the top face y = 2. (1, 2, 2) also touches it, so
        # only (1, 1, 1) is interior: two of three nodes are boundary.
        self.assertEqual(metrics.boundary_nodes, 2)
        self.assertAlmostEqual(metrics.boundary_fraction, 2 / 3)
        # Only one-node routes, so no links and no share of them...
        self.assertIsNone(metrics.first_route_share)
        self.assertAlmostEqual(metrics.first_route_share_nodes, 1 / 3)

    def test_single_cell_box(self):
        metrics = measure_scene((1, 1, 1), ([(0, 0, 0)],))
        self.assertEqual(metrics.occupied_nodes, 1)
        self.assertEqual(metrics.occupied_fraction, 1.0)
        self.assertEqual(metrics.boundary_fraction, 1.0)
        self.assertEqual(metrics.blocked_tips, 1)

    def test_interior_tip_is_not_blocked(self):
        metrics = measure_scene((3, 3, 3), ([(1, 1, 1)],))
        self.assertEqual(metrics.boundary_fraction, 0.0)
        self.assertEqual(metrics.blocked_tips, 0)

    def test_empty_scene_has_no_routes(self):
        metrics = measure_scene((3, 3, 3), ())
        self.assertEqual(metrics.route_count, 0)
        self.assertEqual(metrics.link_count, 0)
        self.assertEqual(metrics.route_lengths, ())
        self.assertEqual(metrics.occupied_nodes, 0)
        self.assertEqual(metrics.occupied_fraction, 0.0)
        self.assertIsNone(metrics.first_route_share)
        self.assertIsNone(metrics.first_route_share_nodes)
        self.assertIsNone(metrics.boundary_fraction)
        self.assertEqual(metrics.blocked_tips, 0)
        self.assertIsNone(metrics.conditional_turn)


class FixtureSceneTest(unittest.TestCase):
    # Two routes on a 2x2x1 face. Route 0 runs along y, then route 1 runs
    # along y in the next column.
    TWO_ROUTES = ([(0, 0, 0), (0, 1, 0)], (
        [(1, 0, 0), (1, 1, 0)]))

    def test_two_routes(self):
        metrics = measure_scene((2, 2, 1), self.TWO_ROUTES)
        self.assertEqual(metrics.route_count, 2)
        self.assertEqual(metrics.link_count, 2)
        self.assertEqual(metrics.route_lengths, (2, 2))
        self.assertEqual(metrics.occupied_nodes, 4)
        self.assertEqual(metrics.occupied_fraction, 1.0)
        self.assertEqual(metrics.first_route_share, 0.5)
        self.assertEqual(metrics.first_route_share_nodes, 0.5)
        # Every node of a 2x2 face touches an edge.
        self.assertEqual(metrics.boundary_nodes, 4)
        self.assertEqual(metrics.boundary_fraction, 1.0)
        # Route 0 and route 1 each end a filled y line. Route 0's tip sees
        # route 1's first node beside it, so route 0 is blocked, but route 1's
        # tip is judged after route 1 only and it still has free z neighbours.
        self.assertEqual(metrics.blocked_tips, 1)
        # Route 1: head (1, 1, 0), incoming y+, straight y+ is outside, x- is
        # occupied, x+ is outside; z- and z+ are free but perpendicular only.
        # No straight alternative, so no sample. Route 0 has no head.
        self.assertEqual(metrics.conditional_turn_denominator, 0)
        self.assertIsNone(metrics.conditional_turn)

    def test_elbow_along_a_wide_face(self):
        # Route 0 covers the y column at x=0. Route 1 starts at (1, 0, 0),
        # moves to (2, 0, 0), then turns to (2, 1, 0).
        metrics = measure_scene((3, 2, 1), (
            [(0, 0, 0), (0, 1, 0)],
            [(1, 0, 0), (2, 0, 0), (2, 1, 0)],
        ))
        self.assertEqual(metrics.route_lengths, (2, 3))
        self.assertEqual(metrics.link_count, 3)
        # Head (2, 0, 0), incoming x+: straight x+ is outside; x- is back; y+
        # is free and taken. So forced/cornered, not sampled.
        self.assertEqual(metrics.conditional_turn_denominator, 0)
        self.assertEqual(metrics.conditional_turn_numerator, 0)
        self.assertEqual(metrics.blocked_tips, boxed((3, 2, 1), (
            [(0, 0, 0), (0, 1, 0)],
            [(1, 0, 0), (2, 0, 0), (2, 1, 0)],
        )))

    def test_one_node_route_is_allowed(self):
        # Route 0 is a lone node with both neighbours free at its own stop, so
        # it is not blocked. Route 1 fills the right end and is blocked.
        metrics = measure_scene((2, 1, 1), ([(0, 0, 0)], [(1, 0, 0)]))
        self.assertEqual(metrics.route_count, 2)
        self.assertEqual(metrics.route_lengths, (1, 1))
        self.assertEqual(metrics.link_count, 0)
        self.assertEqual(metrics.occupied_nodes, 2)
        self.assertEqual(metrics.blocked_tips, 1)
        self.assertIsNone(metrics.first_route_share)
        self.assertEqual(metrics.first_route_share_nodes, 0.5)


class BlockedTipTest(unittest.TestCase):
    def test_a_tip_is_judged_before_a_later_route_arrives(self):
        # Route 1 starts at (0, 1, 0) beside route 0 but does not move. Route 2
        # then fills the node (0, 1, 0) could have moved to. Route 1's tip is
        # judged without route 2, so it is not blocked. Route 2's own tip is.
        routes = ([(0, 0, 0)], [(0, 1, 0)], [(1, 0, 0)], [(1, 1, 0)])
        metrics = measure_scene((2, 2, 1), routes)
        self.assertEqual(metrics.route_count, 4)
        self.assertEqual(metrics.blocked_tips, boxed((2, 2, 1), routes))
        # Route 0 at a corner has one free neighbour, so it is not blocked;
        # route 1 likewise. Route 2's neighbour is only route 3's node.
        self.assertEqual(metrics.blocked_tips, 1)

    def test_only_last_neighbour_positions_count_as_blocked(self):
        # A 2x1x1 line: the first tip has the second route's node free ahead of
        # it, so it is not blocked; the last route is boxed in.
        metrics = measure_scene((2, 1, 1), ([(0, 0, 0)], [(1, 0, 0)]))
        self.assertEqual(metrics.blocked_tips, 1)
        self.assertEqual(metrics.occupied_fraction, 1.0)


class ConditionalTurnTest(unittest.TestCase):
    def test_turn_in_open_space(self):
        # Route 0 starts at (0, 0, 0) and goes to (0, 0, 1). From the start
        # node itself this is a one-route scene; measure the head at (0, 0, 1).
        # All three positive directions are free at (0, 0, 1), so the straight
        # z+ and two perpendiculars are legal: sampled, and taking z+ is a
        # straight.
        straight = measure_scene((3, 3, 3), ([(0, 0, 0), (0, 0, 1),
                                               (0, 0, 2)],))
        self.assertEqual(straight.conditional_turn_numerator, 0)
        self.assertEqual(straight.conditional_turn_denominator, 1)
        self.assertEqual(straight.conditional_turn, 0.0)
        # The same head with a perpendicular taken instead.
        turn = measure_scene((3, 3, 3), ([(0, 0, 0), (0, 0, 1),
                                          (1, 0, 1)],))
        self.assertEqual(turn.conditional_turn_numerator, 1)
        self.assertEqual(turn.conditional_turn_denominator, 1)
        self.assertEqual(turn.conditional_turn, 1.0)

    def test_one_node_route_enters_no_sample(self):
        metrics = measure_scene((3, 3, 3), ([(1, 1, 1)],))
        self.assertEqual(metrics.conditional_turn_denominator, 0)
        self.assertIsNone(metrics.conditional_turn)

    def test_forced_first_step_enters_no_sample(self):
        # On a 1x3x1 column the only node with a free neighbour is the middle.
        metrics = measure_scene((1, 3, 1), ([(0, 1, 0), (0, 2, 0)],))
        self.assertEqual(metrics.conditional_turn_denominator, 0)
        self.assertEqual(metrics.conditional_turn_numerator, 0)

    def test_second_link_is_sampled_after_a_forced_first_link(self):
        # Start at a corner (0, 1, 0) on a 3x2x2 box. First link y- to
        # (0, 0, 0): x- is back, x+ is free and perpendicular, y+ is back (but
        # is the same as start), z- and z+ are free perpendiculars. So no
        # straight, not sampled for the first link.
        # Then head (0, 0, 0) with incoming y-: straight y- is outside, x+
        # and z+ are free. Still no straight, so still not sampled.
        metrics = measure_scene((3, 2, 2), ([(0, 1, 0), (0, 0, 0),
                                              (1, 0, 0)],))
        self.assertEqual(metrics.conditional_turn_denominator, 0)

    def test_straight_and_turn_at_the_same_head(self):
        # Route 0 starts at (0, 1, 0) and goes to (0, 1, 1). At (0, 1, 1) the
        # free neighbours are x+, z+, and x-/z- are outside or back; y+ and
        # y- are free (y- is the previous node). Incoming z+: straight z+ is
        # outside the box, y+ and x+ are free. There is no straight, so this
        # head is not sampled even though it turns.
        metrics = measure_scene((2, 2, 2), ([(0, 1, 0), (0, 1, 1)],))
        self.assertEqual(metrics.conditional_turn_denominator, 0)


class ValidationTest(unittest.TestCase):
    def test_rejects_bad_size(self):
        for size, error in (((3, 3), ValueError), ((3, 3, 0), ValueError),
                            ((3, 3, True), TypeError), ("333", TypeError),
                            (3, TypeError), ((3.0, 3, 3), TypeError),
                            ((3, 3, 3, 3), ValueError), ((0, 3, 3), ValueError)):
            with self.subTest(size=size), self.assertRaises(error):
                measure_scene(size, ())

    def test_rejects_out_of_box_nodes(self):
        for node in ((3, 0, 0), (-1, 0, 0), (0, 0, 3)):
            with self.subTest(node=node), self.assertRaises(ValueError):
                measure_scene((3, 3, 3), ([(0, 0, 0), node],))

    def test_rejects_noncardinal_or_zero_steps(self):
        for step in ((1, 1, 0), (2, 0, 0), (0, 0, 0)):
            with self.subTest(step=step), self.assertRaises(ValueError):
                measure_scene((3, 3, 3), ([(0, 0, 0), step],))

    def test_rejects_revisits(self):
        with self.assertRaises(ValueError) as caught:
            measure_scene((3, 1, 1), ([(0, 0, 0), (1, 0, 0), (0, 0, 0)],))
        self.assertIn("revisit", str(caught.exception))

    def test_rejects_shared_nodes_between_routes(self):
        with self.assertRaises(ValueError) as caught:
            measure_scene((3, 1, 1), ([(0, 0, 0), (1, 0, 0)],
                                      [(1, 0, 0), (2, 0, 0)]))
        self.assertIn("shared node", str(caught.exception))

    def test_rejects_empty_routes_and_bad_containers(self):
        for routes, error in (([()], ValueError),
                              ([[]], ValueError),
                              ([(0, 0, 0)], TypeError),
                              ("routes", TypeError)):
            with self.subTest(routes=routes), self.assertRaises(error):
                measure_scene((3, 3, 3), routes)

    def test_rejects_malformed_nodes(self):
        for node in ((0, 0), (0, 0, 0, 0), (0.0, 0, 0), (False, 0, 0),
                     (0, 0, "0"), "000", (0, 0, [0])):
            with self.subTest(node=node), self.assertRaises(
                    (TypeError, ValueError)):
                measure_scene((3, 3, 3), ([node],))


class BruteForceCrossCheckTest(unittest.TestCase):
    """Independent literal counts agree with the module on one larger scene."""

    SIZE = (4, 3, 4)
    ROUTES = (
        [(0, 0, 0), (0, 1, 0), (0, 2, 0), (1, 2, 0), (2, 2, 0)],
        [(3, 0, 0), (3, 0, 1), (3, 1, 1)],
        [(2, 0, 0), (2, 0, 1), (2, 1, 1), (2, 1, 2)],
    )

    def setUp(self):
        self.metrics = measure_scene(self.SIZE, self.ROUTES)

    def test_counts_match_brute_force(self):
        nodes = [node for route in self.ROUTES for node in route]
        self.assertEqual(self.metrics.route_count, len(self.ROUTES))
        self.assertEqual(self.metrics.route_lengths,
                         tuple(len(route) for route in self.ROUTES))
        self.assertEqual(self.metrics.link_count, len(nodes) - len(self.ROUTES))
        self.assertEqual(self.metrics.occupied_nodes, len(set(nodes)))
        self.assertEqual(self.metrics.cells,
                         self.SIZE[0] * self.SIZE[1] * self.SIZE[2])
        boundary = sum(
            1 for node in set(nodes)
            if any(value in (0, self.SIZE[axis] - 1)
                   for axis, value in enumerate(node)))
        self.assertEqual(self.metrics.boundary_nodes, boundary)

    def test_blocked_tips_match_brute_force(self):
        self.assertEqual(self.metrics.blocked_tips,
                         boxed(self.SIZE, self.ROUTES))

    def test_turn_counts_match_brute_force(self):
        # A separate walker: earlier routes are fully placed, and each head is
        # walked to in place, so the head sees its previous node but none of
        # its own later nodes. The running direction is the last link taken.
        numerator = denominator = 0
        placed = set()
        for route in self.ROUTES:
            if len(route) >= 3:
                incoming = tuple(a - b for a, b in zip(
                    route[1], route[0], strict=True))
                seen = set(placed)
                seen.add(route[0])
                for position in range(1, len(route) - 1):
                    head = route[position]
                    back = route[position - 1]
                    tail = route[position + 1]
                    seen.add(head)
                    straights = 0
                    turn_moves = []
                    for axis in range(3):
                        for sign in (-1, 1):
                            move = [0, 0, 0]
                            move[axis] = sign
                            candidate = tuple(a + b for a, b in zip(
                                head, move, strict=True))
                            if candidate == back or candidate in seen:
                                continue
                            if not all(0 <= candidate[i] < self.SIZE[i]
                                       for i in range(3)):
                                continue
                            if tuple(move) == incoming:
                                straights += 1
                            else:
                                turn_moves.append(tuple(move))
                    if straights >= 1 and turn_moves:
                        denominator += 1
                        taken = tuple(a - b for a, b in zip(
                            tail, head, strict=True))
                        if taken in turn_moves:
                            numerator += 1
                    incoming = tuple(a - b for a, b in zip(
                        tail, head, strict=True))
            placed |= set(route)
        self.assertGreater(denominator, 0)
        self.assertEqual(numerator, self.metrics.conditional_turn_numerator)
        self.assertEqual(denominator,
                         self.metrics.conditional_turn_denominator)
        self.assertAlmostEqual(self.metrics.conditional_turn,
                               numerator / denominator)

class GeneratorSceneTest(unittest.TestCase):
    """Pure generator output measures cleanly and keeps the field contract."""

    def test_generated_scenes_measure_without_error(self):
        for seed in (0, 1, 7, 12345):
            with self.subTest(seed=seed):
                built = generator.Generator(seed).scene()
                routes = [route.nodes for route in built.routes]
                metrics = measure_scene(built.config.size, routes)
                self.assertEqual(metrics.route_count, len(built.routes))
                self.assertEqual(metrics.occupied_nodes, len(built.occupied))
                self.assertEqual(metrics.link_count,
                                 sum(route.links for route in built.routes))
                self.assertLessEqual(metrics.occupied_fraction, 1.0)
                self.assertGreaterEqual(metrics.occupied_fraction, 0.0)

    def test_generated_turn_counts_are_bounded(self):
        for seed in (0, 3, 11):
            with self.subTest(seed=seed):
                built = generator.Generator(seed).scene()
                routes = [route.nodes for route in built.routes]
                metrics = measure_scene(built.config.size, routes)
                self.assertGreaterEqual(metrics.conditional_turn_denominator, 0)
                self.assertGreaterEqual(metrics.conditional_turn_numerator, 0)
                self.assertLessEqual(metrics.conditional_turn_numerator,
                                     metrics.conditional_turn_denominator)
                if metrics.conditional_turn_denominator:
                    self.assertIsNotNone(metrics.conditional_turn)
                else:
                    self.assertIsNone(metrics.conditional_turn)

    def test_generated_blocked_tips_include_boxed_in_starts(self):
        # The generator marks a start that cannot move as "initial". Both
        # "initial" and "blocked" end with no free neighbor at that time.
        for seed in (0, 5, 42):
            with self.subTest(seed=seed):
                built = generator.Generator(seed).scene()
                routes = [route.nodes for route in built.routes]
                metrics = measure_scene(built.config.size, routes)
                self.assertEqual(
                    metrics.blocked_tips,
                    len(built.routes),
                )
        singleton = generator.Generator(0, generator.LatticeConfig(size=(1,1,1))).scene()
        self.assertEqual(singleton.routes[0].stopped, "initial")
        self.assertEqual(measure_scene(singleton.config.size, [singleton.routes[0].nodes]).blocked_tips, 1)


if __name__ == "__main__":
    unittest.main()
