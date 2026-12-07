#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Measure non-black decoded pixels in a saver capture without resizing it."""

import argparse
import csv
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import subprocess
import sys

from fidelity.capture_continuity import analyze


VIDEO_STREAM = "V:0"  # First video stream, excluding attached pictures.


def probe_capture(video):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", VIDEO_STREAM,
         "-show_streams", "-show_frames", "-show_entries",
         "stream=width,height:frame=width,height,pts_time",
         "-of", "json", str(video)],
        check=True, capture_output=True, text=True,
    )
    if probe.stderr:
        raise ValueError(f"ffprobe: {probe.stderr.strip()}")
    data = json.loads(probe.stdout)
    streams = data.get("streams", [])
    if not streams:
        raise ValueError("no video stream found")
    width, height = streams[0].get("width", 0), streams[0].get("height", 0)
    if width <= 0 or height <= 0:
        raise ValueError("video dimensions must be positive")

    times = []
    for index, frame in enumerate(data.get("frames", [])):
        if (frame.get("width"), frame.get("height")) != (width, height):
            raise ValueError(f"frame {index} dimensions differ from {width}x{height}")
        time = frame.get("pts_time")
        try:
            valid = time is not None and Decimal(time).is_finite()
        except InvalidOperation:
            valid = False
        if not valid:
            raise ValueError(f"frame {index} has no valid presentation timestamp")
        times.append(time)
    if not times:
        raise ValueError("ffprobe found no video frames")
    return width, height, times


def count_lit_bgr0(frame):
    """Count pixels with any nonzero color channel; ignore the fourth byte."""
    pixels, remainder = divmod(len(frame), 4)
    if remainder:
        raise ValueError("BGR0 frame requires four bytes per pixel")
    # Pack each color plane into an integer. The OR combines bytes at the
    # same pixel without a Python loop per pixel or dependence on host order.
    blue, green, red = (int.from_bytes(frame[i::4], "little") for i in range(3))
    combined = (blue | green | red).to_bytes(pixels, "little")
    return pixels - combined.count(0)


def sample_frames(raw, width, height, times, every):
    """Read every decoded frame so sampling does not change source indices."""
    frame_size = width * height * 4
    samples = []
    for index, time in enumerate(times):
        frame = raw.read(frame_size)
        if not frame:
            raise ValueError(f"frame count mismatch: decoded {index}, probed {len(times)}")
        if len(frame) != frame_size:
            raise ValueError(f"truncated raw frame {index}: got {len(frame)} of {frame_size} bytes")
        if index % every == 0:
            samples.append((index, time, count_lit_bgr0(frame)))
    if raw.read(1):
        raise ValueError(f"frame count mismatch: decoded extra data after {len(times)} probed frames")
    return samples


def measure_capture(video, every):
    width, height, times = probe_capture(video)
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-noautorotate",
        "-i", str(video), "-map", f"0:{VIDEO_STREAM}", "-fps_mode", "passthrough",
        "-c:v", "rawvideo", "-pix_fmt", "bgr0", "-f", "rawvideo", "pipe:1",
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as decoder:
        try:
            samples = sample_frames(decoder.stdout, width, height, times, every)
        except BaseException:
            # A decoder can block writing to the pipe after we stop reading.
            decoder.kill()
            raise
        if decoder.wait():
            raise ValueError(f"ffmpeg exited with status {decoder.returncode}")
    return width, height, samples


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Measure decoded pixel coverage (not lattice occupancy or reset timing). "
        "Requires ffprobe and ffmpeg on PATH."
    )
    parser.add_argument("video", type=Path, help="input capture")
    parser.add_argument("-o", "--output", type=Path, required=True, help="output TSV path")
    parser.add_argument(
        "--every", type=int, default=1, metavar="N",
        help="sample source frames 0, N, 2N, ... (default: 1)",
    )
    parser.add_argument(
        "--max-gap-ms", type=int, metavar="MS",
        help="report uninterrupted nonblack spans, splitting at larger timestamp gaps",
    )
    args = parser.parse_args(argv)
    if args.every < 1:
        parser.error("--every must be positive")
    if args.max_gap_ms is not None:
        if args.max_gap_ms <= 0:
            parser.error("--max-gap-ms must be positive")
        if args.every != 1:
            parser.error("--max-gap-ms requires every frame (--every 1)")
    continuity = None
    try:
        video = args.video.resolve(strict=True)
        if args.output.resolve() == video or (
            args.output.exists() and args.output.samefile(video)
        ):
            raise ValueError("output must not overwrite the input capture")
        width, height, samples = measure_capture(video, args.every)
        if args.max_gap_ms is not None:
            # ffprobe provides timestamp strings in seconds; preserve its
            # decimal precision when converting to integer nanoseconds.
            continuity = analyze(
                ((int(Decimal(time) * 1_000_000_000), lit) for _, time, lit in samples),
                args.max_gap_ms * 1_000_000,
            )
        pixels = width * height
        with args.output.open("w", encoding="utf-8", newline="") as output:
            writer = csv.writer(output, delimiter="\t", lineterminator="\n")
            writer.writerow(("frame_index", "presentation_time_s", "lit_pixels", "lit_percent"))
            for index, time, lit in samples:
                writer.writerow((index, time, lit, f"{100 * lit / pixels:.6f}"))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", None)
        print(f"measure_capture: {detail.strip() if detail else error}", file=sys.stderr)
        return 2

    index, time, lit = max(samples, key=lambda sample: sample[2])
    print(f"{width}x{height}; {len(samples)} sampled frames; "
          f"peak sampled coverage: {100 * lit / pixels:.6f}% "
          f"({lit}/{pixels} pixels) at frame {index}, {time} s")
    if continuity is not None:
        longest = continuity.longest
        span = (f"{longest.length} frames [{longest.first}, {longest.last})"
                if longest else "none")
        print(f"{continuity.black_samples} black frames; "
              f"{continuity.timestamp_gaps} timestamp gaps over {args.max_gap_ms} ms; "
              f"{continuity.equal_time_pairs} equal-time pairs; "
              f"{len(continuity.runs)} nonblack spans; longest: {span}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
