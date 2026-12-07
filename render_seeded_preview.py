# SPDX-License-Identifier: GPL-3.0-only
"""Render ordered replay JSON to a watchable, lossless FFV1 preview video.

This is a developer tool, not the public shader and not a claim about the
original screensaver. It joins three pieces that already exist and adds only
the frame-by-frame glue:

* :func:`fidelity.replay.load` reads and validates an ordered JSON replay, for
  example the output of ``python3 -m fidelity.generated_replay config.json
  replay.json``;
* :func:`render_replay.build_draws` turns the pieces that became visible on a
  frame into posed triangles in draw order;
* :func:`fidelity.offscreen.render_growth` keeps one framebuffer and draws only
  the new pieces for each frame, so idle frames repeat the image and a
  ``"clear"`` empties colour *and* depth before that frame's new pieces.

The frames stream straight into ``ffmpeg`` as raw top-down RGB24, encoded with
FFV1 (lossless) into a new ``.mkv``. No intermediate image files are written,
so a long run does not leave gigabytes of PPM on disk.

Frames and timing
-----------------
The replay numbers frames; the video needs a fixed cadence. ``--fps`` states,
in plain words, how many replay frames pass per second of video. The default of
30 is *provisional*: no measured cadence is claimed yet. Nothing is retimed
per event, so a whole scene plays at the replay's own frame spacing.

By default, frames 0 through the replay's last event frame are rendered
inclusive. Each mapped event lands on its source frame. Frames follow the
replay clock rather than draw updates:

* a frame with no events repeats the previous image;
* a ``"clear"`` on a frame clears first, then draws that same frame's pieces,
  so the blank *clear* frame appears only when a clear has no pieces beside it;
* a clear is never merged into the following frame. The renderer clears depth
  as well as colour, so a single-frame "clear plus pieces" differs from a clear
  held for an extra frame; both are produced faithfully, and the tests compare
  both against a full redraw.

With ``--clear-tile-size`` the movie inserts a procedural tile transition
before each replay clear. This changes only movie timing, not replay events.

The replay contract only appends and clears, so growth is append-only by
construction. A caller of :func:`frame_updates` with something else is refused
rather than rendering a frame that quietly drops geometry.

Camera and detail
-----------------
The defaults are the measured fixed-function camera on this Wine run:
90 degree vertical field of view, near plane 1, far plane 299 and camera
distance 75 (one of the numbers in ``docs/fidelity-plan.md``). The default
geometry (8 sides, 8 round-cap latitude steps, 4 elbow steps) is a coarse,
provisional mesh chosen for a watchable preview. All are explicit options.

Safety
------
The output path must be a new ``.mkv`` path. An existing file is never
overwritten, and nothing is written under the output's name until ``ffmpeg``
has reported success: the encoder writes to ``NAMEDIR/.NAME.<random>.partial``
on the same filesystem, then links the finished file to the final path
without replacing any existing file. This requires a filesystem that
supports hard links. Any normal error (missing
``ffmpeg``, an encoder that refuses the stream, no GL path, a renderer error,
an interrupt) closes both sides, deletes the partial file and leaves no output.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping, Sequence
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from fidelity.camera import projection_matrix
from fidelity.fixed_function import Light, Material, render_fixed_growth
from fidelity.generated_clear import clear_batches
from fidelity.generated_lighting import adapt_updates
from fidelity.offscreen import render_growth
from fidelity.replay import SHAPES, load
from render_replay import build_draws
from replay_clear import replay as apply_clear

__all__ = [
    "DEFAULT_CAMERA",
    "DEFAULT_FPS",
    "DEFAULT_GEOMETRY",
    "DEFAULT_SIZE",
    "EncoderUnavailable",
    "PreviewError",
    "frame_updates",
    "render_video",
    "main",
]

DEFAULT_SIZE = (640, 480)
DEFAULT_FPS = 30  # Provisional; not a measured cadence.
DEFAULT_CAMERA = {"fov_y": 90.0, "near": 1.0, "far": 299.0, "distance": 75.0}
DEFAULT_GEOMETRY = {"sides": 8, "cap_steps": 8, "steps": 4}

# Observed direction and ambient state; the material below is a preview model.
PREVIEW_LIGHT = Light((90, 90, 150), (.1,)*3, (1,)*3, (1,)*3,
                      positional=False, model_ambient=(1,)*3)


def _preview_material(rgb):
    return Material(tuple(.18 * c for c in rgb), rgb, (.35,)*3, 32)

# One encoded frame is (width * height * 3) bytes; refuse absurd allocations.
_MAX_FRAME_BYTES = 1 << 30


class PreviewError(RuntimeError):
    """A refused or failed preview with a message meant for the console."""


class EncoderUnavailable(PreviewError):
    """``ffmpeg`` is missing, not executable, or did not accept its arguments."""


# --- validation ------------------------------------------------------------

def _integer(name: str, value, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    return value


def _real(name: str, value, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    result = float(value)
    if result != result or result in (float("inf"), float("-inf")):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if positive and result <= 0.0:
        raise ValueError(f"{name} must be positive, got {value!r}")
    return result


def _pair(name: str, value, *, minimum: int) -> tuple[int, int]:
    try:
        first, second = value
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be two integers") from None
    return (_integer(f"{name}[0]", first, minimum=minimum),
            _integer(f"{name}[1]", second, minimum=minimum))


def _output_path(output) -> Path:
    """Resolve the destination and refuse anything but a new ``.mkv`` file."""
    target = Path(output)
    if target.suffix.lower() != ".mkv":
        raise ValueError(f"output must end in .mkv, got {target.name!r}")
    if not target.name or target.name.startswith("."):
        raise ValueError(f"output must have a visible file name, got {target.name!r}")
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"refusing to overwrite existing output: {target}")
    parent = target.parent
    if not parent.is_dir():
        raise FileNotFoundError(f"output directory does not exist: {parent}")
    if not os.access(parent, os.W_OK | os.X_OK):
        raise PermissionError(f"output directory is not writable: {parent}")
    return target.absolute()


def _check_options(size, fps, camera, geometry, *, last_frame):
    width, height = _pair("size", size, minimum=1)
    if width * height * 3 > _MAX_FRAME_BYTES:
        raise ValueError(f"frame size {width}x{height} is unreasonably large")
    rate = _real("fps", fps, positive=True)
    if rate > 1000.0:
        raise ValueError(f"fps must be at most 1000, got {rate!r}")
    if not isinstance(camera, Mapping):
        raise TypeError("camera must be a mapping")
    _missing = {"fov_y", "near", "far", "distance"} - set(camera)
    if _missing:
        raise ValueError(f"camera is missing keys: {sorted(_missing)}")
    fov = _real("fov_y", camera["fov_y"])
    near = _real("near", camera["near"], positive=True)
    far = _real("far", camera["far"], positive=True)
    distance = _real("distance", camera["distance"])
    if not 0.0 < fov < 180.0:
        raise ValueError(f"fov_y must be in (0, 180) degrees, got {fov!r}")
    if not near < far:
        raise ValueError(f"far ({far!r}) must be greater than near ({near!r})")
    # The offscreen renderer places a world point at eye depth (distance - z).
    # The replay camera sits 75 units out, and the lattice here reaches z = +49,
    # so a far plane beyond distance - 49 would intersect the scene through the
    # camera; refuse that instead of silently clipping the near half.
    if distance - far > -49.0:
        raise ValueError(
            f"camera distance {distance!r} and far plane {far!r} would clip the "
            f"scene at z=+49; require distance - far <= -49")
    if not isinstance(geometry, Mapping):
        raise TypeError("geometry must be a mapping")
    _missing = {"sides", "cap_steps", "steps"} - set(geometry)
    if _missing:
        raise ValueError(f"geometry is missing keys: {sorted(_missing)}")
    sides = _integer("geometry['sides']", geometry["sides"], minimum=3)
    cap_steps = _integer("geometry['cap_steps']", geometry["cap_steps"], minimum=2)
    steps = _integer("geometry['steps']", geometry["steps"], minimum=1)
    if not (isinstance(last_frame, int) and last_frame >= 0):
        raise ValueError(f"last_frame must be a non-negative integer, got {last_frame!r}")
    return (width, height), rate, (fov, near, far, distance), (sides, cap_steps, steps)


# --- replay frames to renderer updates -------------------------------------

def _is_mapping(value) -> bool:
    return isinstance(value, Mapping)


def frame_updates(events: Sequence[Mapping], *, sides: int, steps: int,
                  cap_steps: int | None = None, last_frame: int) -> list:
    """Return one ``(clear_before, new_draws)`` update per replay frame.

    ``events`` are validated in the shape :func:`fidelity.replay.load` returns.
    The result covers frames ``0..last_frame`` inclusive. Pieces are grouped by
    frame and converted in file order with :func:`render_replay.build_draws`,
    so a frame whose first event is ``"clear"`` clears and then draws its own
    pieces; any other frame appends. An event that would hide a visible piece -
    anything but append or clear - is refused with ``ValueError`` because the
    growth stream cannot represent it.

    ``cap_steps`` selects the round-cap latitude count; ``None`` uses
    ``steps``, exactly like :func:`render_replay.build_draws`.
    """
    last = _integer("last_frame", last_frame, minimum=0)
    groups: dict[int, list] = {}
    clears: set[int] = set()
    last_seen = 0
    for index, event in enumerate(events):
        if not _is_mapping(event):
            raise ValueError(f"events[{index}] must be a mapping")
        frame = event.get("frame")
        if isinstance(frame, bool) or not isinstance(frame, int):
            raise ValueError(f"events[{index}].frame must be an integer")
        if frame < last_seen:
            raise ValueError(
                f"events[{index}].frame {frame} is earlier than {last_seen}")
        last_seen = frame
        if frame > last:
            raise ValueError(f"events[{index}].frame {frame} is after last_frame {last}")
        kind = event.get("kind")
        if kind == "clear":
            # Only pieces *after* the last clear on this frame are visible.
            groups[frame] = []
            clears.add(frame)
        elif kind == "piece":
            if event.get("shape") not in SHAPES:
                raise ValueError(
                    f"events[{index}] has unknown shape {event.get('shape')!r}")
            groups.setdefault(frame, []).append(event)
        else:
            raise ValueError(f"events[{index}] has unknown kind {kind!r}")

    updates = []
    for frame in range(last + 1):
        pieces = groups.get(frame, ())
        if pieces:
            # build_draws validates every piece only when it builds the draws.
            new_draws = list(build_draws(pieces, sides, steps, cap_steps=cap_steps))
        else:
            new_draws = []
        updates.append((frame in clears, new_draws))
    return updates


# --- encoder ---------------------------------------------------------------

def _ffmpeg_command(binary: str, width: int, height: int, fps: float,
                    target: Path) -> list[str]:
    """FFV1 in Matroska, raw top-down RGB24 in, viewable lossless RGB out."""
    return [
        binary, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
        "-framerate", f"{fps:.10g}", "-i", "-",
        "-an", "-c:v", "ffv1", "-level", "3", "-pix_fmt", "bgr0",
        "-f", "matroska", str(target),
    ]


def _locate_ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if not binary:
        raise EncoderUnavailable(
            "ffmpeg was not found on PATH; install it or pass --ffmpeg")
    return binary


class _Encoder:
    """One ffmpeg process writing raw RGB24 frames into a new file."""

    def __init__(self, binary: str, width: int, height: int, fps: float,
                 target: Path):
        self.width = width
        self.height = height
        self._target = target
        self._command = _ffmpeg_command(binary, width, height, fps, target)
        try:
            self.process = subprocess.Popen(
                self._command, stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except OSError as error:
            raise EncoderUnavailable(
                f"could not start ffmpeg ({binary}): {error}") from error
        self._frames = 0
        self._closed = False

    def write(self, rgb: bytes) -> None:
        expected = self.width * self.height * 3
        if len(rgb) != expected:
            raise PreviewError(
                f"renderer returned {len(rgb)} bytes, expected {expected}")
        if self.process.poll() is not None:
            raise EncoderUnavailable(
                f"ffmpeg stopped early: {self._stderr_tail()}")
        try:
            self.process.stdin.write(rgb)
            # Push each frame through instead of letting it sit in a buffer:
            # a late encoder failure then surfaces on the next frame, and the
            # frame stream can be closed cleanly in order.
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as error:
            raise EncoderUnavailable(
                f"ffmpeg closed its input: {self._stderr_tail()}") from error
        self._frames += 1

    def _stderr_tail(self) -> str:
        try:
            text = self.process.stderr.read() or b""
        except (OSError, ValueError):
            text = b""
        message = text.decode("utf-8", "replace").strip()
        return message or "no diagnostic output"

    def finish(self) -> int:
        """Close stdin, wait, and return the exit status (raising on failure)."""
        return_status = -1
        try:
            self.process.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            return_status = self.process.wait()
        finally:
            self._closed = True
        # Read the diagnosis before closing the pipe: on a clean exit it is
        # empty, and the pipe must not outlive the encoder object.
        diagnosis = "" if return_status == 0 else self._stderr_tail()
        if self.process.stderr and not self.process.stderr.closed:
            self.process.stderr.close()
        if return_status != 0:
            raise EncoderUnavailable(
                f"ffmpeg failed with status {return_status}: {diagnosis}")
        if self._frames == 0:
            raise PreviewError("no frames were encoded")
        return return_status

    def abort(self) -> None:
        """Stop the encoder without waiting for a clean end of stream."""
        if self._closed:
            return
        self._closed = True
        try:
            if self.process.stdin and not self.process.stdin.closed:
                self.process.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.process.stderr and not self.process.stderr.closed:
            self.process.stderr.close()

    def __del__(self):
        # The normal path calls finish() or abort(); this only keeps a Popen
        # pipe from being reported as unclosed if a test forgets both.
        try:
            self.abort()
        except Exception:  # pragma: no cover - interpreter shutdown
            pass

    @property
    def command(self) -> list[str]:
        return list(self._command)


# --- the video -------------------------------------------------------------

def _partial_path(target: Path) -> Path:
    """A hidden, uniquely named file beside the target, on the same filesystem."""
    handle, name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".partial", dir=target.parent)
    os.close(handle)
    os.unlink(name)  # ffmpeg creates it; an existing empty file would survive a failure
    return Path(name)


def _transition(width, height, before, seed, tile_size, tiles_per_frame):
    """Yield snapshots through a fully black tile reset, without mutating before."""
    for batch in clear_batches(width, height, seed, tile_size=tile_size,
                               tiles_per_frame=tiles_per_frame):
        if batch:
            before = apply_clear(width, height, before, batch)
            yield before


def render_video(events, output, *, size=DEFAULT_SIZE, fps=DEFAULT_FPS,
                  camera=DEFAULT_CAMERA, geometry=DEFAULT_GEOMETRY,
                  ffmpeg: str | None = None, last_frame: int | None = None,
                  clear_tile_size: int | None = None, clear_tiles_per_frame: int = 64,
                  clear_seed: int = 0, fixed_lighting: bool = False,
                  log=None) -> dict:
    """Render ``events`` into a new ``output`` ``.mkv`` and return a summary.

    ``events`` is the list from :func:`fidelity.replay.load`. Raises
    :class:`PreviewError` (or its subclass :class:`EncoderUnavailable`) on any
    failure, after cleaning up the partial file; no complete-looking output is
    left behind. ``log`` receives one progress line per ``log_every`` frames
    when given; nothing is printed otherwise.
    """
    target = _output_path(output)
    events = list(events)
    observed_last = 0
    for index, event in enumerate(events):
        if not _is_mapping(event) or not isinstance(event.get("frame"), int):
            raise ValueError(f"events[{index}] is not a loaded replay event")
        observed_last = max(observed_last, event["frame"])
    if last_frame is None:
        last_frame = observed_last
    else:
        last_frame = _integer("last_frame", last_frame, minimum=0)
        if last_frame < observed_last:
            raise ValueError(
                f"last_frame {last_frame} would drop events up to frame {observed_last}")
    (width, height), rate, frustum, counts = _check_options(
        size, fps, camera, geometry, last_frame=last_frame)
    fov, near, far, distance = frustum
    sides, cap_steps, steps = counts
    if clear_tile_size is not None:
        _integer("clear_tile_size", clear_tile_size, minimum=1)
    _integer("clear_tiles_per_frame", clear_tiles_per_frame, minimum=1)
    _integer("clear_seed", clear_seed, minimum=0)
    if not isinstance(fixed_lighting, bool):
        raise TypeError("fixed_lighting must be a bool")
    # frame_updates validates shapes and ordering before any process starts.
    updates = frame_updates(events, sides=sides, steps=steps,
                            cap_steps=cap_steps, last_frame=last_frame)
    if fixed_lighting:
        updates = adapt_updates(updates, _preview_material)
    projection = projection_matrix(width, height, fov, near, far)

    binary = ffmpeg or _locate_ffmpeg()
    partial = _partial_path(target)
    encoder = None
    stream = None
    try:
        encoder = _Encoder(binary, width, height, rate, partial)
        try:
            if fixed_lighting:
                stream = render_fixed_growth(width, height, projection, distance, updates,
                                             light=PREVIEW_LIGHT, depth_compare="lequal")
            else:
                stream = render_growth(width, height, projection, distance, updates,
                                       depth_compare="lequal")
            renderer = ""
            previous = None
            for number, (rgb, renderer) in enumerate(stream):
                if log is not None and (number % 250 == 0 or number == last_frame):
                    log(f"frame {number}/{last_frame} ({renderer})")
                if clear_tile_size is not None and updates[number][0] and previous is not None:
                    for transition in _transition(width, height, previous,
                                                  clear_seed + number, clear_tile_size,
                                                  clear_tiles_per_frame):
                        encoder.write(transition)
                encoder.write(rgb)
                previous = rgb
        finally:
            closer = getattr(stream, "close", None)
            if closer is not None:
                closer()
        encoder.finish()
        frames = encoder._frames
        # Only now is the output visible, and only under its final name.
        try:
            os.link(partial, target)
        except FileExistsError:
            raise FileExistsError(f"refusing to overwrite existing output: {target}")
        else:
            os.unlink(partial)
        return {
            "output": target, "frames": frames, "size": (width, height),
            "fps": rate, "duration": frames / rate, "renderer": renderer,
        }
    except BaseException:
        if stream is not None:
            closer = getattr(stream, "close", None)
            if closer is not None:
                closer()
        if encoder is not None:
            encoder.abort()
        try:
            partial.unlink()
        except FileNotFoundError:
            pass
        raise


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="render_seeded_preview",
        description="Render ordered replay JSON to a new lossless FFV1 .mkv.")
    parser.add_argument("replay", type=Path,
                        help="ordered replay JSON, e.g. from fidelity.generated_replay")
    parser.add_argument("output", type=Path, help="new .mkv path")
    parser.add_argument("--fps", type=float, default=DEFAULT_FPS,
                        help=f"replay frames per second of video (provisional; "
                             f"default {DEFAULT_FPS})")
    parser.add_argument("--size", type=_pair_arg, default=DEFAULT_SIZE,
                        metavar="WxH", help="frame size, default 640x480")
    parser.add_argument("--last-frame", type=int,
                        help="stop after this replay frame; default is the last event")
    parser.add_argument("--fov-y", type=float, default=DEFAULT_CAMERA["fov_y"])
    parser.add_argument("--near", type=float, default=DEFAULT_CAMERA["near"])
    parser.add_argument("--far", type=float, default=DEFAULT_CAMERA["far"])
    parser.add_argument("--distance", type=float, default=DEFAULT_CAMERA["distance"])
    parser.add_argument("--sides", type=int, default=DEFAULT_GEOMETRY["sides"])
    parser.add_argument("--cap-steps", type=int, default=DEFAULT_GEOMETRY["cap_steps"],
                        help="round-cap latitude steps")
    parser.add_argument("--steps", type=int, default=DEFAULT_GEOMETRY["steps"],
                        help="elbow subdivision steps")
    parser.add_argument("--ffmpeg", help="ffmpeg binary to use (default: from PATH)")
    parser.add_argument("--fixed-lighting", action="store_true",
                        help="try directional GL lighting with provisional materials")
    parser.add_argument("--clear-tile-size", type=int, help="insert square-tile clears (pixels)")
    parser.add_argument("--clear-tiles-per-frame", type=int, default=64)
    parser.add_argument("--clear-seed", type=int, default=0)
    args = parser.parse_args(argv)
    camera = {"fov_y": args.fov_y, "near": args.near, "far": args.far,
              "distance": args.distance}
    geometry = {"sides": args.sides, "cap_steps": args.cap_steps, "steps": args.steps}
    try:
        events = load(args.replay)["events"]
    except (OSError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    try:
        summary = render_video(
            events, args.output, size=args.size, fps=args.fps, camera=camera,
            geometry=geometry, ffmpeg=args.ffmpeg, last_frame=args.last_frame,
            clear_tile_size=args.clear_tile_size, clear_tiles_per_frame=args.clear_tiles_per_frame,
            clear_seed=args.clear_seed,
            fixed_lighting=args.fixed_lighting,
            log=lambda line: print(line, file=sys.stderr, flush=True))
    except KeyboardInterrupt:
        parser.exit(130, f"{parser.prog}: interrupted; no output written\n")
    except (OSError, TypeError, ValueError, RuntimeError) as error:
        # RenderBusy and NoGLPath are RuntimeError subclasses, so a stuck or
        # missing renderer also reports cleanly here.
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(f"{summary['output']}: {summary['frames']} frames at "
          f"{summary['fps']:g} fps ({summary['duration']:.3f} s), "
          f"{summary['size'][0]}x{summary['size'][1]}, {summary['renderer']}")
    return 0


def _pair_arg(text: str) -> tuple[int, int]:
    """``WxH`` on the command line; raises ``ArgumentTypeError`` via argparse."""
    parts = text.lower().replace(",", "x").split("x")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"expected WxH, got {text!r}")
    try:
        width, height = int(parts[0]), int(parts[1])
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected WxH, got {text!r}") from None
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError(f"size must be positive, got {text!r}")
    return width, height


if __name__ == "__main__":
    raise SystemExit(main())
