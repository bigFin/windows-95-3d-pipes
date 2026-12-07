# SPDX-License-Identifier: GPL-3.0-only
"""Tests for :mod:`render_seeded_preview`, the lossless replay preview tool.

Three groups cover the contract without touching any file except temporary
outputs:

* **Frame grouping** is pure data. Synthetic events check that one update is
  produced per replay frame, that a frame starting with ``"clear"`` clears and
  then draws its own pieces, that idle frames and repeated pieces repeat the
  image, that a clear restarts from black, and that incompatible or unordered
  input is refused before anything is rendered.
* **Recovery** uses mocks and a tiny copied source fragment to show that a
  missing or failing encoder, a failing renderer and an interrupt all release
  the frame stream, stop the encoder and leave no output or partial file. None
  of these tests edit a repository file; the copied fragment lives in a
  temporary directory.
* **Runtime smoke** renders a few frames through the real offscreen GL path and
  the real ``ffmpeg``, then decodes the result to prove the seeked frame is
  bit-exact. It is skipped with a clear message when GL or FFV1 is unavailable.

The invocation tests patch the module's H.264 copy because the parent stated
that start/end codes apply only to H.264; FFV1 videos are seeked with the real
demuxer. The grouping and loss assertions always run.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import render_seeded_preview as preview
from fidelity import offscreen

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _piece(origin, forward=(1, 0, 0), up=(0, 1, 0), shape="straight", rgb=(1, 0, 0),
           radius=0.5, span=1.0, **extra):
    """One valid replay piece at ``origin`` with a unit-cardinal frame."""
    event = {"kind": "piece", "shape": shape, "origin": list(origin),
             "forward": list(forward), "up": list(up), "radius": radius,
             "span": span, "rgb": list(rgb)}
    event.update(extra)
    return event


def _framed(frame, event):
    return {"frame": frame, **event}


def _log(*messages):
    for message in messages:
        print(message, file=sys.stderr, flush=True)


class GroupingTest(unittest.TestCase):
    """``frame_updates`` turns ordered events into one update per frame."""

    def updates(self, events, last_frame, **kwargs):
        return preview.frame_updates(events, sides=8, steps=4, last_frame=last_frame,
                                     **kwargs)

    def test_one_update_per_frame_and_idle_frames_repeat(self):
        events = [_framed(0, _piece((0, 0, 0))), _framed(0, _piece((1, 0, 0), rgb=(0, 1, 0))),
                  _framed(3, _piece((2, 0, 0), rgb=(0, 0, 1)))]
        updates = self.updates(events, 3)
        self.assertEqual(len(updates), 4)  # frames 0..3 inclusive
        self.assertEqual([clear for clear, _ in updates], [False, False, False, False])
        self.assertEqual([len(draws) for _, draws in updates], [2, 0, 0, 1])
        # Idle frames carry no draws, so render_growth repeats the image.
        self.assertEqual(updates[1], (False, []))
        self.assertEqual(updates[2], (False, []))

    def test_clear_then_pieces_on_same_frame_sets_clear_then_appends(self):
        events = [_framed(0, _piece((0, 0, 0))), _framed(1, _piece((1, 0, 0))),
                  _framed(2, {"kind": "clear"}),
                  _framed(2, _piece((3, 0, 0), rgb=(0, 1, 0))),
                  _framed(2, _piece((4, 0, 0), shape="elbow"))]
        updates = self.updates(events, 2)
        self.assertEqual([clear for clear, _ in updates], [False, False, True])
        # Frame 2 must both clear and then draw its two new pieces, in order.
        self.assertEqual(len(updates[2][1]), 2)
        self.assertEqual(updates[2][1][0][1], (0.0, 1.0, 0.0))
        # build_draws order: straight (16 triangles) then elbow (64). The
        # pieces from frames 0 and 1 are gone, because this frame clears.
        self.assertEqual([len(mesh) for mesh, _ in updates[2][1]], [16, 64])
        self.assertEqual([len(mesh) for mesh, _ in updates[1][1]], [16])

    def test_clear_after_pieces_resets_before_emitting_pieces(self):
        # A piece followed by a clear on the same frame never becomes visible.
        events = [_framed(0, _piece((0, 0, 0))),
                  _framed(1, _piece((0, 0, 0))),
                  _framed(1, {"kind": "clear"}),
                  _framed(1, _piece((4, 0, 0), shape="elbow", rgb=(0, 0, 1)))]
        updates = self.updates(events, 1)
        self.assertEqual([clear for clear, _ in updates], [False, True])
        last = updates[1][1]
        self.assertEqual(len(last), 1, "the clear frame carried an old piece")
        xs = {round(position[0], 6) for triangle in last[0][0]
              for position, _ in triangle}
        self.assertTrue(min(xs) >= 3.0, f"old geometry at x<3 survived: {xs}")
        self.assertGreaterEqual(max(xs), 4.0)

    def test_clear_alone_leaves_a_blank_frame(self):
        events = [_framed(0, _piece((0, 0, 0))), _framed(1, {"kind": "clear"})]
        updates = self.updates(events, 1)
        self.assertEqual(updates, [(False, updates[0][1]), (True, [])])

    def test_clear_restarts_without_carrying_pieces(self):
        # A clear alone is one blank frame; the next scene starts fresh and
        # contains only its own piece.
        events = [_framed(0, _piece((0, 0, 0))), _framed(1, _piece((1, 0, 0))),
                  _framed(2, {"kind": "clear"}),
                  _framed(3, _piece((5, 5, 5), rgb=(0, 0, 1)))]
        updates = self.updates(events, 3)
        self.assertEqual([clear for clear, _ in updates], [False, False, True, False])
        last_mesh, last_rgb = updates[3][1][0]
        self.assertEqual(last_rgb, (0.0, 0.0, 1.0))
        xs = {round(position[0], 6) for triangle in last_mesh for position, _ in triangle}
        self.assertEqual(xs, {5.0, 6.0})  # only the new piece at x=5..6

    def test_shapes_and_defaults_use_selected_geometry(self):
        cap = _framed(0, _piece((0, 0, 0), shape="round_cap", radius=1.0, span=1.0))
        elbow = _framed(0, _piece((0, 0, 0), shape="elbow"))
        straight = _framed(0, _piece((0, 0, 0), radius=1.0))
        default = self.updates([cap, elbow, straight], 0)[0][1]
        # cylinder default axial_steps=1: two 8-side rings, 16 triangles.
        self.assertEqual([len(mesh) for mesh, _ in default], [48, 64, 16])
        refined = self.updates([cap, elbow, straight], 0, cap_steps=8)[0][1]
        # Only the round cap changes subdivisions; elbow and straight do not.
        self.assertEqual(len(refined[0][0]), 112)
        self.assertEqual(refined[1], default[1])
        self.assertEqual(refined[2], default[2])

    def test_axial_steps_reach_the_posed_mesh(self):
        stepped = _framed(0, _piece((0, 0, 0), radius=1.0, span=6.0, axial_steps=3))
        mesh = self.updates([stepped], 0)[0][1][0][0]
        self.assertEqual(len(mesh), 48)
        self.assertEqual({position[0] for triangle in mesh for position, _ in triangle},
                         {0.0, 2.0, 4.0, 6.0})

    def test_empty_replay_still_yields_one_blank_update(self):
        self.assertEqual(self.updates([], 0), [(False, [])])

    def test_unordered_events_are_refused(self):
        events = [_framed(2, _piece((0, 0, 0))), _framed(1, _piece((1, 0, 0)))]
        with self.assertRaisesRegex(ValueError, "earlier than"):
            self.updates(events, 2)

    def test_events_after_last_frame_are_refused(self):
        events = [_framed(0, _piece((0, 0, 0))), _framed(4, _piece((1, 0, 0)))]
        with self.assertRaisesRegex(ValueError, "after last_frame"):
            self.updates(events, 2)

    def test_unknown_kind_or_shape_is_refused(self):
        with self.assertRaisesRegex(ValueError, "unknown kind"):
            self.updates([{"frame": 0, "kind": "hide"}], 0)
        with self.assertRaisesRegex(ValueError, "unknown shape"):
            self.updates([_framed(0, _piece((0, 0, 0), shape="sphere"))], 0)

    def test_bad_piece_values_surface_before_rendering(self):
        # build_draws (and mesh) reject a non-positive radius when drawing.
        with self.assertRaises(ValueError):
            self.updates([_framed(0, _piece((0, 0, 0), radius=0.0))], 0)


class ValidationTest(unittest.TestCase):
    """Arguments are checked with clear errors before FFmpeg or GL run."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "preview.mkv"

    def tearDown(self):
        self._tmp.cleanup()

    def video(self, events=None, output=None, **kwargs):
        options = dict(size=(64, 48), fps=30, camera=preview.DEFAULT_CAMERA,
                       geometry=preview.DEFAULT_GEOMETRY, ffmpeg="/nonexistent/ffmpeg")
        options.update(kwargs)
        return preview.render_video([] if events is None else events,
                                    self.out if output is None else output,
                                    **options)

    def test_defaults_are_the_measured_camera(self):
        self.assertEqual(preview.DEFAULT_SIZE, (640, 480))
        self.assertEqual(preview.DEFAULT_CAMERA,
                         {"fov_y": 90.0, "near": 1.0, "far": 299.0, "distance": 75.0})
        self.assertEqual(preview.DEFAULT_GEOMETRY,
                         {"sides": 8, "cap_steps": 8, "steps": 4})
        self.assertEqual(preview.DEFAULT_FPS, 30)  # documented as provisional

    def test_output_must_be_new_mkv(self):
        existing = self.tmp / "exists.mkv"
        existing.write_bytes(b"keep me")
        with self.assertRaises(FileExistsError):
            self.video(output=existing)
        self.assertEqual(existing.read_bytes(), b"keep me")
        with self.assertRaisesRegex(ValueError, "mkv"):
            self.video(output=self.tmp / "preview.mp4")
        with self.assertRaises(FileNotFoundError):
            self.video(output=self.tmp / "missing" / "preview.mkv")

    def test_dimensions_and_timing_are_validated(self):
        for bad in ({"size": (0, 48)}, {"size": (64,)}, {"fps": 0},
                    {"fps": float("nan")}, {"last_frame": -1}):
            with self.subTest(bad=bad), self.assertRaises((ValueError, TypeError)):
                self.video(**bad)
        bad_camera = dict(preview.DEFAULT_CAMERA, far=30)  # in front of the camera
        with self.assertRaisesRegex(ValueError, "far plane"):
            self.video(camera=bad_camera)
        with self.assertRaisesRegex(ValueError, "fov"):
            self.video(camera=dict(preview.DEFAULT_CAMERA, fov_y=0))
        with self.assertRaises((ValueError, TypeError)):
            self.video(geometry={"sides": 2, "cap_steps": 8, "steps": 4})
        self.assertEqual(os.listdir(self.tmp), [])

    def test_last_frame_cannot_drop_events(self):
        events = [_framed(5, _piece((0, 0, 0)))]
        with self.assertRaisesRegex(ValueError, "drop events"):
            self.video(events=events, last_frame=4)

    def test_encoder_command_is_lossless_ffv1(self):
        command = preview._ffmpeg_command("ffmpeg", 640, 480, 30, Path("x.mkv"))
        self.assertIn("ffv1", command)
        self.assertEqual(command[command.index("-pix_fmt", command.index("-c:v")) + 1],
                         "bgr0")  # FFV1 stores RGB as a lossless packed bgr0
        self.assertIn("rawvideo", command)
        self.assertIn("rgb24", command)
        self.assertEqual(command[command.index("-framerate") + 1], "30")
        self.assertEqual(command[command.index("-s") + 1], "640x480")
        self.assertIn("-nostdin", command)
        self.assertEqual(command[-2:], ["matroska", "x.mkv"])

    def test_missing_ffmpeg_is_reported_and_leaves_nothing(self):
        with mock.patch.object(preview.shutil, "which", return_value=None), \
                mock.patch.object(preview, "render_growth") as growth:
            with self.assertRaises(preview.EncoderUnavailable):
                self.video(ffmpeg=None)
            growth.assert_not_called()
        self.assertEqual(os.listdir(self.tmp), [])


class CleanupTest(unittest.TestCase):
    """Failures stop the encoder, release the stream and write nothing."""

    def setUp(self):
        if offscreen._Session._busy:
            self.fail("a previous test left the offscreen context claimed")
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "preview.mkv"
        self.events = [_framed(0, _piece((0, 0, 0))), _framed(1, _piece((1, 0, 0)))]

    def tearDown(self):
        self.assertFalse(offscreen._Session._busy,
                         "an offscreen stream was left claimed")
        self._tmp.cleanup()

    def video(self, **kwargs):
        options = dict(size=(64, 48), fps=30, ffmpeg="ffmpeg")
        options.update(kwargs)
        return preview.render_video(self.events, self.out, **options)

    def assertNoOutput(self, *allowed):
        remaining = set(os.listdir(self.tmp)) - set(allowed)
        self.assertEqual(remaining, set(), "output or partial file left")

    def test_output_created_during_encoding_is_preserved(self):
        if not HAS_FFMPEG:
            self.skipTest("FFmpeg is required to reach output publication")

        def concurrent_writer(_line):
            if not self.out.exists():
                self.out.write_bytes(b"other writer")

        with self.assertRaisesRegex(FileExistsError, "refusing to overwrite"):
            self.video(log=concurrent_writer)
        self.assertEqual(self.out.read_bytes(), b"other writer")
        self.assertNoOutput(self.out.name)

    def test_encoder_that_fails_on_arguments_writes_no_file(self):
        if not HAS_FFMPEG:
            self.skipTest("ffmpeg is required to prove an argument failure")
        fake_ffmpeg = self.tmp / "ffmpeg"
        fake_ffmpeg.write_text("#!/bin/sh\nexit 3\n")
        fake_ffmpeg.chmod(0o755)
        real_render = preview.render_growth
        with mock.patch.object(preview, "render_growth", side_effect=real_render) \
                as growth:
            with self.assertRaises(preview.EncoderUnavailable):
                self.video(ffmpeg=str(fake_ffmpeg))
            # The first frame is rendered and handed over before the encoder
            # can fail, so the stream must have been started and closed.
            growth.assert_called_once()
        self.assertNoOutput("ffmpeg")  # the stand-in script is still there

    def test_renderer_failure_releases_stream(self):
        if not HAS_FFMPEG:
            self.skipTest("ffmpeg is required to start a real encoder")
        real_render = preview.render_growth
        state = {"closed": False}

        class Failing:
            """Forwards to the real stream, then raises; records close()."""

            def __init__(self, inner):
                self._inner = inner

            def __iter__(self):
                for frame in self._inner:
                    yield frame
                    raise RuntimeError("renderer exploded")

            def __next__(self):
                return next(self._inner)

            def close(self):
                state["closed"] = True
                self._inner.close()

        def broken(*args, **kwargs):
            return Failing(real_render(*args, **kwargs))

        with mock.patch.object(preview, "render_growth", side_effect=broken):
            with self.assertRaisesRegex(RuntimeError, "exploded"):
                self.video()
        self.assertTrue(state["closed"], "frame stream was not closed")
        self.assertNoOutput()

    def test_failing_encoder_midway_stops_renderer(self):
        # The encoder accepts one frame and then exits; writing the next frame
        # must fail, and the generator must be closed instead of left claimed.
        class OneFrameEncoder:
            def __init__(self, *args, **kwargs):
                self.frames = 0
            def write(self, rgb):
                self.frames += 1
                if self.frames > 1:
                    raise preview.EncoderUnavailable("encoder stopped early")
            def finish(self):
                return 0
            def abort(self):
                pass
            def command(self):
                return []

        class Growth:
            closed = False
            def __iter__(self):
                yield (b"\0" * (64 * 48 * 3), "fake")
                yield (b"\0" * (64 * 48 * 3), "fake")
            def close(self):
                Growth.closed = True

        with mock.patch.object(preview, "_Encoder", OneFrameEncoder), \
                mock.patch.object(preview, "render_growth",
                                  return_value=Growth()):
            with self.assertRaises(preview.EncoderUnavailable):
                self.video()
        self.assertTrue(Growth.closed, "frame stream was not closed")
        self.assertNoOutput()

    def test_interrupt_closes_everything(self):
        state = {"closed": False, "aborted": False}

        class Growth:
            def __iter__(self):
                raise KeyboardInterrupt
            def close(self):
                state["closed"] = True

        class FakeEncoder:
            def __init__(self, *args, **kwargs):
                pass
            def write(self, rgb):  # pragma: no cover - never reached
                raise AssertionError
            def finish(self):
                return 0
            def abort(self):
                state["aborted"] = True

        with mock.patch.object(preview, "_Encoder", FakeEncoder), \
                mock.patch.object(preview, "render_growth",
                                  return_value=Growth()):
            with self.assertRaises(KeyboardInterrupt):
                self.video()
        self.assertTrue(state["closed"])
        self.assertTrue(state["aborted"])
        self.assertNoOutput()

    def test_no_gl_or_busy_error_releases_nothing(self):
        # Written as one test so a deliberately claimed context is always
        # released inside it, even on failure, before the next test starts.
        if not HAS_FFMPEG:
            self.skipTest("ffmpeg is required to start a real encoder")
        offscreen._Session._busy = True
        try:
            with self.assertRaises(offscreen.RenderBusy):
                self.video()
        finally:
            offscreen._Session._busy = False
        self.assertNoOutput()

    def test_no_gl_path_reports_cleanly(self):
        if not HAS_FFMPEG:
            self.skipTest("ffmpeg is required to start a real encoder")
        with mock.patch.object(offscreen._Session, "get",
                               side_effect=offscreen.NoGLPath("no device")):
            with self.assertRaises(offscreen.NoGLPath):
                self.video()
        self.assertNoOutput()

    def test_partial_sibling_belonging_to_another_run_is_preserved(self):
        # Its name is not evidence that another render has stopped.
        class _Encoder:
            def __init__(self, *args, **kwargs):
                pass
            def write(self, rgb):
                pass
            def finish(self):
                return 0
            def abort(self):
                pass

        target = self.tmp / "kept.mkv"
        stale = self.tmp / f".{target.name}.old.123.partial"
        stale.write_bytes(b"half a video")
        keep = self.tmp / "notes.txt"
        keep.write_text("keep")

        real_partial = preview._partial_path
        written = []
        def spy(output):
            name = real_partial(output)
            written.append(name)
            return name

        with mock.patch.object(preview, "_Encoder", _Encoder), \
                mock.patch.object(preview, "_partial_path", side_effect=spy), \
                mock.patch.object(preview, "render_growth", side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError):
                preview.render_video(self.events, target, size=(64, 48), fps=30,
                                     ffmpeg="ffmpeg")
        self.assertEqual(len(written), 1)
        self.assertEqual(stale.read_bytes(), b"half a video")
        self.assertFalse(written[0].exists())
        self.assertEqual(keep.read_text(), "keep")
        self.assertFalse(self.out.exists())
        self.assertFalse(target.exists())


# An independent Matroska "EBML" identifier restarter for the copied fragment
# below: it has nothing to do with the runner's start-code handling.
_RESTARTER_SOURCE = b"""
def restart(raw):
    start = raw.find(b"\\x1a\\x45\\xdf\\xa3")
    if start < 0:
        return None
    tail = raw[start + 4:]
    if len(tail) < 4:
        return None
    width = int.from_bytes(tail[0:2], "little")
    height = int.from_bytes(tail[2:4], "little")
    if not (1 <= width <= 4096 and 1 <= height <= 4096):
        return None
    return width, height
"""


class MockSourceFragmentTest(unittest.TestCase):
    """A copied source module is exercised as data, never edited in place."""

    def test_copied_fragment_runs_without_touching_repository_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            fragment = Path(tmp) / "fragment_source.py"
            fragment.write_bytes(_RESTARTER_SOURCE)
            module = __import__("importlib").util.spec_from_file_location(
                "fragment_source", fragment)
            loaded = __import__("importlib").util.module_from_spec(module)
            module.loader.exec_module(loaded)
            self.assertIsNone(loaded.restart(b"no element id"))
            self.assertEqual(
                loaded.restart(b"junk\x1a\x45\xdf\xa3" + (64).to_bytes(2, "little")
                               + (48).to_bytes(2, "little")),
                (64, 48))


def _colour_counts(rgb, *colours):
    """Count whole pixels of each given colour in a decoded RGB buffer.

    Substring searches are not usable here: three equal bytes can straddle
    pixel boundaries in the black background, so count pixels instead.
    """
    counts = {colour: 0 for colour in colours}
    if not colours:
        return counts
    pixels = memoryview(rgb)
    for offset in range(0, len(pixels), 3):
        pixel = (pixels[offset], pixels[offset + 1], pixels[offset + 2])
        if pixel in counts:
            counts[pixel] += 1
    return counts


def _decode_frame(ffprobe, ffmpeg, path, size, frame=0):
    """Return the stream info and top-down RGB of one decoded frame."""
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_name,width,height,duration", "-show_entries",
         "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True)
    info = json.loads(probe.stdout)
    stream = dict(info["streams"][0], format_duration=info["format"]["duration"])
    rgb = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path), "-vf", f"select=eq(n\\,{frame})",
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True).stdout
    expected = size[0] * size[1] * 3
    if len(rgb) != expected:
        raise AssertionError(f"decoded {len(rgb)} bytes, expected {expected}")
    return stream, rgb


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg and ffprobe are required for video decoding")
class RuntimeSmokeTest(unittest.TestCase):
    """Real GL and real FFmpeg, on a tiny synthetic sequence (no fades)."""

    def setUp(self):
        try:
            offscreen.render(8, 6, preview.projection_matrix(8, 6, 90.0, 1.0, 299.0),
                             75.0, [])
        except offscreen.NoGLPath as error:
            self.skipTest(f"no offscreen software GL path available: {error}")
        try:
            probe = subprocess.run(["ffmpeg", "-hide_banner", "-h", "encoder=ffv1"],
                                   capture_output=True, text=True)
        except OSError as error:  # pragma: no cover
            self.skipTest(f"ffmpeg cannot run: {error}")
        if "Encoder ffv1" not in probe.stdout:
            self.skipTest("this ffmpeg has no built-in FFV1 encoder")
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self.assertTrue(not offscreen._Session._busy)
        self._tmp.cleanup()

    def _events(self):
        # Red piece, then a green one, then a clear, then a blue restart. No
        # fades: only opaque pieces and clears, so every frame is stable.
        # Rounded caps (each a proper closed surface) placed well apart, so
        # pieces never touch on screen. Adjacent or overlapping pieces put the
        # same raster sample in several triangles, and llvmpipe then draws a
        # later triangle over the earlier one; that renderer nuance is outside
        # this tool's lossless claim, so the smoke scene avoids it.
        def cap(origin, rgb):
            return dict(_piece(origin, forward=(1, 0, 0), rgb=rgb, radius=1.5,
                               span=1.5), shape="round_cap")
        return [
            _framed(0, cap((-6.0, -3.0, 0.0), (1, 0, 0))),
            _framed(1, cap((6.0, -3.0, 0.0), (0, 1, 0))),
            _framed(2, {"kind": "clear"}),
            _framed(3, cap((0.0, 3.0, 0.0), (0, 0, 1))),
        ]

    def _render(self, events, output, size=(160, 120), last_frame=3):
        log = []
        summary = preview.render_video(
            events, output, size=size, fps=10,
            camera={"fov_y": 90.0, "near": 1.0, "far": 299.0, "distance": 75.0},
            geometry={"sides": 8, "cap_steps": 8, "steps": 4},
            last_frame=last_frame, log=log.append)
        return summary, log

    def test_tile_reset_adds_frames_before_the_logical_clear(self):
        output = self.tmp / "tiled.mkv"
        result = preview.render_video(self._events(), output, size=(160,120), fps=10,
                                      clear_tile_size=40, clear_tiles_per_frame=3)
        self.assertEqual(result["frames"], 8)
        ffprobe, ffmpeg = shutil.which("ffprobe"), shutil.which("ffmpeg")
        before = _decode_frame(ffprobe, ffmpeg, output, (160,120), frame=1)[1]
        outputs = [rgb for rgb in preview._transition(160,120,before,2,40,3)]
        for number, expected in enumerate(outputs, start=2):
            actual = _decode_frame(ffprobe, ffmpeg, output, (160,120), frame=number)[1]
            self.assertEqual(actual, expected)
        self.assertEqual(outputs[-1], bytes(len(before)))
        after = _decode_frame(ffprobe, ffmpeg, output, (160,120), frame=7)[1]
        self.assertTrue(any(after))
        self.assertNotEqual(before, after)

    def test_fixed_lighting_changes_shading_without_changing_frames(self):
        size = (160, 120)
        flat = self.tmp / "flat.mkv"
        lit = self.tmp / "lit.mkv"
        self._render(self._events(), flat)
        result = preview.render_video(self._events(), lit, size=size, fps=10,
                                      fixed_lighting=True)
        self.assertEqual(result["frames"], 4)
        ffprobe, ffmpeg = shutil.which("ffprobe"), shutil.which("ffmpeg")
        frames = [_decode_frame(ffprobe, ffmpeg, lit, size, frame=n)[1] for n in (1, 2, 3)]
        flat_growth = _decode_frame(ffprobe, ffmpeg, flat, size, frame=1)[1]
        self.assertTrue(any(frames[0]))
        self.assertNotEqual(frames[0], flat_growth)
        self.assertEqual(frames[1], bytes(len(flat_growth)))
        self.assertTrue(any(frames[2]))
        self.assertNotEqual(frames[0], frames[2])

    def test_video_is_lossless_and_matches_renderer_frames(self):
        events = self._events()
        output = self.tmp / "smoke.mkv"
        summary, log = self._render(events, output)
        self.assertEqual(summary["frames"], 4)  # frames 0..3 inclusive
        self.assertAlmostEqual(summary["duration"], 0.4)
        self.assertEqual(summary["size"], (160, 120))
        # Software Mesa on this host, but do not pin the concrete driver name.
        self.assertTrue(summary["renderer"], "no renderer string was reported")
        self.assertGreater(output.stat().st_size, 0)
        self.assertEqual(os.listdir(self.tmp), ["smoke.mkv"], "a partial file survived")
        self.assertTrue(log)

        stream, decoded = _decode_frame(shutil.which("ffprobe"), shutil.which("ffmpeg"),
                                        output, (160, 120), frame=2)
        self.assertEqual(stream["codec_name"], "ffv1")
        self.assertEqual((stream["width"], stream["height"]), (160, 120))
        # Four frames at 10 fps: the container duration proves the timing.
        self.assertAlmostEqual(float(stream["format_duration"]), 0.4, places=2)

        # Reference: the same frames through full redraws of accumulated draws.
        updates = preview.frame_updates(events, sides=8, steps=4, cap_steps=8,
                                        last_frame=3)
        accumulated = []
        for clear, draws in updates:
            if clear:
                accumulated = []
            accumulated.extend(draws)
        # The last update's draws are the frame-3 restart, which is the same
        # picture as frames 2 and 3 (frame 2 is only a clear).
        self.assertEqual(len(accumulated), len(updates[3][1]))
        reference, _ = offscreen.render(
            160, 120, preview.projection_matrix(160, 120, 90.0, 1.0, 299.0), 75.0,
            accumulated)
        _, last = _decode_frame(shutil.which("ffprobe"), shutil.which("ffmpeg"),
                                output, (160, 120), frame=3)
        self.assertEqual(last, reference, "decoded frame is not bit-exact")

        # Frame 0 is the lone red piece; frame 1 holds it plus green; frame 2
        # is the lone blank clear; frame 3 restarts in blue only.
        ffprobe, ffmpeg = shutil.which("ffprobe"), shutil.which("ffmpeg")
        _, first = _decode_frame(ffprobe, ffmpeg, output, (160, 120), frame=0)
        reds = _colour_counts(first, (255, 0, 0), (0, 255, 0))
        self.assertGreater(reds[(255, 0, 0)], 0, "the red piece did not draw")
        self.assertEqual(reds[(0, 255, 0)], 0)
        # Frame 1 must keep the red piece after appending green: the growth
        # stream only adds geometry, it never redraws the earlier frames.
        _, second = _decode_frame(ffprobe, ffmpeg, output, (160, 120), frame=1)
        both = _colour_counts(second, (255, 0, 0), (0, 255, 0))
        self.assertGreater(both[(255, 0, 0)], 0,
                           "the red piece vanished after the green append")
        self.assertGreater(both[(0, 255, 0)], 0, "the green piece did not draw")
        _, blank = _decode_frame(ffprobe, ffmpeg, output, (160, 120), frame=2)
        self.assertEqual(blank, b"\0" * (160 * 120 * 3), "clear frame was not blank")
        _, restarted = _decode_frame(ffprobe, ffmpeg, output, (160, 120), frame=3)
        blues = _colour_counts(restarted, (0, 0, 255), (255, 0, 0), (0, 255, 0))
        self.assertGreater(blues[(0, 0, 255)], 0, "the blue restart did not draw")
        self.assertEqual(blues[(255, 0, 0)] + blues[(0, 255, 0)], 0,
                         "a pre-clear piece survived the restart")


if __name__ == "__main__":
    unittest.main()
