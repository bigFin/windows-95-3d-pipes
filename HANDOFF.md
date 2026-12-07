# Handoff: Windows 95 3D Pipes

Pick up the standalone [Windows 95 3D Pipes](https://github.com/bigFin/windows-95-3d-pipes)
project here. The goal is to recreate what made the old screensaver worth
watching: pipes keep growing and accumulating until the scene gets crowded,
and the next scene feels like a new run, not the same clips on repeat. **Target
Windows 95 OSR2; don’t tune against a browser remake or a later Windows build
and call it a match.** There is no deadline tied to the PaperToy Library.

Use the verified OSR2 saver under Wine as the working reference. Byte-exact
replay is an aspiration and a diagnostic, not a blocker for reproducing the
look and generative behavior. See [the fidelity plan](docs/fidelity-plan.md)
for current results and next steps.

Start with the [closing checklist](docs/finish-plan.md#closing-checklist).
The standalone Single candidate is ready for local use. The uninterrupted
visual pacing comparison is not signed off. The standalone preview also
offers experimental `"mode":"multiple"`; two tips take turns growing.
Exact Multiple behavior remains unverified and does not gate either preview.

Run `python3 -m tools.preview_pipes` for a new Single movie and playback,
or add `--mode multiple` for the approximate two-tip mode. Add
`--no-play` to render without opening a player.

## Historical public prototype

- The public prototype baseline was `0982eff`. [CI passed](https://github.com/bigFin/windows-95-3d-pipes/actions/runs/47594326828).
  All 15 local tests passed with PaperToy’s packaged renderer, including three
  rendered scenes. A separate 512-seed route sweep passed. That prototype
  predates the [verified OSR2 reference](docs/osr2-reference.md) and the
  standalone Single candidate.
- The [published GIF](https://raw.githubusercontent.com/bigFin/windows-95-3d-pipes/main/docs/classic-pipes.gif)
  shows **one whole scene at 4× speed**, not the full variety. The shader itself
  still only has three fixed scenes. Each takes about 45 seconds to grow,
  with 8–9 routes sharing a 5×5×5 lattice. The generator creates new routes
  offline from a seed; the shader does not generate new routes at runtime.
  Filling the lattice is not the same as filling the screen.
- The user liked the start but remembers visibly more content and more
  generative behavior. Our earlier, separate “Long Elbows” experiment looked
  closer in some respects, especially its elbows and longer buildup, but its
  independent tiled routes weren’t the answer either. Don’t simply make the
  three clips longer or add more clips and call the generative part done.

## First milestone: measure the original

1. Identify a trusted OSR2 installation or a recording with credible build
   provenance. Record the Windows edition/build, saver filename and version
   (hash it if you have trusted media), display mode, renderer, and saver
   settings. Don’t run a standalone `.scr` from an unknown download.
2. Capture several full scenes from empty through reset, preferably as
   unscaled lossless RGB with timestamps. Begin with the installed defaults.
   Then capture an elbow-only run if the reference offers that setting. If
   you only have a compressed public clip, use it for timing and composition,
   not pixel matching.
3. Write down what changes from one reset to the next. Measure growth cadence,
   how many pipes grow at once, pipe lengths and how they stop, screen
   coverage at reset, joint styles and frequency, camera and lighting, and
   the clear transition. Separate measurements from guesses and note anything
   that may depend on frame rate or settings. The deliverable is a short
   reference report with example frames, not a large rewrite.

The stretch goal is **pixel-identical output for one named reference run**,
not “identical shader bytes”: Microsoft’s was a Win32/OpenGL program, not a
GLSL shader. Line up the route (or compare a recorded run), frame time,
resolution, settings, and renderer before drawing conclusions from an RGB
diff. Prove route, timing, and silhouette fidelity separately from lighting
and rasterization. Our frozen-frame repeatability is a tool, not proof of
fidelity to Windows.

## Sources and boundaries

- [Raymond Chen’s origin story](https://devblogs.microsoft.com/oldnewthing/20240611-00/?p=109881)
  puts the origin on the Windows NT 3.5 OpenGL team.
  [Microsoft’s OSR2 notes](https://jeffpar.github.io/kbarchive/kb/155/Q155003/)
  list OpenGL screensavers; [a period write-up](https://tiplord.com/sysupdate/osr2ss.html)
  names `3D Pipes.scr` among them.
- [Chen’s follow-up](https://devblogs.microsoft.com/oldnewthing/20241224-00/?p=110675)
  documents an NT 4.0 change to the ball/elbow mix. It does **not** establish
  the ratio or default mode for the specific OSR2 build we want. The archived
  NT 4.0 SDK OpenGL sample may be a useful secondary reference, but it’s not
  a verified match for OSR2.
- Leave original Microsoft binaries, source, disassembly, textures, and
  uncertain-rights material out of the public repo. Prefer observation and
  independent implementation. Don’t present this repo as an official release
  or say it was reverse engineered from the original binary. If a specific
  behavior can’t be resolved by observation, first identify the exact
  question and source rather than starting with a broad decompilation.

## Working in this repo

`src/gen_routes.py` schedules growth; `validate_routes.py` replays the schedule
against occupancy at each event; `make_shader.py` emits the checked-in
`proto/pipes-shared.glsl`. `test_routes.py` and `test_packing.py` cover the
invariants and optionally run rendered tests. In particular, keep tests for
far-face coordinates, turns across packed-route boundaries, interleaved pipes,
and nonblank growth in every scene—earlier drafts passed GLSL validation while
rendering the wrong geometry.

```sh
python3 src/gen_routes.py --out out/routes.json --grid 5 --seeds 20261205 20261209 20261221
python3 validate_routes.py
python3 make_shader.py
python3 -m unittest
git diff --exit-code -- proto/pipes-shared.glsl   # for an unchanged baseline
```

For rendered tests set `PAPERTOY_GLSL_HELPER` to the packaged
`libexec/validate-glsl`. On the current machine, the package used for the
initial verification is recorded at
`/tmp/opencode/papertoy-preview-polish.yOv2I8Og/package` if it still exists.
Use `python3 render_frame.py --freeze 0 60` or `--sheet` with that helper.
These render lossless RGBA/PPM at the helper’s 384×216 preview size.

After the reference pass, separate the growth simulator from rendering and
verify seed determinism, no shared cells, changing layouts, and dense-screen
performance. Compare a larger set of deterministic routes with real runtime
state before picking an architecture. Keep the current single-pass shader as
the PaperToy-compatible baseline; if a richer version needs a state buffer or
host-side simulation, prototype it here first. Don't change PaperToy's renderer
or replace its bundled sample as part of this handoff. When a faithful version
is ready, bring it back as an opt-in shader and use it in PaperToy’s Osaka Jade
demo captures.
