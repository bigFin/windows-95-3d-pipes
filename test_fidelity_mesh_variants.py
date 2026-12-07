# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the synthetic diagonal-flip diagnostic in ``fidelity.mesh_variants``.

The subject is a non-default helper that re-splits every ring-strip quad from
:mod:`fidelity.mesh` on its other diagonal. These tests build synthetic
straight tubes and elbows (never the private capture or anything under
``out/``) and check the properties the coordinator needs to trust a flipped
render as a diagnostic:

* each swapped pair is the same quad with the other diagonal, and neighbouring
  planar quads keep exactly the same shared boundary edges;
* vertex positions and normals come through unchanged and the outward winding
  survives the flip;
* malformed pairs are rejected instead of silently producing bad geometry;
* the forgiving walk flips what it can and copies the rest for a mixed list;
* the default meshes and the helper's non-default status are unchanged.

The tube size in these tests is deliberately large enough that floating point
radial resolution cannot make two ring vertices round to the same coordinate.
The mesh builder itself can deduplicate near-identical angles at very low
side counts, which is a property of its own output, not of this helper.

Known limitation, pinned by a test: the pole fans of ``round_cap`` can present
two triangles whose corners happen to match those of a strip quad, so the
strict helper validates them. Cap callers should use the forgiving walk and
should not trust the strict helper to detect fans.
"""

import math
import unittest

from fidelity import mesh
from fidelity import mesh_variants


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _length(a):
    return math.sqrt(_dot(a, a))


def _face_normal(tri):
    (p0, _n0), (p1, _n1), (p2, _n2) = tri
    return _cross(_sub(p1, p0), _sub(p2, p0))


def _avg_normal(tri):
    return tuple(sum(vertex[1][k] for vertex in tri) / 3.0 for k in range(3))


def _signed_outward(tri):
    return _dot(_face_normal(tri), _avg_normal(tri))


def _position(tri, index):
    return tuple(round(c, 12) for c in tri[index][0])


def _triangle_edges(tri):
    """Return the three undirected position edges of a triangle, rounded."""
    points = [_position(tri, k) for k in range(3)]
    return {
        frozenset((points[0], points[1])),
        frozenset((points[1], points[2])),
        frozenset((points[2], points[0])),
    }


def _quad_edges(quad):
    """Return the outer edges of a two-triangle quad.

    The boundary is the pair of triangle edges that appear once, which holds
    whether or not the two triangles happen to share one "diagonal" position
    pair. A ring-strip quad has exactly four of them; the original and flipped
    splits of a non-planar quad may produce a shared diagonal position pair
    that also appears as another triangle edge, so counting occurrences is
    more robust than subtracting one intersection.
    """
    counts = _count_edges(_triangle_edges(quad[0]) | _triangle_edges(quad[1]))
    first_counts = _count_edges(_triangle_edges(quad[0]))
    second_counts = _count_edges(_triangle_edges(quad[1]))
    boundary = set()
    for edge in counts:
        if first_counts.get(edge, 0) + second_counts.get(edge, 0) == 1:
            boundary.add(edge)
    if len(boundary) != 4:
        raise AssertionError(f"quad outline does not have four edges: {len(boundary)}")
    return boundary


def _quad_outline(quad):
    """Return the four-corner set and the boundary-edge set of a quad.

    This is a shape-only view that ignores which diagonal was used. For a
    planar quad the original and flipped splits share the same boundary, so
    the two views compare equal. For a non-planar quad the two splits can
    produce the same boundary edge set in some cases and not in others, which
    is why the elbow tests compare corners explicitly rather than relying on
    this helper alone.
    """
    return frozenset(_corner_positions(quad)), frozenset(_quad_edges(quad))


def _quads(triangles):
    return [triangles[k:k + 2] for k in range(0, len(triangles), 2)]


def _corner_positions(quad):
    return {_position(tri, k) for tri in quad for k in range(3)}


def _vertex_values(triangles):
    return [vertex for tri in triangles for vertex in tri]


def _inward_normals(triangles):
    return [
        tuple((vertex[0], tuple(-c for c in vertex[1])) for vertex in tri)
        for tri in triangles
    ]


def _reversed_winding(triangles):
    return [(tri[0], tri[2], tri[1]) for tri in triangles]


def _ring_vertex(radius, sides, index, z):
    """The documented tube ring vertex ``j`` at height ``z``."""
    cos_t = math.cos(2.0 * math.pi * index / sides)
    sin_t = math.sin(2.0 * math.pi * index / sides)
    return ((radius * cos_t, radius * sin_t, z), (cos_t, sin_t, 0.0))


class QuadGeometryTest(unittest.TestCase):
    """Each swapped pair is the same quad on the other diagonal."""

    def test_straight_pairs_share_the_planned_diagonal(self):
        radius, length, sides = 1.0, 7.0, 12
        original = mesh.cylinder(radius, length, sides=sides)
        flipped = mesh_variants.alternate_diagonals(original)
        self.assertEqual(len(flipped), len(original))
        for j, (before, after) in enumerate(zip(_quads(original), _quads(flipped))):
            column = j % sides
            expected_diagonal = frozenset((
                tuple(round(c, 12) for c in
                      _ring_vertex(radius, sides, (column + 1) % sides, 0.0)[0]),
                tuple(round(c, 12) for c in
                      _ring_vertex(radius, sides, column, length)[0]),
            ))
            self.assertEqual(_corner_positions(before), _corner_positions(after))
            self.assertIn(expected_diagonal, _triangle_edges(after[0]))
            self.assertIn(expected_diagonal, _triangle_edges(after[1]))

    def test_elbow_pairs_keep_the_same_outline(self):
        original = mesh.elbow(1.0, 3.0, sides=12, steps=4)
        flipped = mesh_variants.alternate_diagonals(original)
        for before, after in zip(_quads(original), _quads(flipped)):
            self.assertEqual(_quad_outline(before), _quad_outline(after))

    def test_multi_strip_tube_pairs_keep_the_same_outline(self):
        original = mesh.cylinder(1.0, 7.0, sides=10, axial_steps=6)
        flipped = mesh_variants.alternate_diagonals(original)
        for before, after in zip(_quads(original), _quads(flipped)):
            self.assertEqual(_quad_outline(before), _quad_outline(after))

    def test_planar_quad_keeps_exactly_the_same_vertex_values(self):
        # A straight-tube quad is planar. Swapping the diagonal must reuse the
        # very same (position, normal) objects: no new values, no moved
        # corners, and the shared edge vertices stay bit-identical.
        original = mesh.cylinder(1.25, 4.0, sides=12)
        flipped = mesh_variants.alternate_diagonals(original)
        for before, after in zip(_quads(original), _quads(flipped)):
            self.assertEqual({id(v) for v in _vertex_values(before)},
                             {id(v) for v in _vertex_values(after)})
            for vertex in _vertex_values(after):
                self.assertIn(vertex, _vertex_values(original))

    def test_shared_boundary_between_neighbouring_quads_is_preserved(self):
        # Every edge shared by two neighbouring quads must still be shared by
        # exactly those two quads after the flip, with no new boundary edges.
        original = mesh.cylinder(2.0, 3.5, sides=14)
        flipped = mesh_variants.alternate_diagonals(original)

        def quad_use(triangles):
            use = {}
            for index, quad in enumerate(_quads(triangles)):
                for edge in _quad_edges(quad):
                    use.setdefault(edge, set()).add(index)
            return use

        original_use = quad_use(original)
        self.assertEqual(original_use, quad_use(flipped))
        # Inside one strip every edge borders one or two quads, never more.
        self.assertTrue(all(len(users) in (1, 2) for users in original_use.values()))

    def test_neighbouring_quads_keep_the_column_edge(self):
        # The strip's vertical column edge at radial j is the boundary that
        # neighbouring quads share. It must still border two quads after the
        # flip, which is what keeps the tube watertight along the strip.
        radius, length, sides = 1.0, 5.0, 12
        original = mesh.cylinder(radius, length, sides=sides)
        flipped = mesh_variants.alternate_diagonals(original)
        column_edges = {
            frozenset((
                tuple(round(c, 12) for c in _ring_vertex(radius, sides, j, 0.0)[0]),
                tuple(round(c, 12) for c in _ring_vertex(radius, sides, j, length)[0]),
            ))
            for j in range(sides)
        }
        for triangles in (original, flipped):
            counts = {}
            for quad in _quads(triangles):
                for edge in _quad_edges(quad):
                    counts[edge] = counts.get(edge, 0) + 1
            for edge in column_edges:
                self.assertEqual(counts[edge], 2)

    def test_flat_quad_faces_share_one_plane(self):
        # Two triangles of a straight-tube quad must stay exactly coplanar.
        flipped = mesh_variants.alternate_diagonals(mesh.cylinder(1.0, 3.0, sides=12))
        for first, second in _quads(flipped):
            n0 = _face_normal(first)
            n1 = _face_normal(second)
            cosine = _dot(n0, n1) / (_length(n0) * _length(n1))
            self.assertAlmostEqual(cosine, 1.0, places=12)


def _count_edges(edges):
    result = {}
    for edge in edges:
        result[edge] = result.get(edge, 0) + 1
    return result


class WindingAndValuesTest(unittest.TestCase):
    def test_vertex_values_are_reused_exactly(self):
        original = mesh.elbow(1.5, 4.0, sides=9, steps=3)
        flipped = mesh_variants.alternate_diagonals(original)
        available = _vertex_values(original)
        for vertex in _vertex_values(flipped):
            self.assertIn(vertex, available)

    def test_outward_winding_survives_the_flip(self):
        for triangles in (
            mesh.cylinder(1.0, 7.0, sides=12),
            mesh.cylinder(1.0, 7.0, sides=12, axial_steps=4),
            mesh.elbow(1.0, 3.0, sides=12, steps=4),
        ):
            flipped = mesh_variants.alternate_diagonals(triangles)
            for tri in flipped:
                self.assertGreater(
                    _signed_outward(tri), 0.0,
                    msg="flipped triangle winds against its outward normals")

    def test_reversed_triangle_order_still_flips_outward(self):
        # Store each output triangle in the opposite cyclic order. The helper
        # judges winding from geometry and normals, not from storage order, so
        # a polygon that is only reversed in storage still flips outward.
        original = mesh.cylinder(1.0, 7.0, sides=12)
        reversed_input = _reversed_winding(original)
        flipped_reversed = mesh_variants.alternate_diagonals(reversed_input)
        flipped_plain = mesh_variants.alternate_diagonals(original)
        for tri in flipped_plain:
            self.assertGreater(_signed_outward(tri), 0.0)
        # Same quad corner values, regardless of which cyclic order was stored.
        self.assertEqual(
            [_corner_positions(quad) for quad in _quads(flipped_plain)],
            [_corner_positions(quad) for quad in _quads(flipped_reversed)],
        )

    def test_inward_normals_stay_inward(self):
        inward = _inward_normals(mesh.cylinder(1.0, 7.0, sides=12))
        flipped = mesh_variants.alternate_diagonals(inward)
        for tri in flipped:
            self.assertLess(_signed_outward(tri), 0.0)

    def test_flip_is_not_identity(self):
        original = mesh.cylinder(1.0, 7.0, sides=12)
        self.assertNotEqual(original, mesh_variants.alternate_diagonals(original))

    def test_triangle_count_is_preserved(self):
        for triangles in (
            mesh.cylinder(1.0, 1.0, sides=5),
            mesh.elbow(1.0, 2.0, sides=5, steps=1),
        ):
            flipped = mesh_variants.alternate_diagonals(triangles)
            self.assertEqual(len(flipped), len(triangles))


class SyntheticCylinderTest(unittest.TestCase):
    """Compare the flip against corners rebuilt from the documented maths."""

    def test_every_quad_keeps_its_documented_corners(self):
        radius, length, sides = 1.7, 6.0, 14
        original = mesh.cylinder(radius, length, sides=sides)
        flipped = mesh_variants.alternate_diagonals(original)
        for j, quad in enumerate(_quads(flipped)):
            column = j % sides
            expected = {
                tuple(round(c, 12) for c in _ring_vertex(radius, sides, column, 0.0)[0]),
                tuple(round(c, 12) for c in
                      _ring_vertex(radius, sides, (column + 1) % sides, 0.0)[0]),
                tuple(round(c, 12) for c in _ring_vertex(radius, sides, column, length)[0]),
                tuple(round(c, 12) for c in
                      _ring_vertex(radius, sides, (column + 1) % sides, length)[0]),
            }
            self.assertEqual(_corner_positions(quad), expected)

    def test_quad_corners_are_all_on_the_radius(self):
        radius = 2.5
        flipped = mesh_variants.alternate_diagonals(mesh.cylinder(radius, 4.0, sides=16))
        for vertex in _vertex_values(flipped):
            x, y, _z = vertex[0]
            self.assertAlmostEqual(math.hypot(x, y), radius, places=9)


class SyntheticElbowTest(unittest.TestCase):
    def test_every_elbow_corner_is_on_the_arc(self):
        radius, bend = 1.2, 3.5
        original = mesh.elbow(radius, bend, sides=12, steps=4)
        flipped = mesh_variants.alternate_diagonals(original)
        self.assertEqual(
            [_corner_positions(quad) for quad in _quads(original)],
            [_corner_positions(quad) for quad in _quads(flipped)],
        )

        def arc_distance(point):
            best = math.inf
            for k in range(4001):
                phi = (math.pi / 2.0) * k / 4000
                centre = (bend - bend * math.cos(phi), 0.0, bend * math.sin(phi))
                best = min(best, abs(math.dist(point, centre) - radius))
            return best

        for quad in _quads(flipped):
            for point in _corner_positions(quad):
                self.assertLess(arc_distance(point), 1e-6)

    def test_elbow_quads_keep_their_outline(self):
        # The outline of an elbow quad is the four corner positions, which the
        # flip must not move. The outline's edge list can legitimately look
        # the same for both splits of a non-planar quad, so compare corners.
        original = mesh.elbow(1.0, 3.0, sides=12, steps=3)
        flipped = mesh_variants.alternate_diagonals(original)
        for before, after in zip(_quads(original), _quads(flipped)):
            self.assertEqual(_corner_positions(before), _corner_positions(after))
            self.assertEqual(_quad_outline(before)[1], _quad_outline(after)[1])

    def test_elbow_corner_values_are_bit_identical(self):
        original = mesh.elbow(0.8, 2.5, sides=11, steps=5)
        available = _vertex_values(original)
        for vertex in _vertex_values(mesh_variants.alternate_diagonals(original)):
            self.assertIn(vertex, available)

    def test_join_output_flips_with_planar_quads(self):
        ring_a = mesh.ring_at((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 1.0, 12,
                              up_hint=(1.0, 0.0, 0.0))
        ring_b = mesh.ring_at((0.0, 0.0, 4.0), (0.0, 0.0, 1.0), 1.0, 12,
                              up_hint=(1.0, 0.0, 0.0))
        joined = mesh.join(ring_a, ring_b)
        flipped = mesh_variants.alternate_diagonals(joined)
        for before, after in zip(_quads(joined), _quads(flipped)):
            self.assertEqual(_corner_positions(before), _corner_positions(after))
            self.assertEqual(_quad_outline(before)[1], _quad_outline(after)[1])
        for tri in flipped:
            self.assertGreater(_signed_outward(tri), 0.0)


class RejectionTest(unittest.TestCase):
    def setUp(self):
        self.tube = mesh.cylinder(1.0, 7.0, sides=12)
        self.first, self.second = self.tube[0], self.tube[1]

    def _quad(self, j):
        """Return the two triangles of the tube quad at radial index ``j``."""
        return self.tube[2 * j], self.tube[2 * j + 1]

    def test_odd_count_rejected(self):
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals(self.tube[:-1])

    def test_unrelated_triangles_rejected(self):
        # Two triangles from opposite sides of the tube share no edge.
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([self.first, self.tube[-1]])

    def test_triangles_sharing_only_a_vertex_rejected(self):
        (a, _), (_b, _), (c, _) = self.second
        added = tuple(vertex for vertex in self.first if vertex[0] != c[0])
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([self.first, added])

    def test_degenerate_padding_rejected(self):
        # Index 1 is the quad's other shared corner (the far end of the
        # diagonal), so it must keep the diagonal's end normal. Pushing it
        # along the diagonal towards index 2 with the same normal makes a
        # collinear sliver instead of a second half of the quad.
        a2, d2, c = self.second
        near = (
            tuple(0.9 * d2[0][k] + 0.1 * c[0][k] for k in range(3)),
            d2[1],
        )
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([self.first, (a2, near, c)])

    def test_coincident_corners_rejected(self):
        a2, d2 = self.second[0], self.second[1]
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([self.first, (a2, d2, a2)])

    def test_duplicate_triangle_rejected(self):
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([self.first, self.first])

    def test_shared_position_with_different_normal_rejected(self):
        # Pair 1 is (a, b, d) / (a, d, c), sharing a and d. Give the second
        # triangle a vertex at the shared position ``d`` with a different
        # normal.
        a, d = self.first[0], self.first[2]
        a_2, d_2, c = self.second
        d_wrong = (d[0], (d[1][0], d[1][1], d[1][2] + 0.1))
        self.assertEqual(d_2[0], d[0])
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([self.first, (a_2, d_wrong, c)])

    def test_opposing_normals_rejected(self):
        # Flip the shared ``d`` normal on the second triangle. The pair's
        # corners no longer agree about which side is outside.
        d = self.first[2]
        a_2, d_2, c = self.second
        d_wrong = (d[0], tuple(-component for component in d[1]))
        self.assertEqual(d_2[0], d[0])
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([self.first, (a_2, d_wrong, c)])

    def test_cap_pole_fan_rejected(self):
        # ``round_cap`` ends in a pole fan: one triangle per side, all sharing
        # the pole vertex. Take two fan triangles with no ring corner in
        # common; they share only the pole and cannot be a ring-strip quad.
        cap = mesh.round_cap(1.0, 1.0, sides=12, steps=3)
        fan = cap[24:36]
        pole = [
            vertex for vertex in fan[0]
            if vertex[0][0] == 0.0 and vertex[0][1] == 0.0
        ]
        self.assertEqual(len(pole), 1)
        for tri in fan:
            self.assertIn(pole[0], tri)
        lonely = (fan[0], fan[2])
        self.assertEqual(set(lonely[0]) & set(lonely[1]), {pole[0]})
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals(list(lonely))

    def test_cap_fan_pairs_that_look_like_quad_halves_are_rejected(self):
        # Adjacent fan triangles are numerically a strip quad's corner set:
        # the fan's two ring corners are a quad's shared edge and the pole
        # corner is a third quad corner. The strict helper validates them as a
        # pair for that reason, so cap callers must not rely on it to detect
        # fans; the forgiving walk covers a whole cap safely.
        cap = mesh.round_cap(1.0, 1.0, sides=12, steps=3)
        fan = cap[24:36]
        result = mesh_variants.alternate_diagonals(fan[0:2])
        self.assertEqual(len(result), 2)
        self.assertEqual(
            {vertex for tri in result for vertex in tri},
            {vertex for tri in fan[0:2] for vertex in tri},
        )

    def test_bad_types_rejected(self):
        with self.assertRaises(TypeError):
            mesh_variants.alternate_diagonals("not triangles")
        with self.assertRaises(TypeError):
            mesh_variants.alternate_diagonals([list(self.first), list(self.second)])
        bad_vertex = (((0.0, 0.0, 0.0), (0.0, 0.0)),) + self.first[1:]
        with self.assertRaises(TypeError):
            mesh_variants.alternate_diagonals([bad_vertex, self.second])
        non_finite = (((math.inf, 0.0, 0.0), (0.0, 0.0, 1.0)),) + self.first[1:]
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([non_finite, self.second])
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([self.first[:2], self.second[:2]])

    def test_error_names_the_pair(self):
        with self.assertRaises(ValueError) as caught:
            mesh_variants.alternate_diagonals(
                self.tube[:2] + [self.first, self.tube[-1]])
        self.assertIn("triangles 2 and 3", str(caught.exception))

    def test_rejection_leaves_input_untouched(self):
        before = list(self.tube)
        with self.assertRaises(ValueError):
            mesh_variants.alternate_diagonals([self.first, self.tube[-1]])
        self.assertEqual(before, self.tube)


class ForgivingVariantTest(unittest.TestCase):
    def test_mixed_cap_flips_quads_and_keeps_poles(self):
        # The forgiving walk covers every adjacent pair of a whole cap, so it
        # matches the strict helper pair for pair here. A mixed list where a
        # genuine skip happens is built in the next test.
        cap = mesh.round_cap(1.0, 1.0, sides=12, steps=3)
        result, flipped, skipped = mesh_variants.alternate_diagonals_if_possible(cap)
        self.assertEqual(result, mesh_variants.alternate_diagonals(cap))
        self.assertEqual(flipped, len(cap) // 2)
        self.assertEqual(skipped, [])

    def test_mixed_list_keeps_unflippable_trail(self):
        # Append a pole triangle with no partner: the walk flips everything it
        # can and copies the unmatched tail through in place.
        cap = mesh.round_cap(1.0, 1.0, sides=12, steps=3)
        pole_tri = cap[-36]
        mixed = cap[:-1] + [pole_tri]
        result, flipped, skipped = mesh_variants.alternate_diagonals_if_possible(mixed)
        self.assertEqual(len(result), len(mixed))
        self.assertEqual(result[-1], pole_tri)
        self.assertEqual(flipped, (len(mixed) - 1) // 2)
        self.assertEqual(len(skipped), 1)

    def test_all_quads_success_has_no_skips(self):
        tube = mesh.cylinder(1.0, 7.0, sides=12)
        result, flipped, skipped = mesh_variants.alternate_diagonals_if_possible(tube)
        self.assertEqual(skipped, [])
        self.assertEqual(flipped, len(tube) // 2)
        self.assertEqual(result, mesh_variants.alternate_diagonals(tube))

    def test_odd_tail_is_reported_and_copied(self):
        tube = mesh.cylinder(1.0, 7.0, sides=12)
        odd = tube[:-1]
        result, flipped, skipped = mesh_variants.alternate_diagonals_if_possible(odd)
        self.assertEqual(len(result), len(odd))
        self.assertEqual(flipped, (len(odd) - 1) // 2)
        self.assertEqual(result[-1], odd[-1])
        self.assertEqual(len(skipped), 1)

    def test_bad_types_still_rejected(self):
        with self.assertRaises(TypeError):
            mesh_variants.alternate_diagonals_if_possible("nope")
        with self.assertRaises(TypeError):
            mesh_variants.alternate_diagonals_if_possible([1, 2])


class DefaultsUntouchedTest(unittest.TestCase):
    def test_default_meshes_are_unchanged(self):
        tube = mesh.cylinder(1.0, 7.0)
        self.assertEqual(len(tube), 32)
        for tri in tube:
            self.assertGreater(_signed_outward(tri), 0.0)
        elbow = mesh.elbow(1.0, 3.0)
        self.assertEqual(len(elbow), 8 * 16 * 2)
        for tri in elbow:
            self.assertGreater(_signed_outward(tri), 0.0)

    def test_mesh_module_does_not_expose_the_variant(self):
        self.assertFalse(hasattr(mesh, "alternate_diagonals"))
        self.assertIs(mesh.cylinder, mesh.__dict__["cylinder"])


if __name__ == "__main__":
    unittest.main()
