# Stateless block-routing experiment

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

| Offscreen renderer | Previous main shader | Current main shader | Block shader |
| --- | ---: | ---: | ---: |
| Ryzen 5 5600X, 4-thread llvmpipe, 640×480 | 304.0 ms | 114.1 ms | 63.4 ms |
| RTX 3090, 1920×1080 | 9.36 ms | 8.78 ms | 4.28 ms |

The current main shader uses a cell number and six fixed offsets to check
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
