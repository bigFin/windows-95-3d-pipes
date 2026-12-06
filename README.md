# Windows 95 3D Pipes

An independent GLSL recreation targeting the Windows 95 OSR2 edition of
Microsoft’s 3D Pipes screensaver. Microsoft’s OpenGL team originally made 3D
Pipes for [Windows NT 3.5](https://devblogs.microsoft.com/oldnewthing/20240611-00/?p=109881/);
Windows 95 [added the OpenGL screensavers in OSR2](https://jeffpar.github.io/kbarchive/kb/155/Q155003/).
Windows 95 OSR2 is the target, **not a verified match yet**.

![Glossy colored pipes grow and turn on a black background](docs/classic-pipes.gif)

*Prototype footage, rendered with PaperToy and played at 4× speed.*

## Try it in PaperToy

Put [`proto/pipes-shared.glsl`](proto/pipes-shared.glsl) in a folder watched by
PaperToy, then select it in the Library. It is a single `mainImage` shader using
`iTime` and `iResolution`. It does not require a feedback buffer, textures, or audio.

The prototype grows collision-free routes through one shared 3D grid. It keeps
the old pipes visible until the scene clears, and uses rounded elbows at turns.
Each scene builds for about 45 seconds. Its framing and timing are prototype
choices, not measurements of the original.

## Rebuild and compare frames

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

## What counts as a match?

The next milestone is a lossless capture of one full cycle from a verified
Windows 95 OSR2 installation. Record the OS and screensaver versions, settings,
resolution, graphics renderer, and capture timestamps. Start from black and
keep recording through the first clear and restart. Compare growth, joint shape,
camera, lighting and reset before comparing individual RGB pixels. Different
routes or renderers can produce different pixels even at the same timestamp.

No original Microsoft binary, source, texture, or capture is included. This
project is not affiliated with Microsoft. The original code in this repository
is licensed under [GPL-3.0-only](LICENSE). The dissolve uses Chris Wellons’
public-domain [lowbias32 integer hash](https://github.com/skeeto/hash-prospector).
