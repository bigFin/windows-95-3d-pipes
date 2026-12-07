# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the independent fidelity camera in ``fidelity/camera.py``.

Fixtures are synthetic: the numbers come from the OpenGL projection
definitions, not from any capture or reference frame.
"""

import math
import unittest

from fidelity import camera

# A 4:3 frame with a 90 degree vertical field of view. Near and far are
# plausible for a screened room viewed from 10 units back.
WIDTH, HEIGHT = 640, 480
FOV_Y = 90.0
NEAR, FAR, DISTANCE = 0.1, 100.0, 10.0

# Eye depth of the world origin when the camera sits at the default distance.
ORIGIN_EYE_DEPTH = DISTANCE


def _eye_to_clip(x, y, depth, aspect, fov_y, near, far):
    """The scalar form of the GL perspective transform for an eye-space point.

    ``depth`` is the positive eye depth, so the eye-space z is ``-depth``. The
    decode step (divide by ``w`` and then map to window depth) is left to the
    caller so the same helper covers both ``project`` and ``point_depth``.
    """
    f = 1.0 / math.tan(math.radians(fov_y) / 2.0)
    m10 = (far + near) / (near - far)
    m14 = 2.0 * far * near / (near - far)
    return f / aspect * x, f * y, m10 * -depth + m14, depth


def gl_depth(depth, near=NEAR, far=FAR):
    """GL window depth for a point ``depth`` units in front of the camera.

    Built from the matrix entries through ``_eye_to_clip`` so it shares the
    sign of the matrix path: near maps to 0 and far maps to 1, and the result
    grows with distance.
    """
    _, _, clip_z, w = _eye_to_clip(0.0, 0.0, depth, 4.0 / 3.0, FOV_Y, near, far)
    return (clip_z / w + 1.0) / 2.0


def py_perspective(x, y, z, *, width, height, fov_y, near, far, distance):
    """Independent reference projection written directly from the GL spec.

    Returns ``None`` when clipped and ``(px, py, depth)`` otherwise. This
    recomputes every step (matrix entries, clip test, divide, viewport) instead
    of calling the module, so a regression in the module is caught even if the
    test was edited at the same time.
    """
    depth = distance - z
    if depth <= 0.0:
        return None
    x_c, y_c, z_c, w = _eye_to_clip(x, y, depth, width / height,
                                    fov_y, near, far)
    if not (abs(x_c) <= w and abs(y_c) <= w and -w < z_c < w):
        return None
    ndc_x, ndc_y = x_c / w, y_c / w
    return (width * (ndc_x + 1.0) / 2.0,
            height * (1.0 - ndc_y) / 2.0,
            (z_c / w + 1.0) / 2.0)


def proj(point, **overrides):
    kwargs = dict(width=WIDTH, height=HEIGHT, fov_y=FOV_Y, near=NEAR, far=FAR,
                  distance=DISTANCE)
    kwargs.update(overrides)
    return camera.project(point, **kwargs)


class CenterTest(unittest.TestCase):
    """Points on the view axis land in the middle of the image."""

    def test_center_is_the_image_center(self):
        x, y, depth = proj((0.0, 0.0, 0.0))
        self.assertEqual((x, y), (320.0, 240.0))
        self.assertAlmostEqual(depth, gl_depth(ORIGIN_EYE_DEPTH))

    def test_center_independent_of_depth_along_axis(self):
        for eye in (0.5, 1.0, 9.5, 20.0):
            with self.subTest(eye=eye):
                x, y, _ = proj((0.0, 0.0, DISTANCE - eye))
                self.assertEqual((x, y), (320.0, 240.0))

    def test_odd_viewport_center_is_half_integer(self):
        # 5x3 pixels: continuous centre at (2.5, 1.5), the corner where four
        # pixel centres meet. No bias is introduced by rounding.
        x, y, _ = proj((0.0, 0.0, 0.0), width=5, height=3)
        self.assertEqual((x, y), (2.5, 1.5))

    def test_pixel_centre_convention(self):
        # A point one pixel right of centre and one pixel down of centre under
        # a 1:1 aspect mapping. With fov 90 and distance 10 the half-height at
        # the origin plane is DISTANCE * tan(45) = 10 units over 240 pixels,
        # so one pixel is 10 / 240 world units.
        step = ORIGIN_EYE_DEPTH * math.tan(math.radians(FOV_Y / 2)) / (HEIGHT / 2)
        x, y, _ = proj((step, -step, 0.0))
        self.assertAlmostEqual(x, 321.0)
        self.assertAlmostEqual(y, 241.0)


class AspectTest(unittest.TestCase):
    """x scales by the aspect ratio and y flips into top-down coordinates."""

    def test_y_axis_points_down(self):
        _, up, _ = proj((0.3, 1.0, 0.0))
        _, down, _ = proj((0.3, -1.0, 0.0))
        self.assertAlmostEqual(up + down, HEIGHT)
        self.assertLess(up, HEIGHT / 2)
        self.assertGreater(down, HEIGHT / 2)

    def test_x_axis_points_right(self):
        left, _, _ = proj((-1.0, 0.0, 0.0))
        right, _, _ = proj((1.0, 0.0, 0.0))
        self.assertLess(left, WIDTH / 2)
        self.assertGreater(right, WIDTH / 2)
        self.assertAlmostEqual(left + right, WIDTH)

    def test_full_height_half_fov_in_world_units(self):
        # A world offset of eye_depth * tan(fov / 2) reaches exactly the top
        # or bottom edge of the frame.
        depth = ORIGIN_EYE_DEPTH
        half_height = depth * math.tan(math.radians(FOV_Y / 2))
        top = py_perspective(0.0, half_height, 0.0, width=WIDTH, height=HEIGHT,
                             fov_y=FOV_Y, near=NEAR, far=FAR, distance=DISTANCE)
        bottom = py_perspective(0.0, -half_height, 0.0, width=WIDTH, height=HEIGHT,
                                fov_y=FOV_Y, near=NEAR, far=FAR, distance=DISTANCE)
        self.assertAlmostEqual(top[1], 0.0)
        self.assertAlmostEqual(bottom[1], HEIGHT)
        # Halfway to the top edge is the middle of the top half of the frame.
        mid = proj((0.0, half_height / 2.0, 0.0))
        self.assertAlmostEqual(mid[1], HEIGHT / 4.0)

    def test_pixel_row_maps_to_world_y(self):
        # A point one pixel above centre sits at top-down y = 239.5; the world
        # y that reaches it is the fraction of the half height left over.
        depth = ORIGIN_EYE_DEPTH
        world_y = (depth * math.tan(math.radians(FOV_Y / 2))
                   * (1.0 - 2.0 * 239.5 / HEIGHT))
        self.assertAlmostEqual(proj((0.0, world_y, 0.0))[1], 239.5)

    def test_horizontal_extent_uses_viewport_aspect(self):
        # The horizontal half extent is the vertical half extent times the
        # width / height aspect. A world point just inside that extent is kept
        # and one just outside is clipped, confirming the aspect scaling.
        depth = ORIGIN_EYE_DEPTH
        half_height = depth * math.tan(math.radians(FOV_Y / 2))
        half_width = half_height * WIDTH / HEIGHT
        inside = proj((half_width * 0.9999, 0.0, 0.0))
        self.assertIsNotNone(inside)
        self.assertLess(inside[0], WIDTH)
        self.assertGreater(inside[0], WIDTH * 0.99)
        self.assertIsNone(proj((half_width * 1.0001, 0.0, 0.0)))

    def test_square_viewport_keeps_axis_offsets_equal(self):
        # With a square viewport the aspect is 1, so equal world offsets in x
        # and y produce equal pixel offsets from the centre.
        x, y, _ = proj((1.0, 1.0, 0.0), width=100, height=100)
        self.assertAlmostEqual(x - 50.0, 50.0 - y)

    def test_doubling_both_dimensions_doubles_pixel_offsets(self):
        # Same 4:3 shape at double size: fractional position is unchanged, so
        # every pixel coordinate doubles.
        small = proj((1.0, 1.0, 0.0))
        large = proj((1.0, 1.0, 0.0), width=1280, height=960)
        self.assertAlmostEqual(large[0], small[0] * 2.0)
        self.assertAlmostEqual(large[1], small[1] * 2.0)

    def test_wider_viewport_compresses_world_x(self):
        # Holding the height fixed while doubling the width makes the visible
        # world half width at that depth double. Compare the pixel position of
        # two world points that sit just inside each frame's right edge; the
        # wider frame sees the further one.
        depth = ORIGIN_EYE_DEPTH
        half_height = depth * math.tan(math.radians(FOV_Y / 2))
        narrow_limit = half_height * 640 / 480
        wide_limit = half_height * 1280 / 480
        self.assertIsNone(proj((narrow_limit * 1.05, 0.0, 0.0),
                               width=640, height=480))
        wide = proj((narrow_limit * 1.05, 0.0, 0.0), width=1280, height=480)
        self.assertIsNotNone(wide)
        self.assertGreater(wide[0], 0.0)
        self.assertLess(wide[0], 1280.0)
        self.assertAlmostEqual(wide[0] / 1280.0,
                               (narrow_limit * 1.05) / wide_limit * 0.5 + 0.5)

    def test_vertical_fov_matches_glu_perspective(self):
        # gluPerspective uses f = 1 / tan(fov / 2) for y in NDC, so a point at
        # eye depth d and world y = d * tan(fov / 2) is on the top plane.
        depth = 37.0
        y_world = depth * math.tan(math.radians(60.0) / 2)
        _, y_pixel, _ = proj((0.0, y_world, DISTANCE - depth), fov_y=60.0)
        self.assertAlmostEqual(y_pixel, 0.0)


class DepthTest(unittest.TestCase):
    """Normalized depth follows the OpenGL perspective mapping."""

    def test_depth_interval(self):
        depths = [gl_depth(d) for d in (0.5, 1.0, NEAR * 1.0001,
                                        (NEAR + FAR) / 2, FAR * 0.9999)]
        self.assertGreaterEqual(min(depths), 0.0)
        self.assertLessEqual(max(depths), 1.0)

    def test_depth_endpoints(self):
        # GL's depth range maps the near plane to 0 and the far plane to 1;
        # both are clipped by project, but point_depth shares the formula.
        self.assertAlmostEqual(gl_depth(NEAR), 0.0)
        self.assertAlmostEqual(gl_depth(FAR), 1.0)

    def test_nearer_is_smaller(self):
        nearer = proj((0.0, 0.0, DISTANCE - 2.0))[2]
        farther = proj((0.0, 0.0, DISTANCE - 8.0))[2]
        self.assertLess(nearer, farther)

    def test_matches_independent_formula(self):
        for eye in (2.0, 5.0, 20.0, 60.0):
            with self.subTest(eye=eye):
                self.assertAlmostEqual(
                    proj((0.0, 0.0, DISTANCE - eye))[2], gl_depth(eye))
        # A point off the axis at the same depth gets the same depth.
        self.assertAlmostEqual(
            proj((2.0, -1.0, DISTANCE - 20.0))[2], gl_depth(20.0))

    def test_origin_depth_changes_with_distance(self):
        # Moving the camera back without moving the origin makes the origin
        # farther away, not nearer.
        d10 = proj((0.0, 0.0, 0.0), distance=10.0)[2]
        d20 = proj((0.0, 0.0, 0.0), distance=20.0)[2]
        self.assertGreater(d20, d10)

    def test_depth_ignores_viewport(self):
        one = proj((0.4, 0.7, -3.0))[2]
        two = proj((0.4, 0.7, -3.0), width=100, height=700)[2]
        self.assertEqual(one, two)

    def test_point_depth_without_viewport(self):
        expected = gl_depth(4.0)
        self.assertAlmostEqual(
            camera.point_depth((0.0, 0.0, DISTANCE - 4.0), near=NEAR, far=FAR,
                               distance=DISTANCE), expected)

    def test_point_depth_rejects_clipped_point(self):
        for eye in (NEAR, 0.05, FAR, 200.0):
            with self.subTest(eye=eye), self.assertRaisesRegex(ValueError, "eye depth"):
                camera.point_depth((0.0, 0.0, DISTANCE - eye), near=NEAR,
                                   far=FAR, distance=DISTANCE)

    def test_eye_depth(self):
        self.assertAlmostEqual(camera.eye_depth((0.0, 0.0, 3.0), distance=10.0), 7.0)
        self.assertAlmostEqual(camera.eye_depth((0.0, 0.0, 11.0), distance=10.0), -1.0)


class ClippingTest(unittest.TestCase):
    """Points outside the frustum are reported as None."""

    def test_behind_and_at_near_plane(self):
        for z in (DISTANCE, DISTANCE + 1.0, DISTANCE + NEAR):
            with self.subTest(z=z):
                self.assertIsNone(proj((0.0, 0.0, z)))

    def test_just_inside_near_plane(self):
        point = proj((0.0, 0.0, DISTANCE - NEAR * 1.000001))
        self.assertIsNotNone(point)
        self.assertAlmostEqual(point[2], 0.0, places=4)

    def test_at_and_past_far_plane(self):
        for eye in (FAR, FAR + 1.0):
            with self.subTest(eye=eye):
                self.assertIsNone(proj((0.0, 0.0, DISTANCE - eye)))

    def test_just_inside_far_plane(self):
        point = proj((0.0, 0.0, DISTANCE - FAR * 0.999999))
        self.assertIsNotNone(point)
        self.assertAlmostEqual(point[2], 1.0, places=4)

    def test_side_planes_use_aspect_at_each_depth(self):
        # At eye depth 10 the horizontal half extent is (4/3) * 10. Just
        # inside it is kept, one thousandth of a unit beyond it is clipped.
        half_width = DISTANCE * math.tan(math.radians(FOV_Y / 2)) * WIDTH / HEIGHT
        self.assertIsNotNone(proj((half_width * 0.9999, 0.0, 0.0)))
        self.assertIsNone(proj((half_width + 1e-3, 0.0, 0.0)))
        self.assertIsNone(proj((-half_width - 1e-3, 0.0, 0.0)))
        self.assertLess(proj((half_width * 0.9999, 0.0, 0.0))[0], WIDTH)

    def test_vertical_planes(self):
        half_height = DISTANCE * math.tan(math.radians(FOV_Y / 2))
        self.assertIsNone(proj((0.0, half_height + 1e-3, 0.0)))
        self.assertIsNone(proj((0.0, -half_height - 1e-3, 0.0)))

    def test_corner_inside_and_outside(self):
        depth = 20.0
        half_height = depth * math.tan(math.radians(FOV_Y / 2))
        half_width = half_height * WIDTH / HEIGHT
        inside = (half_width * 0.999, half_height * 0.999, DISTANCE - depth)
        outside = (half_width * 1.001, half_height * 0.999, DISTANCE - depth)
        self.assertIsNotNone(proj(inside))
        self.assertIsNone(proj(outside))


class ReferenceAgreementTest(unittest.TestCase):
    """``project`` matches a separately written spec-derived projection."""

    def test_matches_independent_reference(self):
        src = dict(width=WIDTH, height=HEIGHT, fov_y=FOV_Y, near=NEAR,
                   far=FAR, distance=DISTANCE)
        points = [
            (0.0, 0.0, 0.0), (2.0, 1.0, 0.0), (-3.0, -2.0, -4.0),
            (0.5, 0.25, 6.0), (5.0, 3.0, 8.0), (-5.0, 2.0, -9.0),
            (0.0, 0.0, DISTANCE + 1.0), (0.0, 0.0, DISTANCE - FAR),
            (0.0, 0.0, DISTANCE - NEAR),
        ]
        for point in points:
            with self.subTest(point=point):
                mine = proj(point)
                reference = py_perspective(*point, **src)
                self.assertEqual(mine is None, reference is None)
                if mine is not None:
                    for got, want in zip(mine, reference):
                        self.assertAlmostEqual(got, want)


class ProjectionMatrixTest(unittest.TestCase):
    """The column-major matrix is the GL one and agrees with ``project``."""

    def test_column_major_layout(self):
        m = camera.projection_matrix(WIDTH, HEIGHT, FOV_Y, NEAR, FAR)
        self.assertEqual(len(m), 16)
        self.assertIsInstance(m, tuple)
        f = 1.0 / math.tan(math.radians(FOV_Y) / 2)
        aspect = WIDTH / HEIGHT
        expected = [0.0] * 16
        expected[0] = f / aspect
        expected[5] = f
        expected[10] = (FAR + NEAR) / (NEAR - FAR)
        expected[11] = -1.0
        expected[14] = 2.0 * FAR * NEAR / (NEAR - FAR)
        for index, (got, want) in enumerate(zip(m, expected)):
            with self.subTest(index=index):
                self.assertAlmostEqual(got, want)

    def test_matrix_w_row_is_negative_one(self):
        # Column 3 (indices 12..15, the matrix's fourth column) is the only
        # nonzero entry in the perspective divide row.
        m = camera.projection_matrix(WIDTH, HEIGHT, FOV_Y, NEAR, FAR)
        self.assertEqual(m[3], 0.0)
        self.assertEqual(m[7], 0.0)
        self.assertEqual(m[11], -1.0)
        self.assertEqual(m[15], 0.0)

    def test_matrix_agrees_with_project(self):
        points = [
            (0.0, 0.0, 0.0),
            (1.0, -1.0, 2.0),
            (-2.5, 3.0, -5.0),
            (0.001, 0.002, 0.003),
            (4.0, -6.0, DISTANCE - 1.0),
        ]
        for point in points:
            with self.subTest(point=point):
                direct = proj(point)
                through = camera.project_via_matrix(
                    point, width=WIDTH, height=HEIGHT, fov_y=FOV_Y,
                    near=NEAR, far=FAR, distance=DISTANCE)
                self.assertEqual(direct is None, through is None)
                if direct is not None:
                    for got, want in zip(through, direct):
                        self.assertAlmostEqual(got, want)

    def test_matrix_agrees_on_clipping(self):
        # Far and near plane points must clip identically through both paths;
        # a point just behind the camera must not leak through the matrix path
        # with a positive w.
        clipped = [
            (0.0, 0.0, DISTANCE),
            (0.0, 0.0, DISTANCE + 1.0),
            (0.0, 0.0, DISTANCE - FAR),
            (100.0, 0.0, 0.0),
        ]
        for point in clipped:
            with self.subTest(point=point):
                self.assertIsNone(proj(point))
                self.assertIsNone(camera.project_via_matrix(
                    point, width=WIDTH, height=HEIGHT, fov_y=FOV_Y,
                    near=NEAR, far=FAR, distance=DISTANCE))

    def test_clip_boundary_is_strict_on_planes(self):
        # The module documents that the near and far tests are strict while
        # side planes are inclusive. Floating point means an exact side point
        # can come out either side of the comparison by one ulp, so this test
        # only states the near-plane behaviour precisely and checks a side
        # point just inside the plane is kept.
        half_height = DISTANCE * math.tan(math.radians(FOV_Y / 2))
        self.assertIsNone(proj((0.0, 0.0, DISTANCE - NEAR)))
        near_side = proj((0.0, half_height * 0.9999, 0.0))
        self.assertIsNotNone(near_side)
        self.assertGreater(near_side[1], 0.0)
        self.assertLess(near_side[1], 2.0)

    def test_half_fov_angles(self):
        half_x, half_y = camera.frustum_angles(WIDTH, HEIGHT, FOV_Y)
        self.assertAlmostEqual(half_y, math.radians(45.0))
        self.assertAlmostEqual(half_x, math.atan(math.tan(half_y) * WIDTH / HEIGHT))


class InputValidationTest(unittest.TestCase):
    """Bad arguments fail loudly instead of returning a misleading point."""

    def test_non_finite_point(self):
        for point in ((math.nan, 0.0, 0.0), (0.0, math.inf, 0.0),
                      (0.0, 0.0, -math.inf)):
            with self.subTest(point=point), self.assertRaisesRegex(ValueError, "finite"):
                proj(point)

    def test_bad_point_shape(self):
        for point in ((0.0, 0.0), (0.0, 0.0, 0.0, 0.0), None, "xyz"):
            with self.subTest(point=point), self.assertRaises((TypeError, ValueError)):
                proj(point)

    def test_frustum_arguments(self):
        cases = [
            ({"width": 0}, ValueError, "width must be positive"),
            ({"height": -1}, ValueError, "height must be positive"),
            ({"width": 640.5}, TypeError, "width must be an int"),
            ({"width": True}, TypeError, "width must be an int"),
            ({"fov_y": 0.0}, ValueError, "fov_y"),
            ({"fov_y": 180.0}, ValueError, "fov_y"),
            ({"near": 0.0}, ValueError, "near must be positive"),
            ({"far": -1.0}, ValueError, "far must be positive"),
            ({"near": 1.0, "far": 1.0}, ValueError, "greater than near"),
            ({"near": 2.0, "far": 1.0}, ValueError, "greater than near"),
            ({"distance": math.nan}, ValueError, "distance must be finite"),
        ]
        for overrides, error, message in cases:
            with self.subTest(overrides=overrides), self.assertRaisesRegex(error, message):
                proj((0.0, 0.0, 0.0), **overrides)

    def test_bool_is_not_a_number(self):
        with self.assertRaisesRegex(TypeError, "distance"):
            proj((0.0, 0.0, 0.0), distance=True)

    def test_projection_matrix_validates(self):
        with self.assertRaisesRegex(ValueError, "greater than near"):
            camera.projection_matrix(WIDTH, HEIGHT, FOV_Y, 5.0, 1.0)


if __name__ == "__main__":
    unittest.main()
