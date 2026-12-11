# Windows 95 3D Pipes

An independent GLSL recreation targeting the Windows 95 OSR2 edition of
Microsoft’s 3D Pipes screensaver. Microsoft’s OpenGL team originally made 3D
Pipes for [Windows NT 3.5](https://devblogs.microsoft.com/oldnewthing/20240611-00/?p=109881/);
Windows 95 [added the OpenGL screensavers in OSR2](https://jeffpar.github.io/kbarchive/kb/155/Q155003/).
Windows 95 OSR2 is the target, **not a verified match yet**.

![Glossy colored pipes grow and turn on a black background](docs/classic-pipes.gif)

*Prototype footage, rendered with PaperToy and played at 4× speed.*

## Try it in PaperToy

Install the Desktop app from [bigFin’s PaperToy fork](https://github.com/bigFin/papertoy#install).
Paste [`proto/pipes-procedural.glsl`](proto/pipes-procedural.glsl) into
the Library, or put it in a watched shader folder. It grows one pipe
at a time on a shared 3D grid, dissolves to black, then generates a
fresh layout. It needs no other files, textures, or feedback buffer.

The shader generates a repeatable sequence from time zero. To get
another sequence, change the integer in `#define PIPES_SEED 20261207u`
at the top, keeping the `u`. This is a smaller, slower-growing
approximation of the Windows 95 saver. Use the [baked export](#generate-a-baked-papertoy-shader)
for Multiple mode or for a lighter shader with denser, precomputed layouts.
The [block-routing experiment](experiments/README.md) also generates fresh
layouts and renders faster, but makes more short bends than the main shader.
For a different, faster-growing look, try the optional
[solid weave](experiments/pipes-weave-solid.glsl). It rounds the bends
and closes the pipe tips, without the studio or glass finish.
For studio highlights or brushed metal, try the optional
[modern finishes](experiments/pipes-weave-finishes.glsl).
For futuristic refractive glass pipes with closed tips and chromatic
dispersion, try the [liquid-glass weave](experiments/pipes-weave-liquid-glass.glsl)
(the earlier monochrome prototype remains in
[`experiments/pipes-weave-glass.glsl`](experiments/pipes-weave-glass.glsl)).
For a compact layout where pipes keep going until blocked or the scene
ends, try the optional [blocked-tip walk](experiments/pipes-dense.glsl).
On a big or high-refresh display, the weave leaves the most room in the
[rendering budget](experiments/README.md#4k-and-ultrawide) without shrinking
the scene like the compact walk.
The [project retrospective](docs/pipes-retrospective.md) records how we got
from the OSR2 reference to that tradeoff.

## Rebuild and compare the original prototype

[`proto/pipes-shared.glsl`](proto/pipes-shared.glsl), shown above, remains
available as a baseline. It uses three precomputed scenes that each grow
for about 45 seconds. The commands in this section target that prototype.

Run these commands from the checkout with Python 3:

```sh
python3 src/gen_routes.py --out out/routes.json --grid 5 --seeds 20261205 20261209 20261221
python3 validate_routes.py
python3 make_shader.py
python3 -m unittest
```

The first three commands generate and verify the routes, then rebuild the
checked-in shader. The tests check route geometry and growth across a range of
seeds. Frozen renders make comparisons reproducible; a repeatable frame is not
the same thing as a match.

To render a frozen frame with PaperToy’s packaged helper:

```sh
python3 render_frame.py --helper /path/to/papertoy/libexec/validate-glsl --freeze 0 60
```

This writes raw RGBA8 and a lossless PPM image to `out/frames/`. Add `--sheet`
instead of `--freeze 0 60` for five checkpoints per scene.

For an exact check of two aligned RGB8 frames of the same size:

```sh
python3 compare_frame.py reference.ppm candidate.ppm
```

It reports differing pixels, differing RGB bytes, and the first mismatch.
It does not resize images, align frames, or apply a tolerance.

## What counts as a match?

The [OSR2 reference notes](docs/osr2-reference.md) separate what we measured
under Wine from what remains unverified. The
[local capture guide](docs/screensaver-capture.md) shows how to repeat the
lossless Wine recordings.
The [fidelity plan](docs/fidelity-plan.md) tracks the independent replay,
held-out comparisons, and remaining replay and generation work. The
verified original saver under Wine is the working reference, and
byte-exact comparisons help diagnose differences.

Use the [development loop](docs/dev-loop.md) for fast scoped tests and a
small rendered smoke check that does not require Wine.

## Watch the independent preview

From the checkout, run one of these commands with Python 3, Mesa software
OpenGL/EGL, and FFmpeg with FFV1. Install FFplay to open the movie automatically:

```sh
python3 -m tools.preview_pipes
python3 -m tools.preview_pipes --mode multiple
python3 -m tools.preview_pipes --mode multiple --seed 20261207 --no-play
```

Each run generates a finite two-scene movie in a new directory under `out/`.
It plays once at normal speed unless you pass `--no-play`, which prints the
saved path without opening a player. This standalone preview needs no
original saver files and does not change PaperToy.
If playback fails, the launcher reports where it saved the finished movie.

To generate the replay and render it in separate steps:

```sh
mkdir -p out
run=$(mktemp -d out/pipes-single.XXXXXX)
printf '%s\n' '{"seed":20261206,"scenes":2,"shuffle_palette":true}' > "$run/config.json"
python3 -m fidelity.generated_replay "$run/config.json" "$run/replay.json"
python3 render_seeded_preview.py "$run/replay.json" "$run/preview.mkv" \
  --fps 50 --fixed-lighting --clear-tile-size 11 --clear-tiles-per-frame 32
```

Open `preview.mkv` in a Matroska/FFV1 player. The [finish plan](docs/finish-plan.md)
records what matched the Wine reference and what remains approximate.

The recipe defaults to Single. To use Multiple with the separate steps,
add `"mode":"multiple"` to the JSON and use a fresh output directory.
Two tips take turns growing on a shared lattice, and finished pipes
stay visible until the scene clears. The original trace supports
interleaved growth; it does not establish the original's tip count
or schedule. This option does not change the original PaperToy shader.
Run `python3 -m tools.dev_smoke --mode multiple` for a quick rendered check.

Compare growth, joint shape, camera, lighting and reset before comparing RGB
pixels. Different routes or renderers can produce different pixels even at the
same timestamp.

## Generate a baked PaperToy shader

Use the standalone generator's routes in a new `.glsl` file:

```sh
python3 -m tools.export_pipes_shader out/Pipes-Seeded.glsl
```

Paste the file into the PaperToy Library or copy it to a watched
shader folder. It plays without Python, movies, or textures. It grows
three different seeded scenes, dissolving each to black before the next
starts. The whole sequence then repeats. To switch modes, edit the
line `#define PIPES_MULTIPLE 0` at the top to use `1`. It is an edit to
the shader, not a separate PaperToy control. Use `--mode multiple`
to generate it with that setting already selected.

Change `--seed` and choose a new output filename for another set of
layouts. The original three-scene shader above is unchanged. The new
shader uses the standalone camera and growth order, with its own
lighting and tile dissolve; Multiple is an approximation, not a
verified OSR2 match.

No original Microsoft binary, source, texture, or capture is included. This
project is not affiliated with Microsoft. The original code in this repository
is licensed under [GPL-3.0-only](LICENSE). The dissolve uses Chris Wellons’
public-domain [lowbias32 integer hash](https://github.com/skeeto/hash-prospector).
