# SPDX-License-Identifier: GPL-3.0-only
"""Exercise synthetic replay events through the independent renderer inputs."""

import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from compare_frame import read_ppm
from fidelity.mesh import cylinder, elbow, round_cap
from fidelity.offscreen import NoGLPath, render
from fidelity.replay import load, rotate, to_world
from render_replay import draws_at, main


class RenderReplayTest(unittest.TestCase):
    def test_round_cap_has_axial_and_radial_extents(self):
        mesh = round_cap(1, 2, 8, 4)
        self.assertEqual(len(mesh), 48)
        points = [p for triangle in mesh for p, _ in triangle]
        self.assertEqual({min(p[2] for p in points), max(p[2] for p in points)}, {-2, 2})
        for x, y, z in points:
            self.assertAlmostEqual(x*x + y*y + z*z/4, 1)

    def test_pose_growth_clear_and_restart(self):
        straight = dict(frame=1, kind="piece", shape="straight",
                        origin=[2, 3, 4], forward=[1, 0, 0], up=[0, 1, 0],
                        radius=1, span=2, rgb=[1, 0, 0])
        elbow = dict(straight, frame=2, shape="elbow", origin=[4, 3, 4],
                     span=2, rgb=[0, 1, 0])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "replay.json"
            path.write_text(json.dumps({"events": [straight, elbow,
                            dict(frame=3, kind="clear"), dict(straight, frame=4)]}))
            events = load(path)["events"]
        self.assertEqual(list(draws_at(events, 0, 8, 4)), [])
        mesh, color = next(draws_at(events, 1, 8, 4))
        self.assertEqual(color, (1, 0, 0))
        self.assertEqual({p[0] for tri in mesh for p, _ in tri}, {2, 4})
        self.assertEqual(len(list(draws_at(events, 2, 8, 4))), 2)
        self.assertEqual(list(draws_at(events, 3, 8, 4)), [])
        self.assertEqual(list(draws_at(events, 4, 8, 4)), [(mesh, color)])

    def test_cap_steps_do_not_change_elbows(self):
        cap = dict(frame=1, kind="piece", shape="round_cap", origin=[0, 0, 0],
                   forward=[0, 0, 1], up=[0, 1, 0], radius=1, span=2, rgb=[1, 0, 0])
        elbow = dict(cap, shape="elbow")
        default = list(draws_at([cap, elbow], 1, 8, 4))
        refined = list(draws_at([cap, elbow], 1, 8, 4, cap_steps=8))
        self.assertEqual([len(mesh) for mesh, _ in default], [48, 64])
        self.assertEqual(len(refined[0][0]), 112)
        self.assertEqual(default[1], refined[1])

    def test_straight_axial_steps_reach_posed_mesh(self):
        straight = dict(frame=1, kind="piece", shape="straight", origin=[0, 0, 0],
                        forward=[1, 0, 0], up=[0, 1, 0], radius=1, span=6,
                        rgb=[1, 0, 0], axial_steps=3)
        mesh, _ = next(draws_at([straight], 1, 8, 4))
        self.assertEqual(len(mesh), 48)
        self.assertEqual({p[0] for tri in mesh for p, _ in tri}, {0, 2, 4, 6})

    def test_cached_draws_match_pointwise_pose_and_own_output(self):
        local = {"straight": cylinder(1, 2, 8, axial_steps=3),
                 "elbow": elbow(1, 2, 8, 4), "round_cap": round_cap(1, 2, 8, 4)}
        events = [
            dict(frame=1, kind="piece", shape=shape, origin=origin,
                 forward=[0, -1, 0], up=[0, 0, -1], radius=1, span=2,
                 rgb=[1, 0, 0], **({"axial_steps": 3} if shape == "straight" else {}))
            for origin in ([1, -2, 5], [3, 4, -6]) for shape in local
        ]
        observed = list(draws_at(events, 1, 8, 4))
        for event, (mesh, _) in zip(events, observed, strict=True):
            origin, forward, up = (event[k] for k in ("origin", "forward", "up"))
            expected = [tuple((to_world(origin, forward, up, p), rotate(forward, up, n))
                              for p, n in triangle) for triangle in local[event["shape"]]]
            self.assertEqual(mesh, expected)
        observed[0][0].clear()
        self.assertEqual(len(observed[3][0]), len(local["straight"]))

    def test_cli_renders_and_checks_existing_output(self):
        straight = dict(frame=1, kind="piece", shape="straight",
                        origin=[-1, 0, 0], forward=[1, 0, 0], up=[0, 1, 0],
                        radius=0.5, span=2, rgb=[1, 0, 0])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "replay.json"
            output = Path(tmp) / "frame.ppm"
            path.write_text(json.dumps({"events": [straight]}))
            args = [str(path), str(output), "--frame", "1", "--fov-y", "90",
                    "--near", "1", "--far", "30", "--distance", "3"]
            try:
                render(2, 2, (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1), 1, [])
            except NoGLPath as error:
                self.skipTest(str(error))
            with redirect_stdout(StringIO()):
                main(args)
            width, height, data = read_ppm(output)
            self.assertEqual((width, height), (640, 480))
            self.assertIn(b"\xff\0\0", data)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                main(args)
            self.assertEqual(error.exception.code, 2)
            self.assertEqual(read_ppm(output)[2], data)
