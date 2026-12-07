# SPDX-License-Identifier: GPL-3.0-only
"""Record a short Wine experiment on a private X11 display."""

import argparse
from configparser import ConfigParser, Error as ConfigError
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import subprocess


def stop_group(process):
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except ProcessLookupError:
        process.wait()
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def start_display(authority, log):
    """Own an X server only if there isn't an existing setup display."""
    if Path("/tmp/.X11-unix/X194").exists() or Path("/tmp/.X194-lock").exists():
        if not authority.is_file():
            raise RuntimeError("display :194 is not available for the private capture")
        return None
    authority.parent.mkdir(parents=True, exist_ok=True)
    authority.touch(mode=0o600)
    subprocess.run(
        ["xauth", "-f", str(authority), "add", ":194", "MIT-MAGIC-COOKIE-1",
         secrets.token_hex(16)], check=True, stderr=subprocess.DEVNULL,
    )
    reader, writer = os.pipe()
    display = None
    try:
        with log.open("xb") as transcript:
            display = subprocess.Popen(
                ["Xvfb", ":194", "-screen", "0", "640x480x24", "-nolisten", "tcp",
                 "-auth", str(authority), "-displayfd", str(writer)],
                pass_fds=(writer,), stdout=transcript, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        os.close(writer)
        writer = None
        if not select.select([reader], [], [], 8)[0] or os.read(reader, 32) != b"194\n":
            raise RuntimeError(f"private Xvfb display did not start; see {log}")
        return display
    except BaseException:
        stop_group(display)
        raise
    finally:
        os.close(reader)
        if writer is not None:
            os.close(writer)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run", help="new output name (letters, digits, hyphens, underscores)")
    ap.add_argument("--seconds", type=int, default=45)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg with x11grab enabled")
    ap.add_argument("--wine", required=True, help="absolute path to Wine")
    args = ap.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.run):
        ap.error("invalid run name")
    if not 5 <= args.seconds <= 600 or not 1 <= args.fps <= 120:
        ap.error("give 5–600 seconds and 1–120 fps")
    if not Path(args.wine).is_absolute():
        ap.error("--wine must be an absolute path")

    root = Path(__file__).resolve().parent
    private = root / "out/osr2-private"
    authority = private / "WineXauthority"
    launcher = root / "run_wine_saver.sh"
    out = private / "wine-capture"
    out.mkdir(parents=True, exist_ok=True)
    video, log, record, display_log = (
        out / f"{args.run}.{ext}" for ext in ("mkv", "log", "json", "xvfb.log")
    )
    if any(path.exists() for path in (video, log, record, display_log)):
        ap.error("run already exists; choose a new name")

    env = dict(os.environ, DISPLAY=":194", XAUTHORITY=str(authority))
    command = [
        args.ffmpeg, "-nostdin", "-n", "-loglevel", "warning",
        "-stats_period", "0.1", "-progress", "pipe:1", "-nostats",
        "-f", "x11grab", "-draw_mouse", "0", "-framerate", str(args.fps),
        "-video_size", "640x480", "-i", ":194", "-t", str(args.seconds),
        "-map", "0:v:0", "-c:v", "ffv1", "-level", "3", "-pix_fmt", "bgr0",
        "-fps_mode", "passthrough", str(video),
    ]
    display = recorder = saver = None
    try:
        display = start_display(authority, display_log)
        recorder = subprocess.Popen(command, env=env, stdout=subprocess.PIPE,
                                    start_new_session=True)
        # FFmpeg sends progress only after it has opened the display. Discard
        # the remaining progress output so long captures cannot fill the pipe.
        with recorder.stdout as progress:
            if not select.select([progress], [], [], 8)[0] or not progress.readline():
                raise RuntimeError("recorder did not start; check Xvfb and FFmpeg x11grab")
            config = ConfigParser(interpolation=None, strict=False)
            config.optionxform = str
            config.read(private / "wine-home/.wine/drive_c/windows/control.ini",
                        encoding="latin-1")
            section = "Screen Saver.3DPipes"
            with record.open("x") as metadata:
                json.dump({
                    "run": args.run, "width": 640, "height": 480,
                    "requested_fps": args.fps, "seconds": args.seconds,
                    "wine": str(Path(args.wine).resolve()),
                    "ffmpeg": args.ffmpeg,
                    "wine_debug": os.environ.get("WINEDEBUG", "-all"),
                    "saved_settings": dict(config[section]) if section in config else None,
                }, metadata, indent=2)
                metadata.write("\n")
            with log.open("xb") as transcript:
                saver = subprocess.Popen(
                    ["bash", str(launcher), args.wine, "/s"],
                    stdout=transcript, stderr=subprocess.STDOUT, start_new_session=True,
                )
            for _ in progress:
                if saver.poll() not in (None, 0):
                    raise RuntimeError(f"saver failed; see {log}")
        if recorder.wait() != 0:
            raise RuntimeError("FFmpeg recording failed")
        if saver.poll() is not None:
            raise RuntimeError(f"saver quit before recording finished; see {log}")
    except (OSError, RuntimeError, ConfigError, subprocess.CalledProcessError,
            KeyboardInterrupt) as error:
        ap.exit(1, f"Capture stopped: {error or 'interrupted'}\n")
    finally:
        stop_group(saver)
        stop_group(recorder)
        stop_group(display)
    print(video)
    print("Compatibility capture only. Check for nonblack frames and full resets.")


if __name__ == "__main__":
    main()
