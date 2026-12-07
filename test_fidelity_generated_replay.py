# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the generator-to-replay bridge in ``fidelity.generated_replay``.

The bridge grows a :class:`fidelity.generator.Generator` scene into the replay
``"piece"``/``"clear"`` events :mod:`fidelity.replay` already validates. These
tests pin the promises the bridge makes, using synthetic seeds only; nothing
here reads a capture or claims to match Windows.

Run:
    python3 -m unittest test_fidelity_generated_replay
"""

from __future__ import annotations

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fidelity import generated_replay as generated
from fidelity import generator
from fidelity import replay
from fidelity import route


def _scene(seed=5, size=(6, 4, 6), max_pipes=3):
    return generator.Generator(seed, config=generator.LatticeConfig(
        size=size, max_pipes=max_pipes))


def _route(nodes, *, index=0):
    """Build a well-formed generator Route from integer nodes."""
    nodes = tuple(nodes)
    steps = tuple(
        tuple(b[axis] - a[axis] for axis in (0, 1, 2))
        for a, b in zip(nodes, nodes[1:])
    )
    turns = tuple(
        index for index in range(len(steps) - 1) if steps[index] != steps[index + 1]
    )
    return generator.Route(scene=0, index=index, nodes=nodes, steps=steps,
                           turns=turns, stopped="blocked")


def _by_frame(events):
    """Return ``{frame: [piece dicts ...]}`` for piece events only."""
    frames: dict = {}
    for event in events:
        if event["kind"] == "piece":
            frames.setdefault(event["frame"], []).append(event)
    return frames


def _key(piece):
    return (piece["shape"], tuple(piece["origin"]), tuple(piece["forward"]),
            tuple(piece["up"]), float(piece["radius"]), float(piece["span"]),
            tuple(piece["rgb"]))


class AppendOnlyGrowthTests(unittest.TestCase):
    def test_pieces_never_disappear_between_updates(self):
        events = generated.build_events(_scene(), scenes=2)
        last_frame = max(e["frame"] for e in events)
        clear_frames = {e["frame"] for e in events if e["kind"] == "clear"}
        self.assertGreater(last_frame, 3)
        previous = replay.pieces_at(events, 0)
        for frame in range(1, last_frame + 1):
            current = replay.pieces_at(events, frame)
            if frame in clear_frames:
                self.assertEqual(current, ())  # a clear is the only emptiness
                previous = ()
                continue
            if not previous:
                previous = current  # first frame after a clear
                continue
            remaining = [_key(p) for p in current]
            for piece in previous:
                key = _key(piece)
                self.assertIn(key, remaining,
                              f"piece from an earlier frame vanished by {frame}")
                remaining.remove(key)
            previous = current

    def test_visible_pieces_at_frames_grow_monotonically(self):
        events = generated.build_events(_scene(), scenes=2)
        last_frame = max(e["frame"] for e in events)
        clear_frames = {e["frame"] for e in events if e["kind"] == "clear"}
        previous = None
        for frame in range(last_frame + 1):
            count = len(replay.pieces_at(events, frame))
            # Count never falls within a scene segment; only a clear resets it.
            if previous is not None and frame not in clear_frames:
                self.assertGreaterEqual(count, previous)
            previous = count

    def test_one_link_grows_per_frame_for_a_straight(self):
        # A straight-only route grows by exactly one straight per frame: frame
        # 0 shows the cap only, then each frame adds one straight.
        straight = _route([(0, 0, 0), (1, 0, 0), (2, 0, 0), (3, 0, 0)])
        scene = _SceneStub([straight], size=(5, 5, 5))
        plans = generated._scene_plans(scene, generated.DEFAULT_RADIUS,
                                       generated.DEFAULT_BEND,
                                       generated.DEFAULT_CAP,
                                       generated.DEFAULT_COLORS,
                                       generated.SPACING)
        links = straight.length - 1
        events = list(generated._emit_scene(plans, 0, links))
        self.assertEqual([(e["frame"], e["shape"]) for e in events],
                         [(0, "round_cap"), (1,"straight"), (2,"straight"), (3,"straight")])

    def test_later_caps_wait_and_all_final_links_are_visible(self):
        first = _route([(0, 0, 0), (1, 0, 0), (2, 0, 0)])
        second = _route([(0, 1, 0), (1, 1, 0), (2, 1, 0)])
        scene = _SceneStub([first,second], size=(5,5,5))
        plans = generated._scene_plans(scene, generated.DEFAULT_RADIUS,
                                       generated.DEFAULT_BEND, generated.DEFAULT_CAP,
                                       generated.DEFAULT_COLORS, generated.SPACING)
        expected = [(0,"round_cap"), (1,"straight"), (2,"straight"),
                    (3,"round_cap"), (3,"straight"), (4,"straight")]
        events = list(generated._emit_scene(plans, 0, 4))
        self.assertEqual([(e["frame"],e["shape"]) for e in events], expected)
        fast = list(generated._emit_scene(plans, 0, 1))
        self.assertEqual([e["frame"] for e in fast], [0,1,1,1,1,1])


class _SceneStub:
    """Minimal stand-in exposing the attributes ``_scene_plans`` reads."""

    def __init__(self, routes, size):
        self.routes = tuple(routes)
        self.config = generator.LatticeConfig(size=size, max_pipes=max(len(routes), 1))


class MultipleGrowthTests(unittest.TestCase):
    def setUp(self):
        routes = [
            _route([(0, 0, 0), (1, 0, 0), (1, 1, 0)], index=0),
            _route([(0, 2, 0), (1, 2, 0), (2, 2, 0)], index=1),
            _route([(0, 3, 0), (1, 3, 0)], index=2),
            _route([(0, 4, 0)], index=3),
        ]
        self.built = _SceneStub(routes, size=(5, 5, 5))
        # Route 0 finishes first, route 2 starts before route 1's final link,
        # and a cap-only replacement is appended after all links are drawn.
        self.built.growth = ((0, 0), (1, 0), (0, 1), (1, 1), (0, 2),
                             (2, 0), (1, 2), (2, 1), (3, 0))

    def _events(self, **options):
        gen = generator.Generator(5, self.built.config, mode="multiple")
        with patch.object(generator.Generator, "scene", return_value=self.built):
            return generated.build_events(gen, start_frame=10, **options)

    def test_ledger_not_route_order_and_caps_use_scene_link_clock(self):
        events = self._events(scenes=1)
        palette = generated.DEFAULT_COLORS
        trace = [(e["frame"], e["shape"], palette.index(tuple(e["rgb"])))
                 for e in events]
        self.assertEqual(trace, [
            (10, "round_cap", 0), (10, "round_cap", 1),
            (11, "straight", 0), (11, "elbow", 0),
            (12, "straight", 1), (13, "straight", 0),
            (14, "round_cap", 2), (14, "straight", 1),
            (15, "straight", 2), (15, "round_cap", 3),
        ])
        # No reordering within compressed frames, including the last cap.
        compressed = self._events(scenes=1, frames=2)
        self.assertEqual(list(map(_key, compressed)), list(map(_key, events)))
        self.assertEqual([e["frame"] for e in compressed],
                         [10, 10, 11, 11, 11, 12, 12, 12, 12, 12])

    def test_finished_geometry_stays_until_clear_or_into_the_next_scene(self):
        first_scene = self._events(scenes=1)
        events = self._events(scenes=2)
        for frame in range(11, 16):
            before = replay.pieces_at(events, frame - 1)
            self.assertEqual(replay.pieces_at(events, frame)[:len(before)], before)
        self.assertEqual(replay.pieces_at(events, 15), tuple(first_scene))
        self.assertEqual(events[len(first_scene)], {"frame": 16, "kind": "clear"})
        self.assertEqual(replay.pieces_at(events, 16), ())
        self.assertEqual(list(map(_key, replay.pieces_at(events, 17))),
                         list(map(_key, first_scene[:2])))

        no_clear = self._events(scenes=2, clear_between_scenes=False)
        self.assertEqual(replay.pieces_at(no_clear, 16)[:len(first_scene)],
                         tuple(first_scene))
        self.assertEqual(len(replay.pieces_at(no_clear, 16)), len(first_scene) + 2)

    def test_all_cap_scene_has_no_links_to_scale(self):
        self.built = _SceneStub([_route([(0, 0, 0)])], size=(1, 1, 1))
        self.built.growth = ((0, 0),)
        events = self._events(scenes=1)
        self.assertEqual([(e["frame"], e["shape"]) for e in events],
                         [(10, "round_cap")])

    def test_stub_without_growth_uses_legacy_emitter(self):
        del self.built.growth
        plans = generated._scene_plans(
            self.built, generated.DEFAULT_RADIUS, generated.DEFAULT_BEND,
            generated.DEFAULT_CAP, generated.DEFAULT_COLORS, generated.SPACING)
        gen = generator.Generator(5, self.built.config)
        with patch.object(generator.Generator, "scene", return_value=self.built):
            events = generated.build_events(gen, scenes=1, start_frame=10)
        self.assertEqual(json.dumps(events),
                         json.dumps(list(generated._emit_scene(plans, 10, 5))))


class TangentEndpointTests(unittest.TestCase):
    def test_elbow_meets_trimmed_straight_cap_planes(self):
        # +x for two links, then +y. The x straights must stop exactly one
        # bend before the corner and the elbow must start there.
        route_obj = _route([(0, 0, 0), (1, 0, 0), (2, 0, 0), (2, 1, 0), (2, 2, 0)])
        pieces = generated.route_pieces(route_obj, (5, 5, 5))
        elbow = next(p for p in pieces if p["shape"] == "elbow")
        bend = generated.DEFAULT_BEND
        # corner world centre for node (2, 0, 0) on a size-5 box, spacing 7.
        corner = generated._world((2, 0, 0), (5, 5, 5), generated.SPACING)
        expected_origin = tuple(corner[i] - bend * elbow["forward"][i]
                                for i in (0, 1, 2))
        self.assertEqual(tuple(elbow["origin"]), expected_origin)
        # The straight that arrives at the corner ends on the elbow cap plane.
        arriving = [p for p in pieces if p["shape"] == "straight"
                    and tuple(p["forward"]) == (1.0, 0.0, 0.0)][-1]
        arriving_end = tuple(arriving["origin"][i]
                             + arriving["forward"][i] * arriving["span"]
                             for i in (0, 1, 2))
        for actual, expected in zip(arriving_end, expected_origin, strict=True):
            self.assertAlmostEqual(actual, expected, places=12)

    def test_open_ends_keep_full_spacing(self):
        straight = _route([(0, 0, 0), (1, 0, 0), (2, 0, 0)])
        pieces = [p for p in generated.route_pieces(straight, (5, 5, 5))
                  if p["shape"] == "straight"]
        self.assertEqual([p["span"] for p in pieces],
                         [generated.SPACING, generated.SPACING])

    def test_elbow_and_cap_match_route_compiler(self):
        route_obj = _route([(0, 0, 0), (1, 0, 0), (2, 0, 0), (2, 1, 0), (2, 2, 0)])
        mine = generated.route_pieces(route_obj, (5, 5, 5))
        world = [list(generated._world(node, (5, 5, 5), generated.SPACING))
                 for node in ((0, 0, 0), (2, 0, 0), (2, 2, 0))]
        reference = route.pipe_pieces(
            world, radius=generated.DEFAULT_RADIUS,
            bend_radius=generated.DEFAULT_BEND, rgb=generated.DEFAULT_COLORS[0],
            start_cap_radius=generated.DEFAULT_CAP)

        def geom(piece):
            return (piece["shape"], tuple(round(v, 9) for v in piece["origin"]),
                    tuple(piece["forward"]), tuple(piece["up"]),
                    round(float(piece["span"]), 9))

        self.assertEqual([geom(p) for p in mine if p["shape"] == "elbow"],
                         [geom(p) for p in reference if p["shape"] == "elbow"])
        self.assertEqual([geom(p) for p in mine if p["shape"] == "round_cap"],
                         [geom(p) for p in reference if p["shape"] == "round_cap"])

    def test_up_is_cardinal_with_no_false_nonzero(self):
        # Regression: a zero component must stay zero in the elbow frame.
        route_obj = _route([(0, 0, 0), (1, 0, 0), (1, 1, 0)])
        for piece in generated.route_pieces(route_obj, (5, 5, 5)):
            up = piece["up"]
            self.assertEqual(sum(1 for c in up if c != 0.0), 1)
            self.assertTrue(all(c in (-1.0, 0.0, 1.0) for c in up))


class DeterminismAndResetTests(unittest.TestCase):
    def test_same_seed_gives_identical_json(self):
        first = generated.build_events(_scene(seed=7), scenes=2)
        second = generated.build_events(_scene(seed=7), scenes=2)
        self.assertEqual(json.dumps(first), json.dumps(second))

    def test_default_matches_explicit_false_and_fixed_assignment(self):
        omitted = generated.build_events(_scene(seed=5), scenes=3)
        explicit = generated.build_events(_scene(seed=5), scenes=3,
                                          shuffle_palette=False)
        self.assertEqual(json.dumps(omitted),
                         json.dumps(generated.build_events(_scene(seed=5),
                                                           scenes=3)))
        self.assertEqual(json.dumps(omitted), json.dumps(explicit))
        # Each route keeps ``colors[index % len(colors)]`` in every scene.
        colours = generated.DEFAULT_COLORS
        local = _scene(seed=5)
        for number in range(3):
            built = local.scene()
            for index, route_obj in enumerate(built.routes):
                pieces = generated.route_pieces(
                    route_obj, built.config.size,
                    rgb=colours[index % len(colours)])
                self.assertEqual({tuple(p["rgb"]) for p in pieces},
                                 {colours[index % len(colours)]},
                                 f"scene {number} route {index}")

    def test_different_seed_changes_layout(self):
        one = generated.build_events(_scene(seed=7), scenes=1)
        two = generated.build_events(_scene(seed=8), scenes=1)
        self.assertNotEqual(_by_frame(one).get(0), _by_frame(two).get(0))

    def test_generator_counter_does_not_change_output(self):
        reused = _scene(seed=9)
        reused.scene()  # advance the caller's counter by one
        from_fresh = generated.build_events(_scene(seed=9), scenes=2)
        from_used = generated.build_events(reused, scenes=2)
        self.assertEqual(json.dumps(from_fresh), json.dumps(from_used))

    def test_new_scene_clears_before_rebuilding(self):
        events = generated.build_events(_scene(), scenes=2)
        clear_frames = [e["frame"] for e in events if e["kind"] == "clear"]
        self.assertEqual(len(clear_frames), 1)
        clear = clear_frames[0]
        self.assertEqual(replay.pieces_at(events, clear), ())
        # The next frame restarts from caps only, not the previous scene.
        after = replay.pieces_at(events, clear + 1)
        self.assertEqual({p["shape"] for p in after}, {"round_cap"})

    def test_no_clear_when_disabled_but_frames_keep_increasing(self):
        events = generated.build_events(_scene(), scenes=2,
                                        clear_between_scenes=False)
        self.assertFalse(any(e["kind"] == "clear" for e in events))
        frames = [e["frame"] for e in events]
        self.assertEqual(frames, sorted(frames))


class ValidationTests(unittest.TestCase):
    def test_every_event_is_valid_replay_input(self):
        events = generated.build_events(_scene(), scenes=2)
        validated = replay._validate_events(json.loads(json.dumps(events)))
        self.assertEqual(len(validated), len(events))

    def test_bad_scene_count(self):
        with self.assertRaises(ValueError):
            generated.build_events(_scene(), scenes=0)
        with self.assertRaises(TypeError):
            generated.build_events(_scene(), scenes=1.5)
        with self.assertRaises(TypeError):
            generated.build_events(_scene(), scenes=True)

    def test_bad_geometry_options(self):
        with self.assertRaises(ValueError):
            generated.build_events(_scene(), scenes=1, radius=5.0,
                                   bend_radius=3.5)  # radius >= bend
        with self.assertRaises(ValueError):
            generated.build_events(_scene(), scenes=1, bend_radius=4.0)  # > spacing/2
        with self.assertRaises(ValueError):
            generated.build_events(_scene(), scenes=1, cap_radius=1.0)  # cap <= radius

    def test_bad_colors(self):
        with self.assertRaises(ValueError):
            generated.build_events(_scene(), scenes=1, colors=[(1.5, 0, 0)])
        with self.assertRaises(ValueError):
            generated.build_events(_scene(), scenes=1, colors=[])
        with self.assertRaises(TypeError):
            generated.build_events(_scene(), scenes=1, colors="red")

    def test_non_generator_rejected(self):
        with self.assertRaises(TypeError):
            generated.build_events(object(), scenes=1)

    def test_route_outside_size_rejected(self):
        route_obj = _route([(0, 0, 0), (9, 0, 0)])
        with self.assertRaises(ValueError):
            generated.route_pieces(route_obj, (5, 5, 5))

    def test_config_mapping_rejects_unknown_and_missing_keys(self):
        with self.assertRaises(ValueError):
            generated.build_events_from_config({"seed": 1, "turn_policy": "x"})
        with self.assertRaises(ValueError):
            generated.build_events_from_config({})
        with self.assertRaises(TypeError):
            generated.build_events_from_config([1, 2, 3])

    def test_config_mapping_builds_events(self):
        events = generated.build_events_from_config(
            {"seed": 2, "size": [5, 5, 5], "max_pipes": 2, "scenes": 1})
        replay._validate_events(json.loads(json.dumps(events)))
        self.assertTrue(events)


class CliTests(unittest.TestCase):
    def test_mode_opt_in_and_legacy_file_equivalence(self):
        base = {"seed": 5, "size": [6, 4, 6], "max_pipes": 3, "scenes": 2}
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "in.json"
            outputs = {}
            for mode in (None, "single", "multiple"):
                body = base if mode is None else {**base, "mode": mode}
                config.write_text(json.dumps(body))
                output = Path(tmp) / f"{mode}.json"
                with redirect_stdout(StringIO()):
                    self.assertEqual(generated.main([str(config), str(output)]), 0)
                outputs[mode] = output.read_bytes()
                if mode == "multiple":
                    opening = replay.pieces_at(replay.load(output)["events"], 0)
                    self.assertGreater(len(opening), 1)
                    self.assertTrue(all(p["shape"] == "round_cap" for p in opening))
            self.assertEqual(outputs[None], outputs["single"])
            self.assertNotEqual(outputs["single"], outputs["multiple"])

    def test_invalid_mode_is_a_cli_error_and_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "in.json"
            output = Path(tmp) / "out.json"
            config.write_text(json.dumps({"seed": 5, "mode": "bogus"}))
            with redirect_stderr(StringIO()) as stderr, \
                    self.assertRaises(SystemExit) as err:
                generated.main([str(config), str(output)])
            self.assertEqual(err.exception.code, 2)
            self.assertIn("mode", stderr.getvalue())
            self.assertFalse(output.exists())

    def test_cli_writes_new_file_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "in.json"
            output = Path(tmp) / "out.json"
            config.write_text(json.dumps(
                {"seed": 3, "size": [5, 5, 5], "max_pipes": 2, "scenes": 1}))
            with redirect_stdout(StringIO()):
                generated.main([str(config), str(output)])
            self.assertTrue(output.exists())
            loaded = replay.load(output)
            self.assertTrue(loaded["events"])
            before = output.read_text()
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as err:
                generated.main([str(config), str(output)])
            self.assertEqual(err.exception.code, 2)
            self.assertEqual(output.read_text(), before)

    def test_cli_rejects_malformed_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "in.json"
            config.write_text("{not json")
            output = Path(tmp) / "out.json"
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as err:
                generated.main([str(config), str(output)])
            self.assertEqual(err.exception.code, 2)
            self.assertFalse(output.exists())

    def test_cli_output_renders_with_render_replay(self):
        from render_replay import main as render_main
        from fidelity.offscreen import NoGLPath, render
        try:
            render(2, 2, (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1), 1, [])
        except NoGLPath as error:
            self.skipTest(str(error))
        for mode in ("single", "multiple"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                config = Path(tmp) / "in.json"
                replay_path = Path(tmp) / "replay.json"
                frame_path = Path(tmp) / "frame.ppm"
                config.write_text(json.dumps({
                    "seed": 4, "size": [5, 5, 5], "max_pipes": 2, "scenes": 1,
                    "mode": mode,
                }))
                with redirect_stdout(StringIO()):
                    generated.main([str(config), str(replay_path)])
                events = replay.load(replay_path)["events"]
                last = max(e["frame"] for e in events)
                with redirect_stdout(StringIO()):
                    render_main([str(replay_path), str(frame_path), "--frame", str(last),
                                 "--fov-y", "60", "--near", "1", "--far", "400",
                                 "--distance", "180", "--width", "64", "--height", "48"])
                self.assertTrue(frame_path.read_bytes().startswith(b"P6\n"))


class ShapeTests(unittest.TestCase):
    def test_only_known_shapes_and_positive_spans(self):
        events = generated.build_events(_scene(), scenes=2)
        for event in events:
            if event["kind"] != "piece":
                continue
            self.assertIn(event["shape"], replay.SHAPES)
            self.assertGreater(event["span"], 0)
            self.assertGreater(event["radius"], 0)

    def test_route_index_colors_cycle_in_stable_order(self):
        scene = _scene()
        built = scene.scene()
        colours = generated.DEFAULT_COLORS
        for index, route_obj in enumerate(built.routes):
            pieces = generated.route_pieces(
                route_obj, built.config.size,
                rgb=colours[index % len(colours)])
            self.assertEqual({tuple(p["rgb"]) for p in pieces},
                             {colours[index % len(colours)]})


def _opening_colours(events, frame):
    """The rgb triples of every piece drawn on ``frame``, in event order."""
    return [tuple(e["rgb"]) for e in events
            if e["kind"] == "piece" and e["frame"] == frame]


def _scene_boundaries(events):
    """Return ``[(open_frame, close_frame_or_None), ...]`` for each scene."""
    clears = [e["frame"] for e in events if e["kind"] == "clear"]
    frames = sorted({e["frame"] for e in events if e["kind"] == "piece"})
    bounds = []
    start = frames[0]
    for clear in clears:
        bounds.append((start, clear))
        start = min(f for f in frames if f > clear)
    bounds.append((start, None))
    return bounds


class PaletteShuffleTests(unittest.TestCase):
    """Opt-in per-scene palette permutation; everything else stays put."""

    def test_palette_seed_is_stable_distinct_and_domain_tagged(self):
        key = generated.palette_seed(5, 0)
        self.assertEqual(key, "fidelity.generated_replay.palette/v1:seed=5:scene=0")
        self.assertEqual(key, generated.palette_seed(5, 0))
        # Adjacent scenes and adjacent seeds never share a key.
        self.assertNotEqual(key, generated.palette_seed(5, 1))
        self.assertNotEqual(key, generated.palette_seed(6, 0))
        # Unpadded, labelled fields cannot alias on a digit boundary.
        self.assertNotEqual(generated.palette_seed(1, 23),
                            generated.palette_seed(12, 3))
        self.assertTrue(key.startswith(generated.PALETTE_DOMAIN.decode("ascii")))

    def test_route_colours_permutes_once_per_scene(self):
        colours = generated.DEFAULT_COLORS
        order0 = [colours.index(c) for c in
                  generated._route_colours(colours, seed=5, number=0, shuffle=True)]
        order1 = [colours.index(c) for c in
                  generated._route_colours(colours, seed=5, number=1, shuffle=True)]
        self.assertEqual(order0, [3, 2, 0, 4, 1, 5])
        self.assertEqual(order1, [2, 1, 4, 3, 5, 0])
        self.assertEqual(sorted(order0), list(range(len(colours))))
        self.assertEqual(sorted(order1), list(range(len(colours))))
        # The same scene always gets the same order, whatever the seed's other
        # scenes did, because the key depends only on (seed, scene number).
        self.assertEqual(
            generated._route_colours(colours, seed=5, number=0, shuffle=True),
            tuple(colours[index] for index in order0))
        # Different seeds give different orders for the same scene number.
        other = [colours.index(c) for c in
                 generated._route_colours(colours, seed=6, number=0, shuffle=True)]
        self.assertNotEqual(order0, other)

    def test_route_colours_without_shuffle_returns_palette_untouched(self):
        colours = generated.DEFAULT_COLORS
        self.assertIs(generated._route_colours(colours, seed=5, number=0,
                                               shuffle=False), colours)

    def test_known_seed_changes_scene_colours(self):
        events = generated.build_events(_scene(seed=5), scenes=2,
                                        shuffle_palette=True)
        first, second = _scene_boundaries(events)
        self.assertNotEqual(_opening_colours(events, first[0]),
                            _opening_colours(events, second[0]))
        # Route 0 opens scene 0 (scenes 0 and 1 both have three routes here),
        # so the first rgb of each scene is the permuted palette's entry 0.
        self.assertEqual(_opening_colours(events, first[0])[0],
                         generated.DEFAULT_COLORS[3])
        self.assertEqual(_opening_colours(events, second[0])[0],
                         generated.DEFAULT_COLORS[2])

    def test_same_seed_same_shuffled_json(self):
        first = generated.build_events(_scene(seed=3), scenes=3,
                                       shuffle_palette=True)
        second = generated.build_events(_scene(seed=3), scenes=3,
                                        shuffle_palette=True)
        self.assertEqual(json.dumps(first), json.dumps(second))

    def test_generator_counter_does_not_change_shuffled_output(self):
        reused = _scene(seed=13)
        reused.scene()
        fresh = generated.build_events(_scene(seed=13), scenes=2,
                                       shuffle_palette=True)
        used = generated.build_events(reused, scenes=2, shuffle_palette=True)
        self.assertEqual(json.dumps(fresh), json.dumps(used))

    def test_shuffled_palette_ignores_start_frame(self):
        shifted = generated.build_events(_scene(seed=5), scenes=2,
                                         shuffle_palette=True, start_frame=40)
        at_zero = generated.build_events(_scene(seed=5), scenes=2,
                                         shuffle_palette=True)
        self.assertEqual([tuple(e["rgb"]) for e in shifted if e["kind"] == "piece"],
                         [tuple(e["rgb"]) for e in at_zero if e["kind"] == "piece"])

    def test_shuffle_only_changes_rgb(self):
        default = generated.build_events(_scene(seed=5), scenes=3)
        shuffled = generated.build_events(_scene(seed=5), scenes=3,
                                          shuffle_palette=True)
        self.assertEqual(len(default), len(shuffled))

        def skeleton(events):
            return [
                (e["frame"], e["kind"]) if e["kind"] == "clear" else
                (e["frame"], e["kind"], e["shape"], tuple(e["origin"]),
                 tuple(e["forward"]), tuple(e["up"]), e["radius"], e["span"])
                for e in events
            ]

        self.assertEqual(skeleton(default), skeleton(shuffled))
        # And at least one rgb actually differs, so the test is not vacuous.
        self.assertNotEqual([tuple(e.get("rgb", ())) for e in default],
                            [tuple(e.get("rgb", ())) for e in shuffled])

    def test_shuffled_events_are_still_valid_replay(self):
        events = generated.build_events(_scene(), scenes=2, shuffle_palette=True)
        replay._validate_events(json.loads(json.dumps(events)))
        last_frame = max(e["frame"] for e in events)
        for frame in range(last_frame + 1):
            for piece in replay.pieces_at(events, frame):
                self.assertIn(tuple(piece["rgb"]),
                              {tuple(c) for c in generated.DEFAULT_COLORS})

    def test_palette_of_size_one_is_unchanged(self):
        only = [(0.25, 0.5, 0.75)]
        for seed in (0, 3, 5):
            events = generated.build_events(_scene(seed=seed), scenes=3,
                                            colors=only, shuffle_palette=True)
            self.assertEqual({tuple(e["rgb"]) for e in events
                              if e["kind"] == "piece"}, {tuple(only[0])})

    def test_invalid_option(self):
        for bad in (1, 0, "yes", None):
            with self.assertRaises(TypeError):
                generated.build_events(_scene(), scenes=1, shuffle_palette=bad)

    def test_config_omitted_matches_false_and_true_opts_in(self):
        base = {"seed": 5, "size": [6, 4, 6], "max_pipes": 3, "scenes": 2}
        omitted = generated.build_events_from_config(dict(base))
        explicit = generated.build_events_from_config({**base,
                                                       "shuffle_palette": False})
        shuffled = generated.build_events_from_config({**base,
                                                       "shuffle_palette": True})
        self.assertEqual(json.dumps(omitted), json.dumps(explicit))
        self.assertEqual(
            json.dumps(shuffled),
            json.dumps(generated.build_events(_scene(seed=5), scenes=2,
                                              shuffle_palette=True)))

    def test_config_rejects_non_boolean_shuffle_palette(self):
        base = {"seed": 5, "scenes": 1}
        for bad in ("true", 1, 0, None, [True]):
            with self.assertRaises(TypeError):
                generated.build_events_from_config({**base,
                                                    "shuffle_palette": bad})

    def test_cli_accepts_shuffle_palette(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = {"seed": 5, "size": [6, 4, 6], "max_pipes": 3, "scenes": 2}
            configs = {
                "omitted": base,
                "false": {**base, "shuffle_palette": False},
                "true": {**base, "shuffle_palette": True},
            }
            contents = {}
            for name, body in configs.items():
                config = Path(tmp) / f"{name}.json"
                output = Path(tmp) / f"{name}.json.out"
                config.write_text(json.dumps(body))
                with redirect_stdout(StringIO()):
                    self.assertEqual(
                        generated.main([str(config), str(output)]), 0)
                contents[name] = output.read_text()
            self.assertEqual(contents["omitted"], contents["false"])
            self.assertNotEqual(contents["omitted"], contents["true"])
            # The CLI output is byte-for-byte what the library writes.
            events = generated.build_events(_scene(seed=5), scenes=2,
                                            shuffle_palette=True)
            self.assertEqual(
                contents["true"],
                json.dumps({"events": [generated._framed_like(e) for e in events]},
                           separators=(",", ":")))


class CliShuffleErrorTests(unittest.TestCase):
    def test_cli_rejects_non_boolean_shuffle_palette(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "in.json"
            output = Path(tmp) / "out.json"
            config.write_text(json.dumps(
                {"seed": 5, "scenes": 1, "shuffle_palette": "yes"}))
            with redirect_stderr(StringIO()) as stderr, \
                    self.assertRaises(SystemExit) as err:
                generated.main([str(config), str(output)])
            self.assertEqual(err.exception.code, 2)
            self.assertIn("shuffle_palette", stderr.getvalue())
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
