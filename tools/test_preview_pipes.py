# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the preview wrapper without a real display or encoder."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from tools import preview_pipes


class PreviewPipesTest(unittest.TestCase):
    def setUp(self):
        contexts = contextlib.ExitStack()
        self.addCleanup(contexts.close)
        self.scratch = Path(contexts.enter_context(tempfile.TemporaryDirectory()))
        self.out = self.scratch / "out with spaces; not shell syntax"
        self.which = contexts.enter_context(mock.patch.object(
            preview_pipes.shutil, "which", side_effect=lambda name: f"/test/bin/{name}"))
        self.generate = contexts.enter_context(mock.patch.object(
            preview_pipes, "build_events_from_config", wraps=preview_pipes.build_events_from_config))
        self.render = contexts.enter_context(mock.patch.object(
            preview_pipes, "render_video", side_effect=self.fake_render))
        self.play = contexts.enter_context(mock.patch.object(
            preview_pipes.subprocess, "run", side_effect=self.fake_play))

    def fake_render(self, events, movie, **options):
        self.assertEqual(sum(event["kind"] == "clear" for event in events), 1)
        options["log"]("progress on stderr")
        with movie.open("xb") as handle:
            handle.write(b"completed movie fixture")

    def fake_play(self, args, **kwargs):
        self.assertEqual(Path(args[-1]).read_bytes(), b"completed movie fixture")
        return subprocess.CompletedProcess(args, 0, stderr="")

    def invoke(self, *args, use_default_root=False):
        stdout, stderr = io.StringIO(), io.StringIO()
        argv = list(args) if use_default_root else ["--out-root", str(self.out), *args]
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = preview_pipes.main(argv)
        return status, stdout.getvalue(), stderr.getvalue()

    def assert_recipe(self, stdout, root, *, mode, seed, size):
        movie = Path(stdout.strip())
        self.assertEqual(stdout, f"{movie}\n")
        self.assertEqual(movie.parent.parent, root)
        self.assertTrue(movie.parent.name.startswith(f"pipes-{mode}."))
        self.assertEqual(movie.name, "preview.mkv")
        self.assertEqual(movie.read_bytes(), b"completed movie fixture")
        config = {"mode": mode, "seed": seed, "scenes": 2, "shuffle_palette": True}
        self.generate.assert_called_once_with(config)
        self.assertEqual(json.loads((movie.parent / "config.json").read_text()), config)
        self.render.assert_called_once_with(
            mock.ANY, movie, size=size, fps=50, fixed_lighting=True,
            clear_tile_size=11, clear_tiles_per_frame=32, ffmpeg="/test/bin/ffmpeg",
            log=mock.ANY,
        )
        replay = json.loads((movie.parent / "replay.json").read_text())
        events = self.render.call_args.args[0]
        self.assertEqual(replay["events"], json.loads(json.dumps(events)))
        return movie

    def test_default_recipe_plays_completed_movie_at_native_speed(self):
        cwd = Path.cwd()
        try:
            os.chdir(self.scratch)
            status, stdout, stderr = self.invoke(use_default_root=True)
        finally:
            os.chdir(cwd)
        self.assertEqual(status, 0, stderr)
        self.assertIn("progress on stderr", stderr)
        movie = self.assert_recipe(stdout, self.scratch / "out",
                                   mode="single", seed=20261206, size=(640, 480))
        self.play.assert_called_once_with(
            ["/test/bin/ffplay", "-hide_banner", "-loglevel", "error", "-nostats",
             "-autoexit", "-i", str(movie)],
            stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
        )

    def test_multiple_overrides_and_no_play_without_ffplay(self):
        self.which.side_effect = {"ffplay": None, "ffmpeg": "/test/bin/ffmpeg"}.get
        status, stdout, stderr = self.invoke(
            "--no-play", "--mode", "multiple", "--seed", "0", "--size", "321x201")
        self.assertEqual(status, 0, stderr)
        self.assert_recipe(stdout, self.out, mode="multiple", seed=0, size=(321, 201))
        self.which.assert_called_once_with("ffmpeg")
        self.play.assert_not_called()

    def test_runs_are_unique_and_do_not_replace_existing_files(self):
        previous = self.out / "pipes-single.existing" / "preview.mkv"
        previous.parent.mkdir(parents=True)
        previous.write_bytes(b"previous movie")
        sentinel = self.out / "preview.mkv"
        sentinel.write_bytes(b"separate existing file")
        movies = []
        for _ in range(2):
            status, stdout, stderr = self.invoke("--no-play")
            self.assertEqual(status, 0, stderr)
            movies.append(Path(stdout.strip()))
        self.assertNotEqual(movies[0].parent, movies[1].parent)
        self.assertTrue(all(movie.read_bytes() == b"completed movie fixture" for movie in movies))
        self.assertEqual(previous.read_bytes(), b"previous movie")
        self.assertEqual(sentinel.read_bytes(), b"separate existing file")

    def test_invalid_configuration_does_not_start_work(self):
        for args, message in [
            (("--mode", "invalid"), "invalid choice"),
            (("--seed", "one"), "invalid int"),
            (("--seed", "-1"), "--seed must be nonnegative"),
            (("--size", "640"), "expected WxH"),
            (("--size", "0x480"), "size must be positive"),
        ]:
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as exit_:
                    preview_pipes.main(["--out-root", str(self.out), *args])
                self.assertEqual(exit_.exception.code, 2)
                self.assertIn(message, stderr.getvalue())
        self.which.assert_not_called()
        self.assertFalse(self.out.exists())
        self.generate.assert_not_called()
        self.render.assert_not_called()
        self.play.assert_not_called()

    def test_output_root_that_is_a_file_is_not_modified(self):
        self.out.write_bytes(b"existing evidence")
        status, stdout, stderr = self.invoke("--no-play")
        self.assertNotEqual(status, 0)
        self.assertEqual(stdout, "")
        self.assertIn("Use a writable --out-root", stderr)
        self.assertEqual(self.out.read_bytes(), b"existing evidence")
        self.render.assert_not_called()

    def test_missing_player_fails_before_rendering(self):
        self.which.return_value = None
        self.which.side_effect = None
        status, stdout, stderr = self.invoke()
        self.assertNotEqual(status, 0)
        self.assertEqual(stdout, "")
        self.assertIn("ffplay was not found on PATH", stderr)
        self.assertIn("--no-play", stderr)
        self.assertFalse(self.out.exists())
        self.render.assert_not_called()
        self.play.assert_not_called()

    def test_missing_encoder_in_no_play_mode_is_actionable(self):
        self.which.return_value = None
        self.which.side_effect = None
        status, stdout, stderr = self.invoke("--no-play")
        self.assertNotEqual(status, 0)
        self.assertEqual(stdout, "")
        self.assertIn("ffmpeg was not found on PATH", stderr)
        self.assertIn("FFV1", stderr)
        self.assertFalse(self.out.exists())
        self.render.assert_not_called()
        self.play.assert_not_called()

    def test_render_failures_do_not_report_or_play_a_movie(self):
        for error, explanation in [
            (preview_pipes.EncoderUnavailable("test encoder refused stream"), "encode FFV1"),
            (preview_pipes.NoGLPath("test EGL setup failed"), "Install Mesa"),
            (RuntimeError("test offscreen renderer failed"), "test offscreen renderer failed"),
        ]:
            with self.subTest(error=error):
                def fail_render(events, movie, **kwargs):
                    (movie.parent / ".preview.mkv.fixture.partial").write_bytes(b"unfinished")
                    raise error

                self.render.side_effect = fail_render
                status, stdout, stderr = self.invoke()
                self.assertNotEqual(status, 0)
                self.assertEqual(stdout, "")
                self.assertIn("render failed", stderr)
                self.assertIn(explanation, stderr)
                movie = self.render.call_args.args[1]
                self.assertFalse(movie.exists())
                self.assertTrue((movie.parent / "replay.json").is_file())
                self.play.assert_not_called()

    def test_playback_failures_preserve_the_completed_movie(self):
        for returncode, diagnosis in [(1, "Could not initialize SDL"), (0, "Could not read movie")]:
            with self.subTest(returncode=returncode):
                def fail_play(args, **kwargs):
                    self.fake_play(args, **kwargs)
                    return subprocess.CompletedProcess(args, returncode, stderr=diagnosis)

                self.play.side_effect = fail_play
                status, stdout, stderr = self.invoke()
                movie = self.render.call_args.args[1]
                self.assertNotEqual(status, 0)
                self.assertEqual(stdout, "")
                self.assertIn("playback failed", stderr)
                self.assertIn(diagnosis, stderr)
                self.assertIn(f"Movie saved at {movie}", stderr)
                self.assertEqual(movie.read_bytes(), b"completed movie fixture")

        status, stdout, stderr = self.invoke("--no-play")
        self.assertEqual(status, 0, stderr)
        self.assertNotEqual(Path(stdout.strip()).parent, movie.parent)
        self.assertEqual(movie.read_bytes(), b"completed movie fixture")


if __name__ == "__main__":
    unittest.main()
