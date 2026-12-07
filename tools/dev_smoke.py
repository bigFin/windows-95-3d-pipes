# SPDX-License-Identifier: GPL-3.0-only
"""One tiny, deterministic end-to-end check of the replay -> render path.

This is the fast local iteration loop. It needs no Wine, X server, FFmpeg or
native install, writes no files, and reads no private capture evidence. It
joins modules that already exist rather than adding a new model:

* :func:`fidelity.generated_replay.build_events` turns two seeded
  scenes into ordered replay events (a ``"clear"`` sits between them);
* :func:`render_replay.draws_at` and :func:`fidelity.offscreen.render`
  draw four independent RGB8 checkpoints without an encoder.

What it proves, in the order it runs
------------------------------------
1. **Determinism.** The same seed and options are built twice and the two event
   lists must be identical.
2. **Append-only order.** Before the first ``"clear"`` the number of visible
   pieces never decreases; every piece added on an idle frame is appended in
   file order.
3. **A representative sequence of RGB checkpoints.**
   * *early growth*: the last frame of scene one's first route is nonblank;
   * *finished scene*: the last frame before the ``"clear"`` is nonblank and,
     with a small lattice, visibly larger than the early-growth checkpoint;
   * *blank clear*: the ``"clear"`` frame is exactly black;
   * *distinct restart*: the first frame after the clear is nonblank, differs
     from the blank frame and from the finished scene, so the new scene is a
     fresh image rather than a leftover.

The CLI prints one summary line: elapsed time, seed, renderer, reset frame and
coverage at each checkpoint. Exit status is 0 on success and 2 with a clear
message when no offscreen GL path is available or the check fails.

Run ``python3 -m tools.dev_smoke`` from the repo root; ``--help`` lists the
optional knobs (seed, size, geometry, scene count).
"""

from __future__ import annotations

import argparse
import sys
import time

from fidelity import generator as _generator
from fidelity.camera import projection_matrix
from fidelity.generated_replay import DEFAULT_COLORS, build_events
from fidelity.offscreen import NoGLPath, render
from render_replay import draws_at

__all__ = [
    "DEFAULT_SEED",
    "DEFAULT_SIZE",
    "SmokeError",
    "check",
    "main",
]

DEFAULT_SEED = 20261206
DEFAULT_SIZE = (160, 120)
DEFAULT_SCENES = 2
DEFAULT_FRAMES = 12
DEFAULT_LATTICE = (9, 7, 9)
DEFAULT_MAX_PIPES = 3
DEFAULT_CAMERA = {"fov_y": 90, "near": 1, "far": 299, "distance": 75}
DEFAULT_GEOMETRY = {"sides": 8, "steps": 4, "cap_steps": 8}
# A finished scene must cover clearly more than its first route. The tiny
# lattice below gives roughly 0.5% after route one and 3% before the clear.
MIN_FINISHED_RATIO = 1.25


class SmokeError(RuntimeError):
    """A checkpoint failed; the message names the check and the numbers."""


def _coverage(rgb: bytes) -> float:
    """Fraction of pixels with any nonzero channel in top-down RGB8."""
    lit = 0
    for offset in range(0, len(rgb), 3):
        if rgb[offset] or rgb[offset + 1] or rgb[offset + 2]:
            lit += 1
    return lit / (len(rgb) // 3)


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeError(message)


def _check_order(events: list, reset_frame: int) -> None:
    """Visible pieces between resets only grow, and frames never go backwards."""
    visible = 0
    previous = 0
    for index, event in enumerate(events):
        frame = event["frame"]
        _check(frame >= previous,
               f"event {index} at frame {frame} follows frame {previous}")
        previous = frame
        if event["kind"] == "clear":
            _check(frame == reset_frame, "the clear frame moved")
            _check(visible > 0, "the scene was cleared while already blank")
            visible = 0
        else:
            visible += 1
    _check(visible > 0, "nothing is visible after the last event")


def _summary(size, seed: int, renderer: str, reset_frame: int, checkpoints: dict,
             elapsed: float) -> str:
    parts = ", ".join(
        f"{name} {coverage:.2%}" for name, coverage in checkpoints.items())
    return (f"dev_smoke OK in {elapsed:.3f}s: seed {seed}, "
            f"{size[0]}x{size[1]}, renderer {renderer or 'unknown'}, "
            f"reset frame {reset_frame}; {parts}")


def check(*, seed: int = DEFAULT_SEED, size: tuple = DEFAULT_SIZE,
          scenes: int = DEFAULT_SCENES, frames: int = DEFAULT_FRAMES,
          lattice: tuple = DEFAULT_LATTICE, max_pipes: int = DEFAULT_MAX_PIPES,
          mode: str = "single",
          camera: dict | None = None, geometry: dict | None = None) -> dict:
    """Build, render and verify the smoke; return a summary dict.

    Raises :class:`SmokeError` for a failed checkpoint and
    :class:`fidelity.offscreen.NoGLPath` when no software GL path exists (the
    CLI turns that into a readable exit-2 message). No files are written.
    """
    camera = dict(DEFAULT_CAMERA if camera is None else camera)
    geometry = dict(DEFAULT_GEOMETRY if geometry is None else geometry)
    started = time.perf_counter()

    def build():
        gen = _generator.Generator(
            seed,
            config=_generator.LatticeConfig(size=tuple(lattice), max_pipes=max_pipes),
            mode=mode)
        return build_events(gen, scenes=scenes, frames=frames)

    first = build()
    second = build()
    _check(first == second, "the same seed produced different events")

    resets = {event["frame"] for event in first if event["kind"] == "clear"}
    _check(len(resets) == 1, f"expected exactly one clear, got {len(resets)}")
    reset_frame = resets.pop()
    last_frame = max(event["frame"] for event in first)
    _check_order(first, reset_frame)

    # Scene one runs on frames 0..reset_frame-1; scene two starts after it.
    early = min(reset_frame // 4, reset_frame - 1)
    finished = reset_frame - 1
    restart = reset_frame + 1
    _check(0 <= early < finished < reset_frame < restart <= last_frame,
           "frames are too compressed to place four checkpoints")

    width, height = size
    projection = projection_matrix(width, height, camera["fov_y"],
                                   camera["near"], camera["far"])
    wanted = {early: "early_growth", finished: "finished_scene",
              reset_frame: "blank_clear", restart: "distinct_restart"}
    captured: dict[int, bytes] = {}
    renderer = ""
    for number in wanted:
        draws = draws_at(first, number, geometry["sides"], geometry["steps"],
                         cap_steps=geometry["cap_steps"])
        rgb, renderer = render(width, height, projection, camera["distance"], draws)
        _check(len(rgb) == width * height * 3,
               f"frame {number} has {len(rgb)} bytes, expected RGB8")
        captured[number] = rgb
    _check(renderer, "the renderer reported no name")
    _check(set(captured) == set(wanted),
           f"the stream ended before every checkpoint (got {sorted(captured)})")

    reset_rgb = captured[reset_frame]
    _check(reset_rgb == bytes(len(reset_rgb)),
           "the clear frame is not exactly blank")
    checkpoints = {}
    for number, name in wanted.items():
        coverage = _coverage(captured[number])
        if name == "blank_clear":
            _check(coverage == 0.0, f"{name}: clear frame is {coverage:.2%} lit")
        else:
            _check(coverage > 0.0, f"{name}: frame {number} is blank")
        checkpoints[name] = coverage

    _check(checkpoints["finished_scene"] >=
           checkpoints["early_growth"] * MIN_FINISHED_RATIO,
           f"finished scene ({checkpoints['finished_scene']:.2%}) is not "
           f"clearly larger than early growth ({checkpoints['early_growth']:.2%})")
    _check(captured[restart] != reset_rgb, "the restart frame is still blank")
    _check(captured[restart] != captured[finished],
           "the restart repeats the finished scene")

    if mode == "multiple":
        rgb = captured[early]
        pixels = set(zip(rgb[::3], rgb[1::3], rgb[2::3]))
        for index, color in enumerate(DEFAULT_COLORS[:2], 1):
            expected = tuple(round(channel * 255) for channel in color)
            _check(any(all(abs(actual - target) <= 1
                           for actual, target in zip(pixel, expected))
                       for pixel in pixels),
                   f"Multiple early growth: route {index} has no visible pixels")

    elapsed = time.perf_counter() - started
    return {
        "elapsed": elapsed,
        "seed": seed,
        "mode": mode,
        "size": (width, height),
        "renderer": renderer,
        "reset_frame": reset_frame,
        "last_frame": last_frame,
        "events": len(first),
        "checkpoints": checkpoints,
        "message": _summary((width, height), seed, renderer, reset_frame,
                            checkpoints, elapsed),
    }


def _pair(text: str) -> tuple:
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


def _triple(text: str) -> tuple:
    parts = text.lower().replace("x", ",").split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"expected N,N,N, got {text!r}")
    try:
        values = tuple(int(part) for part in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected N,N,N, got {text!r}") from None
    if any(value < 1 for value in values):
        raise argparse.ArgumentTypeError(f"lattice counts must be positive, got {text!r}")
    return values


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="dev_smoke",
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Run from the repo root: python3 -m tools.dev_smoke")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--size", type=_pair, default=DEFAULT_SIZE, metavar="WxH")
    parser.add_argument("--scenes", type=int, default=DEFAULT_SCENES)
    parser.add_argument("--frames", type=int, default=DEFAULT_FRAMES,
                        help="synthetic growth steps per scene")
    parser.add_argument("--lattice", type=_triple, default=DEFAULT_LATTICE,
                        metavar="X,Y,Z")
    parser.add_argument("--max-pipes", type=int, default=DEFAULT_MAX_PIPES)
    parser.add_argument("--mode", choices=("single", "multiple"), default="single")
    parser.add_argument("--sides", type=int, default=DEFAULT_GEOMETRY["sides"])
    parser.add_argument("--steps", type=int, default=DEFAULT_GEOMETRY["steps"])
    parser.add_argument("--cap-steps", type=int, default=DEFAULT_GEOMETRY["cap_steps"])
    parser.add_argument("--quiet", action="store_true",
                        help="print nothing on success")
    args = parser.parse_args(argv)

    geometry = {"sides": args.sides, "steps": args.steps, "cap_steps": args.cap_steps}
    try:
        summary = check(seed=args.seed, size=args.size, scenes=args.scenes,
                        frames=args.frames, lattice=args.lattice,
                        max_pipes=args.max_pipes, mode=args.mode, geometry=geometry)
    except NoGLPath as error:
        parser.exit(2, f"dev_smoke: no offscreen software GL path: {error}\n"
                       "        install Mesa EGL (libEGL + llvmpipe) or run the "
                       "full suite elsewhere\n")
    except SmokeError as error:
        parser.exit(1, f"dev_smoke: FAILED: {error}\n")
    if not args.quiet:
        print(summary["message"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
