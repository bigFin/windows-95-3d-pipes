# `wgl_drawable_switch_fixture` — bind-switch vs. write observation

`tools/wgl_drawable_switch_fixture.c` is a one-file Win32/WGL program that
produces a tiny synthetic scene and then obeys scripted commands from standard
input. It exists to answer one narrow question under a real driver: **when a
program merely rebinds to a second live WGL context on the same device
context, does the presented image change, or only when the program actually
draws and flushes?**

It is the writer side only. The parent session owns the pinned Wine build, an
isolated Xvfb display with GLX, and the X11 reader that samples the root window.
This fixture does not sample the screen, does not start Wine, and does not
assert what a driver does. It reports what the WGL API returned and leaves the
pixel comparison to the parent.

## The scene

- **One window, one DC.** A borderless `WS_POPUP | WS_VISIBLE` window with a
  client area of exactly `--width` by `--height` (default `320x240`) and one
  `GetDC`. Both contexts use that same DC.
- **Two independent WGL contexts.** Context A and context B are separate
  `wglCreateContext` handles on that one DC. The program never calls
  `wglShareLists`, so the two contexts do not share objects (no display lists,
  textures, or buffers crossing between them).
- **One pixel format.** The first context sets the window's format and the
  second uses it. The program reads back `PFD_DOUBLEBUFFER` and refuses to
  start if it disagrees with the requested mode.

The fixture deliberately does **not** claim the two contexts map to two
separate driver-level drawables, and it does **not** bake in a Wine or GLX
mapping. "Two independent contexts on one DC" is the only thing it sets up;
whether that becomes one framebuffer or two is the observation.

All colours are exact 8-bit values (each channel 0x00 or 0xFF) with `GL_DITHER`
off, so an RGB8 visual reproduces them with no rounding doubt:

| Context | Whole background | 32×32 marker patch | Marker anchor (client px) |
| --- | --- | --- | --- |
| A | red `0xFF0000` | green `0x00FF00` | `(16,16)` |
| B | blue `0x0000FF` | white `0xFFFFFF` | `(160,16)` |

The marker is drawn inside `glScissor` at the anchor, and the anchor is upright
in window coordinates (origin top-left, matching the X reader). Both anchors
fit inside the default window with margin; the minimum sensible size is about
`192x48`, and the program rejects `--width`/`--height` too small for both
anchors rather than drawing outside the client area.

## What the parent can tell apart

Three observations, each a single command:

1. **Bind alone.** `bind a` / `bind b` only calls `wglMakeCurrent`. No draw,
   clear, flush, finish, or swap runs before `DONE`. If the root changes to
   that context's background right after this reply, the switch itself
   presented the other context (shared framebuffer, or a driver present on
   bind). If the root does not change, the switch alone presented nothing the
   root can see — which does not mean the other context's framebuffer is
   stale, only that a rebind did not make it visible.
2. **An actual write.** `mark` (or its alias `drawid`) draws the current
   context's scissored marker, flushes and finishes (and, in double mode, does
   not swap until `swap`). A root change after `mark` is attributable to a
   write, not to the bind.
3. **Nothing at all.** `noop` replies `DONE noop` without touching GL. A sample
   after `noop` is the negative control: it must look exactly like the sample
   before it. If it changes, the sample is not a clean read.

`bindinfo` reports what the program thinks is current, so the parent does not
trust a `DONE` for the intended context:

```
BINDING current=<a|b|none> hglrc_0x<hex> hdc=<value>
```

## Command protocol

One command per line on standard input; one reply line per command on standard
output, flushed after every line. Verbs are case-insensitive; trailing
whitespace and blank lines are ignored.

```
READY renderer=<GL_RENDERER> double=<0|1> draw_buffer=<front|back>
      width=<W> height=<H> mode=<single|double>
      fmt_a=<n> pfd_a_double_buffer=<0|1> pfd_a_color_bits=<n>
      fmt_b=<n> pfd_b_double_buffer=<0|1> pfd_b_color_bits=<n>
      share_lists=0 current=<a|b|none>
```

printed once, after context B was initialized and before any command is read.
`current` is read from WGL; the initial root image is observed, not assumed.
`renderer` has spaces replaced by underscores so
every field is one whitespace-separated token.

| Command | Reply | Notes |
| --- | --- | --- |
| `bind a` / `bind b` | `DONE bind <a|b>` | `wglMakeCurrent` returned nonzero. The command makes no other GL calls. |
| `bind <other>` | `ERROR bind bad_target` | The target is not `a` or `b`. |
| `bind ...` when `MakeCurrent` fails | `ERROR bind bind_failed_<code>` | `code` is `GetLastError`. Previous binding stays; nothing is drawn. Exit code becomes 1. |
| `bindinfo` | `BINDING current=... hglrc_0x... hdc=...` | Read-only report of `wglGetCurrentContext` / `wglGetCurrentDC`. |
| `frontpixel` | `FRONT current=... rgb=R,G,B` | Read one background pixel from the fixture's default front buffer and restore the read/pack state. An X11 sample before and after checks whether the read itself changed the root. |
| `frontframe` | `FRONTFRAME current=... fnv64=...` | Use the shared bounded reader on the whole client area. Hash the top-down RGB8 frame so the parent can compare it with an independent X11 crop. This requires a compatibility context at GL 3.2 or newer and dimensions no greater than 640×480. |
| `mark` / `drawid` | `DONE mark` / `DONE drawid` | Draw the current context's marker, flush + finish, sample one corner. `drawid` is an alias of `mark` by design. |
| `mark` with no current context | `ERROR mark no_current_context` | Should not occur in normal scripts. |
| `mark` when the corner readback or `GL` reports an error | `ERROR mark read_back_failed` or `ERROR mark gl_error_0x....` | Exit code becomes 1. |
| `clear` | `DONE clear` | Fill the current context with its background color, erasing the marker, then flush and finish. |
| `noop` | `DONE noop` | Touches no GL state. Negative control. |
| `swap` | `DONE swap` | Only in `--mode double`: flush + finish, then one `SwapBuffers`. `ERROR swap unsupported_in_single` in single mode. |
| `swap` when `SwapBuffers` fails | `ERROR swap swap_failed_<code>` | Exit code becomes 1. |
| `quit` | `DONE quit` | Acknowledged, then exit 0. |
| anything else | `ERROR <verb> unknown_command` | Exit code becomes 1; the loop continues. |

The double-buffer / back-buffer / swap behaviour is the same as the tracked
`tools/wgl_visibility_fixture.c`, and this fixture reuses that vocabulary
rather than duplicating the whole fixture. Use `wgl_visibility_fixture` for the
dedicated swap-and-present controls; use this one for the bind-versus-write
question. Do not edit that fixture to serve this experiment.

Exit codes: `0` after `quit` or end of input; `2` on any setup failure (window,
DC, pixel format, contexts, actual-vs-requested double-buffer mismatch, initial
draw or readback); `1` if any command was unknown or any bind/swap/readback
failed. There is no timeout and no message loop: the program only pumps
messages already queued, so it never redraws on its own or races the reader.
The parent ends the run with `quit` or by closing stdin.

## Example script

The parent sends the two sides of each comparison around its own root sample.
Samples are taken by the parent; the vertical bars below mark where it reads
the screen, not commands the fixture understands:

```
READY ...                                   # B is current; sample the initial image
bind a                                      # DONE bind a        | sample: did the bind change it?
bindinfo                                    # BINDING current=a ...
noop                                        # DONE noop          | sample: must equal previous
clear                                       # DONE clear         | sample: red, no marker
mark                                        # DONE mark          | sample: green marker at (16,16)
bind b                                      # DONE bind b        | sample: did the bind change it?
clear                                       # DONE clear         | sample: blue, no marker
mark                                        # DONE mark          | sample: white marker at (160,16)
quit                                        # DONE quit
```

A useful ordering for the core question:

1. Sample right after READY, before another command.
2. `bind a`, sample. A changed sample shows a root effect from rebinding;
   an unchanged sample does not identify the underlying framebuffer.
3. `noop`, sample. Must equal the previous sample (control).
4. Sample `clear`, then sample `mark`. The marker should distinguish the two
   writes in single mode. Do not infer readback completion from a bind ACK.
5. `bind b` and repeat to separate
   "switch changed the image" from "the first write after a switch changed it".

## Failure controls to exercise

- **Negative control:** `noop` between any two commands. The root must not
  change; if it does, discard that bracket.
- **Unknown command:** send `bogus`; expect `ERROR bogus unknown_command` and
  exit code 1 on quit. Confirms the parser is live and the run is the one you
  think it is.
- **Bad target:** `bind x`; expect `ERROR bind bad_target`, no bind performed,
  prior context still current (verify with `bindinfo`).
- **Wrong mode:** `swap` in the default single mode; expect
  `ERROR swap unsupported_in_single`.
- **Binding identity:** `bindinfo` after each bind. It should name the context
  just bound; a mismatch means the `DONE` did not reflect the binding you
  intended.
- **Setup mismatch:** run with `--mode double` against a driver that hands back
  a single-buffer format; the fixture must fail before READY with a
  `FIXTURE SETUP FAIL` line naming the mismatch.

## Building

Use a 32-bit MinGW-w64 toolchain. This is a 32-bit PE console program using
legacy WGL (OpenGL 1.1 only; no extension or `wglGetProcAddress` path). In the
repository's Nix environment the gcc wrapper injects a default `-lmcfgthread`,
so its library directory is added explicitly. Nothing is installed or changed
on the host:

```sh
GCC=/nix/store/cp717kr501vjhxbxfm2jcflb4hqmn639-i686-w64-mingw32-gcc-wrapper-16.2.0/bin/i686-w64-mingw32-gcc
MCFG=/nix/store/g1mb77yfimmxhp9ay8bahf3v605v0vn6-mcfgthread-i686-w64-mingw32-2.5.1/lib
mkdir -p out/fixture
"$GCC" -O2 -Wall -Wextra -L"$MCFG" -o out/fixture/wgl_drawable_switch_fixture.exe \
    tools/wgl_drawable_switch_fixture.c -lopengl32 -lgdi32 -luser32
```

The result should be `pei-i386`; check with `objdump -f` if in doubt, for
compatibility with the pinned 32-bit Wine.

## Running under Wine (parent's job)

Start a private Xvfb with a compatible visual, point `DISPLAY` at it, and run
under the pinned Wine with an isolated, disposable `WINEPREFIX`. Redirect stdout
(the protocol) separately from stderr (Wine chatter), for example:

```sh
wine wgl_drawable_switch_fixture.exe --mode single
```

Take the root samples between commands with the parent's existing X11 reader.
Do not treat a root change as proof of context identity without `bindinfo`;
pair every claim with the sample before and after the exact command that
produced it. Keep discussion, scripts, and any pixel evidence under ignored
`out/`, and do not publish captures.

## What is deliberately not included

- No assertion that two contexts are two driver drawables, and no hard-coded
  Wine or GLX drawable mapping. The experiment observes the mapping; it does
  not assume it.
- No screen reading, no observer, no Wine start, no captures. Those belong to
  the parent.
- No textures, framebuffer objects, or shaders. OpenGL 1.1 only.
- No duplicate of the swap/back-buffer control surface; that is
  `tools/wgl_visibility_fixture.c`'s job. Only `--mode double` and `swap` are
  carried over so the bind-versus-write question can be asked on a
  double-buffered drawable too.
