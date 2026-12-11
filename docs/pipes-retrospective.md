# From replaying Pipes to growing Pipes

The goal changed in a useful way. We started by asking whether we could
recreate a Windows 95 OSR2 Pipes scene accurately. We ended up asking
whether one file, pasted into the PaperToy Library, could grow its own
pipes and still be cheap enough to leave running.

## Milestones

| Milestone | What we kept |
| --- | --- |
| **Observe, then rebuild.** Run the OSR2 saver under Wine and compare an independent renderer against it. | We could check lattice dimensions, elbow geometry, lighting and tile clears without copying the original program. We treated byte-for-byte agreement as a diagnostic, not a release requirement. [Reference and limits](osr2-reference.md). |
| **Make an independent generator.** Generate routes, render a preview, then add approximate Multiple. | The preview gave us a repeatable comparison and a way to see growth, occlusion and reset together. The original trace supported interleaved geometry submissions, but not our exact two-tip display schedule. Commits `5203ef1` and `da85987`. |
| **Export a single playable shader.** Package three seeded layouts per mode, with one setting in the file. | PaperToy needed no Python, movies or textures. Mesa accepted the initial three-layout tables, but NVIDIA rejected them at link time. Compact piece records and delta-coded tile lists made both modes work on the tested driver. Commits `0db095d` and `d59506a`. |
| **Generate after each clear.** Use the clear number as the seed, and reconstruct just the visible part of a shared-occupancy walk. | The standalone shader now grows genuinely new layouts instead of choosing from a catalog. Preview checks saw distinct layouts beyond the old loop and hundreds of clears into the sequence. Commit `f44b432`. |
| **Make the per-pixel work cheaper.** Try coarse spatial blocks and, separately, a simpler representation of the existing fine grid. | The cheaper grid walk became the default because its sampled frames stayed identical. The faster block route stayed [an optional experiment](../experiments/README.md) because its pipes make more short U-turns. |

## The question that changed the optimization

“How did the old saver run on a Pentium?” highlighted that we were doing
something the original didn't need to do. The original advances a shared
scene and draws its geometry. Our shader gets only time and resolution;
each pixel has to work out which pipes exist and what the ray hits. Using
software OpenGL made that repeated route work particularly visible.

The default shader now checks neighbors using a cell number, a boundary
mask and six offsets instead of rebuilding three coordinates for every
candidate direction. Across four checkpoints on each of two backends,
the captures were byte-identical to the old shader. Four-thread llvmpipe
at 640×480 went from **304 to 114 ms** on average, and the RTX 3090 at
1080p went from **9.36 to 8.78 ms**. These are averages of the median time
at each checkpoint, not desktop frame rates.

The block shader only expands the short route inside blocks the ray can
hit. It went further, to **63 ms CPU / 4.28 ms GPU**, but that is not a
comparison of identical scenes. We checked foreground coverage, inspected
the shapes side by side, and tested the joins. The short bends were a
real visual cost even where coverage was nearly identical.

### A second pass without changing the picture

We kept the route and renderer fixed and tried cheaper ways to do the same
work. Tighter elbow bounds, earlier depth rejection and normalizing only
the winning hit did not materially improve render time. Swapping the
occupancy array for four vector banks slowed down both tested renderers.
Queuing candidate pipe pieces separately from the walk was about three
times slower on the RTX 3090. The extra data movement mattered more than
the cleaner split in the source code.

The useful change was smaller: when testing a move, read only the one
coordinate that could cross a grid face. This avoided building a full
six-face mask at each node. It kept the same random choices and sampled
pixels. Across the same four checkpoints, the RTX 3090 went from
8.92 to 7.88 ms at 1080p in the confirmation run. CPU rendering at
640×480 was effectively unchanged (113.3 to 114.2 ms). We checked all
3,072 cell/direction pairs, then compared rendered pixels on both
backends, in an odd-sized viewport, and through PaperToy's clear and
restart. Some other bit-packed variants ran
faster on the GPU but slowed down software rendering, so we left them out.

### Does the walk or the drawing cost more?

We rendered a checksum of the route instead of drawing it. The scratch
shader kept the same grid walk, clock and early scene tests. At each
checkpoint, every surviving pixel on both renderers produced the same
checksum. The checksum differed between checkpoints.

| Offscreen renderer | Main shader | Route checksum only |
| --- | ---: | ---: |
| Ryzen 5 5600X, 4-thread llvmpipe, 640×480 | 113.8 ms | 108.5 ms |
| RTX 3090, 1920×1080 | 8.01 ms | 5.25 ms |

These are averages of four per-checkpoint medians. Removing drawing
changes what the compiler generates, so subtracting the columns would
not give the cost of drawing. The probe does show that the route alone
is expensive, especially in software.

We also reused the occupancy word read by each successful probe when
marking the next cell. Captured frames matched byte for byte. In two
matched runs, this reduced render time on llvmpipe by 14–15% but added
about 5% on the RTX 3090. Keeping the current word in a scalar and
flushing it only when leaving that word was flat on the CPU and 7%
slower on the GPU. The default shader stayed unchanged: our bar was
at least a 10% gain on one backend and no repeatable regression above
3% on the other.

We also counted operations for a generator that grows straight runs
instead of picking one move at a time. Of 160 fixed seeds, 77 filled
the same 193-cell budget in both versions. On those pairs, the run
version went from 1.356 to 1.344 neighbor probes per cell: less than
1% fewer. It could batch some occupancy writes and submit fewer straight
pieces before culling, but some layouts were substantially sparser.
That was a CPU model, not a shader timing. We kept the current walk.
We tested the geometry savings separately, without changing the routes.

### Fewer intersections did not mean a faster frame

We merged adjacent straight pieces without swallowing elbows or the
growing tip. An interval check confirmed the same spans across 1,302
growth cutoffs, and 72 synthetic GLSL ray cases passed. The merge
saved some intersection calls but added work to track and flush
spans. It was 12–18% slower on the RTX 3090 and 4–8% slower on
llvmpipe, depending on where we applied it. The CPU captures matched;
nine pixels in two GPU captures differed by one channel level.

Precomputing a per-ray cell mask kept the sampled pixels byte-identical.
It was effectively flat on llvmpipe and 6% slower on the RTX 3090.
The mask skipped geometry checks, not the occupancy walk, and setting
it up and looking it up did not pay off. Both results support leaving
the main shader alone and looking for ways to avoid replaying the whole
route per pixel rather than adding another layer of culling.

### Reject rays before starting the walk

The old scene box padded every outer cell by half a grid step as well
as the pipe radius. No legal link reaches that extra half-step: the
grid stops at the outer cell centers. The endpoints of turns stay
inside those same bounds, so we kept the radius and a numerical guard
but removed the half-step. At 1080p this rejects side rays before
they calculate any of the layout. The tested 640×480 view sits almost
entirely inside the tighter box and gets little benefit.

Two matched offscreen runs cut RTX 3090 render time by 16–18%; the
confirmation went from 7.87 to 6.61 ms at 1080p. The 640×480 llvmpipe
result was flat. An extent check covered 17,600 legal pieces. PaperToy preview
checkpoints and GPU captures at ordinary, odd, ultrawide and portrait
sizes matched the prior shader byte for byte.

### Can a cell tell us when it grows?

We modeled two alternatives in which a cell's coordinates give its route
and growth index without replaying earlier moves. Both used 193 unique
cells per scene on the same 8³ grid, and both passed inverse lookup
checks over all 512 cells in each of 16 scenes. We rendered four scenes
from each at the same early and late growth ticks, using the main
shader's camera, tube geometry and lighting. This was a visual check,
not a benchmark of the new lookup.

- **Slab snake:** long straights were easy to get, but all turns landed
  at a grid wall. The busiest axis carried a median 68% of steps versus
  37% in the main walk. It looked like rows of parallel tubes.
- **Parity weave:** two interleaved routes through the volume mixed axes
  more successfully (43% on the busiest axis), with longer straight
  runs and fewer tight reversals. It looked more plausible, but in the
  four rendered samples it had about 2.6 times the median foreground
  coverage early and 22% more when fully grown. Matching occupied cells
  did not match the visible buildup. A better growth distribution is
  worth testing before a shader port.

Neither indexed route replaced the main shader.

#### A wider look at the weave

The first four previews overstated the gap. At matched growth ticks
across all 16 seeds, the median **per-scene** ratio of weave to main
shader foreground pixels was **1.08× at quarter growth, 1.21×
halfway, and 1.07× when full**. The weave covered more pixels in 9,
12 and 11 scenes, respectively. The mid-scene difference held up;
the early and final differences were much smaller than in the first
sample.

We tried growing the second pipe in a nearby window on the first
chain before switching to the other chain. The variant retained all
occupied cells and passed all 8,192 inverse lookups, but it did not
consistently slow the buildup: among four preview seeds, quarter
growth ranged from 0.61× to 1.53× the unmodified weave. Reversing
a route can move its start cap; at full growth the masks differed
by three pixels in one sample and none in the others. We did not keep the
reordering. The original weave is still worth testing as an optional
ray-local renderer; these previews establish appearance, not speed.

#### Timing the ray-local weave

We built a one-file GLSL fixture that enumerates the cells along a ray
and looks up their growth indices. It tested four fixed weave scene
descriptors (368 bytes including the shared local motifs), not a baked
list of every cell. Descriptor generation was outside the benchmark:
this is a renderer experiment, not a new procedural release.

The indexed lookup matched all 2,048 fixture cells. On 1,220 synthetic
rays the candidate bounds agreed with a 512-cell scan. At the tested
PaperToy checkpoints and on both benchmark backends, the ray-local
fixture matched the pixels of a renderer that draws **the same weave**
in growth order, including the visible tip, dissolve and restart.

| Offscreen renderer | Growth-order weave scan | Ray-local weave |
| --- | ---: | ---: |
| Ryzen 5 5600X, 4-thread llvmpipe, 640×480 | 22.21 ms | 14.50 ms |
| RTX 3090, 1920×1080 | 1.46 ms | 1.12 ms |

These are averages of the four checkpoint medians. The ray-local
fixture was slower at the early checkpoint, when the scan had little
geometry to visit, and faster at all three fully grown checkpoints.
The production shader measured 113.44 ms and 6.60 ms in that run, but
it drew different layouts and generated routes at runtime. That
comparison shows room for improvement, not how fast a fully procedural
weave will run. The next test is to generate the small descriptors
from the clear seed inside the shader and measure that cost too.

#### Generating the weave at runtime

The [weave shader](../experiments/pipes-weave.glsl) now generates its
descriptors from the clear seed inside GLSL. There is no fixed scene
catalog. We reconstructed 18 runtime scenes, including clears 256
and 65,536: each had 193 unique cells, cardinally connected within
their routes. All 16 consecutive layouts differed.

We captured the descriptors from four generated scenes and compared
the live generator against those *same* descriptors held fixed.
The sampled preview and benchmark frames matched byte for byte.
At 1080p on the RTX 3090, generating the descriptors increased the
matched average from 1.16 to 1.77 ms. On four-thread llvmpipe at
640×480 it increased from 16.32 to 17.66 ms. These comparisons include
compiler effects, not just the instructions that build descriptors.

In a confirmation pass against the main shader, the runtime weave
averaged **17.55 ms vs. 119.47 ms** on CPU and **1.77 ms vs. 6.61 ms**
on the GPU. Those comparisons used different layouts. Across 16 seeds,
the runtime weave's median paired foreground coverage was 1.26×,
1.38× and 1.15× the default at quarter growth, halfway and fully grown.
The extra speed is useful, but the different buildup is why the weave
is an option, not a replacement.

#### One pacing curve did not fit every scene

We tried two smooth delays during growth. Both reached the same
finished layout at 12 seconds and left the first growth frame,
dissolve and black frames byte-identical in the checks.

The stronger curve brought median halfway coverage from 53% above
the main shader to 5% above it in the first eight seeds. On eight
different seeds it overshot, taking halfway coverage from 5% above
the main shader to 14% below. The gentler curve improved halfway
coverage in a third group, but pushed quarter-growth coverage from
13% below the main shader to 43% below and made the overall coverage
error worse. We kept the original timing. Early coverage varies
enough by layout that a uniform slowdown helps some scenes and hurts
others.

#### Skipping direction lookup for unrevealed cells

The weave can calculate a cell's growth tick before decoding the
directions of its neighbors. Rejecting future cells at that point
left all four benchmark frames byte-identical on both renderers.
It saved 7% at the early checkpoint on the RTX 3090, but only 1.8%
across the four checkpoints and 1.3% on llvmpipe. We left the shader
unchanged: the denser scenes, where the work matters most, were
essentially unchanged on the GPU.

#### Letting each pipe grow until it gets blocked

We removed the 18–32-move limit from a test copy of the Single shader.
It kept the same grid, camera, 193-cell scene budget, and clear timing.
We read the route back from the shader in 18 scenes. Every uncapped
route that ended before the budget was genuinely blocked (22 endings);
all 18 scenes still hit the budget. In six scenes, the first pipe used
the whole budget without a second pipe starting. The capped shader
showed seven or eight pipes per scene; the uncapped one showed one to
four. The [observed OSR2 scenes](fidelity-plan.md#single-mode-generation-evidence)
showed five.

A CPU model matched all 36 shader traces across both versions. Over
1,024 consecutive uncapped scenes, the median was two pipes, and the
budget cut off a tip with a legal move in 1,009 scenes. Removing the
per-pipe limit mostly shifted the forced stop to the end of the scene.

In four side-by-side 4:3 frame sequences, the long first pipe gave the
uncapped version a more convincing opening in some scenes, but it
often left the finished scene dominated by one color. The frame at
one second matched pixel for pixel in all four scenes, and both
versions still dissolved, reached black, and restarted. In the
reversed-order benchmark, both versions averaged about 114 ms at
640×480 on llvmpipe and 6.6 ms at 1080p on the RTX 3090. They render
different layouts, and the small timing differences did not repeat.

We kept the current shader. The useful next question is how to give
several naturally ending pipes room in one scene, not how to remove
the cap while keeping the rest of the growth budget fixed.

#### Giving uncapped pipes less space to wander

We screened smaller lattices while keeping the 193-cell growth budget.
On 768 scenes held out from the screen, the 8×7×5 grid averaged
4.55 pipes per scene, compared with 1.91 for the uncapped 8³ grid.
The share of single-pipe scenes fell from 38% to 1.3%, and the
median longest pipe was still 114 cells. The flatter 8×8×4 grid
also produced more pipes, but hit the start-attempt or route limit
more often before reaching the budget.

If the 12 random start attempts all fail on the 8×7×5 grid, scanning
for a free cell recovered all seven such holdout scenes and left the
other 761 unchanged. That does not fix every early ending: six scenes
still hit the eight-pipe limit before using their cell budget, and
the cell budget cut off a tip with a legal move in 705 scenes.

PaperToy shader traces matched the model, including a failed start
where the fallback took the scene from 183 to 193 cells. At 4:3 the denser
walk gives the first pipe time to establish its shape, then adds
shorter pipes in other colors. The smaller grid keeps the result
away from the edges. In four held-out visual comparisons, the
finished scenes used a median 69% as many foreground pixels as the
default. Both versions still grew, dissolved to black, and restarted.

In a reversed-order confirmation run, the compact walk averaged
62.7 vs. 113.7 ms at 640×480 on llvmpipe and 5.26 vs. 6.55 ms at
1080p on the RTX 3090. The smaller on-screen bounds are part of
the gain, and the two shaders render different layouts. We kept
the [compact walk](../experiments/pipes-dense.glsl) as an experiment,
not as a replacement for the default.

#### Smoothing the weave's elbows

The weave originally used four straight pieces and rounded joins
for each quarter turn. At 4K, the bends showed bands where the
surface direction changed abruptly. We first shaded the elbow as
if its centerline were a smooth circular arc. That removed most
of the banding without changing a sampled silhouette. Increasing
the outline from four to eight pieces rounded off the corners
that were still visible at the edge.

The [polished weave](../experiments/pipes-weave-polished.glsl) keeps the
same layouts, palette, and growth clock. At 640×360, the finer elbows
changed at most 68 foreground/background pixels per sampled frame.
The clear still reached black and the next layout grew back.
Both weave versions averaged about 6.2 ms at 4K on the RTX 3090 in
two passes. Software measurements were noisier; two follow-up passes
at 640×480 put both around 15 ms on four-thread llvmpipe, with the
ordering flipping between passes. This is a visual upgrade, not a
speed claim or a change to the default.

#### Adding depth cues without lighting the background

We tried a cool edge light on the polished weave, first as a narrow
highlight and then as a broader lift on the shadow side. All sampled
foreground masks and the black clear matched the stock lighting.
The narrow version cost no repeatable time at 4K on the RTX 3090.
The difference showed up in close-ups, but it did not make crossings
noticeably easier to read in whole scenes, so we kept the existing light.

Distance-based shading was more useful. Darkening the farthest pipes
by up to 25% made it easier to see which pipes were in front. A 42%
cut made the back of the scene look too dim. Both kept the same
foreground mask and black clear in the sampled frames. The stock
and gentler versions both averaged about 6.1 ms at 4K on the RTX
3090. We documented the gentler
[one-line option](../experiments/README.md#optional-depth-shading)
rather than adding another standalone shader for a lighting preference.

#### Modern materials without extra render passes

We held the polished weave's layout, camera, and growth clock fixed and
tried three ways to shade the same pipes:

- **Studio reflections.** A warm softbox and a cooler strip are evaluated
  directly in the reflected direction. The view angle changes reflectivity
  using the Fresnel approximation described in
  [Filament](https://google.github.io/filament/Filament.md.html).
  These are shaped highlight lobes, not reflections of other pipes or the
  fitted polygon-light integral in
  [Heitz et al. (2016)](https://eheitzresearch.wordpress.com/415-2/).
- **Brushed metal.** Grain lives on the surface in world space, not on the
  screen. A tangent-plane estimate of the screen pixel's footprint fades
  grain that would be too fine to sample. Its unresolved variation broadens
  the highlight instead. This borrows the filtering principle from
  [PBRT (2023)](https://pbr-book.org/4ed/Textures_and_Materials/Texture_Sampling_and_Antialiasing)
  and [Tokuyoshi and Kaplanyan (2021)](https://jcgt.org/published/0010/02/02/);
  it is not their normal-distribution filter.
- **Contact shadows.** A short probe toward the key light checks at most
  four cells for already-grown blockers. Like
  [Bend Studio's contact shadows (SIGGRAPH 2023)](https://www.bendstudio.com/blog/inside-bend-screen-space-shadows),
  it looks only for nearby occlusion. Unlike their method, it has no depth
  buffer to sample: it queries the weave's geometry and estimates a soft
  shadow from the clearance to nearby tube segments.

Studio reflections made the clearest difference at normal viewing size.
The brushed finish showed subtle grain in native 4K crops; a synthetic
front-facing surface test measured 3.59% RMS grain contrast at 2160p,
1.22% at 1080p, and none at 540p. This checks the footprint filter, not
temporal aliasing under arbitrary camera motion. Contact shadows were
visible up close, but changed the brightness of few pixels in each
sampled scene. They cost an additional 0.19–0.49 ms at 4K versus a separate
paired baseline and remain a prototype.

We kept the studio and brushed looks in
[`pipes-weave-finishes.glsl`](../experiments/pipes-weave-finishes.glsl).
The two passes on the RTX 3090 put the polished weave at 6.15–6.16 ms,
studio at 6.26 ms, and brushed at 6.35–6.43 ms (average of four checkpoint
medians, offscreen at 4K). The slowest checkpoint p95 across the two
passes was 6.50 ms, 6.62 ms, and 6.89 ms, respectively. All three trials
preserved the sampled foreground masks, black clear, and layout restart.

#### Refracting other pipes over a black background

The [OverShifted](https://github.com/OverShifted/LiquidGlass) and
[Archis Vaze](https://github.com/archisvaze/liquid-glass) examples warp an
image behind the glass. Warping black alone still gives black, so we
borrowed the idea, not the code or assets. The existing warm and cool
studio lights give the glass visible edges. For the image behind it, we
tried two ways to reuse the weave geometry:

- A **layered** version keeps a second hit along the original camera
  ray. It shows one other pipe through the front pipe, but it does not
  bend the image.
- A **refractive** version bends the ray at entry and at an approximate
  exit, then searches for already-grown geometry from another route.
  The search is limited to five depth slabs and 20 world units.
  It does not simulate hollow walls, multiple bounces, or caustics.
  It drops sideways or backward rays rather than tracing them.

The refractive version was the more convincing look. In a diagnostic
view that shows flat target colors instead of shading, changing the
index of refraction from 1.0 to 1.30 changed 5,411 pixel labels at the
12-second checkpoint (640×360). The front silhouette was unchanged.
The [close-up](weave-glass-transmission.png) shows the target pipe
actually bending, not just a brighter edge. Both versions kept the
sampled silhouettes, black clear, and restart.

In two paired runs on the RTX 3090 at 4K, average checkpoint medians
were 6.16–6.31 ms for studio enamel, 7.10–7.19 ms for layered glass,
and 7.58–7.82 ms for refractive glass. Its slowest checkpoint p95 was
8.66 ms, before desktop presentation overhead. We kept only the
[refractive shader](../experiments/pipes-weave-glass.glsl) as an option.

#### Closing the visible pipe tips

The studio weave exposed a geometry bug: the last cell of a growing or
finished pipe drew the cylindrical wall but no end surface. Viewed down
the axis, the old shader could show a pipe behind it through an opening
that should have been closed. The [4K comparison](weave-closed-tips.png)
shows the same tips with and without caps.

The [solid weave](../experiments/pipes-weave-solid.glsl) adds the same
round cap at the final end that the polished weave already used at the
start. It leaves interior joins open, so there are no new caps between
cells. A two-pipe fixture renders the rear pipe alone, then the front
cap hiding it, then the rear pipe visible again from the shifted view.
The old shader shows the rear pipe in all three frames.

To separate shape from culling, we compared the studio shader against
a control that visits all 512 cells for each unmasked ray. We then ran
the same comparison on the solid shader. Both versions matched their
control's growth tick and RGBA at all 749,325 sampled pixels across
45 frames each on llvmpipe. These checks covered three scenes and
landscape, portrait, and ultrawide views. An intentionally undersized
bound failed the comparison. The control shares the shape code, so
agreement cannot excuse a missing end surface.

At 4K on the RTX 3090, the polished and solid weaves both averaged
about 6.2–6.3 ms in two offscreen passes. We kept the palette, lighting,
route layout, and growth clock fixed. The existing materials are
unchanged while we establish the solid weave as the base.

#### Separating corner stair-steps from missing geometry

We compared the solid weave at native 4K, at 1080p enlarged to 4K,
and at 8K averaged down to 4K. The enlargement made the stair-steps
more visible. Increasing the elbow outline from eight to 24 segments
changed only 650–758 foreground/background pixels per 4K frame in two
matched scenes, and it did not remove the steps. Offscreen stills
cannot tell us whether a compositor is also tearing during motion.
[Compare the same corners at 2× magnification](weave-corner-sampling.png).

Tracing four quarter-pixel rays only where neighboring center rays
disagree about route or change depth sharply made the contour
much closer to the 8K reference. The mean RGB error on pixels partly
covered by a pipe fell from 22–25 to 2.6–3.1 levels out of 255.
This is a comparison to a same-geometry 2×2 reference, not to
the original saver. The dissolve still uses its original output-pixel
tiles, and the clear still reached black.

The adaptive version averaged 10.05–10.18 ms at 4K on the RTX 3090
versus 6.15–6.21 ms for the solid baseline. Narrowing the trigger saved
less than a millisecond and missed more of the edge. Two diagonal
samples cost 8.41 ms in one pass but had greater edge error than four
samples. We kept both as prototypes and recommend native output
rendering before adding that cost to the base shader.

#### Rebuilding liquid glass on the closed-tip base

The earlier refractive glass shader still used open tips and looked dim
over a pure black background because two studio panels left most reflection
angles dark. We built
[`pipes-weave-liquid-glass.glsl`](../experiments/pipes-weave-liquid-glass.glsl)
on the closed-tip solid weave base and fixed the optics in four steps:

- **Seamless capsule refraction.** Blending cylinder and sphere weights
  across an end cap pinched the refracted image at the equator. Solving the
  far intersection of an exact unit half-capsule (cap sphere for `z >= 0`,
  barrel cylinder for `z <= 0`) shares points and normals across the join
  and removed the seam completely in 1:1 4K crops.
- **Internal back-wall reflections and Beer-Lambert tint.** Evaluating a
  five-panel architectural light dome on both the front surface and the
  internal back wall gives glass tubes crisp double-wall meniscus
  highlights without lifting the black canvas.
- **Chromatic dispersion with low register pressure.** Tracing three
  inlined R/G/B calls took 21.8 ms at 4K on the RTX 3090. Moving the
  channels into one compact loop dropped that to 14.2 ms, and skipping
  red/blue traces when the green ray's bounding-box pass saw no nearby
  occupied cell brought it to **10.10–10.20 ms** (slowest checkpoint p95
  12.83 ms; 5.41 ms at 5120×1440) while matching the unconditional
  three-channel render on 99.99% of sampled 720p pixels.
- **Same-route crossings and liquid motion.** Skipping only adjacent ticks
  (`abs(tick - emittingTick) <= 1`) lets looping routes refract themselves.
  A damped axial capillary wave and a smooth tip glow that tapers to zero
  before the cell join add motion without breaking silhouettes.

[Compare solid, earlier glass, and liquid glass](weave-liquid-glass.png)
or inspect [native 4K crossings and caps](weave-liquid-glass-detail.png).
Across eight checkpoints (growth, dissolve, clear, and restart), the
foreground mask matched `pipes-weave-solid.glsl` with 0 pixel mismatches.
Both earlier shaders remain intact as fallbacks.

## What we'd do again

- **Keep the slow, readable reference.** It makes a faster result testable.
- **Alternate between looking and measuring.** A coverage number can't tell
  us that the long straight runs disappeared. A screenshot can't tell us
  that two shaders did different amounts of work.
- **Change one constraint at a time.** Getting new layouts without a
  feedback buffer mattered more than matching the original random-number
  generator. Speeding up the same route was a different experiment from
  changing what a route is.

The next fidelity target is still **how a pipe ends**. In the observed
Single scenes, tips kept going until there was no legal neighbor; the
procedural shader normally stops a pipe at a short length limit. That is
a better next comparison than another round of color tuning. Native
Windows timing, period hardware performance and live desktop pacing
remain unmeasured. No original Microsoft files or private captures are
included here.
