# SPDX-License-Identifier: GPL-3.0-only
"""Render the pasteable shaders with the optional PaperToy preview helper.

Set PAPERTOY_GLSL_HELPER to a packaged validate-glsl executable, then run
``make check TESTS=test_procedural_shaders``.
"""

import os
from pathlib import Path
import subprocess
import unittest

import render_frame


def lit_pixels(rgba):
    """Return the pixels with nonblack RGB, ignoring alpha."""
    return {i // 4 for i in range(0, len(rgba), 4)
            if rgba[i] or rgba[i + 1] or rgba[i + 2]}


class PasteableSourceTest(unittest.TestCase):
    def test_shaders_end_with_newline_for_papertoy_postamble(self):
        root = Path(__file__).parent
        for folder in ("proto", "experiments"):
            for source in sorted((root / folder).glob("pipes-*.glsl")):
                with self.subTest(source=source.name):
                    self.assertTrue(source.read_bytes().endswith(b"\n"))


class ProceduralShaderTest(unittest.TestCase):
    def setUp(self):
        candidate = os.environ.get(render_frame.ENV_HELPER)
        if not candidate or not Path(candidate).is_file():
            self.skipTest("set PAPERTOY_GLSL_HELPER to a validate-glsl helper")
        self.helper = Path(candidate)

    def check_cycle(self, shader):
        source = (Path(__file__).parent / shader).read_text()

        def at(time):
            try:
                return render_frame.render(self.helper, source, time)
            except subprocess.CalledProcessError as error:
                self.fail(f"{shader} at {time:g}s: {error}\n"
                          f"{error.stderr.decode(errors='replace')}")

        # These shaders grow for 12 s, dissolve for 1.4 s, and start a new
        # layout at 14 s. Sample within the early, dissolve, and black phases,
        # and at the start of dissolution to see each completed layout intact.
        early = lit_pixels(at(2.0))
        full = lit_pixels(at(12.0))
        self.assertTrue(early, "early growth is blank")
        self.assertGreater(len(full), 2 * len(early),
                           "completed growth should cover much more of the frame")
        min_completed = render_frame.W * render_frame.H // 20
        self.assertGreater(len(full), min_completed, "completed layout is too sparse")

        partial = lit_pixels(at(12.7))
        # At the midpoint, roughly half the lit pixels survive the tile mask.
        self.assertGreater(len(partial), len(full) / 4, "dissolve cleared too much")
        self.assertLess(len(partial), 3 * len(full) / 4, "dissolve cleared too little")
        self.assertEqual(len(partial - full), 0, "dissolve added lit pixels")
        self.assertEqual(len(lit_pixels(at(13.7))), 0, "clear phase is not black")

        next_frame = at(26.0)
        next_full = lit_pixels(next_frame)
        self.assertGreater(len(next_full), min_completed, "next layout did not grow back")
        # Compare silhouettes, not colors: a palette change is not a new layout.
        self.assertGreater(len(full ^ next_full), len(full | next_full) / 5,
                           "next completed layout should have a different silhouette")
        self.assertTrue(at(26.0) == next_frame, "same time rendered different RGBA pixels")

    def test_main_procedural_cycle(self):
        self.check_cycle("proto/pipes-procedural.glsl")

    def test_weave_cycle(self):
        self.check_cycle("experiments/pipes-weave.glsl")

    def test_polished_weave_cycle(self):
        self.check_cycle("experiments/pipes-weave-polished.glsl")

    def test_solid_weave_cycle(self):
        self.check_cycle("experiments/pipes-weave-solid.glsl")

    def test_solid_tip_occludes_and_then_reveals_rear_pipe(self):
        fixture = """
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    vec2 offset = (floor(fragCoord) - floor(iResolution.xy * 0.5)) / iResolution.y;
    vec3 eye = vec3(iTime == 2.0 ? 7.0 : 0.0, 0.0, 8.0);
    vec3 forward = normalize(vec3(0.0, 0.0, -5.0) - eye);
    vec3 right = normalize(cross(forward, vec3(0.0, 1.0, 0.0)));
    vec3 ray = forward + offset.x * right + offset.y * cross(right, forward);
    vec3 inverseRay = mix(vec3(1.0), vec3(-1.0), lessThan(ray, vec3(0.0)))
                    / max(abs(ray), vec3(0.0000001));
    float best = 100.0;
    vec3 normal = vec3(0.0);
    fragColor = vec4(0.0, 0.0, 0.0, 1.0);
    if (pipesShape(eye, ray, inverseRay, vec3(0.0, 0.0, -5.0), 0, 0, best, normal))
        fragColor.g = 1.0;
    if (iTime >= 1.0 && pipesShape(eye, ray, inverseRay, vec3(0.0), 4, -1, best, normal))
        fragColor.rgb = vec3(1.0, 0.0, 0.0);
}
"""
        start = 4 * ((render_frame.H // 2) * render_frame.W + render_frame.W // 2)
        green, red = b"\x00\xff\x00\xff", b"\xff\x00\x00\xff"
        directory = Path(__file__).parent / "experiments"
        for mode, expected in (("polished", (green, green, green)),
                               ("solid", (green, red, green)),
                               ("liquid-glass", (green, red, green))):
            with self.subTest(mode=mode):
                source = (directory / f"pipes-weave-{mode}.glsl").read_text()
                scene = source.split("void mainImage(", 1)[0] + fixture
                actual = tuple(render_frame.render(self.helper, scene, time)[start:start + 4]
                               for time in (0.0, 1.0, 2.0))
                self.assertEqual(actual, expected)

    def test_modern_weave_cycle(self):
        self.check_cycle("experiments/pipes-weave-finishes.glsl")

    def test_refractive_glass_cycle(self):
        self.check_cycle("experiments/pipes-weave-glass.glsl")

    def test_liquid_glass_cycle(self):
        self.check_cycle("experiments/pipes-weave-liquid-glass.glsl")

    def test_liquid_glass_bends_and_disperses_over_solid_silhouette(self):
        directory = Path(__file__).parent / "experiments"
        solid = (directory / "pipes-weave-solid.glsl").read_text()
        source = (directory / "pipes-weave-liquid-glass.glsl").read_text()
        debug = "const bool GLASS_DEBUG_TRANSMISSION = false;"
        index = "const float GLASS_IOR = 1.46;"
        dispersion = "const float GLASS_DISPERSION = 0.065;"
        self.assertEqual(source.count(debug), 1)
        self.assertEqual(source.count(index), 1)
        self.assertEqual(source.count(dispersion), 1)

        solid_full = render_frame.render(self.helper, solid, 12.0)
        liquid_full = render_frame.render(self.helper, source, 12.0)
        self.assertEqual(lit_pixels(liquid_full), lit_pixels(solid_full),
                         "liquid glass must keep the closed-tip solid silhouette")

        no_disp = render_frame.render(
            self.helper, source.replace(dispersion, "const float GLASS_DISPERSION = 0.0;"), 12.0
        )
        self.assertEqual(lit_pixels(no_disp), lit_pixels(liquid_full))
        self.assertTrue(no_disp != liquid_full,
                        "chromatic dispersion should change refracted crossings")

        bent = source.replace(debug, "const bool GLASS_DEBUG_TRANSMISSION = true;")
        straight = bent.replace(index, "const float GLASS_IOR = 1.0;")
        for time in (0.0625, 12.0):
            with self.subTest(time=time):
                a, b = (render_frame.render(self.helper, s, time) for s in (straight, bent))
                self.assertEqual(lit_pixels(a), lit_pixels(b))
                if time == 12.0:
                    self.assertTrue(a != b, "bending should change which rear pipe is visible")
                else:
                    self.assertTrue(a == b, "a single-cell pipe should not refract itself")

    def test_glass_bends_the_transmitted_image(self):
        path = Path(__file__).parent / "experiments/pipes-weave-glass.glsl"
        source = path.read_text()
        debug = "const bool GLASS_DEBUG_TRANSMISSION = false;"
        self.assertEqual(source.count(debug), 1)
        bent = source.replace(debug, debug.replace("false", "true"))
        index = "const float GLASS_IOR = 1.30;"
        self.assertEqual(bent.count(index), 1)
        straight = bent.replace(index, index.replace("1.30", "1.0"))
        for time in (0.0625, 12.0):
            with self.subTest(time=time):
                a, b = (render_frame.render(self.helper, s, time) for s in (straight, bent))
                self.assertEqual(lit_pixels(a), lit_pixels(b))
                if time == 12.0:
                    self.assertTrue(a != b, "bending should change which rear pipe is visible")
                else:
                    self.assertTrue(a == b, "the first pipe should not see itself in transmission")

    def test_standalone_studio_matches_combined_shader(self):
        directory = Path(__file__).parent / "experiments"
        standalone = (directory / "pipes-weave-studio.glsl").read_text()
        combined = (directory / "pipes-weave-finishes.glsl").read_text()
        for time in (3.05, 11.99, 12.7, 13.75, 14.0625):
            with self.subTest(time=time):
                self.assertTrue(render_frame.render(self.helper, standalone, time)
                                == render_frame.render(self.helper, combined, time))

    def test_modern_finishes_keep_geometry_and_legacy_lighting(self):
        parent = Path(__file__).parent / "experiments"
        original = (parent / "pipes-weave-polished.glsl").read_text()
        modern = (parent / "pipes-weave-finishes.glsl").read_text()
        setting = "#define PIPES_FINISH 1"
        self.assertEqual(modern.count(setting), 1)
        reference = render_frame.render(self.helper, original, 11.99)
        legacy = render_frame.render(self.helper, modern.replace(setting, "#define PIPES_FINISH 0"), 11.99)
        self.assertTrue(reference == legacy, "setting 0 must restore the original lighting")
        for mode in (1, 2):
            with self.subTest(mode=mode):
                source = modern.replace(setting, f"#define PIPES_FINISH {mode}")
                frame = render_frame.render(self.helper, source, 11.99)
                self.assertEqual(lit_pixels(frame), lit_pixels(reference))
                self.assertTrue(frame != reference, "finish did not change shading")

    def test_dense_cycle(self):
        self.check_cycle("experiments/pipes-dense.glsl")
