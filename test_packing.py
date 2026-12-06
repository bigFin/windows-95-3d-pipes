# SPDX-License-Identifier: GPL-3.0-only
"""Scheduling and packing regression tests for make_shader.py.

These tests pin down behavior that was wrong before and could regress:

  * LINK is emitted in slot*SCENES+scene order, so scene 1 and 2 read their own
    slots and SEGMENT ranges (scenes 1-2 once rendered blank);
  * a pipe's spawn event creates no cylinder: its first drawn link is the
    second event in the global schedule;
  * interleaved pipes keep their exact global event indices, so timing follows
    the global ``events`` order rather than per-pipe concatenation;
  * the start-cell packing uses 3 bits per axis, so cell 4 (the far face on a
    grid-5 scene) round-trips instead of wrapping to 0;
  * a turn at a packet boundary is recorded so the last link of one 32-link
    packet ends in an elbow toward the next packet's first direction;
  * the pipe's final link never draws an elbow.

The render tests need a GLSL helper.  Set ``PAPERTOY_GLSL_HELPER`` to a
`validate-glsl` executable to enable them; without it they are skipped, not
failed, so a plain `python3 -m unittest` run still works.

Run:
    python3 -m unittest test_packing
    PAPERTOY_GLSL_HELPER=/path/to/validate-glsl python3 -m unittest test_packing
"""

import os
import pathlib
import subprocess
import unittest

import make_shader as m


# --- small scene builders -------------------------------------------------

def straight(start, axis, count, sign=1):
    p = [list(start)]
    for _ in range(count):
        q = list(p[-1])
        q[axis] += sign
        p.append(q)
    return p


def zigzag(count):
    """A within-grid path of `count` links: bounce x between 0 and 6."""
    p = [[0, 0, 0]]
    sign = 1
    for _ in range(count):
        q = list(p[-1])
        q[0] += sign
        if q[0] > 6 or q[0] < 0:
            sign = -sign
            q = list(p[-1])
            q[0] += sign
        p.append(q)
    return p


def L_turn(start, first_axis, first_count, second_axis, second_count):
    p = straight(start, first_axis, first_count)
    for _ in range(second_count):
        q = list(p[-1])
        q[second_axis] += 1
        p.append(q)
    return p


def scene_from_paths(paths, spawn_at):
    """A synthetic routes scene: each pipe spawns at spawn_at[pid] and then
    emits one event per route link on consecutive global ticks, so events from
    different pipes interleave in global order like the real generator."""
    pending = []
    for pid, path in enumerate(paths):
        pending.append((spawn_at[pid], pid))
        for k in range(len(path) - 1):
            pending.append((spawn_at[pid] + 1 + k, pid))
    pending.sort(key=lambda item: (item[0], item[1]))
    events, steps, lengths = [], [], [0] * len(paths)
    for tick, pid in pending:
        lengths[pid] += 1
        events.append([pid, lengths[pid], 0])
        steps.append(tick)
    return {"seed": 1, "events": events, "steps": steps,
            "paths": [list(map(list, p)) for p in paths],
            "free_left": 0, "grid": 5, "min_straight": 2}


def link_quad(links, slot, scene, scenes):
    """LINK[slot*SCENES + scene] as a tuple from build()'s flat list."""
    return links[slot * scenes + scene]


def helper_path():
    candidate = os.environ.get("PAPERTOY_GLSL_HELPER")
    if candidate and pathlib.Path(candidate).is_file():
        return pathlib.Path(candidate)
    return None


def render(helper, glsl, t):
    import re
    timed = re.sub(r"\biTime\b", "(" + repr(float(t)) + ")", glsl)
    out = subprocess.run([str(helper), "--preview-glsl"], input=timed.encode(),
                         capture_output=True, timeout=120, check=True).stdout
    return out.split(b"\n", 1)[1]


def lit(rgba):
    return sum(1 for i in range(0, len(rgba), 4)
               if rgba[i] or rgba[i + 1] or rgba[i + 2])


def same_frame(a, b):
    if lit(a) != lit(b):
        return False
    return max((abs(x - y) for x, y in zip(a, b)), default=0) <= 2


# --- pure packing / schedule tests ---------------------------------------

class PackingTest(unittest.TestCase):
    def test_spawn_creates_no_link(self):
        paths = [straight([0, 0, 0], 0, 4), straight([0, 2, 0], 0, 2)]
        scene = scene_from_paths(paths, [0, 1])
        _, links, _, _, _ = m.build({"grid": 5, "scenes": [scene]})
        k0 = [k for k, e in enumerate(scene["events"]) if e[0] == 0]
        k1 = [k for k, e in enumerate(scene["events"]) if e[0] == 1]
        self.assertEqual(link_quad(links, 0, 0, 1)[0] & 0xFFFF, k0[1])
        self.assertEqual(link_quad(links, 1, 0, 1)[0] & 0xFFFF, k1[1])

    def test_interleaved_events_follow_global_order(self):
        paths = [straight([0, 0, 0], 0, 3), straight([0, 2, 0], 0, 3),
                 straight([0, 4, 0], 0, 3)]
        scene = scene_from_paths(paths, [0, 3, 6])
        events = scene["events"]
        _, links, event_indices, _, slots = m.build({"grid": 5, "scenes": [scene]})
        for slot in range(slots):
            quad = link_quad(links, slot, 0, 1)
            want = [k for k, e in enumerate(events) if e[0] == slot][1:]
            self.assertEqual(quad[0] & 0xFFFF, want[0], f"slot {slot} start")
            self.assertEqual(quad[0] >> 16, len(want), f"slot {slot} visible")
            self.assertEqual(event_indices[quad[3]:quad[3] + len(want)], want)

    def test_scene_order_matches_emission(self):
        a = [straight([0, 0, 0], 0, 2), straight([0, 2, 0], 2, 2)]
        b = [straight([4, 4, 4], 2, 2, sign=-1),
             straight([4, 2, 4], 1, 2, sign=-1)]
        scenes = [scene_from_paths(a, [0, 1]), scene_from_paths(b, [0, 1])]
        _, links, _, _, slots = m.build({"grid": 5, "scenes": scenes})
        self.assertEqual(len(links), slots * 2)
        self.assertEqual(link_quad(links, 0, 0, 2)[1], 0)
        self.assertEqual(link_quad(links, 0, 1, 2)[1], 2)
        self.assertEqual(link_quad(links, 0, 1, 2)[2] & 0xFF, 1)

    def test_start_cell_3bit_round_trip(self):
        for x in range(5):
            for y in range(5):
                for z in range(5):
                    cell = (x, y, z)
                    words = [0, 0, 0, m.pack_start(cell)]
                    self.assertEqual(m.unpack_start(words), cell)

    def test_far_face_start(self):
        path = straight([4, 4, 4], 2, 2, sign=-1)
        words, _ = m.pack_route(m.world(path), 0)
        self.assertEqual(m.unpack_start(words), (4, 4, 4))

    def test_continuation_start_matches_31st_cell(self):
        pts = m.world(zigzag(40))
        w0, end0 = m.pack_route(pts, 0)
        w1, _ = m.pack_route(pts, 32)
        self.assertEqual(m.unpack_start(w1), m.cell_of(end0))
        _, end1 = m.unpack_route(w0, m.unpack_start(w0), 32)
        self.assertEqual(end1, m.cell_of(end0))

    def test_turn_at_packet_boundary(self):
        p = zigzag(32)                       # 32 links, ends inside the grid
        x, y, z = p[-1]
        q = [x, y, min(z + 1, 6)]
        if q == p[-1]:
            q = [x, y, max(z - 1, 0)]
        p.append(q)                          # link 32 turns along z
        for _ in range(3):
            z2 = p[-1][2] + 1 if p[-1][2] < 6 else p[-1][2] - 1
            p.append([p[-1][0], p[-1][1], z2])
        words, _, _, _, _ = m.build(
            {"grid": 5, "scenes": [scene_from_paths([p], [0])]})
        a, b = words[:4], words[4:]
        first, end = m.unpack_route(a, m.unpack_start(a), 32)
        second, _ = m.unpack_route(b, m.unpack_start(b), 4)
        self.assertEqual(end, m.unpack_start(b))
        self.assertNotEqual(m.cell_delta(first[-2], end), m.cell_delta(end, second[0]))

    def test_last_link_has_no_elbow(self):
        path = L_turn([0, 0, 0], 0, 1, 2, 1)    # 2 links; link 0 turns
        _, links, events, _, _ = m.build(
            {"grid": 5, "scenes": [scene_from_paths([path], [0])]})
        self.assertEqual(links[0][0] >> 16, 2)
        self.assertEqual(events, [1, 2])

    def test_emitted_shader_structure(self):
        path = L_turn([0, 0, 0], 0, 2, 1, 2)
        routes = {"grid": 5,
                  "scenes": [scene_from_paths([path], [0]),
                             scene_from_paths([path], [0])]}
        words, links, masks, meta, slots = m.build(routes)
        glsl = m.emit_glsl(words, links, masks, slots, meta)
        self.assertIn("LINK[slot * SCENES + scene]", glsl)
        self.assertIn("ROUTE[firstSegment + b]", glsl)
        self.assertIn("EVENT[eventOffset + index]", glsl)
        self.assertIn("segment(firstSegment, b + 1)", glsl)
        self.assertIn("if (index + 1 < visible)", glsl)
        self.assertIn("const float STEP_SECONDS = 0.36;", glsl)


# --- optional render tests (need PAPERTOY_GLSL_HELPER) -------------------

class RenderTest(unittest.TestCase):
    def setUp(self):
        self.helper = helper_path()
        if self.helper is None:
            self.skipTest("set PAPERTOY_GLSL_HELPER to a validate-glsl helper")

    def _build(self, routes):
        words, links, masks, meta, slots = m.build(routes)
        return m.emit_glsl(words, links, masks, slots, meta), meta

    def test_two_scenes_render_identically(self):
        path = L_turn([0, 0, 0], 0, 4, 1, 3)
        routes = {"grid": 5,
                  "scenes": [scene_from_paths([path], [0]),
                             scene_from_paths([path], [0])]}
        glsl, meta = self._build(routes)
        cycle = float(m.scene_seconds(meta))
        links = len(path) - 1
        f0 = render(self.helper, glsl, links * m.STEP_SECONDS)
        f1 = render(self.helper, glsl, cycle + links * m.STEP_SECONDS)
        self.assertGreater(lit(f0), 0, "scene 0 blank")
        self.assertGreater(lit(f1), 0, "scene 1 blank (scene offset broken)")
        self.assertTrue(same_frame(f0, f1),
                        "equal routes render differently per scene")

    def test_interleaved_pipes_both_visible(self):
        a = straight([0, 0, 0], 0, 3)
        b = straight([0, 3, 0], 0, 3)
        glsl, _ = self._build(
            {"grid": 5, "scenes": [scene_from_paths([a, b], [0, 1])]})
        first_only, _ = self._build(
            {"grid": 5, "scenes": [scene_from_paths([a], [0])]})
        frame = render(self.helper, glsl, 3 * m.STEP_SECONDS)
        self.assertTrue(same_frame(frame, render(self.helper, first_only, 2 * m.STEP_SECONDS)))
        with_second = render(self.helper, glsl, 5 * m.STEP_SECONDS)
        self.assertGreater(lit(with_second), lit(frame))

    def test_checked_in_demo_has_visible_growth_in_every_scene(self):
        shader = pathlib.Path(__file__).with_name("proto") / "pipes-shared.glsl"
        glsl = shader.read_text()
        cycle = 125 * m.STEP_SECONDS + m.HOLD_SECONDS + m.DISSOLVE_SECONDS
        for scene in range(3):
            with self.subTest(scene=scene):
                early = render(self.helper, glsl, scene * cycle + 8)
                full = render(self.helper, glsl, scene * cycle + 45)
                self.assertGreater(lit(full), max(4000, 2 * lit(early)))


if __name__ == "__main__":
    unittest.main()
