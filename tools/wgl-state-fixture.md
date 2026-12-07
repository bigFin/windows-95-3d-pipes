# `wgl_state_fixture` — a small WGL state-path test scene

This is a one-file Windows program, `tools/wgl_state_fixture.c`, that draws a
small synthetic triangle through a legacy Win32 WGL context using only
OpenGL 1.1 calls. Its purpose is to give a selective Wine state observer a scene
whose effective state is easy to pin down: every value the observer should
record is either printed on stdout or fixed in the source, and every rendered
frame is reduced to a deterministic hash. The parent session owns the pinned
Wine build and runs the observer; this file does not touch Wine.

## What it exercises

1. **Window, pixel format, legacy context.** It creates one visible window,
   picks a GDI pixel format (`ChoosePixelFormat`) with 24-bit colour and 16-bit
   depth, sets it, and calls `wglCreateContext`/`wglMakeCurrent`. No extension or
   `wglGetProcAddress` path is used, so it is OpenGL 1.1 only.
2. **One display list, compiled once.** The triangle's three vertices are
   synthetic constants in the source (`k_triangle`). They are compiled into a
   single display list and never change. Both frames call the same list.
3. **A positional light under translation.** The modelview is set to a
   translation (`4, -2, 0.5`), then the light is given a world-space position
   with `w == 1`. OpenGL stores the position in eye space. The fixture reads it
   back with `glGetLightfv(GL_POSITION)` and checks it against two independent
   expectations: the translated input, and the modelview matrix multiplied by
   the input.
4. **Load, then multiply, projection.** It loads a nonidentity perspective
   projection, then multiplies in an affine shear (the off-center terms are
   not mirrored). It reads back the composed matrix with
   `glGetFloatv(GL_PROJECTION_MATRIX)` and
   compares all 16 column-major elements against an independently computed
   product, so a composition bug is caught rather than just the two inputs.
5. **Two materials through one stack array.** A single caller-owned
   `GLfloat material[4]` array is overwritten with a red-ish RGBA, passed to
   `glMaterialfv`, read back with `glGetMaterialfv`, then overwritten with a
   blue-ish RGBA and the same read/check repeats. An observer that keys material
   state on the pointer instead of the values will see only one colour.
6. **Deterministic frames.** Each of the two draws clears to black, calls the
   list, reads the RGB8 framebuffer back with `glReadPixels`, and prints a
   FNV-1a hash plus per-channel pixel sums and a count of non-black
   pixels. Running with the observer off and with it on should print identical
   `CHECK` and `FRAME` lines.

   Each draw issues `glFlush()` after calling the list and before
   `glReadPixels`, because a future selective observer may snapshot at flush.
   Pixels are still read only after `glFinish()`, so the hash and the file are
   taken from completed output.
7. **Optional raw pixel dump.** With `--pixels OUTPUT` it also writes the two
   RGB8 frames to one file for byte comparison (see below).

The program never waits for input, never opens a message loop, and is bounded
both by a two-frame counter and a 15-second wall-clock guard. On exit it deletes
the display list, clears the current context, deletes the context, releases the
DC, and destroys the window.

## Reading the output

- `CHECK <name> expected=… observed=… ok=1` — one state assertion.
- `CHECK glError[where] expected=GL_NO_ERROR observed=GL_NO_ERROR` — the GL error
  queue after each stage.
- `FRAME <label> … hash=XXXXXXXX sumR=… sumG=… sumB=… nonBlack=…` — one rendered
  frame's signature.
- `PIXELS <label> bytes=…` — printed once per frame when `--pixels` is
  used, after that frame's bytes are written.
- `RESULT PASS` / `RESULT FAIL code=N` — last line; the process exit code
  matches (`0` pass, `1` a state check failed, `2` setup, render, argument, or
  pixel-dump failure).

The `INFO` lines report `GL_VENDOR`, `GL_RENDERER`, and `GL_VERSION` so a log
carries the driver identity it ran on.

## Byte-exact on/off evidence with `--pixels`

A matching hash is not the same as matching bytes. Run the fixture twice in
the same isolated Wine configuration, once with the observer off and once
with it on. Give each run a new `--pixels` output path inside its private
directory. Both runs must report `RESULT PASS`. Then compare the files:

```sh
cmp out/fixture-off/output.rgb out/fixture-on/output.rgb
```

The output format is fixed, so `cmp` is meaningful:

- Two frames appended in draw order: frame **A** first, then frame **B**.
- Each frame is `320 * 240 * 3` = 230 400 bytes, raw `GL_RGB` /
  `GL_UNSIGNED_BYTE` as returned by `glReadPixels`, no header and no padding.
- Rows are bottom-to-top in GL order (the first row written is the bottom row).
- Total file size is exactly `460 800` bytes. `cmp` reports the first differing
byte position (starting at 1) if they differ. Positions `1..230400` are
frame A; the rest are frame B.

The fixture refuses to start, with exit code `2` and an `ERROR` line, if the
`--pixels` path already exists, so a stale file is never appended to and a typo
cannot overwrite a real file. If the path cannot be opened or a write fails, the
run exits `2` and prints the failing stage.

Do not commit the `.rgb` files. Keep them under ignored `out/`.

## Building

Use a 32-bit MinGW-w64 toolchain. From the repository root:

```sh
mkdir -p out/fixture
i686-w64-mingw32-gcc -O2 -Wall -Wextra -o out/fixture/wgl_state_fixture.exe \
    tools/wgl_state_fixture.c -lopengl32 -lgdi32 -luser32
```

That produces a 32-bit PE console program. Run it with an **isolated,
disposable Wine prefix and its own authenticated X display**, not an active
desktop Wine session. Use the same GLX/llvmpipe settings as the
[capture workflow](../docs/screensaver-capture.md), but a separate sandbox
that binds only the compiled fixture and its output directory, not the
original saver or its prefix. Redirect stdout and observer logs separately.

On stock Wine 11.0 WoW64 with GLX and Mesa llvmpipe 26.3.1, two fresh isolated
prefixes passed the state checks and each produced two distinct frames. The
two runs' complete 460,800-byte outputs matched exactly. This qualifies
the stock fixture, not an instrumented runtime.

## What is deliberately not included

- No dependency on the original 3D Pipes traces, shaders, or recorded values.
  Every expected number is derived from this file's own arithmetic or from the
  first draw in the same run.
- No textures, no framebuffer objects, no shaders. It stays inside OpenGL 1.1.
- No hard-coded hash for the rendered frames, because the hashed pixels depend
  on the rasterizer (Wine's built-in GL or the host driver). The two-frame
  comparison is observer-on versus observer-off on the same build, not against a
  stored constant.
