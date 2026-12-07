# Pipes fidelity plan

Recreate the look and generative behavior of Windows 95 OSR2 3D Pipes.
The working reference is the verified OSR2 saver running under Wine.
We aim for zero differing RGB bytes on independently paired samples;
the byte count is a way to find and describe differences, not a requirement
to finish the project or start work on generation. Keep the public GLSL
baseline and PaperToy unchanged.

The [finish plan](finish-plan.md) defines the remaining Single-mode
milestone, parallel work, and the separate Multiple-mode decision gate.

## First wave: straight and elbow

Use `glx-single-trace-01`, 640×480, frame 52 for tuning. Hold out frames 57
and 60. The [reference report](osr2-reference.md#first-exact-component-the-single-clear)
records the checkpoint. The coordinator keeps all original binaries,
captures, and raw traces private. Workers get only public code, synthetic
fixtures, and the measurements needed for their slice.

| Worker | Owns | Evidence to return |
| --- | --- | --- |
| Geometry | Independent straight and elbow mesh builders | Tests for radius, joins, normals, winding, and segment orientation |
| Camera | Projecting world points to 640×480 image coordinates | Tests for origin, depth, clipping, and viewport dimensions |
| Renderer | Offscreen fixed-function OpenGL test runner | Repeatable native-size RGB8 output from a synthetic fixture; renderer identity |
| Comparator | Silhouette metrics before exact RGB | Tests for missing and extra pixels, bounds, and dimension mismatch |
| Replay input | Small format for posed geometry and growth events | A synthetic timeline that produces reproducible ordered draws without an RNG |

The coordinator sets the module interfaces before implementation, assigns
non-overlapping paths, and integrates after scoped tests pass. Then the
coordinator checks the private frame: first match endpoints, widths, and
silhouette at frame 52, then verify the held-out silhouettes, then compare
RGB. A mismatch is a diagnostic. Unpaired frames don't count as matches.

### Running a checkpoint

The replay input is a JSON object with an `events` array. A piece names its
frame, shape, position, orientation, size, and RGB; a `clear` event removes
all existing pieces. Frames select replay state, not wall-clock time. The
renderer draws solid colors with depth testing to isolate geometry first.
Do not interpret its RGB mismatch as a lighting measurement.

```sh
python3 render_replay.py out/checkpoint.json out/candidate.ppm \
  --frame 52 --fov-y 90 --near 1 --far 250 --distance 75
python3 compare_silhouette.py out/reference.ppm out/candidate.ppm
python3 compare_frame.py out/reference.ppm out/candidate.ppm
```

These camera arguments are a starting hypothesis, not the recorded projection
matrix. Render a new output path on each attempt.

First unlit frame-52 experiment: llvmpipe rendered 640×480 using the camera
arguments above and a privately specified route. The raw nonblack masks
overlap by 208 of 326 union pixels (63.80% IoU), with 47 missing and 71 extra.
The candidate bounds are `(247, 172)–(268, 209)`, versus
`(246, 166)–(268, 209)` in the capture. The candidate lacks the rounded start
cap. In the middle of the vertical segment, it lights two edge columns that
are black in the reference. An unlit solid mask cannot tell whether these
columns are geometry or dark shading; do not fit tube radius to them alone.
This is a working diagnostic, not a geometry or RGB pass.

Adding an independently modeled rounded start increased frame-52 overlap
to **74.85%** (247 of 330 union pixels), with 8 missing and 75 extra. All
four bounding-box edges now agree. The unlit edges remain an open
geometry-versus-shading question, and the held-out frames are not scored yet.

With the mesh and projection unchanged, the optional `--diffuse-light`
diagnostic reached **80.56%** on frame 52 for direction `(1, 1, 1)` (23
missing, 33 extra). Some other directions scored below the unlit result.
This shows that lighting alone changes the measured nonblack silhouette.
It does not identify the original light or material.

For frames 57 and 60, the coordinator supplied the observed continuation
of the route and kept the mesh sizes, projection and light fixed. All four
bounds still matched on both frames. The tuned light **lost** overlap on
both compared to the unlit renderer, so it is not a candidate default.

| Wine frame | Unlit overlap | With `(1, 1, 1)` diffuse |
| --- | ---: | ---: |
| 52 (tuning) | 74.85% | 80.56% |
| 57 (held out) | 84.07% | 78.43% |
| 60 (held out) | 86.30% | 80.18% |

Next, measure the light and material on the original's visible pipe surface
before choosing another direction. Treat all three comparisons as diagnostics,
not as a geometry or RGB pass.

### Lighting wave

1. **Measure first.** Use two cross-sections in frame 52, one on a straight
   vertical run and one on a straight horizontal run. Record the RGB ramp
   including black pixels on both sides. For frames 57 and 60, sample newly
   drawn segments rather than the old pipe pixels that frame 52 already showed.
2. **Keep geometry fixed.** Try a directional diffuse term plus ambient and
   a neutral specular term. The reference has yellow edges with zero blue in
   places, and a small blue contribution near the highlight. That makes a
   colored base plus a neutral highlight a hypothesis worth testing; it does
   not identify the original material. Score the profiles and whole-frame RGB
   separately from the binary nonblack mask.
3. **Reject a frame-specific fit.** Freeze any settings chosen on frame 52
   before rendering frames 57 and 60. Compare both held-out frames against the
   same baseline. Keep an approximate lighting model only if the held-out
    results support it. Report exactly which paired frames reach zero.
4. **Scale up only after that check.** If the model fails, separate uncertainty
   about geometry and rasterization from uncertainty about material. If it
    generalizes, repeat on later geometry and through a complete reset.

Use `python3 -m fidelity.profile REF CAND --axis x --fixed 185 --start 246
--stop 254` to sample frame 52's vertical pipe. Use `--axis y --fixed 262
--start 203 --stop 212` for its horizontal pipe. These are zero-based,
top-down frame coordinates. The checkpoint runner, `score_checkpoints.py`,
takes a JSON manifest with `label`, `group`, `reference` and `candidate`
for each checkpoint. It reports the `tuning` and `held-out` groups separately
and exits with a mismatch if any RGB bytes differ.

The four lit pixels across the frame-52 vertical pipe at row 185 are
`(74,74,9)`, `(117,117,15)`, `(113,113,7)`, and `(101,101,0)`.
Across the horizontal pipe at column 262, the five lit pixels are
`(111,111,0)`, `(115,115,11)`, `(95,95,13)`, `(44,44,3)`, and `(6,6,0)`.
Those two profiles are unchanged in frames 57 and 60 where the old pipe
persists. For the held-out check use the newly drawn vertical at row 216 in
frame 57 and row 231 in frame 60, plus the lower horizontal at column 275
in frame 60.

The first profile fit held geometry fixed and tried 32 combinations on
frame 52 only. The chosen test model uses light direction `(0.4, 0.3, 1)`,
base RGB `(0.42, 0.42, 0)`, ambient `0`, specular `0.12`, and shininess
`12.8`. With those numbers frozen, it improved both newly drawn held-out
profiles and slightly improved the unlit silhouette scores:

| Frame | Mean absolute profile error (unlit → fit, out of 255) | Unlit → fitted overlap | Fitted RGB bytes that differ |
| --- | ---: | ---: | ---: |
| 52 (tuning) | 19.06 → 5.49 | 74.85% → 75.54% | 845 |
| 57 (held out) | 11.55 → 2.36 | 84.07% → 84.74% | 1,536 |
| 60 (held out) | 10.30 → 3.02 | 86.30% → 86.82% | 2,075 |

No frame matched RGB exactly. This model even changes more RGB bytes than
the simpler diffuse probe, despite lower error across the sampled profiles.
Keep it as an optional diagnostic, not as a validated original material.
The next useful split is to measure miss locations at side walls, end caps,
and elbows separately, then test geometry changes without retuning lighting.

The first regional check used the frozen lighting fit and fixed rectangles
in native-size frames. Frame 52's straight vertical wall has 54 extra
pixels and no missing pixels in `x=[244,255), y=[174,201)`: two extra
columns across 27 rows. Its neighboring horizontal wall has no silhouette
errors in `x=[258,267), y=[202,212)`. On held-out frame 60, both sampled
straight walls have zero silhouette errors, but the lower elbow has 11
missing and 3 extra pixels in `x=[283,296), y=[234,244)`. These checks
target specific regions, not the entire pipe. They argue against making
every tube narrower to fix the tuning frame.

The first mesh sweep kept the light, radius and route fixed. The tuning
frame selected eight radial sides and four elbow steps out of seven tested
combinations. That same setting improved both held-out frames:

| Wine frame | 16 sides / 8 steps | 8 sides / 4 steps | Differing RGB bytes, 8 / 4 |
| --- | ---: | ---: | ---: |
| 52 (tuning) | 75.54% | 92.08% | 730 |
| 57 (held out) | 84.74% | 93.55% | 1,478 |
| 60 (held out) | 86.82% | 93.41% | 2,017 |

Run this variant with `--sides 8 --steps 4`. It is a stronger model of
these frames, not proof of the exact original mesh or a native RGB match.

The same-run Wine call log independently supports eight sides for straight
tubes and four strips along each elbow. It also distinguishes six axial
strips on the short straight from eight on the long straight, and shows
eight latitude intervals on the spherical cap. These are topology counts,
not original mesh data in the replay. Increasing only the cap from four
to eight latitude steps (`--cap-steps 8`) changed five more RGB bytes on
each early frame and reduced overlap slightly. The higher count is an
observed property; using it does not by itself establish the correct cap
orientation, lighting, or rasterization.

## From early frames to completion

Each phase has an exit check. Keep the public shader unchanged while building
and testing the separate replay. The coordinator assigns independent modules
to DeepSeek Coder workers, checks their tests, and runs comparisons on the
local evidence. Workers get synthetic fixtures, not the private capture or
raw traces. Use competing implementations only when a controlled test can
choose between them; keep them in separate files.

| Phase | Work in order | Exit check |
| --- | --- | --- |
| 1. Dense checkpoint | Compile measured cardinal routes to independent pipe meshes. Establish a clock offset from clear/launch anchors rather than minimizing RGB errors. Freeze the 8-side/4-step mesh and current light. Compare early, mid-growth and dense checkpoints, with straight walls, elbows and caps scored separately. | Report aligned and unaligned frames, both geometry and RGB errors, and whether the early improvement holds under occlusion. If alignment is ambiguous, do not tune geometry to that frame. |
| 2. Complete Wine replay | Replay growth, clear, and restart from a named capture. Add same-execution observations only where needed. Test clear on the independently rendered starting image, not only on the captured one. Keep fit and held-out scenes separate. | Report exact, mismatched, and unpaired samples for each phase. Aim for zero differing RGB bytes, but distinguish visible problems from small residuals and don't hold up generation over the latter. Do not count the earlier captured-image clear test as a whole-render match. |
| 3. Independent generation | Measure more launches, route lengths, stop behavior, center/edge density and Single/Multiple concurrency on reliable captures. Then build a seeded route generator separate from replay. | Same seed reproduces the route; new seeds vary it. Test overlap rules actually supported by observations, full-scene reset, and performance at observed density. Report distribution comparisons rather than claiming the original RNG. |
| 4. Handoff and audit | Exercise failure paths (bad dimensions, missing timestamps, duplicate/missing events, interrupted capture), rerun baseline and fidelity tests, document reproduction and show what passed. Keep original binaries, assets and captures out of Git. | Verified results can be reproduced locally; claims match their scope; PaperToy and the public baseline are untouched. No publication without separate authorization. |

Phase 1 produced dense checkpoint measurements and a working route compiler.
Phase 2 now has independently paired growth, clear, and restart samples.
All three have exact checkpoints but the full run still has small residuals
and unpaired samples. Phase 3 starts from the measured Single-mode routes;
replay diagnostics can continue in parallel.

### Dense checkpoint alignment

In `glx-single-trace-01`, the first growth transition falls between capture
frames 51 and 52; the first visible clear falls between frames 1172 and 1173.
The first clear group touches nonblack pixels in the intact frame; the first
changed captured frame already includes part of the next clear group. This
is why we use transition brackets, not exact timestamp pairs.

If trace and recorder clocks share a rate and an update is visible
immediately, the two brackets leave a 5 ms range of possible offsets.
Frames 180, 450, 990, and 1140 select a single draw group over that range.
Frame 720 spans two possible groups, so its midpoint pairing is a diagnostic
only. This test does not measure Wine/X11 presentation delay; a constant
offset may still miss an update even on the four stable checkpoints.

### Dense geometry and reset results

An independent replay built straight tubes, elbows and ball caps from
observed route positions and poses. The first scene has 1,172 draw updates
and 1,802 replay pieces. The model does not reuse original vertex arrays,
display lists or frame pixels.

An initial dense probe had a reversed elbow turn axis. The results below
use the corrected orientation, checked against the outgoing route vector
at every bend. The earlier hand-posed checkpoints were not affected.

The route compiler also had a separate defect in the origins of straight
runs after collapsing collinear links. The regression now checks every
tangent join across several turns. With that corrected and spherical caps,
route-only replay reaches **86.69%** overlap on frame 180 (150 pieces)
and **90.13%** on frame 990 (1,052 pieces), effectively the same mask
scores as direct poses with 211 and 1,507 pieces. This tests route assembly;
merged runs may still shade differently from the separate original draws.

| Wine frame | Replay pieces | Unlit overlap, 16 sides / 8 elbow steps | Unlit overlap, 8 sides / 4 elbow steps |
| --- | ---: | ---: | ---: |
| 180 | 211 | 80.99% | 82.87% |
| 450 | 650 | 76.36% | 77.72% |
| 720 (earlier possible update, diagnostic only) | 1,081 | 76.35% | 77.35% |
| 990 | 1,507 | 78.07% | 78.96% |
| 1140 | 1,750 | 79.71% | 80.58% |

The coarse mesh helps throughout, but unlit overlap is much lower than on
the early checkpoints. A single lighting model, frozen from frame 52,
raises overlap from 82.88% to 86.71% on frame 180 and from 78.96% to
90.13% on frame 990 (both with eight cap latitude steps). On frame 990
lighting removes 18,437 extra pixels but adds 1,456 missing pixels. That
is strong evidence that much of the extra unlit coverage should not be
treated as a geometry error. On frame 180, changing only the vertical
field of view from 90° to 88° or 92° dropped unlit overlap from 82.88%
to 46.54% or 41.88%; this supports keeping 90° for the next probe.

The Wine capture shows yellow on the first two launches, then green/cyan,
gray, and pale cyan, measured on newly lit pixels around each launch.
Those are visible output colors, not recovered material parameters.
For exact RGB, the next check needs distinct materials and a diagnosis
of remaining boundaries and interpolation errors where the geometry agrees.

For the reset check, we independently rendered all 1,802 pieces and applied
the observed clear prefix corresponding to frame 1260. With the measured
straight strip counts enabled, 383,874 RGB bytes differed on the intact
frame, and 202,848 still differed after the partial clear. Applying all
8,560 rectangles to the independent render yielded black. The partial
clear observation is not RGB-exact with the independent starting frame;
the earlier 28 exact clear samples used the captured starting frame.

For a regional breakdown, use `python3 score_regions.py REF CAND REGIONS.json`.
The manifest is `{"regions":[{"label":"wall","box":[left,top,right,bottom]}]}`.
Boxes use top-down coordinates and exclude the right and bottom edges.
Read the exact byte count for fidelity, silhouette counts for coverage,
and the shared-pixel error for color only where both images are lit.

Preparing the 1,507 posed pieces for frame 990 took about 7.7 seconds
before caching local meshes and computing the pose basis once per piece,
and about 1.5 seconds after, in one local comparison. The ordered vertex,
normal and color values were equal. This measures draw preparation, not
capture cadence or full-run throughput.

### Separate material for each pipe

The first per-pipe fit kept all geometry and light parameters fixed. It
estimated each base color from one launch checkpoint, using pixels inside
that pipe's rendered identity mask and rejecting low diffuse response.
The holdout compares newly lit reference pixels assigned to the same pipe
in the candidate. The baseline assigns the frame-52 yellow to every pipe.

| Pipe | Fit → holdout frame | Newly lit holdout pixels | Mean RGB error, all-yellow → separate base (out of 255) |
| --- | --- | ---: | ---: |
| 1 | 54 → 68 | 422 | 10.14 → 9.88 |
| 2 | 692 → 704 | 375 | 6.48 → 6.28 |
| 3 | 987 → 995 | 0 | Not measurable with this mask |
| 4 | 1061 → 1075 | 1,008 | 85.25 → 29.98 |
| 5 | 1131 → 1140 | 92 | 67.48 → 25.50 |

The fitted colors help where the later pipes are clearly not yellow, but
do not close the exact gap. Frame 1140 still differs in 334,957 RGB bytes.
Frame 704 has more differing bytes and slightly more whole-frame absolute
error despite the improvement on the new pixels; pipe 2 had just 11
usable fit pixels per channel. Pipe 3 improved whole-frame absolute error,
but its new-pixel holdout could not validate the model. Keep the fit
private and provisional rather than treating these as recovered settings.

The call log shows the first scene's five material shininess settings:
32, 32, 32, 51.2, and 12.8. The light and color vectors in this log are
addresses, not numeric values. Replacing only the first pipe's fitted
shininess (12.8) with its observed setting (32) leaves the nonblack masks
unchanged on frames 52, 57 and 60. It lowers differing RGB bytes on all
three (730→682, 1,478→1,393, and 2,017→1,906), but raises total absolute
RGB error on all three. That is a reason to measure the remaining material
and lighting state, not to discard the observed value or call the other
parameters correct. The trace sets `GL_LEQUAL`, where a fragment can replace
another at the same depth. The renderer already used its numeric value
(`0x0203`), although the constant was misnamed `GL_LESS`. The corrected name
preserves the default behavior.

### First whole-growth audit

The streaming renderer and exact sequence scorer checked every declared
sample from frames 0 through 1170 of `glx-single-trace-01` with the same
single-color diagnostic model for all pipes. Of 1,171 samples, 52 were
exact (the blank lead-in), 847 had RGB differences, and 272 were not scored
because more than one trace update was possible. Frame 52, the first
visible growth, was the first mismatch. The aligned frames had 163,101,724
differing RGB bytes. This is a baseline for the growth phase only, not
an exact scene replay or a native result.

The first reset has a separate timing problem. Applying the same clock
bracket to frames 1173–1343 left 48 of 171 samples ambiguous. Even when
the compositor started from the *captured* intact frame, only 1 of the
123 remaining samples matched; with the independently rendered intact
frame, none matched. The old 28 exact clear checks identified their
prefixes by visible coverage, not by trace time. Taken together, these
checks show that knowing the correct rectangle order does not tell us
which prefix X11 captured. Do not attribute all reset mismatches to the
shape or color of the independently rendered pipes.

The next evidence gate is a new same-execution capture of selected numeric
OpenGL state. Wine 11.0's X11 driver looks up GL symbols through an explicit
libGL handle, then falls back to `glXGetProcAddressARB`, so a regular preload
wrapper is not a reliable observer. The release source is
[Wine commit `db11d0f`](https://github.com/wine-mirror/wine/tree/db11d0fe6a169c457e23d007e20404643d067aa8);
the relevant code is in `dlls/winex11.drv/opengl.c`,
`dlls/win32u/opengl.c`, and `dlls/opengl32/unix_thunks.c`.
Use a small opt-in Wine observer for
projection, effective lights and materials only. First validate it in a
synthetic 32-bit WGL scene against its own readbacks and unchanged rendered
RGB bytes. Do not transfer numeric materials from a different random
launch onto this run or use instrumented cadence as native timing.

The flush-only observer passed that synthetic gate on the pinned Wine
11.0 WoW64 GLX path. With the patched `opengl32.so` mounted read-only
inside the sandbox, its two state records matched the fixture's composed
projection, eye-space light, and two material readbacks in order. All
460,800 output RGB bytes matched both the observer-off run and the stock
Wine control. This qualifies this compatibility context and fixture only;
it is not evidence of a native saver match or unchanged saver cadence.

The first visible paired state run, `single-state-03`, used GLX 1.4 and
llvmpipe. It reached 28.10% sampled coverage. The effective projection
matrix is consistent with 90° vertical FOV, near 1 and far approximately
299 (the earlier 250 was a hypothesis). The observed light is directional:
its eye-space position is `(90, 90, 150, 0)`. Light 0 ambient is
`(0.1, 0.1, 0.1, 1)` and the light model's separate global ambient is
`(1, 1, 1, 1)`. The state records cover two distinct materials. These
results apply to this Wine run, not native Windows or an earlier random
launch. The first observer build omitted its log line terminator, so some
subsequent API call records merged into state records. Do not use that
run's call order for exact frame alignment; the corrected module is
needed for that check.

### Measured-state checkpoint results

The corrected observer passed the same byte-exact fixture gate and then
captured `single-state-04`: 32 seconds of visible GLX footage, paired with
draw and state records. Its first scene has 614 draw/state groups, paired
in order. A launch/clear transition check narrowed the clock offset to a
9 ms interval. The three checkpoints below chose the same draw group
throughout that interval, assuming consistent clocks and immediate
visibility. Later parts of the 32-second record exceed the observer's
4,096-record budget.

On this run, a geometry check exposed a defect in the independent elbow
formula: intermediate rings did not stay perpendicular to the arc's
tangent. Correcting that sign, without fitting any pixel parameter, makes
the nonblack masks identical at all three checkpoints. The resulting
fixed-function replay uses the light and material observed in that same
execution, not the color fit from an earlier launch.

| Wine frame | Silhouette overlap after correction | Differing RGB bytes | Pixels labeled straight / differing RGB bytes on those pixels |
| --- | ---: | ---: | ---: |
| 207 | 100% | 1,404 | 2,114 / 0 |
| 214 | 100% | 1,456 | 3,181 / 0 |
| 239 | 100% | 7,139 | 15,505 / 0 |

A separate piece-ID render placed every differing byte on an elbow; the
start ball in this route is offscreen at these checkpoints. The table
above used the original quad diagonal. Reversing that diagonal only for
elbows reproduces the result of submitting them as oriented quad strips:
frames 207 and 214 are now RGB-exact, and frame 239 differs in 8 bytes
by one level each. On the first-material sequence (frames 202–239),
9 samples are exact, 16 differ, and 13 are ambiguous under the clock
bound. This is not an exact run.

The first scene has four observed material intervals. Rendering them
in order into the same depth buffer, without recoloring the earlier
pipes, gives these further checkpoints:

| Wine frame | Silhouette overlap | Differing RGB bytes |
| --- | ---: | ---: |
| 253 | 100% | 8 |
| 349 | 99.95% | 55 |
| 517 | 100% | 12 |
| 757 | 100% | 14 |
| 782 | 100% | 14 |
| 811 | 100% | 15 |

The large errors on a few otherwise time-paired frames are distinct
from the small persistent color residuals. A smaller epsilon at the
inside of the elbow lowers some one-level differences but does not
eliminate the residuals; this test is not an accepted parameter fit.
Earlier dense diagnostics used the old elbow formula, so their overlap
scores are not the current model's accuracy.

The full `single-state-04` audit includes 1,920 decoded frames: **204 exact,
308 mismatched, and 1,408 unscored**. The mismatches account for 97,019 RGB
bytes under the current timing model. There are 193 exact lead-in frames,
9 exact first-scene growth frames, and 2 exact restart growth frames. All
47 scorable samples of the independently rendered clear differ. The
unscored samples include 473 with repeated presentation timestamps, 571
whose replay state changes across the 9 ms alignment interval, and 364
after the state observer ran out of records. This is an audit of the whole
capture, not a claim that every sample could be compared.

The corrected trace paired 4,096 state records to the first 4,096 of 5,703
flushes in order, not by clock tick or line number. The trace contains
1,376 reset tile clears, 614 first-scene draw groups with state, and 866
second-scene draw groups, only the first 61 of which have state.
Extra flushes without display-list calls do not represent new geometry.
Wine 11.0's debug timestamps are readings of `NtGetTickCount`, which
reads a cached shared value; timestamps printed to three decimals are
not evidence of 1 ms precision. Before treating the large discrepancies
as renderer failures, independently bracket visibility with a shared
monotonic clock and a recorder that retains each sample's timing. Keep
any stronger synchronization used for replay qualification separate
from measurements of unmodified presentation cadence.

Of the scored first-scene growth samples, 235 of 257 differ in 1–15
bytes, and 9 are exact. All 15 scored restart samples differ in at most
2 bytes, including the 2 exact samples. The reset accounts for 86,391
of the 97,019 differing bytes; this concentration is one reason to
qualify visibility bounds before further pixel fitting.

A local-coordinate replay that applied each piece's transform with
`glMultMatrixf` did not reduce those remaining growth errors. It kept
frames 207 and 214 exact but increased the differing-byte count on
the tested later frames (for example, 8 to 10 on frame 239). The
independent renderer keeps its existing geometry submission.

### Synchronized Wine run

`single-visibility-01` used the separate timing module and a requested
30 Hz X11 sampling rate, not the unmodified cadence path. The fixture qualified both
streams on the same host monotonic clock. The saver trace then confirmed
7,899 completed flushes on one GL thread, all drawing to a single-buffer
front surface. A frame was paired only if its actual X11 read bracket
fell strictly between writes, independently of its RGB.

Of 601 samples, **9 growth frames are RGB-exact, and 213 differ in
3,683 bytes total** (at most 26 in any one frame). The remaining 379
are unscored: 26 at startup without observed window mapping, 71 at
overlapping writes, 273 after the 4,096-state cap, and 9 beyond the
replayed phases. The first scene's 1,074 draw groups have state. None of
the 1,102 first-reset tile writes had a separately scorable sample.
The restart had timing markers but no numeric state. This run avoids
the large early growth errors seen with the older clock, but is **not**
an exact whole-run replay. It is Wine evidence only.

At five independently paired checkpoints in this run, the nonblack
masks still match exactly. Every differing channel is off by one level.
Most differences fall on elbows, but a few later differences are on
straight pieces and one is on a round cap. A smaller nonzero bend-radius
epsilon was not a consistent improvement, so it is not adopted.

The next synchronized build raises the numeric cap without changing the
quiet observer's cap or the record format. To study the visible reset in
the synchronized lane, qualify a separate control that gives the recorder
time to read selected tile states after completion. A slower clear in that
control must not be reported as original or native timing.

`single-visibility-02` used the raised cap and retained state for all
13,824 observed flushes, including restart. Of 713 samples, 5 were exact,
586 differed, and 122 were unscored (23 unobserved startup and 99
overlapping writes). The first scene scored 339 samples, with 9,954
differing RGB bytes total and a maximum of 148 in one frame. All 252
scored restart samples differed by 3–22 bytes, for 3,513 differing
bytes total. The first reset used 8,560 6×6 tile writes. None had a
separately scorable read in this recording. State coverage through
restart is confirmed; exact restart pixels and independently rendered
reset pixels are not.

### Reset control with completed tiles held for capture

`single-clear-hold-01` holds the completed image for 75 ms after selected
color-clear flushes so the separate recorder can sample stable states.
The hold qualified on the synthetic fixture without changing any compared
pixels. This run measures reset **images**, not the saver's original timing.
All 7,864 flushes had measured state, and the first reset logged 2,596 tile
writes. Each clear was replayed on pixels produced by the independent
renderer, not on a starting frame copied from the capture.

| Phase | Scored samples | Exact samples | Differing RGB bytes | Maximum in one sample |
| --- | ---: | ---: | ---: | ---: |
| First growth | 388 | 1 | 10,078 | 63 |
| Clear | 46 | 2 | 1,631 | 58 |
| Restart | 165 | 7 | 2,849 | 33 |

The 821-sample capture also has 222 unscored samples: 103 during unobserved
startup and 119 whose read bracket overlapped a write. Two independently
rendered clear samples are byte-exact; the clear sequence as a whole is not.

Across five Single-mode launches, the lead-in used 15×15 tiles. The seven
complete later clears used square tiles of 6, 11, 15, or 17 pixels.
Within each clear the tile rectangles were distinct and the tile size
stayed fixed. A procedural reset preview should preserve that distinction:
one tile size per clear, an optional size choice between clears, and an
eventual all-black frame. These samples do not identify the choice rule
or the saver's clear cadence.

The exact tangent elbow (bend radius equal to tube radius) is a separate
diagnostic. At six synchronized checkpoints it kept identical silhouettes,
matched the baseline's one exact frame, and changed the aggregate RGB
residual from 77 to 68 bytes. It worsened one checkpoint. This modest
mixed result does not justify changing the default replay.

### Single-mode generation evidence

Seven complete scenes from five Wine launches used X/Z from −49 to 49
and Y from −35 to 35 in steps of 7, consistent with a 15×11×15 lattice.
Each introduced five routes. None of their nodes was revisited within
the scene, and at all 35 terminal updates the ending tip had no free
in-bounds cardinal neighbor at that time. This supports shared occupancy and
blocked-tip termination. It does not establish why a new scene starts
after five routes, or identify the original random-number generator.

| Run | Number of links in each route |
| --- | --- |
| `single-state-04` | 41, 484, 18, 39, 27 |
| `single-visibility-01` | 212, 97, 363, 349, 48 |
| `single-visibility-02` | 552, 190, 139, 136, 69 |
| `single-clear-hold-01` | 656, 80, 166, 93, 146 |

The first independent Single-mode generator uses those lattice bounds,
shared occupancy, and a five-route cap as a hypothesis. Its default gives
the straight direction weight 4 and each legal perpendicular direction
weight 1; those are provisional, not reverse-engineered constants.
`fidelity.scene_metrics.measure_scene` applies the same occupancy rules
to both sets. These are per-scene ranges, with medians in parentheses:

| Measure | Wine Single (7 scenes) | Generator (seeds 0–199) |
| --- | ---: | ---: |
| Links | 609–1,167 (1,069) | 596–1,418 (1,006) |
| Occupied lattice nodes | 24.8–47.4% (43.4%) | 24.3–57.5% (40.9%) |
| First route's share of links | 6.7–57.5% (50.8%) | 1.8–90.0% (46.2%) |
| Occupied nodes on the boundary | 32.0–40.9% (36.9%) | 33.3–51.8% (41.3%) |
| Turns when straight and turning were both legal | 41.8–75.5% (48.5%) | 38.6–46.4% (42.2%) |

Pooling eligible moves gives 49.5% turns in Wine and 42.2% in the
generator. All 1,000 generated tips had no free neighbor at their stop,
including two starts that could not take a first step. The model turns
less, reaches the boundary more, and sometimes lets the first route
take most of the scene. The Wine sample is small and Single-mode only;
test whether these differences persist before claiming an original
probability or changing the default.

In a sensitivity check on the same 200 seeds, lowering the straight weight
from 4 to 3 brought pooled turns from 42.2% to 49.1% and median boundary
share from 41.3% to 39.4%. It also lowered median scene length from 1,006
to 976 links, farther from Wine's 1,069, and did not lower the longest
scene. Keep the default: changing one weight does not close all the gaps.
Seeds 200–399 showed the same tradeoff: the lower weight changed pooled
turns from 42.0% to 49.0% and median boundary share from 41.2% to 39.5%,
while median scene length fell from 1,009 to 976 links. This second
generator sample confirms the tradeoff, not the original's distribution.

For Multiple mode, qualify a matching Single/Multiple pair on the same
Wine and GLX setup. Record persisted settings separately from runtime
evidence and require consistent visible output before counting tips.
A positive concurrency check needs two identifiable tips on connected
routes in one uninterrupted 250 ms window, each visibly extending at
least twice, with their growth interleaved. Isolated dense images and
black or dropped intervals are not positive or negative concurrency
evidence. If another pair is unreadable, investigate the completed
display buffer versus the root capture once before adding more runs.

### Render a seeded Single-mode scene

The developer replay can now draw the generated routes in order. The
initial cap appears before its first link, later pipes wait until the
previous route stops, and a clear leaves a blank frame before the next
scene. This is a reproducible preview, not the public shader or a claim
about the original timer.

```sh
mkdir -p out
printf '%s\n' '{"seed":20261206,"scenes":2,"radius":1,"bend_radius":1.00001,"cap_radius":1.530734}' > out/seeded-config.json
python3 -m fidelity.generated_replay out/seeded-config.json out/seeded-replay.json
python3 render_replay.py out/seeded-replay.json out/seeded-growth.ppm \
  --frame 100 --fov-y 90 --near 1 --far 299 --distance 75 \
  --sides 8 --steps 4 --cap-steps 8 --diffuse-light .4 .3 1
python3 render_seeded_preview.py out/seeded-replay.json out/seeded-preview.mkv
python3 render_seeded_preview.py out/seeded-replay.json out/seeded-tiled.mkv \
  --clear-tile-size 11 --clear-tiles-per-frame 64
```

Choose new output paths on repeat; the tools refuse to overwrite existing
replays or images. Colors and frame spacing in this preview are not
recovered from the original.

Seed `20261206` produced the same 2,885-event JSON twice. The two scenes
contain 894 and 991 links, including every final link. At 640×480 the
first finished scene lit 138,157 pixels (44.97%). Frame 895 was all
black; new growth was visible at frame 897 and the second finished scene
lit 129,119 pixels (42.03%). These are rendered preview checkpoints,
not a comparison to the same route in Wine.

The movie path encoded all 1,888 frames as lossless FFV1 at 640×480 and
30 fps. A separate decode confirmed growth, a black frame 895, and fresh
growth in the next scene. The still-frame and movie commands use different
provisional lighting settings; their nonblack counts are not a direct
lighting comparison.

The opt-in tiled version of the same movie encoded 1,929 frames.
Decoded checkpoints showed the lit area shrinking from 147,890 pixels
to zero without recoloring surviving pixels, then fresh growth. The
11-pixel tile size was observed in Wine, but this preview's clipped grid,
seeded order, and 64 tiles per frame are approximations. The replay's
logical clear and geometry are unchanged.

### Behavior to check after deterministic replay

The complete first and second scenes of this one Single-mode Wine execution
contain 1,167 and 772 cardinal links respectively, split across five pipes
in each scene. Neither scene revisits an observed lattice node within that
scene. The first scene turns at 625 of its 1,162 internal move transitions
and the second at 507 of 767. These unequal observed rates are not a fixed
turn probability; routes are constrained by position and surrounding
geometry. The next scene in the same trace also starts with a different
horizontal view angle. Do not bake one route length, turn rate, or view
into the generator, or infer behavior for Multiple mode from this trace.
