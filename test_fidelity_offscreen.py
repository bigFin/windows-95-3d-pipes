# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the offscreen fixed-function GL renderer in :mod:`fidelity.offscreen`.

The tests build small synthetic scenes and check properties the original
Windows 95 Pipes screensaver care about: the image is not blank, world up maps
to image up, a near triangle hides a far one where they overlap, and the same
inputs produce the same bytes. When no offscreen software GL path is available
the rendering tests are skipped with the paths that were tried, so the module
still imports and its input validation is checked everywhere.
"""

import math
import os
import unittest
from unittest.mock import patch

from fidelity import offscreen
from fidelity.fixtures import IDENTITY_CAMERA_DISTANCE, NEAR_PROJECTION
from fidelity.fixtures import pixel as _pixel
from fidelity.fixtures import quad as _quad
from fidelity.fixtures import quad_with_normal as _quad_with_normal


def _render_or_skip(self, *args, **kwargs):
    try:
        return offscreen.render(*args, **kwargs)
    except offscreen.NoGLPath as error:
        self.skipTest(f"no offscreen software GL path available: {error}")


def setUpModule():
    """Open the shared GL context before any render so the first call is clean.

    The renderer caches one process-wide context and allocates a new framebuffer
    per call. Opening it here keeps the first render off the cold-start path and
    lets every class below start from a healthy context.
    """
    try:
        offscreen._Session.get()
    except offscreen.NoGLPath:
        pass


class DriverEnvironmentTest(unittest.TestCase):
    def test_nix_driver_path_is_only_defaulted_when_available(self):
        for available in (False, True):
            with self.subTest(available=available), patch.dict(os.environ, {}, clear=True):
                with patch.object(
                    offscreen.os.path, "isdir",
                    side_effect=lambda path: available and path == offscreen._DRI_PATH,
                ):
                    offscreen._prepare_environment()

                if available:
                    self.assertEqual(os.environ["LIBGL_DRIVERS_PATH"], offscreen._DRI_PATH)
                else:
                    self.assertNotIn("LIBGL_DRIVERS_PATH", os.environ)

    def test_caller_driver_path_is_preserved(self):
        for available in (False, True):
            for override in ("/caller/dri", ""):
                with self.subTest(available=available, override=override), patch.dict(
                    os.environ, {"LIBGL_DRIVERS_PATH": override}, clear=True,
                ):
                    with patch.object(
                        offscreen.os.path, "isdir",
                        side_effect=lambda path: available and path == offscreen._DRI_PATH,
                    ):
                        offscreen._prepare_environment()

                    self.assertEqual(os.environ["LIBGL_DRIVERS_PATH"], override)


class InputValidationTest(unittest.TestCase):
    """Shape and type errors are raised before any GL work is attempted."""

    def test_projection_must_have_sixteen_values(self):
        with self.assertRaisesRegex(ValueError, "16 values"):
            offscreen.render(4, 4, [0.0] * 15, 0.0, [])

    def test_size_must_be_positive_int(self):
        with self.assertRaises(ValueError):
            offscreen.render(0, 4, NEAR_PROJECTION, 0.0, [])
        with self.assertRaises(TypeError):
            offscreen.render(True, 4, NEAR_PROJECTION, 0.0, [])

    def test_colour_needs_three_values(self):
        with self.assertRaisesRegex(ValueError, "3 values"):
            offscreen.render(4, 4, NEAR_PROJECTION, 0.0, [([], (1.0, 0.0))])

    def test_triangle_needs_three_vertices(self):
        two_vertices = _quad(0, 0, 1, 1, -1.0)[0][:2]
        with self.assertRaisesRegex(ValueError, "3 vertices"):
            offscreen.render(4, 4, NEAR_PROJECTION, 0.0,
                             [([two_vertices], (1, 1, 1))])

    def test_non_finite_projection_rejected(self):
        bad = list(NEAR_PROJECTION)
        bad[0] = float("nan")
        with self.assertRaisesRegex(ValueError, "non-finite"):
            offscreen.render(4, 4, bad, 0.0, [])


class RendererTest(unittest.TestCase):
    def test_renderer_is_software_and_repeatable(self):
        draws = [(_quad(-1.0, -1.0, 1.0, 1.0, -1.0), (1.0, 0.0, 0.0))]
        first, renderer = _render_or_skip(
            self, 32, 24, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, draws
        )
        second, renderer_again = _render_or_skip(
            self, 32, 24, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, draws
        )
        self.assertEqual(len(first), 32 * 24 * 3)
        self.assertEqual(first, second, "same inputs must give the same bytes")
        self.assertEqual(renderer, renderer_again)
        # The chosen path is Mesa's software rasteriser, not a GPU driver.
        self.assertIn("llvmpipe", renderer.lower())

    def test_empty_draws_give_black_frame(self):
        rgb, _renderer = _render_or_skip(
            self, 8, 8, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, []
        )
        self.assertEqual(rgb, b"\0" * (8 * 8 * 3))

    def test_nonblank_correctly_oriented_output(self):
        # A quad in the upper half of the world (-2..2 in y) must land in the
        # upper (small row index) half of a top-down image.
        draws = [(_quad(-1.5, 0.5, 1.5, 1.5, -1.0), (1.0, 0.0, 0.0))]
        width, height = 32, 32
        rgb, _renderer = _render_or_skip(
            self, width, height, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, draws
        )
        self.assertNotEqual(rgb, b"\0" * (width * height * 3))
        top_center = _pixel(rgb, width, width // 2, height // 4)
        bottom_center = _pixel(rgb, width, width // 2, 3 * height // 4)
        self.assertEqual(top_center, (255, 0, 0), "filled region is fully red")
        self.assertEqual(bottom_center, (0, 0, 0), "empty region stays black")

    def test_directional_light_changes_pixels_without_changing_geometry(self):
        draws = [(_quad(-1, -1, 1, 1, -1), (1.0, 0.0, 0.0))]
        args = (16, 16, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, draws)
        unlit, _ = _render_or_skip(self, *args)
        facing, _ = _render_or_skip(self, *args, light_direction=(0, 0, 5))
        away, _ = _render_or_skip(self, *args, light_direction=(0, 0, -1))
        self.assertTrue(any(unlit))
        self.assertEqual(unlit, facing)
        self.assertFalse(any(away))
        self.assertEqual(_render_or_skip(self, *args)[0], unlit)
        with self.assertRaises(ValueError):
            offscreen.render(*args, light_direction=(0, 0, 0))

    def test_overlap_depth_near_hides_far(self):
        width, height = 32, 32
        # Same quad footprint at two depths; the near (smaller z) one wins.
        near, far = -0.5, -1.5  # nearer means more negative eye z
        ordered = [
            (_quad(-1.0, -1.0, 1.0, 1.0, far), (0.0, 1.0, 0.0)),
            (_quad(-1.0, -1.0, 1.0, 1.0, near), (0.0, 0.0, 1.0)),
        ]
        rgb, _renderer = _render_or_skip(
            self, width, height, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, ordered
        )
        self.assertEqual(_pixel(rgb, width, width // 2, height // 2),
                         (0, 0, 255), "near blue quad must cover the far green one")
        # Draw order must not change the result when depth testing decides.
        reversed_order = list(reversed(ordered))
        rgb2, _renderer = _render_or_skip(
            self, width, height, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            reversed_order,
        )
        self.assertEqual(rgb, rgb2, "depth test must be independent of draw order")

    def test_distance_moves_camera_along_z(self):
        # A quad at world z=-1 with distance 0 has eye z=-1 and is visible. The
        # same world z=-1 with distance 2 has eye z=-3, beyond the far plane,
        # and must disappear; that proves distance slides the eye along z.
        draws = [(_quad(-1.0, -1.0, 1.0, 1.0, -1.0), (0.5, 0.5, 0.5))]
        width, height = 16, 16
        visible, _renderer = _render_or_skip(
            self, width, height, NEAR_PROJECTION, 0.0, draws
        )
        clipped, _renderer = _render_or_skip(
            self, width, height, NEAR_PROJECTION, 2.0, draws
        )
        self.assertEqual(_pixel(visible, width, width // 2, height // 2),
                         (128, 128, 128))
        self.assertEqual(clipped, b"\0" * (width * height * 3))

    def test_backface_is_culled(self):
        # Reversed winding faces away from the camera and is culled, so the frame
        # stays black even though the triangles overlap the view.
        ccw = _quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        back = [tuple(reversed(triangle)) for triangle in ccw]
        width, height = 16, 16
        rgb, _renderer = _render_or_skip(
            self, width, height, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(back, (1.0, 1.0, 1.0))],
        )
        self.assertEqual(rgb, b"\0" * (width * height * 3))


# A translucent-looking dark grey base makes it easy to tell diffuse scaling and
# the white specular term apart in the byte output.
MATERIAL_QUAD_DEPTH = -1.0
MATERIAL_LIGHT_HEAD_ON = (0.0, 0.0, 1.0)  # points out of the screen, like +Z
MATERIAL_LIGHT_AWAY = (0.0, 0.0, -1.0)    # points into the screen, facing -Z
MATERIAL_NORMAL_FRONT = (0.0, 0.0, 1.0)   # surface normal facing the viewer


def _material_frame(self, material, light, normal=(0.0, 0.0, 1.0),
                     rgb=(1.0, 0.0, 0.0)):
    draws = [(_quad_with_normal(-1.0, -1.0, 1.0, 1.0, MATERIAL_QUAD_DEPTH, *normal), rgb)]
    return _render_or_skip(
        self, 16, 16, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, draws,
        light_direction=light, material=material,
    )[0]


def _centre(rgb):
    return _pixel(rgb, 16, 8, 8)


def _expected(base, diffuse, highlight=0.0):
    """Byte triple for a linear colour under the experimental model.

    GL clamps to 0..1 and rounds to the nearest representable byte, so the test
    mirrors that conversion rather than comparing exact floats.
    """
    return tuple(
        min(255, max(0, int(min(1.0, max(0.0, channel * diffuse + highlight)) * 255.0 + 0.5)))
        for channel in base
    )


class MaterialLightingTest(unittest.TestCase):
    """The optional ambient/diffuse/specular per-vertex model in :func:`render`."""

    def test_ambient_survives_diffuse_only_facing_away(self):
        # The retained diffuse-only behaviour (no material) multiplies the base
        # colour by max(N dot L, 0); with the normal facing the light there is
        # nothing to scale, and with the light pointing away the frame is black.
        # This pins the backwards-compatible path next to the new model.
        facing = _render_or_skip(
            self, 16, 16, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(_quad_with_normal(-1.0, -1.0, 1.0, 1.0, -1.0, *MATERIAL_NORMAL_FRONT),
              (0.8, 0.4, 0.2))],
            light_direction=MATERIAL_LIGHT_HEAD_ON,
        )[0]
        away = _render_or_skip(
            self, 16, 16, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(_quad_with_normal(-1.0, -1.0, 1.0, 1.0, -1.0, *MATERIAL_NORMAL_FRONT),
              (0.8, 0.4, 0.2))],
            light_direction=MATERIAL_LIGHT_AWAY,
        )[0]
        self.assertEqual(_centre(facing), _expected((0.8, 0.4, 0.2), 1.0))
        self.assertEqual(away, b"\0" * (16 * 16 * 3))

    def test_renderer_is_software(self):
        _rgb, renderer = _render_or_skip(
            self, 4, 4, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, []
        )
        self.assertIn("llvmpipe", renderer.lower())

    def test_ambient_only_with_facing_away_normal(self):
        # Normal points at -Z, light at +Z: diffuse is zero, so only ambient
        # remains; the specular term must also stay off for a back-facing normal.
        frame = _material_frame(
            self, (0.5, 4.0, 8.0), MATERIAL_LIGHT_HEAD_ON,
            normal=(0.0, 0.0, -1.0),
        )
        self.assertEqual(_centre(frame), _expected((1.0, 0.0, 0.0), 0.5))

    def test_diffuse_and_ambient_add_for_facing_normal(self):
        frame = _material_frame(
            self, (0.25, 0.0, 8.0), MATERIAL_LIGHT_HEAD_ON, rgb=(0.8, 0.4, 0.2),
        )
        self.assertEqual(_centre(frame), _expected((0.8, 0.4, 0.2), 1.25))

    def test_white_specular_highlight_on_facing_normal(self):
        # N, L and V are all +Z, so half-vector is +Z, N dot H is 1 and the
        # highlight is exactly `specular`, added to every channel.
        frame = _material_frame(
            self, (0.0, 1.0, 16.0), MATERIAL_LIGHT_HEAD_ON, rgb=(0.0, 0.0, 0.0),
        )
        self.assertEqual(_centre(frame), (255, 255, 255))

    def test_shininess_controls_highlight_width(self):
        # Light tilted 10 degrees from the view axis (+Z); the surface normal is
        # +Z. N dot L = cos(10) > 0 enables specular and the half-vector sits 5
        # degrees from N, so N dot H = cos(5 deg) and the highlight is
        # cos(5) ** shininess.
        angle = math.radians(10.0)
        light = (0.0, math.sin(angle), math.cos(angle))
        n_dot_h = math.cos(angle / 2.0)
        low = _material_frame(self, (0.0, 1.0, 4.0), light,
                              rgb=(0.0, 0.0, 0.0))
        high = _material_frame(self, (0.0, 1.0, 16.0), light,
                               rgb=(0.0, 0.0, 0.0))
        # GL rounds glColor3f's float to a byte; take the per-channel linear value
        # from the documented model and convert it the same way the renderer does.
        def byte(linear):
            return int(min(1.0, max(0.0, linear)) * 255.0 + 0.5)

        expected_low = byte(n_dot_h ** 4)
        expected_high = byte(n_dot_h ** 16)
        self.assertEqual(_centre(low), (expected_low,) * 3)
        self.assertEqual(_centre(high), (expected_high,) * 3)
        self.assertGreater(_centre(low)[0], _centre(high)[0],
                           "higher shininess narrows the highlight")

    def test_zero_specular_disables_highlight(self):
        # Red-only base with no ambient: any stray white specular would turn the
        # green and blue channels on, so a pure red pixel proves it is disabled.
        # Material order is (ambient, specular, shininess); specular is 0 here.
        frame = _material_frame(
            self, (0.0, 0.0, 8.0), MATERIAL_LIGHT_HEAD_ON, rgb=(1.0, 0.0, 0.0),
        )
        self.assertEqual(_centre(frame), (255, 0, 0))

    def test_degenerate_half_vector_disables_highlight(self):
        # Light travelling against the view direction: L + V is the zero vector,
        # so a naive normalise would divide by zero. The model must skip the
        # highlight. Diffuse is zero for every normal here because the light
        # points away, so the pixel must equal the ambient-only value; a leaked
        # specular term would raise it toward white.
        material = (0.2, 1.0, 4.0)
        frame = _material_frame(
            self, material, MATERIAL_LIGHT_AWAY,
            normal=MATERIAL_NORMAL_FRONT, rgb=(1.0, 0.0, 0.0),
        )
        self.assertEqual(_centre(frame), _expected((1.0, 0.0, 0.0), 0.2))

    def test_no_state_leak_into_unlit_or_diffuse_renders(self):
        draws = [(_quad(-1.0, -1.0, 1.0, 1.0, -1.0), (0.8, 0.4, 0.2))]
        args = (16, 16, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, draws)
        unlit_before, _ = _render_or_skip(self, *args)
        diffuse_before, _ = _render_or_skip(self, *args,
                                            light_direction=(0, 0, 1))
        _render_or_skip(self, *args, light_direction=(0, 0, 1),
                        material=(0.2, 1.0, 4.0))
        _render_or_skip(self, *args, material=(0.2, 0.0, 4.0),
                        light_direction=(0, 0, -1))
        unlit_after, _ = _render_or_skip(self, *args)
        diffuse_after, _ = _render_or_skip(self, *args,
                                           light_direction=(0, 0, 1))
        self.assertEqual(unlit_after, unlit_before,
                         "material settings must not change unlit output")
        self.assertEqual(diffuse_after, diffuse_before,
                         "material settings must not change diffuse-only output")

    def test_repeatable(self):
        draws = [(_quad(-1.0, -1.0, 1.0, 1.0, -1.0), (0.8, 0.4, 0.2))]
        kwargs = dict(light_direction=(0.3, 0.5, 0.8), material=(0.1, 0.7, 12.0))
        first, _ = _render_or_skip(
            self, 16, 16, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, draws,
            **kwargs,
        )
        second, _ = _render_or_skip(
            self, 16, 16, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, draws,
            **kwargs,
        )
        self.assertEqual(first, second)


class MaterialValidationTest(unittest.TestCase):
    """Material errors are raised before any GL work is attempted."""

    DRAWS = [(_quad(-1.0, -1.0, 1.0, 1.0, -1.0), (1.0, 1.0, 1.0))]

    def _render(self, light_direction=(0, 0, 1), material=None):
        offscreen.render(4, 4, NEAR_PROJECTION, 0.0, self.DRAWS,
                         light_direction=light_direction, material=material)

    def test_material_requires_light_direction(self):
        with self.assertRaisesRegex(ValueError, "light_direction"):
            self._render(light_direction=None, material=(0.1, 0.1, 1.0))

    def test_material_needs_three_values(self):
        with self.assertRaisesRegex(ValueError, "3 values"):
            self._render(material=(0.1, 0.1))
        with self.assertRaisesRegex(ValueError, "3 values"):
            self._render(material=(0.1, 0.1, 1.0, 2.0))

    def test_material_rejects_negative_terms(self):
        for bad in ((-0.1, 0.0, 1.0), (0.0, -1.0, 1.0), (0.0, 0.0, -2.0)):
            with self.assertRaisesRegex(ValueError, "non-negative"):
                self._render(material=bad)

    def test_material_rejects_non_finite_terms(self):
        for bad in ((float("nan"), 0.0, 1.0), (0.0, float("inf"), 1.0),
                    (0.0, 0.0, float("-inf"))):
            with self.assertRaisesRegex(ValueError, "non-finite"):
                self._render(material=bad)

    def test_material_rejects_non_numeric(self):
        with self.assertRaises((TypeError, ValueError)):
            self._render(material=("shiny", 0.0, 1.0))
        with self.assertRaises((TypeError, ValueError)):
            self._render(material=5.0)


if __name__ == "__main__":
    unittest.main()
