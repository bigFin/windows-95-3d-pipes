# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for the independent cardinal-lattice route generator.

Every scene here is built in memory from a seed. Nothing reads a capture, a
trace, or the original program, so a passing result shows only that this
toy model is deterministic and internally consistent, not that it matches
Windows. The tests pin:

* seed reproducibility and seed-to-seed variation;
* bounds, cardinal unit steps, and no shared nodes within a scene;
* dense behaviour: blocked stops, one-node routes, the route bound, and the
  free-node count;
* explicit, independent scene reset;
* invalid configuration is rejected with the right error type.

Run:
    python3 -m unittest test_fidelity_generator
"""

from __future__ import annotations

import unittest

from fidelity import generator, route


def scene(seed, config=None, policy=None, *, mode="single"):
    gen = generator.Generator(seed, config=config, policy=policy, mode=mode)
    return gen.scene()


def _merge_collinear(nodes, steps):
    """Drop the intermediate node of every collinear link pair."""
    kept = [nodes[0]]
    for index, step in enumerate(steps):
        if index + 1 < len(steps) and steps[index + 1] == step:
            continue
        kept.append(nodes[index + 1])
    return kept


def _is_turn(direction, step):
    """True only for a perpendicular move, not a reversal."""
    return sum(a*b for a,b in zip(direction,step,strict=True)) == 0


def check_scene_invariants(test, built):
    """Assert the documented invariants on one scene and return the stats."""
    cfg = built.config
    seen = set()
    final_occupancy = set(built.occupied)
    stats = {}

    def in_box(node):
        return all(0 <= value < cfg.size[axis] for axis, value in enumerate(node))

    def free_neighbours(node):
        occupied = seen if built.growth is None else final_occupancy
        return [
            candidate
            for d in generator.DIRECTIONS
            for candidate in [tuple(a + b for a, b in zip(node, d))]
            if in_box(candidate) and candidate not in occupied
        ]

    for wanted, item in enumerate(built.routes):
        test.assertEqual(item.index, wanted, "routes must be numbered in order")
        test.assertEqual(item.scene, built.number, "route must name its scene")
        test.assertGreaterEqual(item.length, 1)
        test.assertEqual(item.length, item.links + 1)
        for node in item.nodes:
            test.assertEqual(len(node), 3)
            for axis, value in enumerate(node):
                test.assertIsInstance(value, int)
                test.assertFalse(isinstance(value, bool))
                test.assertGreaterEqual(value, 0)
                test.assertLessEqual(value, cfg.size[axis] - 1)
        test.assertNotIn(item.start, seen, "routes may not share a start node")
        seen.add(item.start)
        # Every recorded start must respect the configured start margin.
        for axis, value in enumerate(item.start):
            test.assertGreaterEqual(value, cfg.start_lo(axis))
            test.assertLessEqual(value, cfg.start_hi(axis))
        for step_index, (head, tail) in enumerate(zip(item.nodes, item.nodes[1:])):
            step = item.steps[step_index]
            test.assertEqual(sum(abs(value) for value in step), 1,
                             "every step must be cardinal")
            expected = (head[0] + step[0], head[1] + step[1], head[2] + step[2])
            test.assertEqual(expected, tail)
            test.assertNotIn(tail, seen, "a node may not be revisited in a scene")
            seen.add(tail)

        turns = set(item.turns)
        for index, step in enumerate(item.steps):
            if index == 0 or step == item.steps[index - 1]:
                test.assertNotIn(index, turns)
            else:
                test.assertIn(index, turns)
        test.assertEqual(item.elbow_count(), len(turns))
        test.assertEqual(item.straight_count(), item.links - len(turns))
        # Stop reasons must name a real end condition, and "blocked" must be
        # true from the final node: no free in-box cardinal neighbour.
        test.assertIn(item.stopped, {"blocked", "initial"})
        if item.stopped == "initial":
            test.assertEqual(item.length, 1)
            test.assertEqual(free_neighbours(item.start), [])
        else:
            test.assertEqual(
                free_neighbours(item.end), [],
                f"route {item.index} claims blocked but its tip has a free "
                "neighbour",
            )
        stats.setdefault(item.stopped, 0)
        stats[item.stopped] += 1

    stats["routes"] = len(built.routes)
    stats["nodes"] = len(seen)
    test.assertEqual(final_occupancy, seen,
                      "occupied must be exactly the claimed nodes")
    test.assertEqual(len(built.occupied), len(set(built.occupied)))
    test.assertEqual(built.free_left, cfg.cells - len(seen))
    test.assertEqual(built.free_left >= 0, True)
    test.assertIn(built.terminated, {"full", "cap"})
    return stats


class ReproducibilityTests(unittest.TestCase):
    def test_same_seed_same_scenes(self):
        first = generator.Generator(20261206, config=generator.LatticeConfig(size=(4, 4, 4)))
        second = generator.Generator(20261206, config=generator.LatticeConfig(size=(4, 4, 4)))
        for _ in range(3):
            a, b = first.scene(), second.scene()
            self.assertEqual(a.number, b.number)
            self.assertEqual([r.nodes for r in a.routes], [r.nodes for r in b.routes])
            self.assertEqual([r.stopped for r in a.routes], [r.stopped for r in b.routes])
            self.assertEqual(a.occupied, b.occupied)
            self.assertEqual(a.terminated, b.terminated)

    def test_scene_zero_is_position_independent(self):
        early = generator.Generator(31337, config=generator.LatticeConfig(size=(3, 3, 3))).scene()
        gen = generator.Generator(31337, config=generator.LatticeConfig(size=(3, 3, 3)))
        gen.scene()
        gen.scene()
        gen.reset()
        again = gen.scene()
        self.assertEqual(early, again, "reset must reproduce scene 0 exactly")

    def test_scene_counter_and_repeat_after_end(self):
        gen = generator.Generator(7, config=generator.LatticeConfig(size=(3, 3, 3)))
        self.assertEqual(gen.next_scene_number, 0)
        gen.scene()
        self.assertEqual(gen.next_scene_number, 1)
        gen.reset()
        self.assertEqual(gen.next_scene_number, 0)

    def test_new_seeds_change_layouts(self):
        # One scene per seed, with big enough grids that some route must move.
        layouts = {}
        for seed in range(40):
            built = scene(seed, config=generator.LatticeConfig(size=(4, 4, 4)),
                          policy=generator.make_policy())
            self.assertGreaterEqual(max(r.links for r in built.routes), 1,
                                    f"seed {seed} produced no movement at all")
            layouts[seed] = tuple(tuple(r.nodes) for r in built.routes)
        distinct = len(set(layouts.values()))
        self.assertEqual(distinct, len(layouts),
                         "different seeds should give different layouts")

    def test_scene_numbers_differ_within_one_generator(self):
        gen = generator.Generator(99, config=generator.LatticeConfig(size=(4, 4, 4)))
        first, second = gen.scene(), gen.scene()
        self.assertNotEqual(
            tuple(tuple(r.nodes) for r in first.routes),
            tuple(tuple(r.nodes) for r in second.routes),
        )


class InvariantTests(unittest.TestCase):
    def test_bounds_cardinal_steps_and_no_overlap_across_seeds(self):
        for seed in range(20):
            built = scene(seed, config=generator.LatticeConfig())
            check_scene_invariants(self, built)

    def test_every_route_is_a_single_walk_with_cardinal_transitions(self):
        built = scene(4242, config=generator.LatticeConfig(size=(4, 4, 4)))
        for item in built.routes:
            for step in item.steps:
                self.assertEqual(sum(abs(value) for value in step), 1)
            self.assertEqual(item.end, tuple(map(sum, zip(item.start,
                                                          *(item.steps or [])))))

    def test_no_reversal_step(self):
        # A reversal would re-enter the previous node, so it must never appear.
        for seed in (1, 2, 3, 4, 5):
            for item in scene(seed, config=generator.LatticeConfig(size=(4, 4, 4))).routes:
                for previous, step in zip(item.steps, item.steps[1:]):
                    self.assertNotEqual(step, tuple(-value for value in previous))

    def test_straight_only_policy_turns_only_when_boxed_in(self):
        # Turn weights are zero, so a turn is never chosen while the straight
        # ahead and the reversal are both blocked. With the default turn
        # weights a straight would win whenever one is free.
        policy = generator.make_policy(straight_weight=1.0, turn_weight=0.0)
        built = scene(11, config=generator.LatticeConfig(size=(5, 5, 5)),
                      policy=policy)
        occupied = set(built.occupied)
        checked = 0
        for item in built.routes:
            for turn in item.turns:
                head = item.nodes[turn]
                d = item.steps[turn - 1]
                for candidate in ((head[0] + d[0], head[1] + d[1], head[2] + d[2]),
                                  (head[0] - d[0], head[1] - d[1], head[2] - d[2])):
                    in_bounds = all(0 <= value < 5 for value in candidate)
                    self.assertFalse(
                        in_bounds and candidate not in occupied,
                        "a free straight should have been preferred over a turn",
                    )
                checked += 1
        self.assertGreater(checked, 0, "the scene should contain some turns")

    def test_turn_cap_cuts_straight_runs_short(self):
        policy = generator.make_policy(max_straight=2)
        built = scene(12, config=generator.LatticeConfig(size=(15, 11, 15)),
                      policy=policy)
        lengths = []
        for item in built.routes:
            run = 1
            for previous, step in zip(item.steps, item.steps[1:]):
                run = run + 1 if step == previous else 1
                lengths.append(run)
        self.assertGreater(len(lengths), 100)
        # The run counter starts at 1 on the first step, so a run resets to 1
        # after every turn and the cap forces a turn once the run reaches
        # ``max_straight``. A run can exceed it only where every legal move
        # continues the run. On a roomy box that is rare and short.
        self.assertLessEqual(max(lengths), 3,
                             "the cap should keep straight runs near it")
        self.assertGreater(
            sum(1 for length in lengths if length <= 2) / len(lengths), 0.9,
            "almost every link should sit in a run of at most two",
        )

    def test_cap_never_ignores_a_legal_available_turn(self):
        # The rule: once a route has taken ``max_straight`` steps in a row, a
        # step that continues the run is legal only when no run-resetting move
        # is. Replaying occupancy and the run counter in claim order
        # reproduces each decision, so we can check the recorded step against
        # exactly the candidates ``_grow`` would have built.
        policy = generator.make_policy(max_straight=2)
        checked = 0
        for seed in range(20):
            built = scene(seed, config=generator.LatticeConfig(max_pipes=50),
                          policy=policy)
            occupied = set()
            for item in built.routes:
                occupied.add(item.start)
                run = 0
                for index, step in enumerate(item.steps):
                    head = item.nodes[index]
                    legal, resets = [], []
                    for d in generator.DIRECTIONS:
                        if index > 0 and d == tuple(-v for v in item.steps[index - 1]):
                            continue
                        target = tuple(a + b for a, b in zip(head, d))
                        if not built.config.contains(target) or target in occupied:
                            continue
                        legal.append(d)
                        if d != item.steps[index - 1]:
                            resets.append(d)
                    if index > 0 and run >= 2 and resets:
                        self.assertNotEqual(
                            step, item.steps[index - 1],
                            f"seed {seed} route {item.index} link {index}: "
                            "the cap ignored a legal turn",
                        )
                        self.assertIn(step, resets)
                        checked += 1
                    run = run + 1 if index > 0 and step == item.steps[index - 1] else 1
                    occupied.add(item.nodes[index + 1])
        self.assertGreater(checked, 0, "the cap should sometimes force a turn")

    def test_unmovable_start_is_initial_and_still_blocked(self):
        # A one-cell scene has no possible link, regardless of seed or policy.
        built = scene(24, config=generator.LatticeConfig(size=(1,1,1)))
        stuck = [r for r in built.routes if r.stopped == "initial"]
        self.assertEqual(len(stuck), 1)
        self.assertEqual(stuck[0].length, 1)
        self.assertEqual(stuck[0].start, stuck[0].end)
        for direction in generator.DIRECTIONS:
            candidate = tuple(a + b for a, b in zip(stuck[0].start, direction))
            in_box = all(0 <= value < axis for value, axis in zip(candidate, built.config.size))
            self.assertFalse(in_box and candidate not in set(built.occupied))

    def test_route_points_matches_nodes(self):
        built = scene(5, config=generator.LatticeConfig(size=(3, 3, 3)))
        for index, item in enumerate(built.routes):
            self.assertEqual(built.route_points(index), [list(n) for n in item.nodes])


class DenseAndBlockedTests(unittest.TestCase):
    def test_tiny_grid_stops_routes_and_scene(self):
        # 2x2x2 has 8 nodes; starts are open everywhere. One active route at a
        # time can never be long, so routes end "blocked" against the walls or
        # earlier routes' nodes, and the scene ends "full" when no start node
        # is free.
        built = scene(0, config=generator.LatticeConfig(size=(2, 2, 2),
                                                        max_pipes=8))
        stats = check_scene_invariants(self, built)
        self.assertEqual(built.terminated, "full")
        self.assertLessEqual(len(built.occupied), 8)
        self.assertGreater(stats["blocked"], 0)

    def test_single_node_grid_stops_immediately(self):
        built = scene(0, config=generator.LatticeConfig(size=(1, 1, 1)))
        self.assertEqual(len(built.routes), 1)
        only = built.routes[0]
        self.assertEqual(only.length, 1)
        self.assertEqual(only.steps, ())
        self.assertEqual(only.stopped, "initial")
        self.assertEqual(built.terminated, "full")
        self.assertEqual(built.free_left, 0)

    def test_max_pipes_cap_terminates_scene(self):
        built = scene(0, config=generator.LatticeConfig(size=(6, 6, 6), max_pipes=2))
        self.assertEqual(len(built.routes), 2)
        self.assertEqual(built.terminated, "cap")
        self.assertGreater(built.free_left, 0,
                           "a capped scene need not consume the whole lattice")

    def test_second_start_avoids_claimed_nodes(self):
        # Route 0 claims nodes; route 1 must start somewhere else, and no route
        # may touch route 0's nodes.
        built = scene(77, config=generator.LatticeConfig(size=(3, 3, 3), max_pipes=3))
        first = set(built.routes[0].nodes)
        for later in built.routes[1:]:
            self.assertFalse(set(later.nodes) & first)

    def test_dense_turn_cap_scene_stays_consistent(self):
        # A cap of zero prefers a turn after every single step. Under heavy
        # density that must still produce only lattice-valid routes, and the
        # scene must end by running out of start nodes unless max_pipes cuts
        # it short.
        policy = generator.make_policy(max_straight=0)
        built = scene(3, config=generator.LatticeConfig(size=(4, 4, 4), max_pipes=64),
                      policy=policy)
        stats = check_scene_invariants(self, built)
        self.assertGreater(stats["blocked"], 0)
        if built.terminated == "cap":
            self.assertEqual(len(built.routes), 64)
        else:
            self.assertEqual(built.terminated, "full")

    def test_route_bound_ends_scene_after_a_real_stop(self):
        # A scene with a cap of one route: the route ends in its natural
        # reason ("blocked"/"initial"), and the scene reports it stopped at
        # the bound rather than running out of starts.
        built = scene(8, config=generator.LatticeConfig(size=(3, 3, 3),
                                                        max_pipes=1))
        self.assertEqual(len(built.routes), 1)
        self.assertEqual(built.terminated, "cap")
        self.assertIn(built.routes[0].stopped, {"blocked", "initial"})

    def test_scene_runs_to_full_when_bound_allows(self):
        built = scene(8, config=generator.LatticeConfig(size=(3, 3, 3),
                                                        max_pipes=64))
        self.assertEqual(built.terminated, "full")
        # Every route's start is unique, and each route's claim fits the
        # occupancy, so a full scene can still leave free nodes that no start
        # could reach; it must not claim the same node twice.
        self.assertEqual(len({r.start for r in built.routes}), len(built.routes))


class MultipleModeTests(unittest.TestCase):
    def test_single_default_matches_explicit_mode_and_baseline_route(self):
        config = generator.LatticeConfig(size=(3, 2, 1), max_pipes=2)
        default = generator.Generator(8, config)
        self.assertEqual(default.mode, "single")
        built = default.scene()
        self.assertEqual(built, scene(8, config))
        self.assertIsNone(built.growth)
        self.assertEqual(tuple(r.nodes for r in built.routes), (
            ((1, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0), (0, 1, 0), (0, 0, 0)),
        ))
        self.assertEqual(built.stop_reasons, {"blocked": 1})
        self.assertEqual(built.terminated, "full")

    def test_initial_starts_claim_both_cells_before_either_can_grow(self):
        config = generator.LatticeConfig(size=(2, 1, 1))
        single = scene(0, config)
        multiple = scene(0, config, mode="multiple")
        self.assertEqual([r.links for r in single.routes], [1])
        self.assertEqual(multiple.growth, ((0, 0), (1, 0)))
        self.assertEqual(multiple.stop_reasons, {"initial": 2})
        self.assertEqual(multiple.terminated, "full")
        self.assertEqual(multiple.free_left, 0)
        check_scene_invariants(self, multiple)

    def test_one_node_stop_and_cap_precedence(self):
        for cap, terminated in ((1, "cap"), (5, "full")):
            with self.subTest(cap=cap):
                config = generator.LatticeConfig(size=(1, 1, 1), max_pipes=cap)
                built = scene(0, config, mode="multiple")
                self.assertEqual(built.growth, ((0, 0),))
                self.assertEqual(built.stop_reasons, {"initial": 1})
                self.assertEqual(built.terminated, terminated)
                self.assertEqual(built.free_left, 0)

    def test_full_start_region_does_not_stop_the_remaining_tip(self):
        config = generator.LatticeConfig(size=(3, 3, 3), start_margin=1)
        built = scene(0, config, mode="multiple")
        self.assertEqual(built.terminated, "full")
        self.assertGreater(built.free_left, 0)
        self.assertEqual(len(built.routes), 1)
        self.assertEqual(built.routes[0].start, (1, 1, 1))
        self.assertGreater(built.routes[0].links, 0)
        check_scene_invariants(self, built)

    def test_replacement_joins_behind_surviving_tip_and_both_finish_at_cap(self):
        config = generator.LatticeConfig(size=(7, 1, 1), max_pipes=3)
        built = scene(3, config, mode="multiple")
        # Route 0 blocks on its second turn. Route 2 starts in that slot,
        # then route 1 still gets the next link before route 2 takes one.
        self.assertEqual(built.growth, (
            (0, 0), (1, 0), (0, 1), (1, 1), (2, 0), (1, 2), (2, 1),
        ))
        self.assertEqual(built.terminated, "cap")
        self.assertEqual(built.stop_reasons, {"blocked": 3})
        self.assertEqual(built.free_left, 0)
        check_scene_invariants(self, built)

    def test_deterministic_scenes_and_reset(self):
        first = generator.Generator(123, mode="multiple")
        second = generator.Generator(123, mode="multiple")
        self.assertEqual(first.mode, "multiple")
        scenes = tuple(first.scene() for _ in range(3))
        self.assertEqual(scenes, tuple(second.scene() for _ in range(3)))
        self.assertNotEqual(scenes[0].routes[0].nodes, scenes[1].routes[0].nodes)
        first.reset()
        self.assertEqual(first.scene(), scenes[0])

    def test_growth_claims_every_node_once_using_turn_policy(self):
        config = generator.LatticeConfig(size=(5, 5, 5), start_margin=1, max_pipes=16)
        policy = generator.make_policy(max_straight=1)
        forced_turns = 0
        for seed in range(12):
            with self.subTest(seed=seed):
                built = scene(seed, config, policy, mode="multiple")
                check_scene_invariants(self, built)
                self.assertIsInstance(built.growth, tuple)
                self.assertEqual(built.growth[:2], ((0, 0), (1, 0)))
                next_progress = [0] * len(built.routes)
                occupied = set()
                for event in built.growth:
                    self.assertIsInstance(event, tuple)
                    index, progress = event
                    item = built.routes[index]
                    self.assertEqual(progress, next_progress[index])
                    node = item.nodes[progress]
                    self.assertNotIn(node, occupied)
                    if progress >= 2:
                        previous = item.steps[progress - 2]
                        head = item.nodes[progress - 1]
                        for direction in generator.DIRECTIONS:
                            if not _is_turn(direction, previous):
                                continue
                            target = tuple(a + b for a, b in zip(head, direction))
                            if config.contains(target) and target not in occupied:
                                self.assertNotEqual(item.steps[progress - 1], previous)
                                forced_turns += 1
                                break
                    occupied.add(node)
                    next_progress[index] += 1
                self.assertEqual(next_progress, [r.length for r in built.routes])
                self.assertEqual(occupied, set(built.occupied))
        self.assertGreater(forced_turns, 0)


class ObservedShapeTests(unittest.TestCase):
    """The default box and route cap come from aggregate observed evidence."""

    def test_default_box_matches_observed_extents(self):
        # Extents X/Z = -49..49 and Y = -35..35 at step 7 give 15 x 11 x 15
        # codes; zero-based nodes 0..14, 0..10, 0..14 represent the same set.
        config = generator.LatticeConfig()
        self.assertEqual(config.size, (15, 11, 15))
        self.assertEqual(config.cells, 15 * 11 * 15)
        self.assertEqual(config.start_lo(0), 0)
        self.assertEqual(config.start_hi(1), 10)

    def test_default_scene_starts_at_most_five_routes(self):
        built = scene(20261206)  # all defaults: 15 x 11 x 15, five-route cap
        stats = check_scene_invariants(self, built)
        self.assertEqual(len(built.routes), 5)
        self.assertEqual(built.terminated, "cap")
        self.assertGreater(built.free_left, 0)
        self.assertEqual(stats["blocked"] + stats.get("initial", 0), 5)

    def test_every_terminated_route_leaves_no_free_neighbour(self):
        # The observed scenes' terminal updates all had a tip with zero free
        # in-bounds cardinal neighbours. The invariant helper already checks
        # this per route; pin it over many seeds and a crowded cap.
        for seed in range(25):
            built = scene(seed, config=generator.LatticeConfig(max_pipes=50))
            check_scene_invariants(self, built)

    def test_turn_fraction_follows_the_policy_not_a_fixed_target(self):
        # The defaults are one hypothesis; the tests must not assert the
        # observed 42-75% band as a generator guarantee. A near-straight
        # policy and a turn-preferring policy should differ clearly.
        straight = scene(3, config=generator.LatticeConfig(max_pipes=50),
                         policy=generator.make_policy(straight_weight=10.0))
        turns = scene(3, config=generator.LatticeConfig(max_pipes=50),
                      policy=generator.make_policy(straight_weight=0.2))

        def fraction(built):
            links = sum(r.links for r in built.routes)
            elbows = sum(r.elbow_count() for r in built.routes)
            return elbows / links if links else 0.0

        self.assertLess(fraction(straight), fraction(turns))


class ResetTests(unittest.TestCase):
    def test_scenes_do_not_share_occupancy(self):
        gen = generator.Generator(1234, config=generator.LatticeConfig(size=(3, 3, 3)))
        first, second = gen.scene(), gen.scene()
        # Both scenes may claim the same coordinates; occupancy is per-scene.
        self.assertEqual(first.config.cells, 27)
        self.assertEqual(second.config.cells, 27)
        check_scene_invariants(self, first)
        check_scene_invariants(self, second)

    def test_rebuild_after_reset_is_identical_but_independent(self):
        gen = generator.Generator(555, config=generator.LatticeConfig(size=(3, 3, 3)))
        original = gen.scene()
        gen.reset()
        rebuilt = gen.scene()
        self.assertEqual(
            tuple(r.nodes for r in original.routes),
            tuple(r.nodes for r in rebuilt.routes),
        )
        # They are separate frozen objects; mutating the caller's view of one
        # must not touch the other.
        self.assertIsNot(original.routes[0].nodes, rebuilt.routes[0].nodes)


class InvalidConfigurationTests(unittest.TestCase):
    def test_bad_size_values(self):
        for value in (0, -1):
            with self.assertRaises(ValueError):
                generator.LatticeConfig(size=(value, value, value))
        with self.assertRaises(ValueError):
            generator.LatticeConfig(size=(5, 5))  # only two axes
        with self.assertRaises(ValueError):
            generator.LatticeConfig(size=(5, 5, 5, 5))  # four axes
        with self.assertRaises(TypeError):
            generator.LatticeConfig(size=(True, 2, 2))
        with self.assertRaises(TypeError):
            generator.LatticeConfig(size=(5.0, 5, 5))
        with self.assertRaises(TypeError):
            generator.LatticeConfig(size="555")

    def test_bad_start_margin(self):
        with self.assertRaises(ValueError):
            generator.LatticeConfig(size=(5, 5, 5), start_margin=3)  # 2*3+1 > 5
        with self.assertRaises(ValueError):
            generator.LatticeConfig(size=(5, 5, 5), start_margin=-1)
        with self.assertRaises(TypeError):
            generator.LatticeConfig(size=(5, 5, 5), start_margin="1")
        # A margin that leaves exactly one start node is legal.
        self.assertEqual(generator.LatticeConfig(size=(5, 5, 5), start_margin=2).start_lo(0), 2)

    def test_bad_max_pipes(self):
        with self.assertRaises(ValueError):
            generator.LatticeConfig(size=(2, 2, 2), max_pipes=0)
        with self.assertRaises(TypeError):
            generator.LatticeConfig(size=(2, 2, 2), max_pipes=1.5)

    def test_bad_policy_weights(self):
        with self.assertRaises(ValueError):
            generator.TurnPolicy(straight_weight=-1.0)
        with self.assertRaises(TypeError):
            generator.TurnPolicy(straight_weight=True)
        with self.assertRaises(ValueError):
            generator.TurnPolicy(straight_weight=float("nan"))
        with self.assertRaises(ValueError):
            generator.TurnPolicy(straight_weight=float("inf"))
        with self.assertRaises(ValueError):
            generator.TurnPolicy(turn_weight=-1.0)
        with self.assertRaises(TypeError):
            generator.TurnPolicy(turn_weight="111")
        with self.assertRaises(ValueError):
            generator.TurnPolicy(max_straight=-1)
        with self.assertRaises(TypeError):
            generator.TurnPolicy(max_straight=2.0)

    def test_policy_needs_a_positive_weight(self):
        with self.assertRaises(ValueError):
            generator.TurnPolicy(straight_weight=0.0, turn_weight=0.0)
        # Zero turn weight is allowed as long as straights can be chosen.
        policy = generator.TurnPolicy(straight_weight=1.0, turn_weight=0.0)
        self.assertEqual(policy.turn_weight, 0.0)

    def test_make_policy_validates_plain_values(self):
        with self.assertRaises(ValueError):
            generator.make_policy(turn_weight=-2.0)
        self.assertEqual(
            generator.make_policy(straight_weight=2.0, max_straight=3),
            generator.TurnPolicy(straight_weight=2.0, max_straight=3),
        )

    def test_bad_seed(self):
        with self.assertRaises(ValueError):
            generator.Generator(-1)
        with self.assertRaises(TypeError):
            generator.Generator(1.5)
        with self.assertRaises(TypeError):
            generator.Generator(True)

    def test_large_seed_is_not_truncated_to_low_word(self):
        self.assertNotEqual(scene(1).routes, scene(1+2**32).routes)

    def test_bad_generator_options(self):
        with self.assertRaises(TypeError):
            generator.Generator(0, (15,11,15))
        with self.assertRaises(TypeError):
            generator.Generator(0, policy=5)

    def test_bad_mode(self):
        for mode in ("Multiple", "", "parallel"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "mode"):
                generator.Generator(0, mode=mode)
        for mode in (None, True, 1, ["multiple"]):
            with self.subTest(mode=mode), self.assertRaisesRegex(TypeError, "mode"):
                generator.Generator(0, mode=mode)
        with self.assertRaises(TypeError):
            generator.Generator(0, None, None, "multiple")

    def test_scene_follows_config_getters(self):
        config = generator.LatticeConfig(size=(4, 4, 4), start_margin=1, max_pipes=5)
        gen = generator.Generator(1, config=config)
        self.assertIs(gen.config, config)
        self.assertIs(gen.policy, gen.scene().policy)


class ReplayCompatibilityTests(unittest.TestCase):
    def test_every_route_compiles_through_fidelity_route(self):
        # The nodes must be acceptable to the existing route compiler as
        # cardinal polylines. Turn-only routes are rejected by route.py (a
        # run between two corners needs more than twice the bend radius), so
        # they are compiled with collinear links merged first, which is what
        # the compiler folds internally anyway.
        for seed in range(20):
            built = scene(seed, config=generator.LatticeConfig(size=(4, 4, 4)),
                          policy=generator.make_policy(max_straight=2))
            for item in built.routes:
                points = _merge_collinear(item.nodes, item.steps)
                if len(points) < 2:
                    self.assertEqual(item.links, 0)
                    continue  # a one-node route is zero length in route.py
                pieces = route.pipe_pieces(
                    [list(node) for node in points],
                    radius=0.1,
                    bend_radius=0.4,
                    rgb=(0.5, 0.5, 0.5),
                )
                self.assertEqual(
                    sum(1 for piece in pieces if piece["shape"] == "elbow"),
                    item.elbow_count(),
                )

    def test_turn_only_route_is_rejected_by_route_compiler(self):
        # A route that turns on every link has no run longer than one lattice
        # step, so its corners are closer than twice the bend radius. This is
        # a documented integration limit, not a defect in this generator: such
        # routes need a smaller bend radius (for example 0.4 keeps them legal
        # only where runs reach two steps).
        built = scene(12, config=generator.LatticeConfig(size=(3, 3, 3)),
                      policy=generator.make_policy(max_straight=0))
        item = max(built.routes, key=lambda r: r.elbow_count())
        self.assertGreaterEqual(item.elbow_count(), 3)
        with self.assertRaises(ValueError):
            route.pipe_pieces([list(node) for node in item.nodes],
                              radius=0.1, bend_radius=0.6,
                              rgb=(0.5, 0.5, 0.5))

    def test_one_node_route_is_rejected_by_route_compiler(self):
        # A one-node route is zero length, which route.py rejects.
        built = scene(0, config=generator.LatticeConfig(size=(1, 1, 1)))
        self.assertEqual(built.routes[0].length, 1)
        with self.assertRaises(ValueError):
            route.pipe_pieces(
                built.route_points(0), radius=0.1, bend_radius=0.25,
                rgb=(0.5, 0.5, 0.5),
            )


if __name__ == "__main__":
    unittest.main()
