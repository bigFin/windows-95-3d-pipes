# Fast local captures of original screensavers

The short loop is **verified saver → isolated Wine → lossless recording**.
Use it to study the original program's behavior without setting up Windows
for every run. The result is a Wine compatibility capture, not a reference for
native Windows pixels or timing. See [the OSR2 reference report](osr2-reference.md)
for the provenance and limits of the Pipes results.

## Set up once

1. Put verified media in ignored `out/osr2-private/`. For Pipes, use the
   English `000-45234` OEM ISO and check the SHA-256 in the reference report.
   Extract only the cabinet and saver you need. For example, from the repo root:

   ```sh
   umask 077
   p=out/osr2-private
   mkdir -p "$p/cabs" "$p/wine-input" "$p/wine-home"
   bsdtar -xf "$p/WINDOWS95B.iso" -C "$p/cabs" win95/win95_17.cab
   cabextract -q -s -F SSPIPES.SCR -p "$p/cabs/win95/win95_17.cab" \
     > "$p/wine-input/SSPIPES.SCR"
   sha256sum "$p/wine-input/SSPIPES.SCR"
   ```

   The result must match the report. The launcher also checks it before
   every execution. Neighbor-cabinet warnings are harmless for this specific
   extraction if the hash matches; other files may span cabinets.
2. For the settings dialog only, run an authenticated Xvfb display in a separate
   terminal. The capture command can start and stop its own display later. This setup uses
   display `:194`; check that it is free first. The launcher was tested on NixOS
   with `bwrap`, Wine WoW64 11.0, and the Mesa driver from `/run/opengl-driver`.
   Other distributions will need equivalent system-library mounts.
   On NixOS, give `nix-build` an output link under `out/osr2-private/` for
   Wine and FFmpeg if you plan to return later. A bare store path from
   `--no-out-link` can disappear during garbage collection.

   ```sh
   umask 077
   p="$PWD/out/osr2-private"
   touch "$p/WineXauthority"
   xauth -f "$p/WineXauthority" add :194 MIT-MAGIC-COOKIE-1 "$(openssl rand -hex 16)"
   Xvfb :194 -screen 0 640x480x24 -nolisten tcp -auth "$p/WineXauthority"
   ```

3. Launch the saver once with `bash run_wine_saver.sh /path/to/wine /c` to
   initialize its private Wine prefix and inspect the default settings. Close
   the dialog without saving changes. With that prefix stopped, add the
   following section to `out/osr2-private/wine-home/.wine/user.reg`, or update
   its existing entry if present:

   ```ini
   [Software\\Wine\\X11 Driver]
   "UseEGL"="N"
   ```

   Pipes drew a black screen with Wine's default EGL backend in this setup;
   GLX with Mesa llvmpipe made its fullscreen rendering visible.
   Shut down the temporary settings display when finished.

## Run and compare

```sh
python3 capture_wine.py pipes-default-01 \
  --wine /path/to/wine --ffmpeg /path/to/ffmpeg-with-x11grab
```

The command starts its own Xvfb display if one is not already running, starts
recording before the saver launches, and stops both processes it started when
done. Defaults are 45 seconds at 30 fps, 640×480, lossless FFV1 RGB,
with no cursor or resize. Keep a unique run name for every experiment; use
`--seconds 125 --fps 60` for more cycles and finer timing samples. Files stay
under `out/osr2-private/wine-capture/`; the JSON sidecar records the requested
capture mode and saved Pipes settings. Check that the capture shows nonblack
frames and complete resets before using it. Host recording timestamps are
sampling times, not the application's internal timer.

Use `bash run_wine_saver.sh /path/to/wine /c` to inspect settings. Keep baseline
settings on the first run and change one setting per later run. To compare
individual aligned RGB8 frames, use [`compare_frame.py`](../compare_frame.py)
as described in the [reference report](osr2-reference.md#bit-identical-acceptance-test).

To measure how much of the image is lit, with the capture's presentation
timestamps and no resizing:

```sh
python3 measure_capture.py out/osr2-private/wine-capture/pipes-default-01.mkv \
  --every 6 -o out/osr2-private/wine-capture/pipes-default-01.coverage.tsv
```

Coverage is not the saver’s grid occupancy or its reset trigger. Check suspicious
dark frames against adjacent frames before using them as reset markers.

If you also record draw updates, pair the update log and video from the same
execution. Identify a transition without looking at the reconstruction. For
example, take the last sample before the first visible draw and the first
sample that shows it. Use another independent transition to narrow the
possible clock offset. A frame is ambiguous if more than one update could
be current within those bounds. Do not choose the offset or the update that
minimizes RGB differences. [The Pipes audit](fidelity-plan.md#first-whole-growth-audit)
shows how many samples that distinction can affect.

When profiling a renderer, preserve a normal capture before adding
instrumentation. More logging can change presentation timing. Validate a
selective observer on a synthetic scene before using it with a verified
saver, and record which state it actually measures. Neither a Wine trace
nor a synthetic observer test establishes native Windows output.

### When recorder and trace timestamps are too coarse

The current Wine timestamp path does not establish sub-frame visibility.
For a separate synchronized replay run, record the start and end of each
screen read and of each framebuffer write on the same host monotonic clock.
Start the write bracket before the first operation that could change the
captured pixels. End it only after the capture client can see the complete
update. A flush alone is not that boundary; a back-buffer draw might also
require a swap before it is visible.

Qualify the boundary with two clients on the exact private display setup:
have the writer alternate between a clear and an addition, notify the
reader after each write, and wait for its acknowledgment. Check that each
read saw the expected update. Include a deliberately overlapping read and
verify the scorer leaves it unpaired, regardless of the pixels. If the
context uses double buffering, check that rendering only to the back buffer
does not count as a visible change. Score only reads strictly between known
writes. Keep this synchronized run separate from any run used to measure
normal cadence.

The X11 sampler in `tools/x11_sample_capture.c` writes private top-down RGB8
and a CSV of monotonic read brackets. On a private 640×480 Xvfb, a separate
synthetic WGL writer under Wine/GLX made red additions and black removals
visible after its completion acknowledgment. A blue back-buffer addition
remained invisible until the writer swapped buffers. The reader matched all
11 expected images across the single- and double-buffer tests. The
separate timing module generated by `tools/patch_wine_visibility.py`
also qualified on the single-buffer fixture: with the fixture's own finish
call disabled, its five read brackets fell between acknowledged writes and
all 4,608,000 RGB bytes matched stock Wine. The synchronized lane deliberately
drains GL work between updates; do not use it to measure the saver's normal
cadence. The fixture check does not qualify the saver's drawable.

To build the sampler with system X11 development headers:

```sh
cc -O2 -Wall -Wextra -o out/x11_sample_capture tools/x11_sample_capture.c \
  $(pkg-config --cflags --libs x11)
```

Run it against the private display you started for the experiment, not your
desktop. For example, this asks for 120 real samples on private display
`:194`, with a 16.667 ms sampling period and a 3-second deadline:

```sh
out/x11_sample_capture --display :194 --width 640 --height 480 \
  --frames 120 --seconds 3 --interval-ms 16.667 \
  --raw out/osr2-private/check.rgb --csv out/osr2-private/check.csv
```

The sampler never fills gaps with repeated images. A timeout can leave a
partial recording; check the exit status, sample count, CSV brackets, and
raw byte length. Each RGB frame at this size is 921,600 bytes.

## Apply the method to another saver

Find its cabinet entry in a build-specific media manifest, record its version
and SHA-256, and verify the matched copy before execution. This launcher pins
Pipes on purpose; adapt a separate launcher to the verified hash for the other
saver. Start with a separate fresh prefix and record the selected renderer and
settings. Keep media, executables, original assets, and captures out of Git.
Share measurements and reproduction steps, not Microsoft files.
