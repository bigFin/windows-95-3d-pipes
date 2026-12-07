# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic tests for the axis-aligned route to replay-piece mapper.

Every route here is hand-built, so no trace, capture, or host state is involved.
The tests pin the replay conventions (local +Z forward, +Y up, right-handed
frame), the bend trimming that makes runs meet elbows tangentially, collinear
folding, the optional start cap, and the rejected inputs.

Run:
    python3 -m unittest test_fidelity_route
"""

import math
import unittest
from itertools import pairwise

from fidelity import route
from fidelity.mesh import elbow, round_cap
from fidelity.replay import rotate, to_world

RGB = (0.2, 0.4, 0.6)
RADIUS = 0.5
BEND = 1.0


def pieces(points, **overrides):
    args = {"radius": RADIUS, "bend_radius": BEND, "rgb": RGB}
    args.update(overrides)
    return route.pipe_pieces(points, **args)


def cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def scale(a, k):
    return tuple(x * k for x in a)


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def to_local(frame, point):
    """Inverse of ``to_world`` for an orthogonal unit frame."""
    origin, forward, up = frame
    right = cross(up, forward)
    offset = sub(point, origin)
    return (dot(offset, right), dot(offset, up), dot(offset, forward))


def mean(points):
    points = list(points)
    return tuple(sum(point[axis] for point in points) / len(points) for axis in range(3))


def seams(items):
    """Yield (start, end) world points of each piece's centreline segment.

    A straight runs from ``origin`` along ``forward`` for ``span``; an elbow
    ends one bend past its corner, which the frame gives as local
    ``(span, 0, span)``.
    """
    for item in items:
        if item["shape"] == "straight":
            end = add(item["origin"], scale(item["forward"], item["span"]))
        else:
            end = to_world(item["origin"], item["forward"], item["up"],
                           (item["span"], 0.0, item["span"]))
        yield item["origin"], end


def shapes(items):
    return [item["shape"] for item in items]


def close(a, b, places=9):
    return all(math.isclose(x, y, abs_tol=10**-places) for x, y in zip(a, b))


RECORDS = {
    "kind",
    "shape",
    "origin",
    "forward",
    "up",
    "radius",
    "span",
    "rgb",
}


class ContractTest(unittest.TestCase):
    def test_piece_dictionaries_have_only_contract_fields(self):
        for item in pieces([[0, 0, 0], [3, 0, 0], [3, 0, 3]], start_cap_radius=0.6):
            self.assertEqual(set(item), RECORDS)
            self.assertEqual(item["kind"], "piece")
            # The spherical cap reports its own radius; tubes report the tube.
            expected = 0.6 if item["shape"] == "round_cap" else RADIUS
            self.assertEqual(item["radius"], expected)
            self.assertEqual(item["rgb"], RGB)
            self.assertIsInstance(item["origin"], tuple)
            self.assertIsInstance(item["forward"], tuple)
            self.assertIsInstance(item["up"], tuple)

    def test_every_piece_is_a_valid_replay_piece_event(self):
        # The replay loader normalises a dict with a frame; every piece plus a
        # frame must pass its validation, including frame/up perpendicularity.
        for index, item in enumerate(
            pieces([[0, 0, 0], [3, 0, 0], [3, 0, 3], [3, 4, 3]], start_cap_radius=0.6)
        ):
            event = dict(item, frame=0)
            event["origin"] = list(event["origin"])
            event["forward"] = list(event["forward"])
            event["up"] = list(event["up"])
            event["rgb"] = list(event["rgb"])
            self.assertEqual(len(event) - 1, len(RECORDS))
            self.assertIn(item["shape"], ("straight", "elbow", "round_cap"))
            self.assertIsInstance(event["span"], float)
            self.assertGreater(event["span"], 0.0)
            self.assertIn(index, range(8))

    def test_no_frame_field_is_added(self):
        for item in pieces([[0, 0, 0], [3, 0, 0]]):
            self.assertNotIn("frame", item)

    def test_straight_frame_matches_replay_conventions(self):
        item, = pieces([[1, 2, 3], [1, 2, 8]])
        self.assertEqual(item["shape"], "straight")
        self.assertEqual(item["origin"], (1.0, 2.0, 3.0))
        self.assertEqual(item["forward"], (0.0, 0.0, 1.0))
        self.assertAlmostEqual(dot(item["forward"], item["up"]), 0.0)
        self.assertAlmostEqual(item["span"], 5.0)
        # right = up cross forward, and (right, up, forward) is a right-handed
        # basis, matching replay.rotate.
        right = cross(item["up"], item["forward"])
        self.assertEqual(right, rotate(item["forward"], item["up"], (1, 0, 0)))
        self.assertEqual(cross(right, item["up"]), item["forward"])


class ElbowOrientationTest(unittest.TestCase):
    """Every planar right-angle turn gets the frame the real elbow mesh needs.

    ``fidelity.mesh.elbow`` builds an elbow in local space: the centreline
    starts at the origin travelling along local +Z and ends at local
    ``(bend, 0, bend)``, travelling along local +X. Replay's
    ``to_world(origin, forward, up, p)`` is ``origin + rotate(forward, up, p)``
    with ``rotate`` writing ``p = (x, y, z)`` on the basis
    ``(up cross forward, up, forward)``. So the piece frame is the one that
    sends local +Z to the incoming travel and local +X to the outgoing travel.
    """

    # (incoming, outgoing) for every planar right-angle turn in a plane.
    TURNS = (
        ((1, 0, 0), (0, 1, 0)),
        ((1, 0, 0), (0, 0, 1)),
        ((1, 0, 0), (0, -1, 0)),
        ((1, 0, 0), (0, 0, -1)),
        ((0, 0, 1), (1, 0, 0)),
        ((0, 0, -1), (-1, 0, 0)),
        ((0, -1, 0), (0, 0, -1)),
        ((-1, 0, 0), (0, 1, 0)),
        ((0, 1, 0), (1, 0, 0)),
        ((0, 0, 1), (0, 1, 0)),
        ((0, 1, 0), (0, 0, 1)),
        ((1, 0, 0), (0, 1, 0)),
    )
    LEG = 3.0

    def elbow_for(self, incoming, outgoing, bend=BEND):
        corner = scale(incoming, self.LEG)
        end = add(corner, scale(outgoing, self.LEG))
        return next(
            piece
            for piece in pieces([[0, 0, 0], list(corner), list(end)], bend_radius=bend)
            if piece["shape"] == "elbow"
        )

    @staticmethod
    def world(item, local):
        return add(item["origin"], rotate(item["forward"], item["up"], local))

    def test_up_is_incoming_cross_outgoing(self):
        for incoming, outgoing in self.TURNS:
            with self.subTest(incoming=incoming, outgoing=outgoing):
                item = self.elbow_for(incoming, outgoing)
                self.assertEqual(item["up"], cross(incoming, outgoing))

    def test_forward_is_incoming(self):
        for incoming, outgoing in self.TURNS:
            with self.subTest(incoming=incoming, outgoing=outgoing):
                item = self.elbow_for(incoming, outgoing)
                self.assertEqual(item["forward"], incoming)
                self.assertEqual(dot(item["forward"], item["up"]), 0.0)
                self.assertEqual(item["radius"], RADIUS)

    def test_frame_rotation_matches_the_mesh(self):
        # A frame is only valid when its rotation reproduces the mesh: local
        # +Z must be the incoming travel, and the rotated mesh must still end
        # one bend past the corner along the outgoing travel.
        for incoming, outgoing in self.TURNS:
            with self.subTest(incoming=incoming, outgoing=outgoing):
                item = self.elbow_for(incoming, outgoing)
                corner = scale(incoming, self.LEG)
                self.assertTrue(close(rotate(item["forward"], item["up"], (0, 0, 1)), incoming))
                self.assertTrue(close(self.world(item, (0.0, 0.0, 0.0)),
                                      add(corner, scale(incoming, -BEND))))
                self.assertTrue(close(self.world(item, (0.0, 0.0, BEND)), corner))
                self.assertTrue(close(self.world(item, (BEND, 0.0, BEND)),
                                      add(corner, scale(outgoing, BEND))))

    def test_elbow_mesh_caps_land_on_the_trim_planes(self):
        # The real mesh's start ring sits on the plane through ``origin`` and
        # its end ring on the plane through ``corner + bend * outgoing``.
        for incoming, outgoing in self.TURNS:
            with self.subTest(incoming=incoming, outgoing=outgoing):
                corner = scale(incoming, self.LEG)
                item = self.elbow_for(incoming, outgoing)
                mesh = elbow(item["radius"], item["span"])
                end_x = max(vertex[0][0] for triangle in mesh for vertex in triangle)
                start_ring = {
                    vertex
                    for triangle in mesh
                    for vertex, _normal in triangle
                    if abs(vertex[2]) < 1e-9
                }
                end_ring = {
                    vertex
                    for triangle in mesh
                    for vertex, _normal in triangle
                    if abs(vertex[0] - end_x) < 1e-9
                }
                start_centre = self.world(item, (0.0, 0.0, 0.0))
                self.assertTrue(close(start_centre, add(corner, scale(incoming, -BEND))))
                # Both cap circles a straight shares with the elbow lie in the
                # plane normal to the straights' travel, and every mesh vertex
                # of each ring is one tube radius from the ring's centre.
                start_world = [self.world(item, vertex) for vertex in start_ring]
                for point in start_world:
                    self.assertAlmostEqual(dot(point, incoming), dot(start_centre, incoming))
                end_centre = self.world(item, (BEND, 0.0, BEND))
                self.assertTrue(close(end_centre, add(corner, scale(outgoing, BEND))))
                end_world = [self.world(item, vertex) for vertex in end_ring]
                for point in end_world:
                    self.assertAlmostEqual(dot(point, outgoing), dot(end_centre, outgoing))

    def test_bend_near_the_tube_radius_is_still_a_square_turn(self):
        # Dense integration uses bend radii just above the tube radius; the
        # mesh only needs radius < bend_radius, so the route must too.
        tube, bend = 1.0, 1.00001
        corner = (3.0, 0.0, 0.0)
        item = next(
            piece
            for piece in pieces(
                [[0, 0, 0], list(corner), [3.0, 3.0, 0.0]],
                radius=tube,
                bend_radius=bend,
            )
            if piece["shape"] == "elbow"
        )
        self.assertEqual(item["forward"], (1.0, 0.0, 0.0))
        self.assertEqual(item["up"], (0.0, 0.0, 1.0))
        self.assertAlmostEqual(item["span"], bend)
        self.assertTrue(close(item["origin"], (3.0 - bend, 0.0, 0.0)))
        mesh = elbow(tube, bend)
        end_x = max(vertex[0][0] for triangle in mesh for vertex in triangle)
        end_ring = {
            vertex
            for triangle in mesh
            for vertex, _normal in triangle
            if abs(vertex[0] - end_x) < 1e-9
        }
        end_point = (3.0, bend, 0.0)
        for vertex in end_ring:
            point = add(item["origin"], rotate(item["forward"], item["up"],
                                               (vertex[0] - end_x + bend, vertex[1],
                                                vertex[2] - end_x + bend)))
            self.assertAlmostEqual(math.dist(point, end_point), tube, places=9)
            self.assertAlmostEqual(point[1], bend, places=9)

    def test_long_elbow_keeps_the_same_frame(self):
        for bend in (1.0, 2.0, 0.6):
            with self.subTest(bend=bend):
                item = self.elbow_for((1, 0, 0), (0, 0, 1), bend=bend)
                self.assertEqual(item["up"], (0.0, -1.0, 0.0))
                self.assertAlmostEqual(item["span"], bend)
                self.assertTrue(close(item["origin"], (3.0 - bend, 0.0, 0.0)))


class TrimTest(unittest.TestCase):
    def test_runs_are_trimmed_at_both_cornered_ends(self):
        items = pieces([[0, 0, 0], [3, 0, 0], [3, 0, 4]])
        self.assertEqual(shapes(items), ["straight", "elbow", "straight"])
        first, bend, last = items
        self.assertEqual(first["origin"], (0.0, 0.0, 0.0))
        self.assertAlmostEqual(first["span"], 3.0 - BEND)
        self.assertEqual(last["origin"], (3.0, 0.0, BEND))
        self.assertAlmostEqual(last["span"], 4.0 - BEND)
        self.assertEqual(bend["origin"], (3.0 - BEND, 0.0, 0.0))
        self.assertAlmostEqual(bend["span"], BEND)

    def test_straight_start_meets_elbow_start_plane(self):
        first, bend, last = pieces([[0, 0, 0], [3, 0, 0], [3, 0, 4]])
        straight_end = add(first["origin"], scale(first["forward"], first["span"]))
        self.assertTrue(close(straight_end, bend["origin"]))
        # The elbow cap planes sit one bend before the corner and one after it.
        self.assertTrue(close(bend["origin"], add((3, 0, 0), scale((1, 0, 0), -BEND))))
        self.assertTrue(close(last["origin"], add((3, 0, 0), scale((0, 0, 1), BEND))))
        # Under the elbow frame, local (bend, 0, bend) is the end cap-plane
        # centre one bend past the corner along the outgoing travel.
        elbow_end = to_world(bend["origin"], bend["forward"], bend["up"], (BEND, 0.0, BEND))
        self.assertTrue(close(elbow_end, last["origin"]))
        self.assertTrue(close(add(last["origin"], scale(last["forward"], last["span"])), (3, 0, 4)))

    def test_open_ends_keep_their_full_length(self):
        items = pieces([[0, 0, 0], [10, 0, 0]])
        (item,) = items
        self.assertEqual(item["shape"], "straight")
        self.assertAlmostEqual(item["span"], 10.0)
        self.assertEqual(item["origin"], (0.0, 0.0, 0.0))

    def test_long_route_alternates_straight_and_elbow_in_order(self):
        items = pieces([[0, 0, 0], [3, 0, 0], [3, 0, 3], [6, 0, 3]], radius=0.2, bend_radius=1.0)
        self.assertEqual(shapes(items), ["straight", "elbow", "straight", "elbow", "straight"])
        self.assertAlmostEqual(items[2]["span"], 3.0 - 2.0, places=12)
        self.assertEqual(items[2]["origin"], (3.0, 0.0, 1.0))


class CollinearTest(unittest.TestCase):
    def test_collinear_links_collapse_to_one_straight(self):
        items = pieces([[0, 0, 0], [2, 0, 0], [5, 0, 0], [5, 0, 0], [9, 0, 0]])
        self.assertEqual(shapes(items), ["straight"])
        self.assertAlmostEqual(items[0]["span"], 9.0)

    def test_collinear_run_next_to_corner_counts_full_length(self):
        items = pieces([[0, 0, 0], [2, 0, 0], [5, 0, 0], [5, 0, 2]])
        self.assertEqual(shapes(items), ["straight", "elbow", "straight"])
        self.assertAlmostEqual(items[0]["span"], 5.0 - BEND)

    def test_duplicate_nodes_are_collapsed(self):
        items = pieces([[0, 0, 0], [0, 0, 0], [4, 0, 0], [4, 0, 0]])
        self.assertEqual(shapes(items), ["straight"])
        self.assertAlmostEqual(items[0]["span"], 4.0)

    def test_collinear_links_before_many_turns_join_end_to_end(self):
        # Regression: collapsed links made the raw node index disagree with the
        # run index, so a later straight started at a node instead of one bend
        # past its corner. The route must trace every node in order.
        route_points = [[0, 0, 0], [2, 0, 0], [5, 0, 0], [5, 0, 3],
                        [8, 0, 3], [8, 4, 3], [8, 4, 7], [3, 4, 7]]
        items = pieces(route_points)
        self.assertEqual(shapes(items), ["straight", "elbow"] * 5 + ["straight"])
        self.assertEqual(len(route_points) - 1, 7)  # one collapsed link, six turns
        # The first run keeps the first node and the full folded length of its
        # two collinear links.
        self.assertTrue(close(items[0]["origin"], (0.0, 0.0, 0.0)))
        self.assertAlmostEqual(items[0]["span"], 5.0 - BEND)
        # Every piece ends exactly where the next one starts: no gap, no overlap.
        for (_start, end), (next_start, _end) in pairwise(seams(items)):
            self.assertTrue(close(end, next_start), (end, next_start))
        # Each straight covers one folded leg between its two corner planes.
        folded = [(5.0, (1.0, 0.0, 0.0)), (3.0, (0.0, 0.0, 1.0)),
                  (3.0, (1.0, 0.0, 0.0)), (4.0, (0.0, 1.0, 0.0)),
                  (4.0, (0.0, 0.0, 1.0)), (5.0, (-1.0, 0.0, 0.0))]
        straights = [item for item in items if item["shape"] == "straight"]
        self.assertEqual(len(straights), len(folded))
        for index, (item, (length, direction)) in enumerate(zip(straights, folded)):
            start_trim = 0.0 if index == 0 else BEND
            end_trim = 0.0 if index == len(folded) - 1 else BEND
            self.assertAlmostEqual(item["span"], length - start_trim - end_trim, places=9)
            self.assertEqual(item["forward"], direction)
        # The first node stays put and the last straight ends on the last node.
        self.assertTrue(close(to_world(items[0]["origin"], items[0]["forward"], items[0]["up"],
                                       (0.0, 0.0, 0.0)), (0.0, 0.0, 0.0)))
        last = items[-1]
        self.assertTrue(close(add(last["origin"], scale(last["forward"], last["span"])),
                              (3.0, 4.0, 7.0)))

    def test_collinear_middle_leg_between_two_turns_joins_both(self):
        items = pieces([[0, 0, 0], [3, 0, 0], [3, 0, 2], [3, 0, 5], [6, 0, 5]])
        self.assertEqual(shapes(items), ["straight", "elbow", "straight", "elbow", "straight"])
        first, bend_a, middle, bend_b, last = items
        self.assertAlmostEqual(first["span"], 3.0 - BEND)
        self.assertTrue(close(add(first["origin"], scale(first["forward"], first["span"])),
                              bend_a["origin"]))
        self.assertEqual(middle["origin"], (3.0, 0.0, BEND))
        self.assertAlmostEqual(middle["span"], 5.0 - 2.0 * BEND)
        self.assertTrue(close(to_world(bend_a["origin"], bend_a["forward"], bend_a["up"],
                                       (BEND, 0.0, BEND)), middle["origin"]))
        corner_b = to_world(middle["origin"], middle["forward"], middle["up"],
                            (0.0, 0.0, middle["span"]))
        self.assertTrue(close(corner_b, (3.0, 0.0, 4.0)))
        self.assertTrue(close(add(middle["origin"], scale(middle["forward"], middle["span"])),
                              bend_b["origin"]))
        self.assertTrue(close(to_world(bend_b["origin"], bend_b["forward"], bend_b["up"],
                                       (BEND, 0.0, BEND)), last["origin"]))
        self.assertTrue(close(last["origin"], (4.0, 0.0, 5.0)))

    def test_closed_loop_draws_a_ring_of_turns(self):
        square = [[0, 0, 0], [3, 0, 0], [3, 0, 3], [0, 0, 3], [0, 0, 0]]
        items = pieces(square)
        self.assertEqual(shapes(items), ["straight", "elbow"] * 3 + ["straight"])
        for item in items:
            self.assertEqual(item["shape"] in ("straight", "elbow"), True)
        # The closing link runs along -Z, so it is trimmed at both ends: one
        # bend past the previous corner and one bend before the first node.
        last = items[-1]
        self.assertEqual(last["forward"], (0.0, 0.0, -1.0))
        self.assertEqual(last["origin"], (0.0, 0.0, 2.0 * BEND))
        self.assertAlmostEqual(last["span"], 3.0 - BEND)


class StartCapTest(unittest.TestCase):
    def test_cap_is_first_and_centred_on_first_node(self):
        items = pieces([[1, 2, 3], [1, 2, 9]], start_cap_radius=0.8)
        self.assertEqual(shapes(items), ["round_cap", "straight"])
        cap = items[0]
        self.assertEqual(cap["origin"], (1.0, 2.0, 3.0))
        self.assertAlmostEqual(cap["span"], 0.8)
        self.assertEqual(cap["forward"], (0.0, 0.0, 1.0))
        self.assertAlmostEqual(dot(cap["forward"], cap["up"]), 0.0)

    def test_open_start_by_default(self):
        self.assertEqual(shapes(pieces([[0, 0, 0], [5, 0, 0]])), ["straight"])

    def test_zero_cap_radius_means_open(self):
        self.assertEqual(shapes(pieces([[0, 0, 0], [5, 0, 0]], start_cap_radius=0)), ["straight"])

    def test_cap_follows_first_link_direction(self):
        cap = pieces([[0, 0, 0], [0, -4, 0]], start_cap_radius=0.6)[0]
        self.assertEqual(cap["forward"], (0.0, -1.0, 0.0))

    def test_cap_is_spherical_when_radius_differs_from_tube(self):
        # RADIUS is 0.5 and the cap is 0.8, so a tube-radius cap would be an
        # ellipsoid. Both the radial and the axial extent must be the cap.
        items = pieces([[0, 0, 0], [3, 0, 0], [3, 0, 3]], radius=0.5, start_cap_radius=0.8)
        cap, first, bend, last = items
        self.assertEqual(cap["shape"], "round_cap")
        self.assertAlmostEqual(cap["radius"], 0.8)
        self.assertAlmostEqual(cap["span"], 0.8)
        self.assertEqual(cap["origin"], (0.0, 0.0, 0.0))
        # Every other piece keeps the independent tube radius.
        for item in (first, bend, last):
            self.assertAlmostEqual(item["radius"], 0.5)
        # The cap mesh is a sphere of radius 0.8: radial and axial extents match.
        mesh = round_cap(cap["radius"], cap["span"])
        flat = [vertex for triangle in mesh for vertex, _normal in triangle]
        radial = max(math.hypot(vertex[0], vertex[1]) for vertex in flat)
        axial = max(abs(vertex[2]) for vertex in flat)
        self.assertAlmostEqual(radial, 0.8, places=9)
        self.assertAlmostEqual(axial, 0.8, places=9)
        self.assertAlmostEqual(radial, axial, places=9)
        # The cap's radial reach differs from the tube's, as it must.
        self.assertGreater(radial, 0.5)


class SevereErrorTest(unittest.TestCase):
    def assertRejected(self, points, **overrides):
        with self.assertRaises(ValueError):
            pieces(points, **overrides)

    def assertTypeRejected(self, points, **overrides):
        with self.assertRaises(TypeError):
            pieces(points, **overrides)

    def test_single_node(self):
        self.assertRejected([[0, 0, 0]])

    def test_zero_length_route(self):
        self.assertRejected([[1, 1, 1], [1, 1, 1]])

    def test_empty_route(self):
        self.assertRejected([])

    def test_diagonal_step(self):
        self.assertRejected([[0, 0, 0], [1, 1, 0]])

    def test_diagonal_step_after_straight(self):
        self.assertRejected([[0, 0, 0], [3, 0, 0], [3, 1, 1]])

    def test_immediate_backtrack(self):
        self.assertRejected([[0, 0, 0], [3, 0, 0], [3, 0, 0], [0, 0, 0]])

    def test_run_too_short_for_two_bend_trims(self):
        self.assertRejected([[0, 0, 0], [5, 0, 0], [5, 0, 1.5], [8, 0, 1.5]])

    def test_leg_shorter_than_one_bend(self):
        self.assertRejected([[0, 0, 0], [0.5, 0, 0], [0.5, 0, 3]])

    def test_radius_not_positive(self):
        self.assertRejected([[0, 0, 0], [3, 0, 0]], radius=0)
        self.assertRejected([[0, 0, 0], [3, 0, 0]], radius=-0.5)

    def test_radius_not_smaller_than_bend(self):
        # mesh.elbow rejects radius >= bend_radius; the route matches it.
        self.assertRejected([[0, 0, 0], [3, 0, 0], [3, 0, 3]], radius=1.0, bend_radius=1.0)
        self.assertRejected([[0, 0, 0], [3, 0, 0], [3, 0, 3]], radius=1.01, bend_radius=1.0)

    def test_radius_just_below_bend_is_accepted(self):
        items = pieces([[0, 0, 0], [3, 0, 0], [3, 0, 3]], radius=1.0, bend_radius=1.00001)
        self.assertEqual(shapes(items), ["straight", "elbow", "straight"])

    def test_bend_radius_not_positive(self):
        self.assertRejected([[0, 0, 0], [3, 0, 0]], bend_radius=0)

    def test_rgb_out_of_range(self):
        self.assertRejected([[0, 0, 0], [3, 0, 0]], rgb=[1.2, 0.0, 0.0])
        self.assertRejected([[0, 0, 0], [3, 0, 0]], rgb=[0.0, -0.1, 0.0])

    def test_rgb_wrong_shape_or_type(self):
        self.assertRejected([[0, 0, 0], [3, 0, 0]], rgb=[0.0, 0.5])
        self.assertTypeRejected([[0, 0, 0], [3, 0, 0]], rgb="rgb")
        self.assertTypeRejected([[0, 0, 0], [3, 0, 0]], rgb=[0.0, True, 0.0])

    def test_cap_radius_not_larger_than_tube(self):
        self.assertRejected([[0, 0, 0], [3, 0, 0]], start_cap_radius=0.5)
        self.assertRejected([[0, 0, 0], [3, 0, 0]], start_cap_radius=-1)

    def test_non_finite_coordinates(self):
        self.assertRejected([[0, 0, 0], [math.inf, 0, 0]])
        self.assertRejected([[0, 0, 0], [math.nan, 0, 0]])

    def test_wrong_type_coordinates(self):
        self.assertTypeRejected([[0, 0, 0], [3, 0, 0]], radius=True)
        self.assertTypeRejected([[0, 0, 0], ["3", 0, 0]])
        self.assertTypeRejected([[0, 0, 0], [3, 0, True]])
        self.assertTypeRejected([[0, 0, 0], 5])

    def test_wrong_length_coordinate(self):
        self.assertRejected([[0, 0, 0], [3, 0]])

    def test_non_iterable_points(self):
        self.assertTypeRejected(None)
        self.assertTypeRejected("0003000")


if __name__ == "__main__":
    unittest.main()
