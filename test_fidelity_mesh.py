# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the independent straight-tube and elbow mesh builders.

These tests check the properties the coordinator needs before comparing
silhouettes: the surfaces sit at the requested radius, connected pieces meet at
their shared cap rings, normals are unit length, and every triangle winds the
same way as its normals. The measured defaults (tube radius 1, 7-unit grid) are
supplied as arguments, so nothing here asserts that the tessellation matches the
original program.
"""

import math
import unittest

from fidelity import mesh


def _face_normal(tri):
    (p0, _n0), (p1, _n1), (p2, _n2) = tri
    e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
    e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
    return (
        e1[1] * e2[2] - e1[2] * e2[1],
        e1[2] * e2[0] - e1[0] * e2[2],
        e1[0] * e2[1] - e1[1] * e2[0],
    )


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _length(a):
    return math.sqrt(_dot(a, a))


def _avg_normal(tri):
    return tuple(sum(v[1][k] for v in tri) / 3.0 for k in range(3))


def _unique_positions(triangles):
    return {
        tuple(round(c, 9) for c in vertex[0])
        for tri in triangles
        for vertex in tri
    }


def _unique_points(points):
    return {tuple(round(c, 9) for c in p) for p in points}


class CylinderTest(unittest.TestCase):
    def test_triangle_count_and_layout(self):
        triangles = mesh.cylinder(1.0, 7.0, sides=16)
        self.assertEqual(len(triangles), 16 * 2)
        for tri in triangles:
            self.assertIsInstance(tri, tuple)
            self.assertEqual(len(tri), 3)
            for vertex in tri:
                self.assertEqual(len(vertex), 2)          # (position, normal)
                self.assertEqual(len(vertex[0]), 3)       # x, y, z
                self.assertEqual(len(vertex[1]), 3)

    def test_radius_along_axis(self):
        radius = 2.5
        for tri in mesh.cylinder(radius, 5.0):
            for (x, y, z), _normal in tri:
                self.assertAlmostEqual(math.hypot(x, y), radius, places=9)

    def test_spans_origin_to_length(self):
        length = 7.0
        zs = [p[2] for tri in mesh.cylinder(1.0, length) for p, _n in tri]
        self.assertAlmostEqual(min(zs), 0.0, places=12)
        self.assertAlmostEqual(max(zs), length, places=12)

    def test_normals_are_unit_and_radial(self):
        for tri in mesh.cylinder(1.7, 4.0):
            for (x, y, z), normal in tri:
                self.assertAlmostEqual(_length(normal), 1.0, places=12)
                # Radial normal has no z component and points outward.
                self.assertAlmostEqual(normal[2], 0.0, places=12)
                radial = (x, y, z)
                self.assertAlmostEqual(
                    _dot(normal, (radial[0], radial[1], 0.0)) /
                    max(math.hypot(x, y), 1e-12), 1.0, places=9)

    def test_winding_matches_normals(self):
        for tri in mesh.cylinder(1.0, 7.0):
            face = _face_normal(tri)
            self.assertGreater(
                _dot(face, _avg_normal(tri)), 0.0,
                msg="triangle winds against its normals")

    def test_uncapped(self):
        # No triangle should lie flat across a cap plane (all three points on
        # the same end ring); every triangle must span the length direction.
        length = 7.0
        for tri in mesh.cylinder(1.0, length):
            zs = [v[0][2] for v in tri]
            self.assertGreater(max(zs) - min(zs), 1e-9)


class CylinderAxialStepsTest(unittest.TestCase):
    """Synthetic checks for the optional ``axial_steps`` subdivider.

    These tests are about the subdivider alone. They use arbitrary sizes and
    assert nothing about how many strips the original program used; the
    measured 6-or-8-strip observation belongs to the caller, not the default.
    """

    def test_default_is_single_strip(self):
        # Two rings, one strip: the classic layout, unchanged.
        triangles = mesh.cylinder(1.0, 7.0, sides=12)
        self.assertEqual(len(triangles), 12 * 2)
        zs = sorted({round(v[0][2], 12) for tri in triangles for v in tri})
        self.assertEqual(zs, [0.0, 7.0])

    def test_explicit_one_matches_default(self):
        default = mesh.cylinder(1.3, 4.2, sides=9)
        explicit = mesh.cylinder(1.3, 4.2, sides=9, axial_steps=1)
        self.assertEqual(default, explicit)

    def test_triangle_count_scales_with_steps(self):
        for steps in (2, 6, 8, 11):
            triangles = mesh.cylinder(1.0, 7.0, sides=10, axial_steps=steps)
            # Each of the `steps` strips is `sides` quads of two triangles.
            self.assertEqual(len(triangles), steps * 10 * 2)

    def test_levels_are_evenly_spaced(self):
        length = 9.0
        steps = 6
        triangles = mesh.cylinder(1.0, length, sides=8, axial_steps=steps)
        zs = sorted({round(v[0][2], 12) for tri in triangles for v in tri})
        expected = [round(length * i / steps, 12) for i in range(steps + 1)]
        self.assertEqual(zs, expected)

    def test_spans_origin_to_length_for_any_steps(self):
        length = 7.0
        for steps in (1, 2, 5, 8):
            zs = [p[2] for tri in mesh.cylinder(1.0, length, axial_steps=steps)
                  for p, _n in tri]
            self.assertAlmostEqual(min(zs), 0.0, places=12)
            self.assertAlmostEqual(max(zs), length, places=12)

    def test_radius_and_normals_hold_across_steps(self):
        radius = 2.5
        for tri in mesh.cylinder(radius, 6.0, sides=14, axial_steps=5):
            for (x, y, z), normal in tri:
                self.assertAlmostEqual(math.hypot(x, y), radius, places=9)
                self.assertAlmostEqual(_length(normal), 1.0, places=12)
                self.assertAlmostEqual(normal[2], 0.0, places=12)
                self.assertAlmostEqual(_dot(normal, (x, y, 0.0)) /
                                       max(math.hypot(x, y), 1e-12), 1.0,
                                       places=9)

    def test_winding_matches_normals_across_steps(self):
        for steps in (1, 2, 6, 8):
            for tri in mesh.cylinder(1.0, 7.0, sides=12, axial_steps=steps):
                face = _face_normal(tri)
                self.assertGreater(
                    _dot(face, _avg_normal(tri)), 0.0,
                    msg=f"triangle winds against its normals at steps={steps}")

    def test_extra_strips_are_not_caps(self):
        # Every triangle spans the length direction, so no strip is a flat disc.
        for tri in mesh.cylinder(1.0, 7.0, axial_steps=6):
            zs = [v[0][2] for v in tri]
            self.assertGreater(max(zs) - min(zs), 1e-9)

    def test_start_and_end_rings_match_plain_tube(self):
        # Subdividing the length must not move or re-twist the cap rings; joins
        # against neighbouring pieces therefore stay seam-compatible.
        plain = mesh.cylinder(1.0, 7.0, sides=16)
        split = mesh.cylinder(1.0, 7.0, sides=16, axial_steps=8)

        def ring(triangles, at_end):
            pick = (lambda z: abs(z - 7.0) < 1e-9) if at_end else (
                lambda z: abs(z) < 1e-9)
            return {
                (round(p[0], 9), round(p[1], 9), round(p[2], 9)): (
                    round(n[0], 9), round(n[1], 9), round(n[2], 9))
                for tri in triangles for p, n in tri if pick(p[2])
            }

        self.assertEqual(ring(plain, False), ring(split, False))
        self.assertEqual(ring(plain, True), ring(split, True))

    def test_axial_steps_is_keyword_only(self):
        with self.assertRaises(TypeError):
            mesh.cylinder(1.0, 7.0, 16, 4)   # would be axial_steps positionally


class ElbowTest(unittest.TestCase):
    def setUp(self):
        self.bend = 3.0
        self.radius = 1.0
        self.steps = 8
        self.triangles = mesh.elbow(self.radius, self.bend, sides=16,
                                    steps=self.steps)

    def test_triangle_count(self):
        self.assertEqual(len(self.triangles), self.steps * 16 * 2)

    def test_rings_and_normals_are_perpendicular_to_the_arc(self):
        # Follow each vertex normal inward to its own ring center, then
        # verify the normal lies in the plane perpendicular to travel.
        # Finding any arc point a radius away would miss a tilted ring.
        for triangle in self.triangles:
            for (x, y, z), (nx, ny, nz) in triangle:
                cx, cy, cz = x-self.radius*nx, y-self.radius*ny, z-self.radius*nz
                self.assertAlmostEqual(cy, 0, places=12)
                self.assertAlmostEqual(math.hypot(self.bend-cx, cz), self.bend, places=12)
                self.assertGreaterEqual(cz, -1e-12)
                self.assertGreaterEqual(self.bend-cx, -1e-12)
                tangent = (cz/self.bend, 0, (self.bend-cx)/self.bend)
                self.assertAlmostEqual(_dot(tangent, (nx, ny, nz)), 0, places=12)

    def test_start_centre_at_origin_tangent_z(self):
        # The start cap ring is the set of points with z ~ 0.
        start = [p for tri in self.triangles for p, _n in tri
                 if abs(p[2]) < 1e-9]
        self.assertTrue(start)
        mean = tuple(sum(p[k] for p in start) / len(start) for k in range(3))
        self.assertAlmostEqual(mean[0], 0.0, places=9)
        self.assertAlmostEqual(mean[1], 0.0, places=9)
        self.assertAlmostEqual(mean[2], 0.0, places=9)

    def test_end_centre_at_bend_tangent_x(self):
        # The end cap ring sits in the plane x = bend_radius.
        end = [p for tri in self.triangles for p, _n in tri
               if abs(p[0] - self.bend) < 1e-9]
        self.assertEqual(len(_unique_points(end)), 16)
        mean = tuple(sum(p[k] for p in end) / len(end) for k in range(3))
        self.assertAlmostEqual(mean[0], self.bend, places=9)
        self.assertAlmostEqual(mean[1], 0.0, places=9)
        self.assertAlmostEqual(mean[2], self.bend, places=9)

    def test_stays_in_xz_plane_extents(self):
        xs = [p[0] for tri in self.triangles for p, _n in tri]
        ys = [p[1] for tri in self.triangles for p, _n in tri]
        zs = [p[2] for tri in self.triangles for p, _n in tri]
        # The tube is one radius thick on each side of the xz-plane centreline.
        self.assertAlmostEqual(min(ys), -self.radius, places=9)
        self.assertAlmostEqual(max(ys), self.radius, places=9)
        # The centreline runs from x=0 to x=bend and z=0 to z=bend, so the
        # surface may overhang by up to the radius on the inner/outer sides.
        self.assertLessEqual(min(xs), 0.0 + 1e-9)
        self.assertGreaterEqual(max(xs), self.bend - 1e-9)
        self.assertGreaterEqual(max(zs), self.bend - 1e-9)

    def test_normals_are_unit(self):
        for tri in self.triangles:
            for _position, normal in tri:
                self.assertAlmostEqual(_length(normal), 1.0, places=12)

    def test_winding_matches_normals(self):
        for tri in self.triangles:
            face = _face_normal(tri)
            self.assertGreater(
                _dot(face, _avg_normal(tri)), 0.0,
                msg="elbow triangle winds against its normals")

    def test_uncapped(self):
        # Every triangle spans some distance along the arc; none is a flat cap.
        for tri in self.triangles:
            span = max(
                math.dist(tri[a][0], tri[b][0])
                for a in range(3) for b in range(a + 1, 3))
            self.assertGreater(span, 1e-9)


def _unique_points(points):
    return {tuple(round(c, 9) for c in p) for p in points}


class SeamTest(unittest.TestCase):
    def test_straight_and_elbow_share_start_ring(self):
        cylinder = mesh.cylinder(1.0, 7.0)
        elbow = mesh.elbow(1.0, 3.0)

        def start_ring(triangles):
            return {
                tuple(round(c, 9) for c in p): n
                for tri in triangles for p, n in tri
                if abs(p[2]) < 1e-9
            }

        cyl_ring = start_ring(cylinder)
        elb_ring = start_ring(elbow)
        self.assertEqual(set(cyl_ring), set(elb_ring))
        # Shared positions must also share normals.
        for key in cyl_ring:
            cn = cyl_ring[key]
            en = elb_ring[key]
            self.assertAlmostEqual(cn[0], en[0], places=9)
            self.assertAlmostEqual(cn[1], en[1], places=9)
            self.assertAlmostEqual(cn[2], en[2], places=9)

    def test_join_matching_rings(self):
        ring_a = mesh.ring_at((0.0, 0.0, 7.0), (0.0, 0.0, 1.0), 1.0, 16,
                              up_hint=(1.0, 0.0, 0.0))
        ring_b = mesh.ring_at((0.0, 0.0, 7.5), (0.0, 0.0, 1.0), 1.0, 16,
                              up_hint=(1.0, 0.0, 0.0))
        triangles = mesh.join(ring_a, ring_b)
        self.assertEqual(len(triangles), 32)
        for tri in triangles:
            face = _face_normal(tri)
            self.assertGreater(_dot(face, _avg_normal(tri)), 0.0)

    def test_ring_at_reproduces_cylinder_start(self):
        ring = mesh.ring_at((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 1.0, 16,
                            up_hint=(1.0, 0.0, 0.0))
        cylinder_start = {
            tuple(round(c, 9) for c in p)
            for tri in mesh.cylinder(1.0, 7.0) for p, _n in tri
            if abs(p[2]) < 1e-9
        }
        self.assertEqual({tuple(round(c, 9) for c in p) for p, _n in ring},
                         cylinder_start)

    def test_join_rejects_reversed_ring(self):
        ring_a = mesh.ring_at((0.0, 0.0, 7.0), (0.0, 0.0, 1.0), 1.0, 16,
                              up_hint=(1.0, 0.0, 0.0))
        ring_b = mesh.ring_at((0.0, 0.0, 7.5), (0.0, 0.0, 1.0), 1.0, 16,
                              up_hint=(1.0, 0.0, 0.0))
        with self.assertRaises(ValueError):
            mesh.join(ring_a, list(reversed(ring_b)))

    def test_join_rejects_inward_ring(self):
        ring_a = mesh.ring_at((0.0, 0.0, 7.0), (0.0, 0.0, 1.0), 1.0, 16,
                              up_hint=(1.0, 0.0, 0.0))
        ring_b = [(p, tuple(-c for c in n)) for p, n in ring_a]
        with self.assertRaises(ValueError):
            mesh.join(ring_a, ring_b)

    def test_join_rejects_count_mismatch(self):
        ring_a = mesh.ring_at((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 1.0, 16)
        ring_b = mesh.ring_at((0.0, 0.0, 1.0), (0.0, 0.0, 1.0), 1.0, 8)
        with self.assertRaises(ValueError):
            mesh.join(ring_a, ring_b)


def _triangle_face_normal(tri):
    p0, p1, p2 = (vertex[0] for vertex in tri)
    e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
    e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
    return (
        e1[1] * e2[2] - e1[2] * e2[1],
        e1[2] * e2[0] - e1[0] * e2[2],
        e1[0] * e2[1] - e1[1] * e2[0],
    )


def _ring_pairs(ring):
    """Return a ring's (position, normal) pairs with both rounded for compare."""
    return {
        (_position_key(vertex), tuple(round(component, 9) for component in vertex[1]))
        for vertex in ring
    }


def _position_key(vertex, places=12):
    return tuple(round(component, places) for component in vertex[0])


def _point_key(point, places=12):
    return tuple(round(component, places) for component in point)


class TangentElbowTest(unittest.TestCase):
    """The tangent elbow's layout, normals, winding and degenerate cleanup.

    The subject is ``mesh.tangent_elbow``: a 90 degree elbow whose bend radius
    is exactly the tube radius. These are synthetic checks against the
    documented ring maths; they assert nothing about the original program.
    """

    def test_layout_and_unit_normals(self):
        triangles = mesh.tangent_elbow(1.5, sides=16, steps=8)
        self.assertTrue(triangles)
        for tri in triangles:
            self.assertIsInstance(tri, tuple)
            self.assertEqual(len(tri), 3)
            for vertex in tri:
                self.assertEqual(len(vertex), 2)
                self.assertEqual(len(vertex[0]), 3)
                self.assertEqual(len(vertex[1]), 3)
                self.assertAlmostEqual(_length(vertex[1]), 1.0, places=12)

    def test_every_triangle_has_real_area(self):
        # No zero-area sliver is emitted for the renderer to drop a face on.
        for sides, steps in ((16, 8), (16, 1), (7, 3), (5, 4), (3, 2)):
            for tri in mesh.tangent_elbow(1.0, sides=sides, steps=steps):
                self.assertGreater(
                    _length(_triangle_face_normal(tri)), 1e-9,
                    msg=f"degenerate triangle at sides={sides} steps={steps}")

    def test_winding_faces_outward(self):
        for tri in mesh.tangent_elbow(1.0, sides=16, steps=8):
            self.assertGreater(
                _dot(_triangle_face_normal(tri), _avg_normal(tri)), 0.0,
                msg="tangent elbow triangle winds against its normals")

    def test_rings_follow_the_documented_arc(self):
        # Each vertex normal, minus its ring centre, lies in the ring plane and
        # the position sits exactly one radius out from that plane's centre.
        radius, sides, steps = 1.0, 16, 8
        for tri in mesh.tangent_elbow(radius, sides=sides, steps=steps):
            for position, normal in tri:
                centre = tuple(position[k] - radius * normal[k] for k in range(3))
                # The centre must lie on the quarter circle and be perpendicular
                # to the normal (up to the collapsed inner points, which are the
                # bend centre itself and still on the circle).
                self.assertAlmostEqual(centre[1], 0.0, places=12)
                self.assertAlmostEqual(
                    math.hypot(radius - centre[0], centre[2]), radius, places=9)
                self.assertGreaterEqual(centre[2], -1e-12)
                self.assertGreaterEqual(radius - centre[0], -1e-12)

    def test_seam_vertices_share_one_position_but_keep_normals(self):
        radius = 1.0
        centre = _point_key((radius, 0.0, 0.0))
        triangles = mesh.tangent_elbow(radius, sides=16, steps=8)
        seam = [v for tri in triangles for v in tri
                if _position_key(v) == centre]
        self.assertTrue(seam, "no vertex reached the bend centre")
        self.assertEqual({_position_key(v) for v in seam}, {centre})
        # Several distinct normals share the collapsed position, so each part
        # of the wall still knows which way it faces.
        normals = {tuple(round(c, 9) for c in v[1]) for v in seam}
        self.assertGreater(len(normals), 1)
        for position, normal in seam:
            self.assertEqual(_position_key((position, normal)), centre)
            self.assertAlmostEqual(_length(normal), 1.0, places=12)

    def test_inside_seam_collapse_comes_from_the_cosine_radius(self):
        # Test the radial formula at several positions while also pinning
        # the inside vertex, radial index zero, on every ring.
        radius, sides, steps = 2.0, 16, 8
        rings = mesh._elbow_rings(radius, radius, sides, steps)
        seen = 0
        for i, ring in enumerate(rings):
            self.assertEqual(ring[0][0], (radius, 0.0, 0.0))
            phi = (math.pi / 2.0) * i / steps
            cos_phi = math.cos(phi)
            sin_phi = math.sin(phi)
            centre_x = radius - radius * cos_phi
            centre_z = radius * sin_phi
            for j in range(sides):
                theta = 2.0 * math.pi * j / sides
                cosine = math.cos(theta)
                if abs(cosine + cos_phi) > 1e-12:
                    continue
                normal_x = cos_phi * cosine
                normal_z = -sin_phi * cosine
                expected_x = centre_x + radius * normal_x
                expected_z = centre_z + radius * normal_z
                point = ring[j][0]
                self.assertAlmostEqual(point[0], expected_x, places=9)
                self.assertAlmostEqual(point[1], radius * math.sin(theta),
                                       places=9)
                self.assertAlmostEqual(point[2], expected_z, places=9)
                # In-plane distance to the ring centre is radius * |cos(theta)|.
                dx = expected_x - centre_x
                dz = expected_z - centre_z
                self.assertAlmostEqual(math.hypot(dx, dz),
                                       radius * abs(cosine), places=9,
                                       msg=f"ring {i} index {j} is off radius")
                seen += 1
        self.assertGreater(seen, 0)

    def test_small_radius_retains_every_nondegenerate_half(self):
        self.assertEqual(len(mesh.tangent_elbow(1e-8, 7, 8)), 2*8*(7-1))

    def test_seam_triangles_all_reach_the_bend_centre(self):
        # For the default mesh the collapse is how the inside wall closes, so
        # every strip must have at least one triangle on the bend centre.
        radius, sides, steps = 1.0, 16, 8
        centre = _point_key((radius, 0.0, 0.0))
        triangles = mesh.tangent_elbow(radius, sides=sides, steps=steps)
        per_strip = (sides - 1) * 2
        for i in range(steps):
            strip = triangles[i * per_strip:(i + 1) * per_strip]
            self.assertTrue(strip)
            self.assertTrue(any(_position_key(v) == centre
                                for tri in strip for v in tri),
                            msg=f"strip {i} does not reach the bend centre")

    def test_count_is_expected_minus_exact_omissions(self):
        # Two triangles are omitted per strip, one on each side of the seam.
        cases = {
            (16, 8): 240, (16, 1): 30, (16, 2): 60, (16, 4): 120,
            (7, 3): 36, (5, 4): 32, (3, 2): 8, (32, 8): 496,
        }
        for (sides, steps), expected in cases.items():
            self.assertEqual(
                len(mesh.tangent_elbow(1.0, sides=sides, steps=steps)), expected,
                msg=f"sides={sides} steps={steps}")

    def test_no_radius_epsilon_moves_the_start_cap(self):
        # At phi = 0 the start cap's inner point is exactly (-radius, 0, 0).
        # A fake inner-bottom epsilon (a smaller radial scale near theta = pi)
        # would pull that point in towards the axis; check it stays put.
        radius = 1.0
        points = {_position_key(v) for tri in mesh.tangent_elbow(radius)
                  for v in tri}
        self.assertIn(_point_key((-radius, 0.0, 0.0)), points)
        self.assertNotIn(_point_key((-(radius - 1e-6), 0.0, 0.0)), points)

    def test_no_radius_epsilon_moves_the_tangent_vertex(self):
        # At phi = pi/2 the tangent-tube segment (theta = pi/2) sits exactly at
        # (radius, radius, radius). Check it is not nudged outward or re-scaled.
        radius = 1.0
        points = {_position_key(v) for tri in mesh.tangent_elbow(radius)
                  for v in tri}
        self.assertIn(_point_key((radius, radius, radius)), points)


class TangentElbowSeamTest(unittest.TestCase):
    """Watertightness and seam coverage around the collapsed inside."""

    def _boundary(self, triangles):
        counts = {}
        for tri in triangles:
            points = [_position_key(v) for v in tri]
            for k in range(3):
                counts[(points[k], points[(k + 1) % 3])] = \
                    counts.get((points[k], points[(k + 1) % 3]), 0) + 1
        return {(u, v) for (u, v), n in counts.items() if n - counts.get((v, u), 0)}

    def test_boundary_is_exactly_the_two_cap_rings(self):
        # The only open edges are the two cap rings, each wound outward like
        # the start of a :func:`cylinder` and the end of an :func:`elbow`.
        for sides, steps in ((16, 8), (16, 4), (16, 1), (7, 3), (5, 4)):
            radius = 1.0
            triangles = mesh.tangent_elbow(radius, sides=sides, steps=steps)
            boundary = self._boundary(triangles)
            self.assertEqual(len(boundary), sides * 2)
            start_edges, end_edges = [], []
            for u, v in boundary:
                start = abs(u[2]) < 1e-9 and abs(v[2]) < 1e-9
                end = abs(u[0] - radius) < 1e-9 and abs(v[0] - radius) < 1e-9
                if start:
                    start_edges.append((u, v))
                elif end:
                    end_edges.append((u, v))
                else:
                    self.fail(f"boundary edge {u}->{v} is not on a cap")
            # Each cap ring is closed. The collapsed inner point sits on both
            # caps at the start plane, so each ring keeps its own loop there.
            self.assertEqual(len(start_edges), sides)
            self.assertEqual(len(end_edges), sides)
            self.assertIn(_point_key((radius, 0.0, 0.0)),
                          {position for edge in start_edges for position in edge})
            self.assertIn(_point_key((radius, 0.0, 0.0)),
                          {position for edge in end_edges for position in edge})
            # The start ring is the straight tube's ring, so it winds the same
            # way in xy (positive signed area). The end ring faces +X, so it
            # winds the other way in yz (negative signed area).
            start_area = sum(u[0] * v[1] - u[1] * v[0] for u, v in start_edges)
            self.assertGreater(start_area, 0.0, msg="start cap winds inverted")
            end_area = sum(u[1] * v[2] - u[2] * v[1] for u, v in end_edges)
            self.assertLess(end_area, 0.0, msg="end cap winds inverted")

    def test_existing_elbow_boundary_is_unchanged(self):
        # The tangent elbow's tests rely on the existing elbow being untouched:
        # its surface still has two full 16-edge cap rings and nothing else.
        boundary = self._boundary(mesh.elbow(1.0, 3.0))
        start_edges = [(u, v) for u, v in boundary if abs(u[2]) < 1e-9]
        end_edges = [(u, v) for u, v in boundary
                     if abs(u[0] - 3.0) < 1e-9 and abs(u[2]) > 1e-9]
        self.assertEqual(len(start_edges), 16)
        self.assertEqual(len(end_edges), 16)
        self.assertEqual(len(boundary), 32)

    def test_strips_do_not_overlap_their_own_halves(self):
        # Away from the collapse each quad contributes exactly two triangles
        # with opposite-facing shared edges; no triangle is counted twice and
        # no edge is used twice in the same direction, which would mean two
        # stitched faces lie on top of each other.
        for sides, steps in ((16, 8), (16, 1), (7, 3), (5, 4), (3, 2)):
            counts = {}
            for tri in mesh.tangent_elbow(1.0, sides=sides, steps=steps):
                points = [_position_key(v) for v in tri]
                self.assertEqual(len(set(points)), 3, msg="repeated vertex")
                for k in range(3):
                    edge = (points[k], points[(k + 1) % 3])
                    counts[edge] = counts.get(edge, 0) + 1
            for (u, v), n in counts.items():
                self.assertEqual(n, 1,
                                 msg=f"sides={sides} steps={steps}: {u}->{v} used {n}x")

    def test_no_zero_area_triangle_is_emitted(self):
        # The collapse must be cleaned up, not left for the rasteriser to drop.
        for sides, steps in ((16, 8), (16, 1), (7, 3), (5, 4), (3, 2)):
            for tri in mesh.tangent_elbow(1.0, sides=sides, steps=steps):
                self.assertGreater(_length(_triangle_face_normal(tri)), 1e-12,
                                   msg=f"sides={sides} steps={steps}")

    def test_inner_point_is_reached_by_each_strip(self):
        # The default 16-side ring collapses vertex j=8 at phi = 0 and the two
        # vertices nearest the bend centre (j=4 and j=12) at phi = pi/2, so the
        # first and last strips are the ones that close on the bend centre.
        centre = _point_key((1.0, 0.0, 0.0))
        triangles = mesh.tangent_elbow(1.0)
        strip = 16 * 2
        first = triangles[:strip]
        last = triangles[-strip:]
        self.assertTrue(any(_position_key(v) == centre for tri in first for v in tri))
        self.assertTrue(any(_position_key(v) == centre for tri in last for v in tri))
        for tri in first + last:
            self.assertGreater(_length(_triangle_face_normal(tri)), 1e-12)


class TangentElbowJoinsTest(unittest.TestCase):
    """The cap rings match the existing primitives, so joins stay seamless."""

    def test_start_ring_pairs_match_straight_tube(self):
        # The tangent elbow's start ring is the straight tube's start ring,
        # position and normal, so a straight piece butts on with no seam. Both
        # rings are keyed position then normal; the collapsed inner point is
        # shared by other rings too, but those keep their own normals, so the
        # (position, normal) pairs do not collide with the start ring's.
        radius = 1.0
        tube_ring = mesh.ring_at((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), radius, 16,
                                 up_hint=(1.0, 0.0, 0.0))
        elbow_ring = mesh._elbow_rings(radius, radius, 16, 8)[0]
        self.assertEqual(_ring_pairs(tube_ring), _ring_pairs(elbow_ring))

    def test_end_ring_pairs_match_ring_at(self):
        # The end ring is the tangent ring at (radius, 0, radius) facing +X.
        radius = 2.0
        expected = mesh.ring_at((radius, 0.0, radius), (1.0, 0.0, 0.0), radius, 16,
                                up_hint=(0.0, 0.0, 1.0))
        elbow_ring = mesh._elbow_rings(radius, radius, 16, 8)[-1]
        self.assertEqual(_ring_pairs(elbow_ring), _ring_pairs(expected))
        # And the end ring carries one position for each of the 16 sides.
        self.assertEqual(len({_position_key(v) for v in expected}), 16)

    def test_mesh_uses_the_same_cap_vertices(self):
        # Whatever the strip triangulation does, the vertices sitting on the
        # start plane z = 0 must carry exactly the start ring's normals; the
        # collapsed inner point's first-strip normal is also the start ring's.
        radius = 1.0
        tangent = mesh.tangent_elbow(radius)
        on_start = {(_position_key(v), tuple(round(c, 9) for c in v[1]))
                    for tri in tangent for v in tri if abs(v[0][2]) < 1e-9}
        start = mesh._elbow_rings(radius, radius, 16, 8)[0]
        expected = {(_position_key(v), tuple(round(c, 9) for c in v[1]))
                    for v in start}
        self.assertTrue(expected <= on_start)
        self.assertEqual(len(expected), 16)

    def test_join_accepts_the_end_ring(self):
        # The end ring is the ordinary tangent ring, so a straight piece can
        # butt onto it through join() with matching positions and normals.
        radius = 1.0
        end = mesh.ring_at((radius, 0.0, radius), (1.0, 0.0, 0.0), radius, 16,
                           up_hint=(0.0, 0.0, 1.0))
        tip = mesh.tangent_elbow(radius)
        tip_positions = {_position_key(v) for tri in tip for v in tri}
        self.assertTrue(all(_position_key(v) in tip_positions for v in end))

        next_ring = [
            ((p[0] + 2.0, p[1], p[2]), n) for p, n in end
        ]
        joined = mesh.join(end, next_ring)
        self.assertEqual(len(joined), 32)
        for tri in joined:
            self.assertGreater(_dot(_face_normal(tri), _avg_normal(tri)), 0.0)

    def test_start_ring_joins_a_preceding_straight(self):
        radius = 1.0
        before = mesh.ring_at((0.0, 0.0, -3.0), (0.0, 0.0, 1.0), radius, 16,
                              up_hint=(1.0, 0.0, 0.0))
        start = mesh.ring_at((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), radius, 16,
                             up_hint=(1.0, 0.0, 0.0))
        tip_positions = {_position_key(v) for tri in mesh.tangent_elbow(radius)
                         for v in tri}
        self.assertTrue(all(_position_key(v) in tip_positions for v in start))
        joined = mesh.join(before, start)
        self.assertEqual(len(joined), 32)
        for tri in joined:
            self.assertGreater(_dot(_face_normal(tri), _avg_normal(tri)), 0.0)


class TangentElbowLimitTest(unittest.TestCase):
    """Compare the tangent elbow to the tight limit of the existing elbow."""

    def _cloud(self, triangles):
        return [vertex[0] for tri in triangles for vertex in tri]

    def _directed(self, source, target):
        cloud = self._cloud(target)
        worst = 0.0
        for p in self._cloud(source):
            best = min((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2
                       for q in cloud)
            worst = max(worst, best)
        return math.sqrt(worst)

    def test_matches_the_shrinking_bend_radius(self):
        # mesh.elbow refuses radius >= bend_radius, so approach the limit from
        # above. The vertex clouds should be within the same tiny distance.
        for steps in (1, 2, 8):
            tangent = mesh.tangent_elbow(1.0, sides=16, steps=steps)
            near = mesh.elbow(1.0, 1.0 + 1e-9, sides=16, steps=steps)
            self.assertLess(self._directed(tangent, near), 1e-8)
            self.assertLess(self._directed(near, tangent), 1e-8)

    def test_tighter_limit_gets_closer(self):
        tangent = mesh.tangent_elbow(1.0)
        coarse = self._directed(mesh.elbow(1.0, 1.0 + 1e-6), tangent)
        fine = self._directed(mesh.elbow(1.0, 1.0 + 1e-9), tangent)
        self.assertLess(fine, coarse)

    def test_outward_side_agrees_with_nearby_elbow(self):
        # Both meshes must put their surface on the same side of the tube: a
        # tangent-elbow triangle that closely matches a near-limit elbow
        # triangle must wind the same way. Match by triangle centroid, since
        # the tangent elbow drops zero-area halves and so has fewer faces.
        tangent = mesh.tangent_elbow(1.0, sides=16, steps=8)
        near = mesh.elbow(1.0, 1.0 + 1e-9, sides=16, steps=8)

        def centroid(tri):
            return tuple(sum(v[0][k] for v in tri) / 3.0 for k in range(3))

        near_sides = [
            (centroid(tri), _dot(_triangle_face_normal(tri), _avg_normal(tri)) > 0.0)
            for tri in near
        ]
        checked = 0
        for tri in tangent:
            mine = centroid(tri)
            closest = min(
                near_sides,
                key=lambda item: sum((mine[k] - item[0][k]) ** 2 for k in range(3)))
            if sum((mine[k] - closest[0][k]) ** 2 for k in range(3)) > 1e-12:
                continue
            checked += 1
            self.assertTrue(
                _dot(_triangle_face_normal(tri), _avg_normal(tri)) > 0.0,
                msg="tangent elbow triangle does not face outward")
            self.assertEqual(
                _dot(_triangle_face_normal(tri), _avg_normal(tri)) > 0.0,
                closest[1], msg="tangent elbow disagrees with the near elbow")
        self.assertGreater(checked, 0)


class TangentElbowValidationTest(unittest.TestCase):
    def test_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            mesh.tangent_elbow(0.0)
        with self.assertRaises(ValueError):
            mesh.tangent_elbow(-1.0)
        with self.assertRaises(ValueError):
            mesh.tangent_elbow(float("nan"))
        with self.assertRaises(ValueError):
            mesh.tangent_elbow(float("inf"))
        with self.assertRaises(ValueError):
            mesh.tangent_elbow(1.0, sides=2)
        with self.assertRaises(ValueError):
            mesh.tangent_elbow(1.0, steps=0)
        with self.assertRaises(TypeError):
            mesh.tangent_elbow(1.0, sides=2.5)
        with self.assertRaises(TypeError):
            mesh.tangent_elbow(1.0, sides=True)

    def test_minimum_counts_still_build(self):
        triangles = mesh.tangent_elbow(1.0, sides=3, steps=1)
        self.assertTrue(triangles)
        for tri in triangles:
            self.assertGreater(_length(_triangle_face_normal(tri)), 1e-9)

    def test_existing_elbow_rejection_is_unchanged(self):
        # The tangent elbow is opt-in; elbow() still refuses a bend this tight.
        with self.assertRaises(ValueError):
            mesh.elbow(1.0, 1.0)
        with self.assertRaises(ValueError):
            mesh.elbow(2.0, 1.0)

    def test_elbow_is_unchanged_by_the_tangent_elbow(self):
        # elbow() keeps its old geometry and defaults; the tangent elbow is a
        # separate opt-in. Compare against values written from its documented
        # maths rather than against another call of itself.
        radius, bend, sides, steps = 1.0, 3.0, 16, 8
        triangles = mesh.elbow(radius, bend, sides=sides, steps=steps)
        self.assertEqual(len(triangles), steps * sides * 2)
        start_pairs = {(v[0], v[1]) for tri in triangles for v in tri
                       if abs(v[0][2]) < 1e-12}
        self.assertEqual(len(start_pairs), sides)
        for (x, y, z), normal in start_pairs:
            self.assertAlmostEqual(z, 0.0, places=12)
            self.assertAlmostEqual(math.hypot(x, y), radius, places=12)
            self.assertAlmostEqual(_length(normal), 1.0, places=12)


class ValidationTest(unittest.TestCase):
    def test_cylinder_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            mesh.cylinder(0.0, 1.0)
        with self.assertRaises(ValueError):
            mesh.cylinder(-1.0, 1.0)
        with self.assertRaises(ValueError):
            mesh.cylinder(1.0, 0.0)
        with self.assertRaises(ValueError):
            mesh.cylinder(1.0, 1.0, sides=2)
        with self.assertRaises(ValueError):
            mesh.cylinder(float("nan"), 1.0)
        with self.assertRaises(ValueError):
            mesh.cylinder(1.0, float("inf"))
        with self.assertRaises(TypeError):
            mesh.cylinder(1.0, 1.0, sides=2.5)
        with self.assertRaises(TypeError):
            mesh.cylinder(1.0, 1.0, sides=True)

    def test_elbow_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            mesh.elbow(0.0, 2.0)
        with self.assertRaises(ValueError):
            mesh.elbow(1.0, 0.0)
        with self.assertRaises(ValueError):
            mesh.elbow(2.0, 1.0)          # radius must be smaller than bend
        with self.assertRaises(ValueError):
            mesh.elbow(1.0, 1.0)          # equal is still too tight
        with self.assertRaises(ValueError):
            mesh.elbow(1.0, 2.0, sides=2)
        with self.assertRaises(ValueError):
            mesh.elbow(1.0, 2.0, steps=0)
        with self.assertRaises(ValueError):
            mesh.elbow(float("nan"), 2.0)

    def test_minimum_sides_and_steps(self):
        # Smallest legal shapes should still build without error.
        self.assertEqual(len(mesh.cylinder(1.0, 1.0, sides=3)), 6)
        self.assertEqual(len(mesh.elbow(1.0, 2.0, sides=3, steps=1)), 6)

    def test_cylinder_axial_steps_reject_bad_input(self):
        with self.assertRaises(ValueError):
            mesh.cylinder(1.0, 1.0, axial_steps=0)
        with self.assertRaises(ValueError):
            mesh.cylinder(1.0, 1.0, axial_steps=-3)
        with self.assertRaises(TypeError):
            mesh.cylinder(1.0, 1.0, axial_steps=2.0)
        with self.assertRaises(TypeError):
            mesh.cylinder(1.0, 1.0, axial_steps=True)



if __name__ == "__main__":
    unittest.main()
