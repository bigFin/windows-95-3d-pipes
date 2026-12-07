# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the clean-room native GL lighting replay in :mod:`fidelity.fixed_function`.

These tests pin the *native* fixed-function OpenGL lighting pipeline against a
small synthetic scene whose expected colours can be computed by hand, then check
the two things that are easy to get wrong when wrapping that pipeline:

* the light position (supplied in eye space) is transformed exactly once, so a
  camera translation never shifts a directional light, and a positional light is
  not silently double-transformed; and
* the shared offscreen context is put back exactly as it was, so the default
  unlit renderer and growth stream afterwards are byte-identical, and a malformed
  call or a failure mid-draw leaves the context healthy.

All scenes are built from the shared fixtures in :mod:`fidelity.fixtures`; no
file under ``out/``, captures, or host configuration is read. When no offscreen
software GL path is available the rendering tests skip with the reason, and the
input-validation tests still run so the contract is checked everywhere.

Run:

    python3 -m unittest test_fidelity_fixed_function
"""

from __future__ import annotations

import dataclasses
import math
import unittest

from fidelity import fixed_function as ff
from fidelity import offscreen
from fidelity.fixtures import (
    IDENTITY_CAMERA_DISTANCE,
    NEAR_PROJECTION,
    orthographic,
    pixel,
    quad,
    quad_with_normal,
)

# A larger orthographic box so a quad can sit at a fixed eye-space depth while
# the camera slides along z; near/far are eye-space distances along -Z.
WIDE_PROJECTION = orthographic(-2.0, 2.0, -2.0, 2.0, 0.0, 8.0)

SIZE = 16

# Materials and lights used by the colour tests. They are chosen so each expected
# channel is a simple sum, with no specular unless a test asks for it, so a wrong
# formula shows up as an obvious mismatch rather than being hidden by clamping.
BLACK = (0.0, 0.0, 0.0)
WHITE = (1.0, 1.0, 1.0)


def _material(ambient=BLACK, diffuse=WHITE, specular=BLACK, shininess=1.0):
    return ff.Material(ambient, diffuse, specular, shininess)


def _light(position=(0.0, 0.0, 1.0), ambient=BLACK, diffuse=WHITE,
           specular=BLACK, positional=False):
    return ff.Light(position, ambient, diffuse, specular, positional=positional)


def _byte(linear):
    """The byte GL produces for a clamped linear channel (round to nearest)."""
    return int(min(1.0, max(0.0, linear)) * 255.0 + 0.5)


def _centre(rgb):
    return pixel(rgb, SIZE, SIZE // 2, SIZE // 2)


def setUpModule():
    """Open the shared GL context once; a missing path becomes a test skip."""
    try:
        offscreen._Session.get()
    except offscreen.NoGLPath:
        pass


def _rgb_only(rgb, width, x, y):
    """``pixel`` tuple as a plain 3-tuple, matching the lighting helpers' shape."""
    return tuple(pixel(rgb, width, x, y))


def _render_or_skip(case, *args, **kwargs):
    try:
        return ff.render_fixed(*args, **kwargs)
    except (offscreen.NoGLPath, offscreen.RenderBusy) as error:
        case.skipTest(f"no usable offscreen GL context: {error}")


class _RenderBase(unittest.TestCase):
    def setUp(self):
        # A previous test must never leave the shared context claimed.
        self.assertFalse(
            offscreen._Session._busy,
            "a previous test left the offscreen context claimed",
        )

    def render(self, draws, *, light=None, material=None, projection=NEAR_PROJECTION,
               distance=IDENTITY_CAMERA_DISTANCE, width=SIZE, height=SIZE,
               depth_compare="lequal"):
        light = _light() if light is None else light
        material = _material() if material is None else material
        return _render_or_skip(
            self, width, height, projection, distance, draws,
            light=light, material=material, depth_compare=depth_compare,
        )

    def render_batches(self, batches, *, light=None, projection=NEAR_PROJECTION,
                       distance=IDENTITY_CAMERA_DISTANCE, width=SIZE, height=SIZE,
                       depth_compare="lequal"):
        light = _light() if light is None else light
        try:
            return ff.render_fixed_batches(
                width, height, projection, distance, batches,
                light=light, depth_compare=depth_compare,
            )
        except (offscreen.NoGLPath, offscreen.RenderBusy) as error:
            self.skipTest(f"no usable offscreen GL context: {error}")


class InputValidationTest(unittest.TestCase):
    """Malformed input is rejected before any GL work or context claim."""

    DRAWS = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
    LIGHT = {"light": _light(), "material": _material()}

    def _render(self, **overrides):
        kwargs = dict(self.LIGHT)
        kwargs.update(overrides)
        size = kwargs.pop("width", 4)
        height = kwargs.pop("height", 4)
        projection = kwargs.pop("projection", NEAR_PROJECTION)
        distance = kwargs.pop("distance", 0.0)
        draws = kwargs.pop("draws", self.DRAWS)
        ff.render_fixed(size, height, projection, distance, draws, **kwargs)

    def test_context_not_claimed_by_bad_calls(self):
        # Every failure below must happen before claim(), so the busy flag never
        # flips and later renders are never blocked.
        bad_calls = [
            dict(width=0),
            dict(width=True),
            dict(projection=[0.0] * 15),
            dict(distance=float("nan")),
            dict(light=("x", 0.0, 1.0), material=_material()),
            dict(light=((0.0, 0.0, 1.0), (0.1, 0.1, 0.1, 0.1, 0.1), WHITE, BLACK)),
            dict(material=((0.0, 0.0, 0.0), (-1.0, 0.0, 0.0), BLACK, 1.0)),
            dict(material=(BLACK, WHITE, BLACK, -1.0)),
            dict(material=(BLACK, WHITE, BLACK, float("inf"))),
        ]
        for bad in bad_calls:
            with self.assertRaises((TypeError, ValueError)):
                self._render(**bad)
        self.assertFalse(offscreen._Session._busy)

    def test_projection_needs_sixteen_values(self):
        with self.assertRaisesRegex(ValueError, "16 values"):
            self._render(projection=[0.0] * 15)

    def test_non_finite_projection_rejected(self):
        bad = list(NEAR_PROJECTION)
        bad[0] = float("nan")
        with self.assertRaisesRegex(ValueError, "non-finite"):
            self._render(projection=bad)

    def test_size_positive_int(self):
        with self.assertRaisesRegex(ValueError, "positive"):
            self._render(width=0)
        with self.assertRaisesRegex(TypeError, "int"):
            self._render(width=True)

    def test_triangle_needs_three_vertices(self):
        two = self.DRAWS[0][:2]
        with self.assertRaisesRegex(ValueError, "3 vertices"):
            self._render(draws=[two])

    def test_vertex_needs_position_and_normal(self):
        # One triangle whose single vertex is a bare position, not a pair.
        broken = [[(0.0, 0.0, -1.0)] * 3]
        with self.assertRaisesRegex(ValueError, "position, normal"):
            self._render(draws=broken)

    def test_mesh_rgb_pair_is_rejected(self):
        # The contract deliberately drops the (mesh, rgb) wrapper: the material
        # supplies colour. Passing a pair must fail loudly rather than being
        # misread as a triangle of one mesh and one 3-tuple.
        wrapped = [self.DRAWS, (1.0, 0.0, 0.0)]
        with self.assertRaises((TypeError, ValueError)):
            self._render(draws=wrapped)

    def test_light_position_needs_three_values(self):
        with self.assertRaisesRegex(ValueError, "3 values"):
            self._render(light=((0.0, 1.0), BLACK, WHITE, BLACK))

    def test_light_colour_needs_three_or_four_values(self):
        with self.assertRaisesRegex(ValueError, "3 or 4"):
            self._render(light=((0.0, 0.0, 1.0), (1.0, 1.0), WHITE, BLACK))

    def test_light_colour_rejects_negative(self):
        with self.assertRaisesRegex(ValueError, "non-negative"):
            self._render(light=((0.0, 0.0, 1.0), (-0.1, 0.0, 0.0), WHITE, BLACK))

    def test_light_positional_must_be_bool(self):
        with self.assertRaisesRegex(TypeError, "positional"):
            ff.Light((0.0, 0.0, 1.0), BLACK, WHITE, BLACK, positional=1)

    def test_material_needs_four_or_five_values(self):
        with self.assertRaisesRegex(ValueError, "4 or 5"):
            self._render(material=(BLACK, WHITE, BLACK))

    def test_material_rejects_negative_terms(self):
        with self.assertRaisesRegex(ValueError, "non-negative"):
            self._render(material=(BLACK, (-0.5, 0.0, 0.0), BLACK, 1.0))

    def test_bad_depth_compare(self):
        with self.assertRaisesRegex(ValueError, "depth_compare"):
            self._render(depth_compare="greater")

    def test_frozen_structs_reject_mutation(self):
        material = _material()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            material.shininess = 3.0
        light = _light()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            light.ambient = WHITE


class StructCoercionTest(_RenderBase):
    """Plain tuples are accepted and produce the same pixels as the structs."""

    def test_tuple_material_and_light_match_structs(self):
        draws = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        struct_rgb, _ = self.render(
            draws,
            light=ff.Light((0.0, 0.0, 1.0), BLACK, WHITE, BLACK, positional=False),
            material=ff.Material((0.1, 0.1, 0.1), WHITE, BLACK, 4.0),
        )
        tuple_rgb, _ = self.render(
            draws,
            light=((0.0, 0.0, 1.0), BLACK, WHITE, BLACK, False),
            material=((0.1, 0.1, 0.1), WHITE, BLACK, 4.0),
        )
        self.assertEqual(struct_rgb, tuple_rgb)


class DiffuseAndAmbientTest(_RenderBase):
    """Native diffuse and ambient combine as the GL lighting equation says."""

    def test_directional_diffuse_scales_material_diffuse(self):
        # A +Z-facing quad under a +Z directional light: N dot L = 1, so the
        # pixel is exactly material.diffuse * light.diffuse with no ambient.
        for level in (0.25, 0.5, 1.0):
            material = _material(diffuse=(level, level, level))
            rgb, _ = self.render(quad(-1.0, -1.0, 1.0, 1.0, -1.0), material=material)
            self.assertEqual(_centre(rgb), (_byte(level),) * 3)

    def test_coloured_light_multiplies_material_per_channel(self):
        material = _material(diffuse=(1.0, 0.5, 0.25))
        light = _light(diffuse=(0.5, 1.0, 1.0))
        rgb, _ = self.render(quad(-1.0, -1.0, 1.0, 1.0, -1.0),
                             light=light, material=material)
        expected = tuple(_byte(m * l) for m, l in zip((1.0, 0.5, 0.25), (0.5, 1.0, 1.0)))
        self.assertEqual(_centre(rgb), expected)

    def test_light_pointing_away_leaves_ambient_only(self):
        # Light points away (+Z normal, -Z light) so diffuse is zero. The only
        # non-black term is material.ambient times the light's own ambient.
        material = _material(ambient=(0.4, 0.2, 0.1))
        light = _light(position=(0.0, 0.0, -1.0), ambient=(0.5, 0.5, 0.5))
        rgb, _ = self.render(quad(-1.0, -1.0, 1.0, 1.0, -1.0),
                             light=light, material=material)
        expected = tuple(_byte(a * 0.5) for a in (0.4, 0.2, 0.1))
        self.assertEqual(_centre(rgb), expected)

    def test_material_ambient_alone_contributes_nothing(self):
        # This pins the light-model ambient choice: the module sets
        # GL_LIGHT_MODEL_AMBIENT to black, so a material ambient with a black
        # light ambient yields no light, matching the GL equation rather than
        # leaking a default grey.
        material = _material(ambient=(0.9, 0.9, 0.9), diffuse=BLACK)
        light = _light(ambient=BLACK, diffuse=BLACK)
        rgb, _ = self.render(quad(-1.0, -1.0, 1.0, 1.0, -1.0),
                             light=light, material=material)
        self.assertEqual(_centre(rgb), (0, 0, 0))

    def test_light_model_ambient_is_not_the_gl_default(self):
        # If GL's default 0.2 grey light-model ambient leaked in, a material
        # ambient of 1.0 with no other terms would glow grey. It must stay black.
        material = _material(ambient=WHITE, diffuse=BLACK)
        light = _light(ambient=BLACK, diffuse=BLACK)
        rgb, _ = self.render(quad(-1.0, -1.0, 1.0, 1.0, -1.0),
                             light=light, material=material)
        self.assertFalse(any(rgb), "default light-model ambient must be overridden")

    def test_explicit_model_ambient_contributes_without_diffuse(self):
        light = ff.Light((0, 0, 1), BLACK, BLACK, BLACK, False, (1, .5, .25, 1))
        material = _material(ambient=(.4, .4, .4), diffuse=BLACK)
        rgb, _ = self.render(quad(-1, -1, 1, 1, -1), light=light, material=material)
        measured = _centre(rgb)
        self.assertTrue(all(abs(a-b) <= 1 for a, b in zip(measured, (102, 51, 26))))


class SpecularTest(_RenderBase):
    """The specular term follows the GL half-vector and the material shininess."""

    def _specular_pixel(self, shininess, *, tint=WHITE):
        # Head-on: light, normal, and view are all +Z, so N dot H = 1 and the
        # highlight equals material.specular * light.specular exactly.
        material = _material(ambient=BLACK, diffuse=BLACK, specular=tint,
                             shininess=shininess)
        light = _light(position=(0.0, 0.0, 1.0), diffuse=BLACK, specular=WHITE)
        rgb, _ = self.render(quad(-1.0, -1.0, 1.0, 1.0, -1.0),
                             light=light, material=material)
        return _centre(rgb)

    def test_head_on_highlight_equals_specular(self):
        self.assertEqual(self._specular_pixel(16.0), (255, 255, 255))
        self.assertEqual(self._specular_pixel(16.0, tint=(0.5, 0.0, 0.25)),
                         (_byte(0.5), 0, _byte(0.25)))

    def test_higher_shininess_narrows_highlight(self):
        # Tilt the light 10 degrees off the view axis; with normal +Z the
        # half-vector is 5 degrees from N, so N dot H = cos 5 deg and the
        # highlight is cos(5 deg) ** shininess. A larger exponent is dimmer.
        angle = math.radians(10.0)
        light = ff.Light((0.0, math.sin(angle), math.cos(angle)),
                         BLACK, BLACK, WHITE, positional=False)
        material_low = _material(specular=WHITE, shininess=4.0)
        material_high = _material(specular=WHITE, shininess=16.0)
        low, _ = self.render(quad(-1.0, -1.0, 1.0, 1.0, -1.0),
                             light=light, material=material_low)
        high, _ = self.render(quad(-1.0, -1.0, 1.0, 1.0, -1.0),
                              light=light, material=material_high)
        n_dot_h = math.cos(angle / 2.0)
        self.assertEqual(_centre(low), (_byte(n_dot_h ** 4),) * 3)
        self.assertEqual(_centre(high), (_byte(n_dot_h ** 16),) * 3)
        self.assertGreater(_centre(low)[0], _centre(high)[0])

    def test_zero_shininess_lowers_highlight_to_full_lobe(self):
        # GL raises N dot H to the shininess, so 0 means the lobe is flat: with
        # any diffuse-facing geometry the head-on highlight is full strength.
        self.assertEqual(self._specular_pixel(0.0), (255, 255, 255))


class LightPositionTest(_RenderBase):
    """The eye-space light is transformed exactly once, independent of camera z."""

    def test_directional_light_is_camera_independent(self):
        # A +Z directional light must light a +Z-facing quad identically no
        # matter where the camera sits along z. A double transform of a w = 0
        # light would add the camera translation and tilt the direction, dimming
        # or blanking the quad. Keep eye z fixed at -1 and move the world quad.
        light = _light(position=(0.0, 0.0, 1.0), positional=False)
        material = _material(diffuse=WHITE)
        reference = None
        for distance in (0.0, 1.0, 5.0, 30.0):
            world_z = -1.0 + distance  # eye z stays -1
            rgb, _ = self.render(
                quad(-1.0, -1.0, 1.0, 1.0, world_z),
                light=light, material=material, projection=WIDE_PROJECTION,
                distance=distance,
            )
            centre = _centre(rgb)
            self.assertEqual(centre, (255, 255, 255),
                             f"directional light shifted at distance {distance}")
            if reference is None:
                reference = centre
            self.assertEqual(centre, reference)

    def test_sideways_directional_light_is_camera_independent(self):
        # A +Y light on a +Y-facing quad is the sharpest double-transform probe:
        # any z translation leaked into the light direction would move it off +Y.
        light = _light(position=(0.0, 1.0, 0.0), positional=False)
        material = _material(diffuse=WHITE)
        for distance in (0.0, 3.0, 20.0):
            world_z = -1.0 + distance
            rgb, _ = self.render(
                quad_with_normal(-1.0, -1.0, 1.0, 1.0, world_z, 0.0, 1.0, 0.0),
                light=light, material=material, projection=WIDE_PROJECTION,
                distance=distance,
            )
            self.assertEqual(_centre(rgb), (255, 255, 255),
                             f"+Y light shifted at distance {distance}")

    def test_positional_light_distance_falloff_follows_geometry(self):
        # A positional light is a point in eye space. Two quads at the same world
        # xy but different depths see different directions to the light, so their
        # N dot L differs. If the light were double-transformed the pattern would
        # change with camera distance; here it must repeat exactly.
        material = _material(diffuse=WHITE)
        light = _light(position=(0.0, 0.0, 1.0), positional=True)

        def frame(distance):
            world_z = -1.0 + distance
            rgb, _ = self.render(
                quad(-1.0, -1.0, 1.0, 1.0, world_z),
                light=light, material=material, projection=WIDE_PROJECTION,
                distance=distance,
            )
            return rgb

        first = frame(0.0)
        self.assertNotEqual(_centre(first), (255, 255, 255),
                            "a point light should not be flat full-bright")
        for distance in (2.0, 7.0):
            self.assertEqual(frame(distance), first,
                             f"positional light pattern changed at {distance}")


class ContextRestorationTest(_RenderBase):
    """The native replay leaves the shared context exactly as it found it."""

    UNLIT_DRAWS = [(quad(-1.0, -1.0, 1.0, 1.0, -1.0), (0.8, 0.4, 0.2))]

    def _unlit(self):
        return offscreen.render(
            SIZE, SIZE, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, self.UNLIT_DRAWS
        )[0]

    def test_default_render_unchanged_after_lit_call(self):
        before = self._unlit()
        self.render(
            quad(-1.0, -1.0, 1.0, 1.0, -1.0),
            light=_light(ambient=(0.2, 0.2, 0.2), specular=WHITE, positional=True),
            material=_material(ambient=(0.5, 0.5, 0.5), specular=WHITE, shininess=8.0),
        )
        after = self._unlit()
        self.assertEqual(before, after, "lit replay leaked state into unlit render")

    def test_growth_stream_unchanged_after_lit_call(self):
        self.render(
            quad(-1.0, -1.0, 1.0, 1.0, -1.0),
            light=_light(ambient=WHITE, diffuse=WHITE, positional=True),
            material=_material(ambient=WHITE, diffuse=WHITE),
        )
        frames = list(offscreen.render_growth(
            SIZE, SIZE, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(True, self.UNLIT_DRAWS)],
        ))
        self.assertEqual(frames[0][0], self._unlit(),
                         "growth stream differs from render after lit replay")

    def test_lit_call_is_repeatable_and_state_clean(self):
        draws = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        args = dict(
            light=_light(position=(0.3, 0.4, 0.8), ambient=(0.1, 0.1, 0.1),
                         specular=WHITE, positional=False),
            material=_material(ambient=(0.1, 0.1, 0.1), diffuse=(0.8, 0.6, 0.4),
                               specular=(1.0, 1.0, 1.0), shininess=12.0),
        )
        first, renderer = self.render(draws, **args)
        second, renderer_again = self.render(draws, **args)
        self.assertEqual(first, second)
        self.assertEqual(renderer, renderer_again)
        self.assertIn("llvmpipe", renderer.lower())

    def test_empty_draws_are_black_but_context_still_restored(self):
        before = self._unlit()
        rgb, _ = self.render([], light=_light(ambient=WHITE, positional=True),
                             material=_material(ambient=WHITE))
        self.assertEqual(rgb, b"\x00" * (SIZE * SIZE * 3))
        self.assertEqual(self._unlit(), before)


# Colours chosen so depth order is obvious in a single channel: red is drawn
# first and blue last, and a losing batch leaves only green behind.
RED = (1.0, 0.0, 0.0)
GREEN = (0.0, 1.0, 0.0)
BLUE = (0.0, 0.0, 1.0)


def _coloured(material_colour):
    """A material whose diffuse is the given RGB and nothing else."""
    return _material(ambient=BLACK, diffuse=material_colour, specular=BLACK)


class BatchesTest(_RenderBase):
    """Ordered ``(triangles, material)`` batches share one camera and depth buffer."""

    UNLIT_DRAWS = ContextRestorationTest.UNLIT_DRAWS

    def _unlit(self):
        return offscreen.render(
            SIZE, SIZE, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, self.UNLIT_DRAWS
        )[0]

    def test_near_batch_wins_regardless_of_draw_order(self):
        # A far red quad fills the frame; a near blue quad covers only world
        # x,y in [-2, 0], which is the top-down image's lower-left corner. The
        # depth buffer must keep the nearer blue wherever the two overlap, and
        # show red only outside it, whatever order the batches are listed.
        near = quad(-2.0, -2.0, 0.0, 0.0, -0.5)
        far = quad(-2.0, -2.0, 2.0, 2.0, -1.5)
        for order in (
            [(near, _coloured(BLUE)), (far, _coloured(RED))],
            [(far, _coloured(RED)), (near, _coloured(BLUE))],
        ):
            rgb, _ = self.render_batches(order)
            self.assertEqual(_rgb_only(rgb, SIZE, 3, SIZE - 4), (0, 0, 255),
                             "near batch must occlude the far one")
            self.assertEqual(_rgb_only(rgb, SIZE, SIZE - 4, 3),
                             (255, 0, 0),
                             "far batch must show where the near one does not")

    def test_adjacent_batches_keep_their_own_colour(self):
        # Two touching quads, left red and right blue, share an edge but never
        # overlap, so each half must be its own material's colour: this pins
        # the material reset between batches.
        left = quad(-2.0, -2.0, 0.0, 2.0, -1.0)
        right = quad(0.0, -2.0, 2.0, 2.0, -1.0)
        rgb, _ = self.render_batches(
            [(left, _coloured(RED)), (right, _coloured(BLUE))]
        )
        self.assertEqual(_rgb_only(rgb, SIZE, 2, SIZE // 2), (255, 0, 0))
        self.assertEqual(_rgb_only(rgb, SIZE, SIZE - 3, SIZE // 2), (0, 0, 255))

    def test_later_equal_depth_batch_wins_under_lequal(self):
        # Both quads at the same depth. The default "lequal" lets the later
        # batch replace the earlier one, matching offscreen.render.
        quad_a = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        rgb, _ = self.render_batches(
            [(quad_a, _coloured(RED)), (quad_a, _coloured(BLUE))]
        )
        self.assertEqual(_centre(rgb), (0, 0, 255))
        rgb_less, _ = self.render_batches(
            [(quad_a, _coloured(RED)), (quad_a, _coloured(BLUE))],
            depth_compare="less",
        )
        self.assertEqual(_centre(rgb_less), (255, 0, 0),
                         "'less' must keep the first equal-depth batch")

    def test_single_batch_matches_render_fixed(self):
        # The shared drawing path means a one-batch call is byte-identical to
        # the single-material renderer.
        draws = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        material = _material(ambient=(0.1, 0.1, 0.1), diffuse=(0.7, 0.6, 0.5),
                             specular=WHITE, shininess=8.0)
        light = _light(position=(0.3, 0.2, 1.0), ambient=(0.05, 0.05, 0.05),
                       specular=WHITE, positional=False)
        single, _ = self.render(draws, light=light, material=material)
        batched, _ = self.render_batches([(draws, material)], light=light)
        self.assertEqual(single, batched)

    def test_empty_batches_are_black_but_context_still_restored(self):
        before = self._unlit()
        rgb, _ = self.render_batches([], light=_light(ambient=WHITE))
        self.assertEqual(rgb, b"\x00" * (SIZE * SIZE * 3))
        self.assertEqual(self._unlit(), before)

    def test_empty_batch_between_batches_draws_nothing(self):
        # A batch with no triangles is legal and contributes no pixels, leaving
        # the neighbouring batches' colours intact.
        quad_a = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        rgb, _ = self.render_batches(
            [(quad_a, _coloured(RED)), ([], _coloured(GREEN)),
             (quad_a, _coloured(BLUE))],
        )
        self.assertEqual(_centre(rgb), (0, 0, 255))
        self.assertNotIn((0, 255, 0), [tuple(rgb[i:i + 3]) for i in range(0, len(rgb), 3)])

    def test_bad_second_batch_is_rejected_before_claim(self):
        # The first batch is valid and would draw if validation were lazy; the
        # second has a bad material. Validation must run before claim() so the
        # context is never taken and no half-frame is drawn.
        good = [(quad(-1.0, -1.0, 1.0, 1.0, -1.0), _coloured(RED))]
        bad_calls = [
            good + [([], (BLACK, WHITE, BLACK, -1.0))],        # bad shininess
            good + [([], (BLACK, (-1.0, 0.0, 0.0), BLACK, 1.0))],  # negative
            good + [([], (BLACK, WHITE, BLACK))],              # wrong arity
            good + [("not a pair",)],                          # bad shape
        ]
        for batches in bad_calls:
            with self.assertRaises((TypeError, ValueError)):
                self.render_batches(batches)
            self.assertFalse(offscreen._Session._busy,
                             "bad batch claimed the context")

    def test_non_iterable_batches_rejected(self):
        with self.assertRaisesRegex(ValueError, "iterable"):
            self.render_batches(42)

    def test_state_restored_after_batches(self):
        before = self._unlit()
        maze = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        light = _light(position=(0.2, 0.3, 1.0), ambient=(0.1, 0.1, 0.1),
                       specular=WHITE, positional=True)
        material = _material(ambient=(0.2, 0.2, 0.2), diffuse=(0.8, 0.5, 0.3),
                             specular=WHITE, shininess=16.0)
        first, _ = self.render_batches(
            [(maze, material), (maze, _coloured(BLUE))], light=light,
        )
        second, _ = self.render_batches(
            [(maze, material), (maze, _coloured(BLUE))], light=light,
        )
        self.assertEqual(first, second, "batched call must be repeatable")
        self.assertEqual(self._unlit(), before,
                         "batched call leaked state into unlit render")
    def test_failure_mid_batch_restores_and_releases(self):
        before = self._unlit()
        gl = offscreen._Session.get()
        original_read = gl.read_rgb

        def boom(*_args, **_kwargs):
            raise _InjectedFailure

        gl.read_rgb = boom
        try:
            with self.assertRaises(_InjectedFailure):
                self.render_batches([
                    (quad(-1.0, -1.0, 1.0, 1.0, -1.0), _coloured(RED)),
                    (quad(-1.0, -1.0, 1.0, 1.0, -0.5), _coloured(BLUE)),
                ])
        finally:
            gl.read_rgb = original_read
        self.assertFalse(offscreen._Session._busy,
                         "batched failure did not release context")
        self.assertEqual(self._unlit(), before,
                         "batched failure left lighting state behind")


class _InjectedFailure(Exception):
    """Sentinel raised from inside the draw path to test the finally cleanup."""


class ErrorRecoveryTest(_RenderBase):
    """A failure mid-replay restores the context and frees it for later calls."""

    def test_failure_mid_draw_restores_and_releases(self):
        before, _ = offscreen.render(
            SIZE, SIZE, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(quad(-1.0, -1.0, 1.0, 1.0, -1.0), (0.8, 0.4, 0.2))],
        )
        gl = offscreen._Session.get()
        original_read = gl.read_rgb

        def boom(*_args, **_kwargs):
            raise _InjectedFailure

        gl.read_rgb = boom
        try:
            with self.assertRaises(_InjectedFailure):
                self.render(
                    quad(-1.0, -1.0, 1.0, 1.0, -1.0),
                    light=_light(ambient=WHITE, positional=True),
                    material=_material(ambient=WHITE),
                )
        finally:
            gl.read_rgb = original_read

        self.assertFalse(offscreen._Session._busy, "failure did not release context")
        after, _ = offscreen.render(
            SIZE, SIZE, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(quad(-1.0, -1.0, 1.0, 1.0, -1.0), (0.8, 0.4, 0.2))],
        )
        self.assertEqual(after, before, "failure left lighting state behind")

    def test_validation_error_after_success_does_not_block(self):
        draws = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        ok, _ = self.render(draws)
        with self.assertRaises((TypeError, ValueError)):
            self.render(draws, material=_material(shininess=-1.0))
        again, _ = self.render(draws)
        self.assertEqual(ok, again)


# Materials for the growth stream. Each is a single non-black diffuse channel
# under a head-on white directional light, so a filled pixel is exactly that
# channel at full strength and an occluded one keeps the winner's channel.
def _growth_material(colour):
    return _material(ambient=BLACK, diffuse=colour, specular=BLACK)


def _growth_projection():
    # A wide orthographic box so the tiles below fill the frame at 16x16 and the
    # overlap region maps to an exact set of centre pixels.
    return orthographic(-2.0, 2.0, -2.0, 2.0, 0.0, 2.0)


def _growth_scene():
    """Overlapping tiles in three depths and three materials.

    The grey-ish base tile fills the whole frame furthest away; a red tile sits
    nearer over the centre; a green tile overlaps the red's left half; a blue
    tile overlaps the red's right half. The three nearer tiles share different
    materials *and* different depths, so a stream that reset the material
    incorrectly, reused a stale depth buffer, or lost the camera would show a
    wrong channel in a known pixel. The base the nearer tiles leave uncovered
    stays its own colour, pinning the material reset between batches.
    """
    base = ("red", (quad(-2.0, -2.0, 2.0, 2.0, -1.8),
                    _growth_material((0.3, 0.3, 0.3))))
    near_red = ("near_red", (quad(-1.0, -1.0, 1.0, 1.0, -1.4),
                             _growth_material((1.0, 0.0, 0.0))))
    near_green = ("near_green", (quad(-1.0, -1.0, 0.0, 1.0, -1.0),
                                 _growth_material((0.0, 1.0, 0.0))))
    near_blue = ("near_blue", (quad(0.0, -1.0, 1.0, 1.0, -0.6),
                               _growth_material((0.0, 0.0, 1.0))))
    return {"base": base, "near_red": near_red,
            "near_green": near_green, "near_blue": near_blue}


GROWTH_LIGHT = _light(position=(0.0, 0.0, 1.0), diffuse=WHITE,
                      positional=False)
GROWTH_PROJECTION = _growth_projection()


def _split_updates(updates):
    """Independent reference: accumulate batches (reset on clear) per update.

    This mirrors the plain-list bookkeeping ``test_fidelity_stream`` uses as its
    independent reference, but for typed ``(bare_triangles, material)`` batches.
    It returns, per update, the ordered batch list a full redraw must contain.
    """
    accumulated = []
    frames = []
    for clear_before, new_batches in updates:
        if clear_before:
            accumulated = []
        accumulated.extend(new_batches)
        frames.append(list(accumulated))
    return frames


class _GrowthBase(unittest.TestCase):
    def setUp(self):
        # A previous test must never leave the shared context claimed.
        self.assertFalse(
            offscreen._Session._busy,
            "a previous test left the offscreen context claimed",
        )

    def growth(self, updates, *, light=None, projection=None, distance=0.0,
               width=SIZE, height=SIZE, depth_compare="lequal"):
        light = GROWTH_LIGHT if light is None else light
        projection = GROWTH_PROJECTION if projection is None else projection
        try:
            return list(ff.render_fixed_growth(
                width, height, projection, distance, updates,
                light=light, depth_compare=depth_compare,
            ))
        except (offscreen.NoGLPath, offscreen.RenderBusy) as error:
            self.skipTest(f"no usable offscreen GL context: {error}")

    def redraw(self, batches, *, light=None, projection=None, distance=0.0,
               width=SIZE, height=SIZE, depth_compare="lequal"):
        light = GROWTH_LIGHT if light is None else light
        projection = GROWTH_PROJECTION if projection is None else projection
        try:
            return ff.render_fixed_batches(
                width, height, projection, distance, batches,
                light=light, depth_compare=depth_compare,
            )
        except (offscreen.NoGLPath, offscreen.RenderBusy) as error:
            self.skipTest(f"no usable offscreen GL context: {error}")

    def assertGrowthMatchesRedraw(self, updates, **options):
        """Each yielded frame must equal a full redraw of the batches so far."""
        expected = _split_updates(updates)
        frames = self.growth(updates, **options)
        self.assertEqual(len(frames), len(expected))
        for index, ((rgb, renderer), batches) in enumerate(zip(frames, expected)):
            full, full_renderer = self.redraw(batches, **options)
            self.assertEqual(
                rgb, full,
                f"frame {index} differs from a full redraw of {len(batches)} batches",
            )
            self.assertEqual(renderer, full_renderer)
        return frames


class GrowthValidationTest(_GrowthBase):
    """Configuration and each update are validated as the stream reaches them."""

    def _frames(self, updates, **kwargs):
        return self.growth(updates, **kwargs)

    def test_config_validated_on_first_frame_not_call(self):
        # Creating the generator does no work; the first next() validates the
        # camera and light before claiming the context.
        bad = [
            {"width": 0},
            {"width": True},
            {"projection": [0.0] * 15},
            {"distance": float("nan")},
            {"light": ("x", 0.0, 1.0)},
        ]
        for override in bad:
            stream = ff.render_fixed_growth(
                override.get("width", 4), 4,
                override.get("projection", NEAR_PROJECTION),
                override.get("distance", 0.0), [],
                light=override.get("light", GROWTH_LIGHT),
            )
            with self.assertRaises((TypeError, ValueError)):
                next(stream)
            self.assertFalse(offscreen._Session._busy,
                             "bad configuration claimed the context")

    def test_bad_depth_compare_rejected(self):
        stream = ff.render_fixed_growth(
            4, 4, NEAR_PROJECTION, 0.0, [], light=GROWTH_LIGHT,
            depth_compare="greater",
        )
        with self.assertRaisesRegex(ValueError, "depth_compare"):
            next(stream)
        self.assertFalse(offscreen._Session._busy)

    def test_update_must_be_a_pair(self):
        for update in ((False,), False, ("x",)):
            stream = ff.render_fixed_growth(
                4, 4, NEAR_PROJECTION, 0.0, [update], light=GROWTH_LIGHT,
            )
            with self.assertRaises((TypeError, ValueError)):
                next(stream)
            self.assertFalse(offscreen._Session._busy)

    def test_clear_before_must_be_bool(self):
        for bad in (0, 1, None, "yes"):
            stream = ff.render_fixed_growth(
                4, 4, NEAR_PROJECTION, 0.0, [(bad, [])], light=GROWTH_LIGHT,
            )
            with self.assertRaisesRegex(TypeError, "clear_before"):
                next(stream)
            self.assertFalse(offscreen._Session._busy)

    def test_batches_must_be_iterable(self):
        stream = ff.render_fixed_growth(
            4, 4, NEAR_PROJECTION, 0.0, [(False, 5)], light=GROWTH_LIGHT,
        )
        with self.assertRaisesRegex(ValueError, "batches"):
            next(stream)
        self.assertFalse(offscreen._Session._busy)

    def test_bad_batch_shape_rejected(self):
        scene = _growth_scene()
        good = scene["base"][1]
        bad_batches = [
            [("not a pair",)],
            [(good[0], (BLACK, WHITE, BLACK))],               # wrong arity
            [(good[0], (BLACK, WHITE, BLACK, -1.0))],         # bad shininess
            [(good[0], (BLACK, (-1.0, 0.0, 0.0), BLACK, 1.0))],  # negative
        ]
        for batches in bad_batches:
            stream = ff.render_fixed_growth(
                4, 4, NEAR_PROJECTION, 0.0, [(False, batches)],
                light=GROWTH_LIGHT,
            )
            with self.assertRaises((TypeError, ValueError)):
                next(stream)
            self.assertFalse(offscreen._Session._busy,
                             "bad batch claimed the context")

    def test_updates_must_be_iterable(self):
        stream = ff.render_fixed_growth(
            4, 4, NEAR_PROJECTION, 0.0, 5, light=GROWTH_LIGHT,
        )
        with self.assertRaisesRegex(ValueError, "updates"):
            next(stream)

    def test_malformed_later_update_releases_context(self):
        # A valid first frame yields; the second update is malformed, so the
        # error is only known after the stream already owns the context. It must
        # restore and release so a later render works.
        scene = _growth_scene()
        stream = ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0,
            [(False, [scene["base"][1]]), (False, 5)],
            light=GROWTH_LIGHT,
        )
        next(stream)
        with self.assertRaisesRegex(ValueError, "batches"):
            next(stream)
        self.assertFalse(offscreen._Session._busy)

    def test_empty_updates_yields_nothing(self):
        self.assertEqual(self.growth([]), [])
        self.assertFalse(offscreen._Session._busy)


class GrowthMatchesRedrawTest(_GrowthBase):
    """Append-only frames are byte-identical to a full redraw of the growth."""

    def test_overlapping_different_materials_match_redraw(self):
        scene = _growth_scene()
        updates = [
            (False, [scene["base"][1]]),
            (False, [scene["near_red"][1]]),
            (False, [scene["near_green"][1]]),
            (False, [scene["near_blue"][1]]),
            (False, []),  # repeat frame: no new batches
        ]
        frames = self.assertGrowthMatchesRedraw(updates)
        # Final frame: the near green covers the left of the red, the near blue
        # covers the right, and the base shows around all of them. If a stream
        # reused the material from the previous batch, added its batches in the
        # wrong order, or lost depth across updates these pixels would differ.
        self.assertEqual(_rgb_only(frames[-1][0], SIZE, SIZE // 2 - 3, SIZE // 2),
                         (0, 255, 0), "near green must win the left overlap")
        self.assertEqual(_rgb_only(frames[-1][0], SIZE, SIZE // 2 + 3, SIZE // 2),
                         (0, 0, 255), "near blue must win the right overlap")
        # The base the nearer tiles leave uncovered keeps its own colour, which
        # pins the material reset between batches. Compare against the same base
        # drawn on its own rather than a hand-rounded byte.
        base_only, _ = self.redraw([scene["base"][1]])
        self.assertEqual(_rgb_only(frames[-1][0], SIZE, 1, 1),
                         _rgb_only(base_only, SIZE, 1, 1),
                         "base must show where nothing covers")

    def test_draw_order_within_one_frame_matches_redraw(self):
        # Several batches in a single update, listed nearer-last and nearer-first
        # in two separate streams: both must match the matching redraw exactly.
        scene = _growth_scene()
        far_first = [scene["base"][1], scene["near_red"][1],
                     scene["near_green"][1], scene["near_blue"][1]]
        near_first = list(reversed(far_first))
        for order in (far_first, near_first):
            self.assertGrowthMatchesRedraw([(False, order)])

    def test_clear_mid_stream_matches_redraw_and_restarts(self):
        scene = _growth_scene()
        updates = [
            (False, [scene["base"][1], scene["near_red"][1]]),
            (True, []),                                # explicit clear to empty
            (False, [scene["near_blue"][1]]),          # restart with one batch
            (False, [scene["near_green"][1]]),         # grow again
            (True, [scene["base"][1]]),                # clear then draw same frame
            (False, [scene["near_red"][1]]),
        ]
        frames = self.assertGrowthMatchesRedraw(updates)
        # The explicit clear leaves a black frame.
        self.assertEqual(frames[1][0], b"\x00" * (SIZE * SIZE * 3))
        # After the restart only the near blue is present: the base that was
        # cleared away must not reappear, and the blue fills the centre-right.
        self.assertEqual(_rgb_only(frames[2][0], SIZE, SIZE // 2 + 2, SIZE // 2),
                         (0, 0, 255))
        self.assertEqual(_rgb_only(frames[2][0], SIZE, 1, 1), (0, 0, 0),
                         "cleared base must stay gone after restart")

    def test_equal_depth_depth_compare_is_preserved(self):
        # Two quads at the same depth in two separate updates: "lequal" lets the
        # later replace the earlier, "less" keeps the earlier. Both must match a
        # redraw under the same rule, proving depth_compare survives the stream.
        mesh = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        updates = [(False, [(mesh, _growth_material((1.0, 0.0, 0.0)))]),
                   (False, [(mesh, _growth_material((0.0, 0.0, 1.0)))])]
        for rule, centre in (("lequal", (0, 0, 255)), ("less", (255, 0, 0))):
            with self.subTest(rule=rule):
                frames = self.assertGrowthMatchesRedraw(
                    updates, depth_compare=rule,
                )
                self.assertEqual(
                    _rgb_only(frames[-1][0], SIZE, SIZE // 2, SIZE // 2), centre,
                )

    def test_repeat_frames_are_black_before_first_draw(self):
        frames = self.assertGrowthMatchesRedraw(
            [(False, []), (False, []), (False, [_growth_scene()["base"][1]])],
        )
        black = b"\x00" * (SIZE * SIZE * 3)
        self.assertEqual(frames[0][0], black)
        self.assertEqual(frames[1][0], black)

    def test_first_frame_clear_is_harmless(self):
        scene = _growth_scene()
        self.assertGrowthMatchesRedraw([
            (True, [scene["base"][1]]),
            (False, [scene["near_red"][1]]),
        ])

    def test_state_restored_after_growth(self):
        before, _ = offscreen.render(
            SIZE, SIZE, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(quad(-1.0, -1.0, 1.0, 1.0, -1.0), (0.8, 0.4, 0.2))],
        )
        lit_light = _light(position=(0.2, 0.3, 1.0), ambient=(0.1, 0.1, 0.1),
                           specular=WHITE, positional=True)
        scene = _growth_scene()
        self.growth([(False, [scene["base"][1], scene["near_red"][1]]),
                     (False, [scene["near_blue"][1]])], light=lit_light)
        after, _ = offscreen.render(
            SIZE, SIZE, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(quad(-1.0, -1.0, 1.0, 1.0, -1.0), (0.8, 0.4, 0.2))],
        )
        self.assertEqual(before, after, "growth stream leaked lighting state")


class GrowthClearDoesNotDisruptCameraOrLightTest(_GrowthBase):
    """A ``clear_before`` frame keeps the camera and the light settings."""

    def test_cleared_frame_equals_fresh_render_with_light(self):
        # A positional light whose angle depends on eye-space geometry makes a
        # moved camera or a re-set light visible. A frame drawn after a clear
        # must equal a fresh render_fixed_batches with the very same light and
        # camera, not a differently lit one.
        light = _light(position=(0.0, 0.0, 1.0), diffuse=WHITE,
                       positional=True)
        material = _growth_material((0.8, 0.6, 0.4))
        tile = quad(-1.0, -1.0, 1.0, 1.0, -1.0)
        frames = self.growth(
            [(False, [(quad(-2.0, -2.0, 2.0, 2.0, -1.9),
                       _growth_material((0.1, 0.1, 0.1)))]),
             (True, [(tile, material)])],
            light=light,
        )
        fresh, _ = self.redraw([(tile, material)], light=light)
        self.assertEqual(frames[-1][0], fresh,
                         "a clear must not move the camera or shift the light")

    def test_camera_distance_survives_clear(self):
        # With a distance the world-to-eye translation matters. If a clear reset
        # the model-view, the second frame would be drawn at a different eye
        # depth and either project differently or clip away.
        distance = 1.0
        tile = quad(-1.0, -1.0, 1.0, 1.0, 0.0)  # world z 0 -> eye z -1
        material = _growth_material((0.2, 0.7, 0.3))
        frames = self.growth(
            [(False, [(quad(-2.0, -2.0, 2.0, 2.0, 0.5),
                       _growth_material((0.5, 0.5, 0.5)))]),
             (True, [(tile, material)])],
            distance=distance,
            projection=orthographic(-2.0, 2.0, -2.0, 2.0, 0.0, 3.0),
        )
        fresh, _ = self.redraw(
            [(tile, material)], distance=distance,
            projection=orthographic(-2.0, 2.0, -2.0, 2.0, 0.0, 3.0),
        )
        self.assertEqual(frames[-1][0], fresh)


class GrowthOwnershipTest(_GrowthBase):
    """While suspended the stream is the only user of the context."""

    def setUp(self):
        super().setUp()
        try:
            offscreen._Session.get()
        except offscreen.NoGLPath as error:
            self.skipTest(f"no offscreen software GL path available: {error}")

    def _scene_updates(self):
        scene = _growth_scene()
        return [(False, [scene["base"][1]]), (False, [scene["near_red"][1]])]

    def _assert_recovered(self):
        self.assertFalse(offscreen._Session._busy)
        # A full render right after the stream proves the next call gets a fresh
        # target and the unlit path still works.
        first, _ = self.redraw([_growth_scene()["base"][1]])
        second, _ = self.redraw([_growth_scene()["base"][1]])
        self.assertEqual(first, second)

    def test_lit_render_rejected_while_suspended(self):
        stream = ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0, self._scene_updates(),
            light=GROWTH_LIGHT,
        )
        next(stream)
        with self.assertRaisesRegex(offscreen.RenderBusy, "render_growth"):
            ff.render_fixed(
                SIZE, SIZE, GROWTH_PROJECTION, 0.0,
                quad(-1.0, -1.0, 1.0, 1.0, -1.0),
                light=GROWTH_LIGHT, material=_growth_material(RED),
            )
        # The rejected call must not disturb the stream: the second frame is
        # still correct and the stream ends normally.
        updates = self._scene_updates()
        second, _ = next(stream)
        with self.assertRaises(StopIteration):
            next(stream)
        self.assertEqual(second, self.redraw(_split_updates(updates)[-1])[0])
        self._assert_recovered()

    def test_batched_render_rejected_while_suspended(self):
        stream = ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0, self._scene_updates(),
            light=GROWTH_LIGHT,
        )
        next(stream)
        with self.assertRaises(offscreen.RenderBusy):
            ff.render_fixed_batches(
                SIZE, SIZE, GROWTH_PROJECTION, 0.0, [], light=GROWTH_LIGHT,
            )
        stream.close()
        self._assert_recovered()

    def test_unlit_render_and_growth_rejected_while_suspended(self):
        stream = ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0, self._scene_updates(),
            light=GROWTH_LIGHT,
        )
        next(stream)
        with self.assertRaises(offscreen.RenderBusy):
            offscreen.render(SIZE, SIZE, NEAR_PROJECTION, 0.0, [])
        with self.assertRaises(offscreen.RenderBusy):
            next(offscreen.render_growth(
                SIZE, SIZE, NEAR_PROJECTION, 0.0, [(False, [])],
            ))
        stream.close()
        self._assert_recovered()

    def test_second_lit_growth_rejected(self):
        stream = ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0, self._scene_updates(),
            light=GROWTH_LIGHT,
        )
        next(stream)
        with self.assertRaises(offscreen.RenderBusy):
            next(ff.render_fixed_growth(
                SIZE, SIZE, GROWTH_PROJECTION, 0.0, [(False, [])],
                light=GROWTH_LIGHT,
            ))
        stream.close()
        self._assert_recovered()

    def test_close_before_first_frame_releases_nothing(self):
        stream = ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0, self._scene_updates(),
            light=GROWTH_LIGHT,
        )
        stream.close()  # Never started: nothing was claimed.
        self.assertFalse(offscreen._Session._busy)
        self._assert_recovered()

    def test_partial_consumption_then_close_matches_redraw(self):
        updates = self._scene_updates()
        stream = ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0, updates, light=GROWTH_LIGHT,
        )
        first, _ = next(stream)
        stream.close()
        self.assertFalse(offscreen._Session._busy)
        recovered, _ = self.redraw(_split_updates(updates)[0])
        self.assertEqual(recovered, first)

    def test_error_inside_draw_restores_and_releases(self):
        before, _ = self.redraw([_growth_scene()["base"][1]])
        gl = offscreen._Session.get()
        original_read = gl.read_rgb

        def boom(*_args, **_kwargs):
            raise _InjectedFailure

        gl.read_rgb = boom
        try:
            stream = ff.render_fixed_growth(
                SIZE, SIZE, GROWTH_PROJECTION, 0.0, self._scene_updates(),
                light=GROWTH_LIGHT,
            )
            with self.assertRaises(_InjectedFailure):
                next(stream)
        finally:
            gl.read_rgb = original_read
        self.assertFalse(offscreen._Session._busy,
                         "growth failure did not release context")
        after, _ = self.redraw([_growth_scene()["base"][1]])
        self.assertEqual(before, after, "growth failure left lighting state behind")

    def test_exception_through_generator_throw_releases(self):
        stream = ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0, self._scene_updates(),
            light=GROWTH_LIGHT,
        )
        next(stream)
        with self.assertRaisesRegex(KeyError, "cancel"):
            stream.throw(KeyError("cancel"))
        self._assert_recovered()

    def test_generator_close_is_idempotent(self):
        stream = ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0, self._scene_updates(),
            light=GROWTH_LIGHT,
        )
        next(stream)
        stream.close()
        stream.close()
        self._assert_recovered()

    def test_busy_flag_is_false_after_full_consumption(self):
        list(ff.render_fixed_growth(
            SIZE, SIZE, GROWTH_PROJECTION, 0.0, self._scene_updates(),
            light=GROWTH_LIGHT,
        ))
        self.assertFalse(offscreen._Session._busy)


class MeshReplayTest(_RenderBase):
    """A real tube mesh lit natively renders deterministically and sensibly."""

    def test_cylinder_lit_is_deterministic_and_lit(self):
        from fidelity import mesh
        tube = mesh.cylinder(0.4, 2.0, sides=12)
        # The tube's axis is +Z and it is uncapped, so looking down -Z sees
        # straight through the hole. Turn it so the axis runs along +X (the
        # side then faces the camera) and move it back to z in [-3, -1].
        def turn(position, normal):
            x, y, z = position
            nx, ny, nz = normal
            return (z - 1.0, y, -x - 2.0), (nz, ny, -nx)

        shifted = [tuple(turn(p, n) for p, n in tri) for tri in tube]
        material = _material(ambient=(0.1, 0.1, 0.1), diffuse=(0.7, 0.7, 0.7),
                             specular=WHITE, shininess=16.0)
        light = _light(position=(0.2, 0.3, 1.0),
                       ambient=(0.1, 0.1, 0.1), specular=WHITE, positional=False)

        def frame():
            rgb, _ = self.render(
                shifted, light=light, material=material,
                projection=orthographic(-1.5, 1.5, -1.5, 1.5, 0.0, 6.0),
                distance=0.0,
            )
            return rgb

        first = frame()
        self.assertTrue(any(first), "a lit tube must draw something")
        self.assertEqual(frame(), first, "lit tube must be byte-repeatable")


if __name__ == "__main__":
    unittest.main()
