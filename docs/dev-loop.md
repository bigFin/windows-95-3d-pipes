# Fast Pipes development loop

Use synthetic inputs for edit-and-test work. Use the existing Wine captures
for evidence. Most changes do not need a new Wine build, display, or
recording.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and
run `uv sync --locked` from the checkout. The Python tools use only the
standard library. uv selects Python 3.14; it does not install native
graphics or video libraries.

On Ubuntu 24.04, use the same native dependencies as CI:

```sh
sudo apt-get install libegl1 libegl-mesa0 libgl1 libgl1-mesa-dri ffmpeg
```

The Make targets use `uv run --locked python` by default. For direct
commands, use `uv run --locked python` in place of `python3` if you have
not activated `.venv`.

| Need | Command or evidence |
| --- | --- |
| Check one slice | `make check TESTS='test_fidelity_mesh test_fidelity_route'` |
| Check generator-to-replay basics | `make check` |
| Check that generated growth actually renders and clears | `make smoke` |
| Run the repository suite before handoff | `make test` |
| Change the Wine observer, paired-log parser, or X11 sampler | `make observers` |

`make test` and `make observers` are separate discovery runs; the former
does not collect `tools/test_*.py`. Run both when an observer change affects
the integrated behavior.

On the development host, a representative mesh-and-route slice finished in
0.8 seconds, `make smoke` in 2.1 seconds, and the default `make check` in
6.4 seconds of wall time. These are examples, not CI limits. The full
repository suite recently took about 23 seconds. A pinned-source observer
run exercised 143 tests in about 98 seconds; Wine rebuilds and captures
belong in the slow path below.

`make smoke` uses synthetic scenes and the same offscreen renderer as the
checkpoint tool. It does not start Wine or a capture. The repository tests
can skip PaperToy-dependent checks unless `PAPERTOY_GLSL_HELPER` points to an
already available validator. With that variable set, run
`make check TESTS=test_procedural_shaders` to render the main, weave,
polished weave, and compact shaders through growth, dissolve, clear,
and restart. The observer tests
may need `WINE110_TREE` for pinned-source checks and a working X11 toolchain
and Xvfb for live sampler checks. Report skips instead of treating them as passes.

## Parallel slices

Start two or three bounded OpenCode children when their work is independent.
Good cuts are route policy and its tests, replay/video output and its tests,
and timing diagnostics and their tests. One agent owns each file, including
the tests that accompany it. If two tasks need the same helper, integrate
that helper first, then start the children. The parent keeps moving on a
separate slice and integrates when results arrive.

For the first pilot, the preview encoder owns `render_seeded_preview.py`
and its tests; the rendered smoke check owns `tools/dev_smoke.py` and its
tests. Both consume the already integrated replay contract. Neither needs
the other’s unfinished code. Measure elapsed time to accepted integration,
including review and fixes, rather than adding up child runtimes.

Use this checklist when handing off a slice:

1. State the behavior and list the only files the child can change.
2. Name the interface the child can rely on, and give synthetic inputs or
   aggregate evidence. Do not pass original footage or raw traces.
3. Name the scoped test command and one important failure case. Ask for the
   result, any skipped tests, and what is still unproven.
4. Keep faults inside tests or scratch copies; never change a live shared
   source file to make a test fail. Leave captures, full integration checks,
   commits, and publication to the coordinating agent.

Disjoint slices can use the same checkout. For an overlapping or risky edit,
use a linked worktree under the sibling `windows-95-3d-pipes-worktrees`
directory once the required source baseline has been handed off. A worktree
from `HEAD` does not contain this checkout's untracked fidelity code. Do not
commit somebody else's work or copy ignored evidence just to make isolation
convenient.

Before starting another batch, name the observation or check that would
change the next decision. Keep the private Wine capture and side-by-side
review with the parent. In parallel, delegate only work that can be checked
now with an existing interface and synthetic inputs. Use an independent
review when the evidence changes the intended scope or the acceptance bar.

## Slow tasks

- **Capture once, score many times.** A replay-side change uses the existing
  checkpoints or synchronized run. Recapture when the observation changes:
  a new setting, backend, or missing measurement.
- **Reuse qualified observer builds.** A module is tied to the Wine source,
  patch content, build recipe, toolchain, build target, and runtime. Keep
  the last qualified module until the replacement both matches fixture
  pixels and emits the expected records. A Python scorer update does not
  invalidate the module.
- **Serialize capture, not development.** Only the parent runs the current
  private Xvfb display and disposable Wine prefix. Preserve the run ID and
  timing sidecar. Run a new suffix on failure; don't overwrite evidence.
  Let children run their scoped tests; the parent runs the full suite after
  the edits settle, so an unfinished sibling does not register as a failure.
- **Check footage before assigning behavior work.** For stock 60 fps
  footage, `measure_capture.py --max-gap-ms 25` flags black frames,
  repeated timestamps, and long gaps without guessing why they happened.
  Use nonblack spans
  to find material for review, not as proof that tips grew or that a reset
  happened. A full 7,500-frame scan at 640×480 took 42 seconds and produced
  the same coverage table byte for byte after the pixel counter was sped up.
  Run long decodes separately from timing-sensitive recording.
- **Keep large scratch files off a nearly full root filesystem.** Check free
  space before recording. On this host, use `/storage` for new large scratch
  outputs if needed. Preserve media, captures, and timing logs; delete
  disposable Wine prefixes after a successful run. Replace raw RGB with
  a lossless archive only after comparing the decoded stream byte for byte.
