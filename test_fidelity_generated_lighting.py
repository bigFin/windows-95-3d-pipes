# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the opt-in lit adapter in ``fidelity.generated_lighting``.

The adapter is pure data plus one small real-GL check. The data tests use
synthetic ``frame_updates`` output - no replay file, capture, or host scan - and
pin the promises the module makes:

* the result has one entry per frame, in the same order, with the same
  ``clear_before`` flags (including idle frames and mid-stream clears);
* each ``(posed_triangles, rgb)`` draw keeps its exact geometry object and its
  place in the frame, while its ``rgb`` is replaced by whatever the caller's
  material factory returns;
* the default provisional factory is a plain diffuse mapping and is explicitly
  not a measured material;
* bad pairs, bad flags, a raising factory, and a non-``Material`` return are
  refused before anything renders, and every refusal keeps the shared GL
  context free.

The one GL test, run only when an offscreen path exists, renders the adapted
stream through :func:`fidelity.fixed_function.render_fixed_growth` side by side
with the unlit :func:`fidelity.offscreen.render_growth` over the same upstream
updates. It proves the geometry, order, and a mid-stream clear survive the
adapter: counts match frame for frame, the clear makers agree, and idle frames
repeat the previous image. It makes no claim that the colours are the
screensaver's.

Run:
    python3 -m unittest test_fidelity_generated_lighting
"""

from __future__ import annotations

import unittest
from unittest import mock

from fidelity import fixed_function as ff
from fidelity import generated_lighting as lighting
from fidelity import offscreen
from fidelity.camera import projection_matrix
import render_seeded_preview as preview
from render_replay import build_draws


# --- synthetic replay input -------------------------------------------------

def _upstream_events():
    """A small ordered replay with an idle frame and a mid-stream clear."""
    return [
        {"frame": 0, "kind": "piece", "shape": "straight", "origin": [0, 0, 0],
         "forward": [1, 0, 0], "up": [0, 1, 0], "radius": 0.5, "span": 1.0,
         "rgb": [1.0, 0.0, 0.0]},
        {"frame": 1, "kind": "piece", "shape": "straight", "origin": [1, 0, 0],
         "forward": [1, 0, 0], "up": [0, 1, 0], "radius": 0.5, "span": 1.0,
         "rgb": [0.0, 1.0, 0.0]},
        # frame 2 is idle on purpose
        {"frame": 3, "kind": "clear"},
        {"frame": 3, "kind": "piece", "shape": "round_cap", "origin": [2, 0, 0],
         "forward": [1, 0, 0], "up": [0, 1, 0], "radius": 0.5, "span": 0.5,
         "rgb": [0.0, 0.0, 1.0]},
        {"frame": 5, "kind": "piece", "shape": "straight", "origin": [3, 0, 0],
         "forward": [1, 0, 0], "up": [0, 1, 0], "radius": 0.5, "span": 1.0,
         "rgb": [1.0, 1.0, 0.0]},
    ]


def _upstream(last_frame=5, sides=8, steps=4):
    return preview.frame_updates(_upstream_events(), sides=sides, steps=steps,
                                 last_frame=last_frame)


def _toy_draw(name):
    triangles = [((float(index), 0.0, 0.0),
                  (0.0, 0.0, 1.0)) for index in range(3)]
    return (triangles, name)


def _tagged_material(rgb):
    """A factory that lets a test see which draw produced which batch."""
    return ff.Material((0.0, 0.0, 0.0), tuple(rgb), (0.0, 0.0, 0.0), 0.0)


# --- shape and order --------------------------------------------------------

class OrderAndIdentityTest(unittest.TestCase):
    def setUp(self):
        self.updates = [
            (False, [_toy_draw((0.1, 0.0, 0.0)), _toy_draw((0.2, 0.1, 0.0))]),
            (False, []),                                     # idle
            (True, [_toy_draw((0.0, 0.0, 0.3))]),            # clear + one
            (True, []),                                      # clear alone
            (False, []),                                     # idle after clear
        ]
        self.adapted = lighting.adapt_updates(self.updates, _tagged_material)

    def test_one_entry_per_frame_same_order_and_same_clear_flags(self):
        self.assertEqual(len(self.adapted), len(self.updates))
        self.assertEqual([clear for clear, _ in self.adapted],
                         [clear for clear, _ in self.updates])
        self.assertEqual([len(batches) for _, batches in self.adapted],
                         [2, 0, 1, 0, 0])

    def test_idle_and_clear_alone_stay_empty_frames_in_place(self):
        self.assertEqual(self.adapted[1], (False, []))
        self.assertEqual(self.adapted[3], (True, []))
        self.assertEqual(self.adapted[4], (False, []))

    def test_geometry_is_the_same_object_not_a_copy(self):
        for (_, before), (_, after) in zip(self.updates, self.adapted):
            for (tri_b, _), (tri_a, _) in zip(before, after):
                self.assertIs(tri_a, tri_b)

    def test_draws_keep_order_within_a_frame(self):
        self.assertEqual([m.diffuse for _, m in self.adapted[0][1]],
                         [(0.1, 0.0, 0.0, 1.0), (0.2, 0.1, 0.0, 1.0)])

    def test_every_result_batch_is_a_material(self):
        for _, batches in self.adapted:
            for _, material in batches:
                self.assertIsInstance(material, ff.Material)


class MaterialReplacementTest(unittest.TestCase):
    def test_colour_in_the_upstream_draw_is_replaced_by_the_factory_material(self):
        updates = [(False, [((((0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),) * 3,
                             (1.0, 0.0, 0.0))])]
        adapter = mock.Mock(return_value=ff.Material(
            (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 0.0), 0.0))
        adapted = lighting.adapt_updates(updates, adapter)
        adapter.assert_called_once_with((1.0, 0.0, 0.0))
        _, batches = adapted[0]
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0][1].diffuse, (0.0, 1.0, 0.0, 1.0))

    def test_factory_is_called_once_per_draw_in_frame_and_draw_order(self):
        seen = []

        def factory(rgb):
            seen.append(rgb)
            return _tagged_material(rgb)

        upstream = _upstream()
        lighting.adapt_updates(upstream, factory)
        expected = [rgb for _, draws in upstream for _triangles, rgb in draws]
        self.assertEqual(seen, expected)
        self.assertEqual(len(seen), 4)  # one draw on frames 0, 1, 3 and 5

    def test_factory_controls_material_without_any_default_look(self):
        calls = []

        def scalar(rgb):
            level = float(rgb[0])
            calls.append(level)
            return ff.Material((level, 0.0, 0.0), (level, 0.0, 0.0),
                               (level, 0.0, 0.0), 32.0)

        adapted = lighting.adapt_updates(
            [(False, [(((0.0, 0.0, 0.0), (0.0, 0.0, 1.0)), (0.25, 0.0, 0.0))])],
            scalar)
        material = adapted[0][1][0][1]
        self.assertEqual(material.shininess, 32.0)
        self.assertEqual(material.ambient, (0.25, 0.0, 0.0, 1.0))
        self.assertEqual(calls, [0.25])


class ProvisionalFactoryTest(unittest.TestCase):
    def test_provisional_material_maps_rgb_to_diffuse_only(self):
        material = lighting.provisional_material()((0.25, 0.5, 0.75))
        self.assertEqual(material.diffuse, (0.25, 0.5, 0.75, 1.0))
        self.assertEqual(material.ambient, (0.0, 0.0, 0.0, 1.0))
        self.assertEqual(material.specular, (0.0, 0.0, 0.0, 1.0))
        self.assertEqual(material.emission, (0.0, 0.0, 0.0, 1.0))
        self.assertEqual(material.shininess, 0.0)

    def test_provisional_factory_is_documented_as_unmeasured(self):
        # The docstrings must say it is a side-by-side stand-in, not a fit.
        public = lighting.provisional_material.__doc__.lower()
        internal = lighting._provisional_material.__doc__.lower()
        self.assertIn("manual", public)
        self.assertIn("not a measurement", internal)
        self.assertIn("a fit", internal)

    def test_provisional_factory_rejects_an_out_of_range_colour_loudly(self):
        with self.assertRaises(lighting.GeneratedLightingError):
            lighting.adapt_updates([(False, [_toy_draw((-0.1, 0.0, 0.0))])],
                                   lighting.provisional_material())


# --- refusal ----------------------------------------------------------------

class FailureTest(unittest.TestCase):
    def assert_refused(self, updates, factory=_tagged_material):
        with self.assertRaises(lighting.GeneratedLightingError):
            lighting.adapt_updates(updates, factory)
        self.assertFalse(offscreen._Session._busy,
                         "a refused adaptation claimed the GL context")

    def test_update_must_be_a_pair(self):
        self.assert_refused([(False, [], [])])
        self.assert_refused([False])
        self.assert_refused(["not-a-pair"])

    def test_clear_flag_must_be_a_real_bool(self):
        self.assert_refused([(0, [])])
        self.assert_refused([(1, [_toy_draw((1.0, 0.0, 0.0))])])
        self.assert_refused([("false", [])])

    def test_draw_must_be_a_pair(self):
        self.assert_refused([(False, [_toy_draw((1.0, 0.0, 0.0))[0]])])
        self.assert_refused([(False, [[[((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))]]])])

    def test_draws_must_be_an_ordered_sequence_not_a_mapping_or_string(self):
        self.assert_refused([(False, {"rgb": (1.0, 0.0, 0.0)})])
        self.assert_refused([(False, "xyz")])
        self.assert_refused([(False, None)])

    def test_factory_must_be_callable(self):
        for bad in (None, 3, "provisional"):
            with self.subTest(bad=bad):
                with self.assertRaises(TypeError):
                    lighting.adapt_updates([(False, [])], bad)

    def test_updates_must_be_a_sequence(self):
        for bad in (None, 3, "abc", b"abc", iter([(False, [])])):
            with self.subTest(bad=type(bad).__name__):
                with self.assertRaises(TypeError):
                    lighting.adapt_updates(bad, _tagged_material)

    def test_raising_factory_is_reported_and_chained(self):
        def broken(rgb):
            raise ValueError("factory exploded")

        with self.assertRaises(lighting.GeneratedLightingError) as caught:
            lighting.adapt_updates([(False, [_toy_draw((1.0, 0.0, 0.0))])],
                                   broken)
        self.assertIn("factory exploded", str(caught.exception))
        self.assertIsInstance(caught.exception.__cause__, ValueError)

    def test_factory_returning_something_else_is_refused(self):
        for wrong in ((0.0, 0.0, 0.0), {"diffuse": (1.0, 0.0, 0.0)}, 1.0):
            with self.subTest(wrong=type(wrong).__name__):
                self.assert_refused([(False, [_toy_draw((1.0, 0.0, 0.0))])],
                                    lambda rgb, value=wrong: value)

    def test_a_bad_later_frame_invalidates_before_any_render(self):
        updates = [(False, [_toy_draw((1.0, 0.0, 0.0))]),
                   (False, []),
                   (True, [("not", "a", "pair")])]
        self.assert_refused(updates)

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(lighting.GeneratedLightingError, ValueError))


# --- real GL, when available ------------------------------------------------

SIZE = 48


def _projection():
    # The preview's measured fixed-function camera, so the pieces are in view.
    return projection_matrix(SIZE, SIZE, 90.0, 1.0, 299.0)


DISTANCE = 75.0

# The preview camera sits 75 units away, where a unit-radius pipe is less than
# a pixel wide on a 48 pixel frame. These pieces are scaled up so the geometry
# covers a checkerboard of pixel centres; only the pixel grid matters here.
GL_RADIUS = 14.0
GL_Y = 0.0


def _fallback_light():
    # An eye-space directional light straight down +Z, used only to give the
    # native pipeline something to shade with. It is a test fixture, not a
    # claim about the screensaver's light.
    return ff.Light((0.0, 0.0, 1.0), (0.0, 0.0, 0.0), (1.0, 1.0, 1.0),
                    (0.0, 0.0, 0.0), positional=False)


def _gl_events():
    """Upstream replay events with an idle frame and a mid-stream clear.

    Frames 0..5: one bar, a second bar, an idle frame, a clear plus a short
    bar, an idle frame, then a final bar that extends the scene.
    """
    def bar(frame, x, span, rgb):
        return {"frame": frame, "kind": "piece", "shape": "straight",
                "origin": [x, GL_Y, -DISTANCE], "forward": [1, 0, 0],
                "up": [0, 1, 0], "radius": GL_RADIUS, "span": span,
                "rgb": rgb}

    return [
        bar(0, -DISTANCE, 60.0, [1.0, 0.0, 0.0]),
        bar(1, 0.0, 60.0, [0.0, 1.0, 0.0]),
        # frame 2 idle
        {"frame": 3, "kind": "clear"},
        bar(3, -70.0, 40.0, [0.0, 0.0, 1.0]),
        # frame 4 idle
        bar(5, -70.0, 120.0, [1.0, 1.0, 0.0]),
    ]


def _upstream():
    """The real ordered ``frame_updates`` output for the synthetic events."""
    return preview.frame_updates(_gl_events(), sides=8, steps=4, last_frame=5)


class _GLRenderBase(unittest.TestCase):
    def setUp(self):
        self.assertFalse(offscreen._Session._busy,
                         "a previous test left the shared context claimed")

    def _exhaust(self, stream):
        try:
            return list(stream)
        except (offscreen.NoGLPath, offscreen.RenderBusy) as error:
            self.skipTest(f"no usable offscreen GL context: {error}")
        finally:
            stream.close()
            self.assertFalse(offscreen._Session._busy)

    def _unlit(self, updates):
        try:
            stream = offscreen.render_growth(SIZE, SIZE, _projection(),
                                             DISTANCE, updates)
        except (offscreen.NoGLPath, offscreen.RenderBusy) as error:
            self.skipTest(f"no usable offscreen GL context: {error}")
        return self._exhaust(stream)

    def _lit(self, updates):
        try:
            stream = ff.render_fixed_growth(
                SIZE, SIZE, _projection(), DISTANCE, updates,
                light=_fallback_light(), depth_compare="lequal")
        except (offscreen.NoGLPath, offscreen.RenderBusy) as error:
            self.skipTest(f"no usable offscreen GL context: {error}")
        return self._exhaust(stream)

    def _lit_fresh(self, batches):
        try:
            return ff.render_fixed_batches(
                SIZE, SIZE, _projection(), DISTANCE, batches,
                light=_fallback_light())[0]
        except (offscreen.NoGLPath, offscreen.RenderBusy) as error:
            self.skipTest(f"no usable offscreen GL context: {error}")


class FixedStreamComparisonTest(_GLRenderBase):
    def test_adapted_stream_draws_the_same_frames_and_clear_as_upstream(self):
        upstream = _upstream()
        lit_updates = lighting.adapt_updates(upstream, _tagged_material)
        self.assertEqual([clear for clear, _ in lit_updates],
                         [clear for clear, _ in upstream])
        self.assertEqual([len(batches) for _, batches in lit_updates],
                         [len(draws) for _, draws in upstream])

        unlit = self._unlit(upstream)
        lit = self._lit(lit_updates)
        black = bytes(SIZE * SIZE * 3)
        self.assertEqual(len(lit), len(unlit))
        self.assertEqual(len(lit), 6)

        # Growth is drawn: frame 1 has more non-black pixels than frame 0.
        def painted(rgb):
            return sum(1 for index in range(0, len(rgb), 3) if rgb[index:index + 3] != b"\0\0\0")

        self.assertGreater(painted(lit[0][0]), 0, "first frame drew nothing")
        self.assertGreater(painted(lit[1][0]), painted(lit[0][0]))
        self.assertGreater(painted(unlit[1][0]), painted(unlit[0][0]))

        # Idle frames repeat the previous image exactly, for lit and unlit.
        self.assertEqual(lit[2][0], lit[1][0])
        self.assertEqual(unlit[2][0], unlit[1][0])
        self.assertEqual(lit[4][0], lit[3][0])
        self.assertEqual(unlit[4][0], unlit[3][0])

        # The mid-stream clear frame equals a fresh lit batch of only the
        # draws made since that clear, in the same order.
        self.assertNotEqual(lit[3][0], lit[2][0], "the clear frame kept old pixels")
        self.assertEqual(lit[3][0], self._lit_fresh(lit_updates[3][1]))

        # The unlit and lit streams draw the same silhouettes: both leave the
        # frame black exactly where neither has geometry.
        def silhouette(rgb):
            return tuple(index for index in range(0, len(rgb), 3)
                         if rgb[index:index + 3] != b"\0\0\0")

        self.assertEqual(silhouette(lit[0][0]), silhouette(unlit[0][0]))
        self.assertEqual(silhouette(lit[1][0]), silhouette(unlit[1][0]))
        self.assertEqual(silhouette(lit[3][0]), silhouette(unlit[3][0]))

    def test_lit_growth_frame_matches_fixed_batches_since_clear(self):
        upstream = _upstream()
        lit_updates = lighting.adapt_updates(upstream, _tagged_material)
        streamed = self._lit(lit_updates)
        # Every frame's pixels equal a fresh batch over the same draws since
        # the last clear, which is the fixed stream's own contract.
        since_clear = []
        for frame, (clear, batches) in enumerate(lit_updates):
            if clear:
                since_clear = []
            since_clear.extend(batches)
            self.assertEqual(streamed[frame][0], self._lit_fresh(since_clear))

    def test_provisional_factory_gives_a_different_colour_same_silhouette(self):
        upstream = _upstream()
        adaptive = self._lit(lighting.adapt_updates(
            upstream, lighting.provisional_material()))
        custom = self._lit(lighting.adapt_updates(
            upstream, lambda rgb: ff.Material(
                (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0.0)))
        self.assertNotEqual(adaptive[0][0], custom[0][0],
                            "the provisional material left the frame black")
        self.assertEqual(custom[0][0], bytes(SIZE * SIZE * 3))


if __name__ == "__main__":
    unittest.main()
