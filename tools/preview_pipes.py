# SPDX-License-Identifier: GPL-3.0-only
"""Generate a two-scene lossless Pipes preview and watch it with FFplay."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from fidelity.generated_replay import build_events_from_config, write_replay
from fidelity.offscreen import NoGLPath
from render_seeded_preview import DEFAULT_SIZE, EncoderUnavailable, _pair_arg, render_video


def _play(player: str, movie: Path) -> str | None:
    try:
        result = subprocess.run(
            [player, "-hide_banner", "-loglevel", "error", "-nostats",
             "-autoexit", "-i", str(movie)],
            stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
        )
    except OSError as error:
        return f"could not start FFplay: {error}"
    diagnosis = result.stderr.strip()
    if result.returncode != 0:
        status = f"FFplay exited with status {result.returncode}"
        return f"{status}: {diagnosis}" if diagnosis else status
    # FFplay can print a playback error and still exit zero (e.g. bad input).
    if diagnosis:
        return f"FFplay reported an error: {diagnosis}"
    return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.preview_pipes", description=__doc__)
    parser.add_argument("--mode", choices=("single", "multiple"), default="single",
                        help="growth mode (default: single)")
    parser.add_argument("--seed", type=int, default=20261206,
                        help="nonnegative route seed (default: 20261206)")
    parser.add_argument("--size", type=_pair_arg, default=DEFAULT_SIZE, metavar="WxH",
                        help="movie size (default: 640x480)")
    parser.add_argument("--out-root", type=Path, default=Path("out"),
                        help="parent for fresh run directories (default: ./out)")
    parser.add_argument("--no-play", action="store_true",
                        help="save the movie and print its path without opening FFplay")
    args = parser.parse_args(argv)
    if args.seed < 0:
        parser.error("--seed must be nonnegative")

    def fail(message: str, *, status: int = 1) -> int:
        print(f"preview_pipes: {message}", file=sys.stderr)
        return status

    player = None
    if not args.no_play:
        player = shutil.which("ffplay")
        if player is None:
            return fail("ffplay was not found on PATH. Install FFplay or use --no-play.")
    encoder = shutil.which("ffmpeg")
    if encoder is None:
        return fail("ffmpeg was not found on PATH. Install FFmpeg with FFV1 support.")

    try:
        root = args.out_root.absolute()
        root.mkdir(parents=True, exist_ok=True)
        run = Path(tempfile.mkdtemp(prefix=f"pipes-{args.mode}.", dir=root))
        movie = run / "preview.mkv"
    except OSError as error:
        return fail(f"could not create a fresh run directory under {args.out_root}: "
                    f"{error}. Use a writable --out-root.")

    config = {"seed": args.seed, "scenes": 2, "shuffle_palette": True, "mode": args.mode}
    try:
        with (run / "config.json").open("x", encoding="utf-8") as handle:
            json.dump(config, handle)
            handle.write("\n")
        events = build_events_from_config(config)
        write_replay(events, run / "replay.json")
    except KeyboardInterrupt:
        return fail("generation interrupted", status=130)
    except (OSError, TypeError, ValueError, RuntimeError) as error:
        return fail(f"could not generate replay in {run}: {error}")

    try:
        render_video(
            events, movie, size=args.size, fps=50, fixed_lighting=True,
            clear_tile_size=11, clear_tiles_per_frame=32, ffmpeg=encoder,
            log=lambda line: print(line, file=sys.stderr, flush=True),
        )
    except KeyboardInterrupt:
        return fail("render interrupted", status=130)
    except EncoderUnavailable as error:
        return fail(f"render failed in {run}: {error}. "
                    "Check that FFmpeg on PATH can encode FFV1.")
    except NoGLPath as error:
        return fail(f"render failed in {run}: {error}. "
                    "Install Mesa with software OpenGL and EGL support.")
    except (OSError, TypeError, ValueError, RuntimeError) as error:
        return fail(f"render failed in {run}: {error}")

    if player is not None:
        try:
            failure = _play(player, movie)
        except KeyboardInterrupt:
            return fail(f"playback interrupted. Movie saved at {movie}", status=130)
        if failure is not None:
            return fail(f"playback failed: {failure}\n"
                        f"Movie saved at {movie}\n"
                        "Check that FFplay can open a display, or use --no-play next time.")
    print(movie)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
