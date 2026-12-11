# Pipes shader experiments

## 4K and ultrawide

All three shaders draw at the resolution PaperToy gives them. The
compact walk is a smaller scene, not a lower-resolution image. For
a full-size scene with the most rendering headroom, try the weave.

| Offscreen resolution, RTX 3090 | Default | Compact | Weave |
| --- | ---: | ---: | ---: |
| 3840×2160 (4K) | 20.02 ms | 16.44 ms | **6.29 ms** |
| 5120×1440 (32:9) | 11.59 ms | 9.82 ms | **3.07 ms** |

These are averages of four checkpoint medians from the reverse-order
confirmation pass. The slowest checkpoint p95 across both 4K passes was
30.64 ms for the default, 23.66 ms for compact, and 6.65 ms for the
weave. These are offscreen GPU times, not desktop frame rates, and
the shaders draw different layouts.

Extra width shows more to the sides without stretching the pipes. At
equal height, the center crop of each of the seven sampled 32:9 frames
per shader matched its 16:9 render pixel for pixel, including the clear
and restart.
In three fully grown 32:9 frames, the median horizontal span of the
pipes was about 32% for the default and weave, and 24% for compact.

## Modern weave finishes

Paste [`pipes-weave-finishes.glsl`](pipes-weave-finishes.glsl) into
PaperToy. Change `PIPES_FINISH` at the top to pick one look:

| Setting | Look | 4K render time, RTX 3090 |
| --- | --- | ---: |
| `1` (default) | Glossy enamel with warm and cool studio reflections | 6.26 ms |
| `2` | Brushed metal with grain that fades when it becomes too fine to resolve | 6.43 ms |
| `0` | Original polished-weave lighting | 6.16 ms |

These finishes still use the older open-tip geometry. For the corrected
geometry without a material experiment, use the [solid weave](pipes-weave-solid.glsl).

Times are averages of four checkpoint medians in the reverse-order
offscreen pass. The layouts, timing, and black background are the
same in all three. No texture or feedback is required. See the
[research notes](../docs/pipes-retrospective.md#modern-materials-without-extra-render-passes)
for the techniques we tried and why contact shadows stayed a prototype.

[Compare all four trial renders](../docs/weave-finishes.png) or inspect
[the brushed finish at native 4K pixel size](../docs/weave-brushed-detail.png).

If PaperToy rejects the combined file, try the
[plain-text studio-only shader](https://raw.githubusercontent.com/bigFin/windows-95-3d-pipes/main/experiments/pipes-weave-studio.glsl).
It has the same studio finish without conditional shader code. Open the
raw link and save it as `.glsl`, or replace the entire editor draft with
the raw text. Leave a newline after the final `}`. If the diagnostic is
`unexpected HASH_TOKEN` at the end of the file, press Enter after that
brace and validate again: the tested PaperToy version needs the newline
before its own final GLSL directives. Do not include Markdown fences
or add a `#version` line; PaperToy supplies the preamble. If it still
fails, copy the first compiler diagnostic, including the editor line
if shown.

## Liquid-glass pipes

For the closed-tip futuristic look, save or paste the
[futuristic liquid-glass shader](https://raw.githubusercontent.com/bigFin/windows-95-3d-pipes/main/experiments/pipes-weave-liquid-glass.glsl).
It builds on the [solid weave's](pipes-weave-solid.glsl) closed spherical
caps and adds seamless capsule refraction across both endpoints,
three-channel RGB chromatic dispersion at crossings, internal back-wall
reflections, self-refraction for looping routes, a subtle animated surface
shimmer, and a soft luminous meniscus on the active growing tip. No texture,
feedback buffer, or PaperToy change is required. Leave a newline after the
final `}` when pasting.

[Compare solid, earlier glass, and liquid glass](../docs/weave-liquid-glass.png)
or inspect [native 4K crossings and seamless caps](../docs/weave-liquid-glass-detail.png).
In two paired offscreen passes on an RTX 3090 at 4K, it averaged
**10.1–10.2 ms** (slowest checkpoint p95 **12.8 ms**) versus **6.1–6.2 ms**
for the solid weave and **7.7–7.8 ms** for the earlier glass shader. At
5120×1440 (32:9), it averaged **5.41 ms** versus **2.99 ms** for the solid
weave.

The earlier open-tip [refractive glass shader](https://raw.githubusercontent.com/bigFin/windows-95-3d-pipes/main/experiments/pipes-weave-glass.glsl)
remains available as a lighter monochrome fallback.
[Compare enamel and two earlier glass prototypes](../docs/weave-glass.png)
or [inspect the bent rays at a crossing](../docs/weave-glass-transmission.png).

## Compact blocked-tip walk

Paste [`pipes-dense.glsl`](pipes-dense.glsl) into the PaperToy Library
for a more compact Single-mode layout. Each pipe grows until blocked
or until the scene runs out of growth ticks. The smaller grid lets
several pipes start without putting a fixed length limit on each one.
The first pipe usually does most of the early growth, and the scene
sits closer to the center instead of spreading to the edges.

The compact walk rendered in **62.7 ms** at 640×480 on four-thread
llvmpipe and **5.26 ms** at 1080p on the RTX 3090 in the confirmation
run. The default took 113.7 ms and 6.55 ms, respectively, drawing
different layouts across a larger area. The weave below is still the
faster option. See the [retrospective](../docs/pipes-retrospective.md#giving-uncapped-pipes-less-space-to-wander)
for the route and visual comparisons.

## Procedural weave

For basic solid pipes, start with the
[solid weave](https://raw.githubusercontent.com/bigFin/windows-95-3d-pipes/main/experiments/pipes-weave-solid.glsl).
It keeps the polished weave's layout, smoother elbows, and lighting, and
closes the growing and finished tips. See the
[4K before and after](../docs/weave-closed-tips.png). Leave a newline
after the last `}` when you paste it.

If corners look jagged, try rendering at your display's native
resolution instead of enlarging a smaller render. The
[corner comparison](../docs/weave-corner-sampling.png) shows the
same bends at native 4K, upscaled, and antialiased.

The earlier [`pipes-weave-polished.glsl`](pipes-weave-polished.glsl)
keeps the same layouts, colors, and timing but uses finer elbow
outlines and smooths the stepped highlights. In two 4K runs on the
RTX 3090, both versions averaged about 6.2 ms per frame across the
timed checkpoints. The original weave remains available below.

Paste [`pipes-weave.glsl`](pipes-weave.glsl) into the PaperToy Library,
or put it in a watched shader folder. It uses two interleaved networks.
At each clear it generates a
small set of chamber and growth descriptors from the seed. Each ray
then checks only nearby cells and uses their coordinates to look up
when they grow. It stores shared chamber motifs, not full scenes.

The weave is a different layout generator, not a faster replay of the
main shader's pictures. It makes longer runs and tends to fill the
screen earlier. The current walk remains the default.

In offscreen confirmation runs, the weave averaged **17.55 ms** at
640×480 on four-thread llvmpipe and **1.77 ms** at 1080p on an RTX 3090.
The main shader averaged 119.47 ms and 6.61 ms in that same run, drawing
different layouts. These are averages of four checkpoint medians, not
desktop presentation times. See the [retrospective](../docs/pipes-retrospective.md#generating-the-weave-at-runtime)
for the same-layout comparison and visual checks.

### How it scales

| Offscreen renderer | Resolution | Typical frame | Slowest checkpoint p95 |
| --- | ---: | ---: | ---: |
| Ryzen 5 5600X, four llvmpipe threads | 640×480 | 14.2 ms | 17.1 ms |
| Ryzen 5 5600X, four llvmpipe threads | 1280×720 | 31.1 ms | 34.0 ms |
| Ryzen 5 5600X, four llvmpipe threads | 1920×1080 | 69.4 ms | 76.2 ms |
| RTX 3090 | 1920×1080 | 1.76 ms | 1.83 ms |
| RTX 3090 | 2560×1440 | 2.98 ms | 3.11 ms |
| RTX 3090 | 3840×2160 | 6.18 ms | 6.40 ms |

Typical is the average of the warm medians at 3.05, 11.99 and
39.99 seconds. The CPU test synchronized each draw and used 16 samples
per checkpoint; the GPU test used timer queries and 32 samples.
These are local offscreen results, not desktop frame rates. On this
CPU, 720p is roughly a 30 fps rendering budget; 1080p is closer to
14 fps before any app or compositor overhead.

A separate experiment computed each layer's projected cell bounds
from its center and half-width instead of both endpoints. The sampled
pixels matched, but the gain was only 2.7% on the CPU and 1% on the
GPU at the benchmark sizes. We kept the existing calculation.

### Optional depth shading

To give crossings more depth, paste the polished weave into PaperToy.
Inside the last `if (best < 100.0)` block, add this line just after
the `fragColor.rgb = clamp(...)` assignment:

```glsl
fragColor.rgb *= 1.0 - 0.25 * smoothstep(24.0, 57.0, best);
```

This dims the far pipes without changing the near ones or lifting the
black background. Delete the line to restore the original lighting.

## Coarse block routing

[`pipes-blocks.glsl`](pipes-blocks.glsl) is a standalone PaperToy shader.
It generates fresh layouts like the [main procedural shader](../proto/pipes-procedural.glsl),
but each pixel follows at most 38 coarse blocks instead of replaying up to
192 fine-grid steps. It expands a local path only in blocks its ray can hit.
Sections of the same pipe meet at shared face-center ports.

This is an alternative, not the default. It makes visibly more short
U-turns and fewer long straight runs. At 384×216, four fully grown scenes
covered 73–101% as many foreground pixels as the main shader at the same
times. They are independently generated layouts, not a pixel-for-pixel
comparison.

| Offscreen renderer | Original walk | Indexed walk | Block shader |
| --- | ---: | ---: | ---: |
| Ryzen 5 5600X, 4-thread llvmpipe, 640×480 | 304.0 ms | 114.1 ms | 63.4 ms |
| RTX 3090, 1920×1080 | 9.36 ms | 8.78 ms | 4.28 ms |

The indexed walk uses a cell number and six fixed offsets to check
neighbors instead of recomputing three coordinates for every direction.
It rendered byte-identical captures to the previous main shader at all four
timed checkpoints on both backends. The small GPU gain is from one local
benchmark pass.

These are the averages of the median frame times at 3.05, 11.99,
25.99 and 39.99 seconds. At the three fully grown checkpoints, CPU
medians were 354–374 ms for the previous main shader and 75–80 ms for blocks.
This measures offscreen rendering, not desktop presentation or an
old Windows PC.

PaperToy's helper rendered growth, dissolve, opaque black and distinct
new layouts. Two sections met without a gap in a synthetic seam check.
Disabling block culling produced identical pixels at the sampled seam
and dense checkpoints.
