# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for the independent replay input contract.

These tests do not touch traces, captures, or the real screensaver. They build
tiny replay files by hand, write them to a temporary directory, and check the
loader, the clear/replay rules, and the local-to-world coordinate helpers.

Run:
    python3 -m unittest test_fidelity_replay
"""

from __future__ import annotations

import json
import pathlib
import tempfile
import unittest

import fidelity.replay as replay


def piece(frame, **overrides):
    base = {
        "frame": frame,
        "kind": "piece",
        "shape": "straight",
        "origin": [0, 0, 0],
        "forward": [0, 0, 1],
        "up": [0, 1, 0],
        "radius": 0.1,
        "span": 1.0,
        "rgb": [1.0, 0.5, 0.0],
    }
    base.update(overrides)
    return base


def clear(frame):
    return {"frame": frame, "kind": "clear"}


class TempReplay:
    """Context manager that writes one JSON document to a temp file."""

    def __init__(self, document):
        self.document = document

    def __enter__(self):
        self._dir = tempfile.TemporaryDirectory()
        path = pathlib.Path(self._dir.name) / "replay.json"
        path.write_text(json.dumps(self.document), encoding="utf-8")
        return path

    def __exit__(self, *exc_info):
        self._dir.cleanup()
        return False


class LoadTests(unittest.TestCase):
    def test_valid_file_round_trips(self):
        events = [piece(0), piece(2, shape="elbow", span=0.5), clear(5)]
        with TempReplay({"events": events}) as path:
            loaded = replay.load(path)
        self.assertEqual(len(loaded["events"]), 3)
        self.assertEqual(loaded["events"][1]["shape"], "elbow")
        self.assertEqual(loaded["events"][2]["kind"], "clear")

    def test_missing_events_key(self):
        with TempReplay({"frames": []}) as path:
            with self.assertRaises(ValueError):
                replay.load(path)

    def test_unexpected_top_level_key(self):
        with TempReplay({"events": [], "version": 2}) as path:
            with self.assertRaises(ValueError):
                replay.load(path)

    def test_top_level_not_object(self):
        with TempReplay([piece(0)]) as path:
            with self.assertRaises(ValueError):
                replay.load(path)

    def test_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                replay.load(path)

    def test_missing_file_raises_oserror(self):
        with self.assertRaises(OSError):
            replay.load("/nonexistent/replay.json")


class EventValidationTests(unittest.TestCase):
    def _reject(self, event):
        with TempReplay({"events": [event]}) as path:
            with self.assertRaises(ValueError):
                replay.load(path)

    def test_negative_frame(self):
        self._reject(piece(-1))

    def test_bool_frame(self):
        self._reject(piece(True))

    def test_float_frame(self):
        self._reject(piece(0.5))

    def test_unknown_kind(self):
        self._reject({"frame": 0, "kind": "spawn"})

    def test_clear_with_extra_fields(self):
        self._reject({"frame": 0, "kind": "clear", "radius": 1})

    def test_bad_shape(self):
        self._reject(piece(0, shape="spiral"))

    def test_missing_field(self):
        event = piece(0)
        del event["span"]
        self._reject(event)

    def test_extra_field(self):
        self._reject(piece(0, colour=[1, 1, 1]))

    def test_straight_accepts_optional_axial_steps(self):
        with TempReplay({"events": [piece(0), piece(1, axial_steps=3)]}) as path:
            plain, subdivided = replay.load(path)["events"]
        self.assertNotIn("axial_steps", plain)
        self.assertEqual(subdivided["axial_steps"], 3)

    def test_axial_steps_rejects_wrong_types_and_shapes(self):
        for steps in (0, -1, True, 1.0, None):
            with self.subTest(steps=steps):
                self._reject(piece(0, axial_steps=steps))
        for shape in ("elbow", "round_cap"):
            with self.subTest(shape=shape):
                self._reject(piece(0, shape=shape, axial_steps=2))

    def test_non_cardinal_forward(self):
        self._reject(piece(0, forward=[1, 1, 0]))

    def test_diagonal_forward(self):
        self._reject(piece(0, forward=[0.7071, 0, 0.7071]))

    def test_zero_forward(self):
        self._reject(piece(0, forward=[0, 0, 0]))

    def test_parallel_forward_and_up(self):
        self._reject(piece(0, forward=[0, 0, 1], up=[0, 0, -1]))

    def test_zero_radius(self):
        self._reject(piece(0, radius=0))

    def test_negative_span(self):
        self._reject(piece(0, span=-1))

    def test_nan_radius(self):
        # json.dumps writes NaN; the loader must reject it as non-finite.
        with TempReplay({"events": [piece(0, radius=float("nan"))]}) as path:
            with self.assertRaises(ValueError):
                replay.load(path)

    def test_rgb_out_of_range(self):
        self._reject(piece(0, rgb=[1.5, 0, 0]))

    def test_wrong_vector_length(self):
        self._reject(piece(0, origin=[0, 0]))

    def test_frames_must_not_decrease(self):
        with TempReplay({"events": [piece(5), piece(3)]}) as path:
            with self.assertRaises(ValueError):
                replay.load(path)

    def test_shared_frames_allowed(self):
        with TempReplay({"events": [piece(4), piece(4)]}) as path:
            self.assertEqual(len(replay.load(path)["events"]), 2)


class PiecesAtTests(unittest.TestCase):
    def setUp(self):
        self.events = replay._validate_events(
            [
                piece(0, shape="straight", span=1.0),
                piece(3, shape="elbow", span=2.0),
                clear(10),
                piece(12, rgb=[0.0, 0.0, 1.0]),
            ]
        )

    def test_before_first_event_empty(self):
        self.assertEqual(replay.pieces_at([], 0), ())
        self.assertEqual(len(replay.pieces_at([piece_dict(0)], 0)), 1)

    def test_events_are_inclusive_of_frame(self):
        self.assertEqual(len(replay.pieces_at(self.events, 0)), 1)
        self.assertEqual(len(replay.pieces_at(self.events, 2)), 1)
        self.assertEqual(len(replay.pieces_at(self.events, 3)), 2)

    def test_clear_empties_at_its_frame(self):
        self.assertEqual(len(replay.pieces_at(self.events, 9)), 2)
        self.assertEqual(replay.pieces_at(self.events, 10), ())
        self.assertEqual(replay.pieces_at(self.events, 11), ())

    def test_piece_after_clear(self):
        active = replay.pieces_at(self.events, 12)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["rgb"], (0.0, 0.0, 1.0))

    def test_same_frame_order_preserved(self):
        events = replay._validate_events(
            [
                piece(5, span=1.0),
                piece(5, span=2.0),
                piece(5, span=3.0),
            ]
        )
        active = replay.pieces_at(events, 5)
        self.assertEqual([item["span"] for item in active], [1.0, 2.0, 3.0])

    def test_same_frame_clear_order_matters(self):
        events = replay._validate_events([piece(5), clear(5)])
        self.assertEqual(replay.pieces_at(events, 5), ())
        events = replay._validate_events([clear(5), piece(5)])
        self.assertEqual(len(replay.pieces_at(events, 5)), 1)

    def test_result_is_immutable_copy(self):
        active = replay.pieces_at(self.events, 3)
        self.assertIsInstance(active, tuple)
        active[0]["span"] = 99.0
        again = replay.pieces_at(self.events, 3)
        self.assertEqual(again[0]["span"], 1.0)

    def test_rejects_negative_frame(self):
        with self.assertRaises(ValueError):
            replay.pieces_at(self.events, -1)


def piece_dict(frame, **overrides):
    """Raw piece event (not yet validated) for direct pieces_at calls."""
    event = piece(frame, **overrides)
    return replay._validate_event(0, event)


class CoordinateTests(unittest.TestCase):
    def test_identity_frame(self):
        # forward +Z, up +Y gives right = Y x Z = +X.
        self.assertEqual(replay.rotate([0, 0, 1], [0, 1, 0], [1, 0, 0]), (1.0, 0.0, 0.0))
        self.assertEqual(replay.rotate([0, 0, 1], [0, 1, 0], [0, 1, 0]), (0.0, 1.0, 0.0))
        self.assertEqual(replay.rotate([0, 0, 1], [0, 1, 0], [0, 0, 1]), (0.0, 0.0, 1.0))

    def test_local_z_maps_to_forward(self):
        for forward, up in _cardinal_frames():
            self.assertEqual(
                replay.rotate(forward, up, [0, 0, 1]),
                tuple(float(c) for c in forward),
            )

    def test_local_y_maps_to_up(self):
        for forward, up in _cardinal_frames():
            self.assertEqual(
                replay.rotate(forward, up, [0, 1, 0]),
                tuple(float(c) for c in up),
            )

    def test_right_is_up_cross_forward(self):
        for forward, up in _cardinal_frames():
            expected = _cross(up, forward)
            self.assertEqual(
                replay.rotate(forward, up, [1, 0, 0]),
                tuple(float(c) for c in expected),
            )

    def test_to_world_adds_origin(self):
        world = replay.to_world([10, 20, 30], [1, 0, 0], [0, 0, 1], [0, 0, 2])
        self.assertEqual(world, (12.0, 20.0, 30.0))

    def test_to_world_full_frame(self):
        # forward +Y, up +Z => right = Z x Y = -X.
        result = replay.to_world([1, 2, 3], [0, 1, 0], [0, 0, 1], [1, 1, 1])
        self.assertEqual(result, (0.0, 3.0, 4.0))

    def test_straight_endpoint(self):
        event = piece_dict(0, origin=[5, 0, 0], forward=[0, 0, -1], up=[0, 1, 0], span=4.0)
        end = replay.to_world(
            event["origin"], event["forward"], event["up"], [0, 0, event["span"]]
        )
        self.assertEqual(end, (5.0, 0.0, -4.0))

    def test_handedness_signed_permutations(self):
        # A proper rotation preserves handedness: right x up == forward.
        for forward, up in _cardinal_frames():
            right = _cross(up, forward)
            self.assertEqual(_cross(right, up), forward)


def _cardinal_axes():
    axes = []
    for axis in range(3):
        for sign in (1, -1):
            vector = [0, 0, 0]
            vector[axis] = sign
            axes.append(tuple(vector))
    return axes


def _cardinal_frames():
    frames = []
    for forward in _cardinal_axes():
        for up in _cardinal_axes():
            if _dot(forward, up) == 0:
                frames.append((forward, up))
    return frames


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


if __name__ == "__main__":
    unittest.main()
