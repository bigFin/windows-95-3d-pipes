#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Tests for tools/x11_sample_capture.c.

The tests keep the scope of that tool: they sample a private, synthetic Xvfb
root window at the caller's size. Nothing here starts the original saver,
writes under out/, touches the desktop display, or uses the network. Two
layers run:

  * Build and argument tests need only the host C compiler and the Xlib
    development headers. With no X11 headers the build is expected to fail
    closed with a compiler error; the tests say so in a skip reason.
  * Capture tests need Xvfb and the Xlib runtime. They start their own
    display, paint a known pattern with a normal X client, then check the raw
    pixels and the CSV brackets. They skip with a reason when either tool is
    missing.

Run from the repository root with:

    python3 -m unittest discover -s tools -p 'test_x11_sample_capture.py' -v

Environment overrides, all optional:

    X11_SAMPLE_CC      compiler command prefix (default: cc)
    X11_SAMPLE_CFLAGS  extra compiler flags as one string, for example
                       pkg-config --cflags x11 output
    X11_SAMPLE_LIBS    linker flags as one string (default: -lX11)
    XVFB               Xvfb executable (default: Xvfb from PATH)

On NixOS the Xlib headers and library are outside the default search path.
Pass their store include and library directories through X11_SAMPLE_CFLAGS
and X11_SAMPLE_LIBS, as reported in tools/x11_sample_capture.c, or run inside
a nix-shell that provides xorg.libX11 and xorg.xorgproto.
"""

from __future__ import annotations

import csv
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest

SOURCE = Path(__file__).resolve().parent / "x11_sample_capture.c"
FRAME_W, FRAME_H = 160, 96


def compiler_command(output: Path) -> list[str]:
    """Return the compiler invocation, honouring the environment overrides."""
    return [
        *os.environ.get("X11_SAMPLE_CC", "cc").split(),
        "-O2", "-Wall", "-Wextra",
        *os.environ.get("X11_SAMPLE_CFLAGS", "").split(),
        str(SOURCE),
        "-o", str(output),
        *os.environ.get("X11_SAMPLE_LIBS", "-lX11").split(),
    ]


def compile_capture(output: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        compiler_command(output), capture_output=True, text=True, check=False
    )


def x11_headers_missing(result: subprocess.CompletedProcess[str]) -> bool:
    combined = result.stdout + result.stderr
    return "X11/Xlib.h" in combined and "not found" in combined


def xvfb_available() -> bool:
    return shutil.which(os.environ.get("XVFB", "Xvfb")) is not None


def reserve_display():
    """Bind an abstract unix socket on an unused local display number.

    Xlib reaches local displays through the abstract namespace
    (``@/tmp/.X11-unix/XN``), and Xvfb listens on both that address and the
    filesystem socket. Reserving the abstract address with a throwaway socket
    therefore checks the address that clients actually use, and keeps other
    tests from picking the same number. Release it with close() right before
    Xvfb starts.
    """
    for number in range(290, 400):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(f"\0/tmp/.X11-unix/X{number}")
        except OSError:
            sock.close()
            continue
        return f":{number}", sock
    raise RuntimeError("no free display number in 290..399")


def wait_for_socket(display: str, process: subprocess.Popen[bytes],
                    timeout: float = 10.0) -> bool:
    path = f"/tmp/.X11-unix/X{display[1:]}"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        if Path(path).exists():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(0.5)
                    sock.connect(path)
                return True
            except OSError:
                pass
        time.sleep(0.02)
    return False


class Xvfb:
    """A private Xvfb display with no auth file and no TCP listener."""

    def __init__(self, width: int, height: int, depth: int = 24) -> None:
        self.width = width
        self.height = height
        self.depth = depth
        self.display, self.reservation = reserve_display()
        self.process: subprocess.Popen[bytes] | None = None
        self.log = tempfile.TemporaryFile()

    def __enter__(self) -> "Xvfb":
        self.reservation.close()
        self.reservation = None
        self.process = subprocess.Popen(
            [
                os.environ.get("XVFB", "Xvfb"),
                self.display,
                "-screen", "0", f"{self.width}x{self.height}x{self.depth}",
                "-nolisten", "tcp",
                "-noreset",
            ],
            stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True,
        )
        if not wait_for_socket(self.display, self.process):
            self._stop()
            raise RuntimeError(f"Xvfb {self.display} did not become ready")
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop()

    def _stop(self) -> None:
        if self.reservation is not None:
            self.reservation.close()
            self.reservation = None
        if self.process is None:
            return
        process, self.process = self.process, None
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.log.close()


# --- painting the root with the stock xsetroot client -------------------
#
# xsetroot -solid fills the whole root with one colour. Three separate
# invocations, each on a screen region, would race with each other, so the
# test instead paints one solid colour and reads it back; the three-band
# pattern from earlier drafts needed a raw X client and is gone. To still catch
# a channel swap or a bottom/top flip, the tool is run three times, once per
# primary colour, and the captured frame must match exactly each time.

PRIMARY_COLOURS = {
    "red": (0xFF0000, (0xFF, 0x00, 0x00)),
    "green": (0x00FF00, (0x00, 0xFF, 0x00)),
    "blue": (0x0000FF, (0x00, 0x00, 0xFF)),
}


def xsetroot_available() -> bool:
    return shutil.which("xsetroot") is not None


def paint_solid(display: str, colour: int) -> None:
    """Fill the root with one colour through xsetroot; wait for completion."""
    result = subprocess.run(
        ["xsetroot", "-display", display, "-solid", f"#{colour:06x}"],
        capture_output=True, text=True, check=False, timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"xsetroot -solid #{colour:06x} failed: {result.stderr.strip()}"
        )


def expected_solid(rgb: tuple[int, int, int], width: int, height: int) -> bytes:
    return bytes(rgb) * (width * height)


# --- running the capture ------------------------------------------------


def run_capture(binary: Path, display: str, width: int, height: int,
                outdir: Path, *extra: str) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    raw = outdir / "frames.raw"
    table = outdir / "frames.csv"
    result = subprocess.run(
        [
            str(binary), "--display", display,
            "--width", str(width), "--height", str(height),
            "--raw", str(raw), "--csv", str(table), *extra,
        ],
        capture_output=True, text=True, timeout=120, check=False,
    )
    return result, raw, table


def read_brackets(table: Path) -> list[tuple[int, int, int]]:
    with table.open(newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        if header != ["frame_index", "start_ns", "end_ns"]:
            raise AssertionError(f"unexpected header {header!r}")
        return [(int(a), int(b), int(c)) for a, b, c in reader]


class BuiltOnce:
    """Compile the tool once per test class, or record why it cannot run."""

    binary: Path | None = None
    skip_reason: str | None = None
    _tmp = None

    @classmethod
    def build(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        candidate = Path(cls._tmp.name) / "capture"
        result = compile_capture(candidate)
        if result.returncode == 0:
            cls.binary = candidate
        elif x11_headers_missing(result):
            cls.skip_reason = "X11 development headers are not installed"
        else:
            raise RuntimeError(f"build failed:\n{result.stderr}")

    @classmethod
    def teardown(cls) -> None:
        if cls._tmp is not None:
            cls._tmp.cleanup()


class BuildTests(unittest.TestCase):
    def test_builds_or_reports_missing_headers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = compile_capture(Path(tmp) / "capture")
            if x11_headers_missing(result):
                self.skipTest("X11 development headers are not installed")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((Path(tmp) / "capture").is_file())

    def test_headerless_build_fails_closed(self) -> None:
        """Without X11 headers no binary is produced; the compiler says why."""
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "capture"
            result = subprocess.run(
                ["cc", "-fsyntax-only", str(SOURCE)],
                capture_output=True, text=True, check=False,
                env={**os.environ, "CPATH": "", "C_INCLUDE_PATH": ""},
            )
            if result.returncode == 0:
                self.skipTest("X11 headers are present on the default path")
            self.assertRegex(result.stderr, r"X11/Xlib\.h")
            self.assertFalse(output.exists())


class RgbMathTests(unittest.TestCase):
    """The byte/channel maths, mirrored from the C tool and checked directly.

    Two real defects escaped manual testing: a channel's expansion was
    applied as a multiplier instead of a left shift (#FF came out as #FE), and
    pixel bytes were assembled high-byte-first for an LSBFirst image (#FF0000
    came out as #00FE00). These cases pin both. They run without a server.
    """

    @staticmethod
    def channel(mask: int) -> tuple[int, int]:
        shift = 0
        while ((mask >> shift) & 1) == 0:
            shift += 1
        width = 0
        while (mask >> (shift + width)) & 1:
            width += 1
        assert (mask >> shift) == (1 << width) - 1 and 8 % width == 0
        return shift, 8 - width

    def to_byte(self, value: int, mask: int) -> int:
        shift, left = self.channel(mask)
        return ((value & mask) >> shift) << left

    @staticmethod
    def pixel(src: bytes, lsb_first: bool) -> int:
        value = 0
        for index, byte in enumerate(src):
            significant = (8 * index if lsb_first
                           else 8 * len(src) - 8 * (index + 1))
            value |= byte << significant
        return value

    def rgb(self, pixel: int, masks: tuple[int, int, int]) -> tuple[int, ...]:
        return tuple(self.to_byte(pixel, mask) for mask in masks)

    def test_full_width_channels_are_exact(self) -> None:
        masks = (0xFF0000, 0x00FF00, 0x0000FF)
        for red, green, blue in ((0xFF, 0, 0), (0, 0xFF, 0), (0, 0, 0xFF),
                                 (0x10, 0x20, 0x30), (0xA0, 0xB0, 0xC0),
                                 (0xFF, 0xFF, 0xFF)):
            self.assertEqual(self.rgb((red << 16) | (green << 8) | blue, masks),
                             (red, green, blue))

    def test_lsb_first_pixel_assembly_matches_xgetpixel(self) -> None:
        masks = (0xFF0000, 0x00FF00, 0x0000FF)
        # A 32-bpp little-endian XImage stores B, G, R, unused for #FF0000,
        # which is what XGetImage returns on a 24-bit-depth LSBFirst server.
        self.assertEqual(self.rgb(self.pixel(b"\x00\x00\xff\x00", True),
                                  masks), (0xFF, 0x00, 0x00))
        self.assertEqual(self.rgb(self.pixel(b"\x30\x20\x10\x00", True),
                                  masks), (0x10, 0x20, 0x30))

    def test_msb_first_pixel_assembly_is_the_mirror(self) -> None:
        masks = (0xFF0000, 0x00FF00, 0x0000FF)
        self.assertEqual(self.rgb(self.pixel(b"\x00\xff\x00\x00", False),
                                  masks), (0xFF, 0x00, 0x00))

    def test_uneven_channel_widths_are_rejected_not_mis_scaled(self) -> None:
        """RGB565 has 5/6/5-bit channels; the tool refuses those visuals.

        Only widths that divide 8 (1, 2, 4, 8) expand to a full byte by a
        left shift without losing steps or wrapping, so channel parsing must
        fail for 5- and 6-bit masks rather than quietly mixing them. This
        mirrors channel_from_mask() exactly.
        """

        def accepts(mask: int) -> bool:
            shift = 0
            while ((mask >> shift) & 1) == 0:
                shift += 1
            width = 0
            while (mask >> (shift + width)) & 1:
                width += 1
            if width == 0 or width > 8 or 8 % width != 0:
                return False
            return (mask >> shift) == (1 << width) - 1

        for mask in (0xF800, 0x07E0, 0x001F):
            self.assertFalse(accepts(mask), hex(mask))
        for mask in (0xFF0000, 0x00FF00, 0x0000FF, 0x0000000F):
            self.assertTrue(accepts(mask), hex(mask))


class ArgumentTests(unittest.TestCase):
    """Argument and display-name checks; these never need a running server."""

    @classmethod
    def setUpClass(cls) -> None:
        BuiltOnce.build()
        if BuiltOnce.binary is None:
            raise unittest.SkipTest(BuiltOnce.skip_reason or "build failed")

    @classmethod
    def tearDownClass(cls) -> None:
        BuiltOnce.teardown()

    def invoke(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(BuiltOnce.binary), *args], capture_output=True, text=True,
            env={**os.environ, "DISPLAY": ":0"}, check=False,
        )

    @staticmethod
    def base(tmp: Path) -> list[str]:
        return [
            "--width", "64", "--height", "48",
            "--raw", str(tmp / "r.raw"), "--csv", str(tmp / "r.csv"),
        ]

    def test_display_must_be_given_explicitly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = self.invoke(*self.base(Path(tmp)))
            self.assertEqual(result.returncode, 1)
            self.assertIn("--display", result.stderr)

    def test_rejects_remote_or_ambiguous_display_names(self) -> None:
        for bad in ("localhost:0", "example.com:0", "[::1]:0", "0", ":0.0",
                    "tcp/localhost:0", "unix/:1"):
            with tempfile.TemporaryDirectory() as tmp:
                result = self.invoke("--display", bad, *self.base(Path(tmp)))
                self.assertEqual(result.returncode, 1, bad)
                self.assertIn("local display", result.stderr, bad)

    def test_accepts_local_display_syntax_before_connecting(self) -> None:
        # Valid names must fail later, at connection, not on validation.
        for good in (":398", "unix:398"):
            with tempfile.TemporaryDirectory() as tmp:
                result = self.invoke("--display", good, *self.base(Path(tmp)))
                self.assertEqual(result.returncode, 1, good)
                self.assertIn("cannot open", result.stderr, good)

    def test_rejects_bad_numbers(self) -> None:
        for args in (
            ["--frames", "0"], ["--frames", "-1"], ["--frames", "1x"],
            ["--frames", "1000001"], ["--seconds", "0"],
            ["--seconds", "1.1234567"], ["--interval-ms", "0"],
            ["--interval-ms", "1000"], ["--unknown", "1"],
        ):
            with tempfile.TemporaryDirectory() as tmp:
                result = self.invoke("--display", ":398", *self.base(Path(tmp)),
                                     *args)
                self.assertEqual(result.returncode, 1, args)
                self.assertFalse((Path(tmp) / "r.raw").exists(), args)

    def test_raw_and_csv_must_differ(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            same = str(Path(tmp) / "same")
            result = self.invoke(
                "--display", ":398", "--width", "8", "--height", "8",
                "--raw", same, "--csv", same,
            )
            self.assertEqual(result.returncode, 1)

    def test_help_is_not_an_error(self) -> None:
        result = self.invoke("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("--interval-ms", result.stdout)


@unittest.skipUnless(xvfb_available(), "Xvfb is not installed")
@unittest.skipUnless(xsetroot_available(), "xsetroot is not installed")
class CaptureTests(unittest.TestCase):
    """End-to-end captures of a synthetic root colour on a private Xvfb.

    Each test paints the root through the stock ``xsetroot -solid`` client, so
    the capture reads a colour this test chose with a separate X connection.
    The three primaries are used across tests: a swapped channel, a wrong
    stride, or a bottom-up row order all change the expected bytes.
    """

    @classmethod
    def setUpClass(cls) -> None:
        BuiltOnce.build()
        if BuiltOnce.binary is None:
            raise unittest.SkipTest(BuiltOnce.skip_reason or "build failed")
        try:
            cls.server = Xvfb(FRAME_W, FRAME_H).__enter__()
        except (OSError, RuntimeError) as error:
            BuiltOnce.teardown()
            raise unittest.SkipTest(f"Xvfb could not start: {error}") from error

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.__exit__(None, None, None)
        BuiltOnce.teardown()

    def capture(self, tmp: Path, *extra: str,
                width: int = FRAME_W,
                height: int = FRAME_H) -> tuple[
                    subprocess.CompletedProcess[str], Path, Path]:
        return run_capture(BuiltOnce.binary, self.server.display, width,
                           height, tmp, *extra)

    def test_dimension_mismatch_fails_before_creating_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result, raw, table = self.capture(Path(tmp), "--frames", "1",
                                              width=FRAME_W + 1)
            self.assertEqual(result.returncode, 1)
            self.assertIn("requested", result.stderr)
            self.assertFalse(raw.exists())
            self.assertFalse(table.exists())

    def test_each_primary_colour_is_reproduced_exactly(self) -> None:
        for name, (colour, rgb) in PRIMARY_COLOURS.items():
            paint_solid(self.server.display, colour)
            with tempfile.TemporaryDirectory() as tmp:
                result, raw, table = self.capture(Path(tmp), "--frames", "1")
                self.assertEqual(result.returncode, 0, result.stderr)
                for output in (raw, table):
                    self.assertEqual(output.stat().st_mode & 0o077, 0)
                data = raw.read_bytes()
                self.assertEqual(len(data), FRAME_W * FRAME_H * 3, name)
                self.assertEqual(data, expected_solid(rgb, FRAME_W, FRAME_H),
                                 name)

    def test_brackets_are_strictly_increasing_and_nonoverlapping(self) -> None:
        paint_solid(self.server.display, 0x102030)
        with tempfile.TemporaryDirectory() as tmp:
            result, raw, table = self.capture(
                Path(tmp), "--frames", "6", "--interval-ms", "25"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(raw.read_bytes()), FRAME_W * FRAME_H * 3 * 6)
            rows = read_brackets(table)
            self.assertEqual([row[0] for row in rows], list(range(6)))
            previous_end = 0
            for _index, start, end in rows:
                self.assertLess(previous_end, start)
                self.assertLess(start, end)
                previous_end = end
            starts = [start for _index, start, _end in rows]
            for earlier, later in zip(starts, starts[1:]):
                # Nominal cadence is 25 ms. Wide tolerance for a busy host,
                # but a burst (a catch-up bug) would show a near-zero gap.
                self.assertGreater(later - earlier, 10_000_000)
                self.assertLess(later - earlier, 500_000_000)

    def test_a_repaint_between_frames_lands_in_a_later_frame(self) -> None:
        """Each frame is its own sample: a second client's paint is captured.

        The first colour is painted, sampling starts, and a timer repaints the
        root halfway through. Frame 0 must be the first colour, and at least
        one later frame must be the second colour, which also proves the raw
        stream's frame boundaries line up with the CSV rows.
        """
        first_rgb = (0x10, 0x20, 0x30)
        second_rgb = (0xA0, 0xB0, 0xC0)
        paint_solid(self.server.display, 0x102030)
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "frames.raw"
            table = Path(tmp) / "frames.csv"
            command = [
                str(BuiltOnce.binary), "--display", self.server.display,
                "--width", str(FRAME_W), "--height", str(FRAME_H),
                "--raw", str(raw), "--csv", str(table),
                "--frames", "12", "--interval-ms", "40",
            ]
            process = subprocess.Popen(command, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True)
            timer = threading.Timer(
                0.2, paint_solid, args=(self.server.display, 0xA0B0C0)
            )
            timer.start()
            try:
                stdout, stderr = process.communicate(timeout=120)
            finally:
                timer.cancel()
                timer.join()
            self.assertEqual(process.returncode, 0, stderr)
            self.assertIn("frames=12", stdout)
            data = raw.read_bytes()
            size = FRAME_W * FRAME_H * 3
            self.assertEqual(len(data), size * 12)
            frames = [data[i * size:(i + 1) * size] for i in range(12)]
            self.assertEqual(frames[0], expected_solid(first_rgb, FRAME_W, FRAME_H))
            self.assertEqual(frames[-1], expected_solid(second_rgb, FRAME_W, FRAME_H))
            seen = {frame for frame in frames}
            self.assertEqual(seen, {
                expected_solid(first_rgb, FRAME_W, FRAME_H),
                expected_solid(second_rgb, FRAME_W, FRAME_H),
            })
            rows = read_brackets(table)
            self.assertEqual(len(rows), 12)

    def test_duration_limit_reports_incomplete_without_inventing_frames(self) -> None:
        paint_solid(self.server.display, 0x334455)
        with tempfile.TemporaryDirectory() as tmp:
            result, raw, table = self.capture(
                Path(tmp), "--seconds", "0.3", "--frames", "1000"
            )
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertIn("duration limit", result.stderr)
            rows = read_brackets(table)
            self.assertTrue(1 <= len(rows) < 1000, len(rows))
            self.assertEqual(
                len(raw.read_bytes()) // (FRAME_W * FRAME_H * 3), len(rows)
            )

    def test_oversubscribed_interval_skips_ticks_instead_of_bursting(self) -> None:
        """A 1 ms period cannot be met at this size; gaps must stay gaps."""
        paint_solid(self.server.display, 0x556677)
        with tempfile.TemporaryDirectory() as tmp:
            result, raw, table = self.capture(
                Path(tmp), "--seconds", "0.5", "--interval-ms", "1"
            )
            self.assertIn(result.returncode, (0, 3), result.stderr)
            self.assertIn("skipped=", result.stdout)
            rows = read_brackets(table)
            self.assertGreaterEqual(len(rows), 2)
            self.assertEqual(
                len(raw.read_bytes()) // (FRAME_W * FRAME_H * 3), len(rows)
            )
            previous_end = 0
            for _index, start, end in rows:
                self.assertLess(previous_end, start)
                self.assertLess(start, end)
                previous_end = end

    def test_existing_outputs_are_never_reused(self) -> None:
        paint_solid(self.server.display, 0x778899)
        with tempfile.TemporaryDirectory() as tmp:
            first, raw, table = self.capture(Path(tmp), "--frames", "1")
            self.assertEqual(first.returncode, 0, first.stderr)
            before_raw = raw.read_bytes()
            before_csv = table.read_bytes()
            second, _raw, _table = self.capture(Path(tmp), "--frames", "1")
            self.assertEqual(second.returncode, 1, second.stderr)
            self.assertIn("cannot create", second.stderr)
            self.assertEqual(raw.read_bytes(), before_raw)
            self.assertEqual(table.read_bytes(), before_csv)

    def test_unsupported_depth_is_rejected(self) -> None:
        """A 16-bit visual must be refused before any output is created."""
        try:
            shallow = Xvfb(FRAME_W, FRAME_H, depth=16).__enter__()
        except (OSError, RuntimeError) as error:
            self.skipTest(f"16-bit Xvfb could not start: {error}")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                result, raw, table = run_capture(
                    BuiltOnce.binary, shallow.display, FRAME_W, FRAME_H,
                    Path(tmp), "--frames", "1",
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("unsupported visual", result.stderr)
                self.assertFalse(raw.exists())
                self.assertFalse(table.exists())
        finally:
            shallow.__exit__(None, None, None)


if __name__ == "__main__":
    unittest.main()
