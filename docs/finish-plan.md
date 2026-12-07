# Finish plan

Finish the independent Single-mode recreation first. Keep Multiple mode
as a separate fidelity target until it can be observed. The verified OSR2
saver under Wine is the reference. Byte-exact replay is a diagnostic;
native capture is not a milestone. Leave the public GLSL baseline and
PaperToy unchanged. A local release candidate does not authorize publication.

## What done means

The current implementation goal is a convincing **opt-in Multiple
preview**, not exact OSR2 scheduling. No emulator work is planned for
this preview. The remaining evidence gates below apply to an exact
reference claim, not to shipping the independent approximation locally.

### Local finish line

1. Keep the frozen Single output byte-identical and Single as the
   default. Synthetic Multiple must visibly grow two distinct routes,
   fill the scene, clear to black, and restart.
2. Provide one command to render and play either mode, plus a
   render-only option. Every invocation must write a fresh directory;
   if playback fails after rendering, report where the movie was saved.
3. Verify both modes through the launcher and record what the display
   check actually established. Keep PaperToy and the public GLSL
   shader unchanged. Leave full OSR2 fidelity and the uninterrupted
   reference comparison unclaimed.

In a same-seed checkpoint comparison at 640×480, Single starts with
one visible blue pipe and Multiple has separate blue and yellow growth
almost immediately. Both build recognizable dense fields; the tested
Multiple scene did not need a pacing or density change to distinguish
it from Single. This compares still frames at equal playback times,
not a continuous visual review.

The local handoff is ready: `python3 -m tools.preview_pipes` renders
and plays Single, `--mode multiple` selects the two-tip preview, and
`--no-play` saves without opening a player. The clean source archive
passed the 974-test suite (3 skips), 29 scoped launcher and smoke
tests, and both rendered smoke modes. The launcher regenerated the
expected replay bytes for both modes. Its 640×480 Multiple movie
matched all 2,158 previously checked decoded frames. FFplay launched
and exited with the dummy display on Single; a forced player failure
returned an error and preserved a decodable movie. The browser route
could not reach the local preview, so visible desktop playback and
uninterrupted comparison remain unsigned. The handoff does not claim
exact OSR2 fidelity.

### Generated PaperToy wallpaper

`python3 -m tools.export_pipes_shader` makes a standalone `mainImage`
GLSL file from seeded standalone replays. The default export embeds
three different layouts for each mode, with a dissolve and black frame
before the next layout. Only `iTime` and `iResolution` are required
after export. Single is the default; edit `#define PIPES_MULTIPLE 0`
to `1` to get the preview's alternating tips in the same file. A
different seed produces a different sequence. The geometry follows
the existing replays; shading and the reset pattern are shader
approximations. There is no runtime layout generation.

With the earlier one-layout export for seed `20261206`, PaperToy's
packaged helper compiled both shaders
and rendered cap, bend, buildup, dissolve, black and restart. Early
and dense 384×216 foreground overlap against the same replay ranged
from 98.96% to 99.94% (intersection divided by union). The sparse
opening differs by a few pixels. Dedicated offscreen OpenGL draws on
an RTX 3090 at 1920×1080 reached 1.23 ms (Single) and 1.29 ms
(Multiple) at the 95th percentile across 32 warm dense frames.
This is not a live PaperToy compositor or Library test. No installed
shader or existing Library entry was changed.

The three-layout export packs repeated dimensions and per-tile piece
lists so both modes fit the NVIDIA driver as well as the PaperToy
source limit. The default file is about 421 kB. PaperToy's packaged
helper rendered growth, dissolve, and opaque black for all six
layouts, and the first growth checkpoint repeated byte for byte after
the full loop in each mode. The six fully grown 384×216 silhouettes
matched their corresponding replays at 99.71–99.94% foreground overlap.
At 1920×1080 on the RTX 3090, the slowest layout took 2.28 ms at
the 95th percentile across 32 warm offscreen draws per layout. This
measures the shader draw, not desktop presentation.

**Single handoff:** Someone can generate and watch fresh seeded scenes
from a source-only checkout. The frozen candidate grows new routes, retains
old pipes, builds visual density, clears and restarts at both tested sizes.
The last gate is an uninterrupted normal-speed comparison against the
reserved Wine launch. Differences in exact colors, geometry bytes, and
timer internals can remain documented.

**Full two-mode recreation:** In addition to Single, a trustworthy observation
defines how overlapping tips grow and stop in Multiple, an independent
implementation reproduces the documented behavior, and a different usable
Wine run checks it without tuning. If the bounded diagnostic cannot provide
that evidence, hand off Single and explicitly defer Multiple. Calling that
handoff done does not make two-mode fidelity 100%.

## Closing checklist

- [x] Technical Single candidate: two distinct seeds at 640×480 and
  960×540, deterministic event streams, decoded resets and restarts, and
  the demo generated from a source-only checkout. The latest integration
  check passed 960 tests and the render smoke check.
- [ ] **Single visual playback — not observed.** The frozen 640×480
  seeds and held-out Wine run still need an uninterrupted 1× visual
  comparison. This session has no live video viewer; frame checkpoints
  and player timing do not substitute for seeing the movement. The
  candidate remains available for local use without that sign-off.
  If a visual issue leads to tuning against the holdout, reserve a
  different whole launch for the final review.
- [ ] **Stopped at a control — Multiple presentation qualification.** The
  physical GLX reader failed the synthetic double-buffer swap check.
  The passive X11/Xvfb follow-up also failed the final synthetic
  qualification. Do not repeat those probes or increase their caps.
- [ ] **Conditional — Multiple behavior.** Resume only if a different,
  verified completion boundary can pass both synthetic controls and the
  Single positive control. Then allow one bounded Multiple run. If it
  shows interleaved extensions, specify the behavior before delegating
  code and reserve independent validation. The final passive fixture
  qualification failed on both paths; the original attempt remains unused.

### Regrouping on Multiple

The preview starts up to two tips and takes turns advancing them on
the same occupied lattice. A blocked tip stops; its finished route
stays visible, and another route can fill the open slot until the
scene's route limit is reached. Two active slots, strict alternation,
and replacement are design choices. Keep Single as the default and
require the frozen Single replays to stay byte-identical. Check that
the Multiple preview grows two routes, clears, and starts a different
scene without changing the shader or PaperToy.

The integrated preview passed 974 tests (3 skips), including a
rendered check that finds both early route colors and a black clear.
Both previously frozen Single replays regenerated byte for byte.
Multiple regenerated deterministically for the same two seeds, with
growth order different from Single. No source or capture from the
original saver is needed to run either mode.
At 50 fps, the 640×480 and 960×540 FFV1 previews decoded through all
2,158 and 2,263 frames respectively. Both started with alternating
advances in the generator ledger. Decoded checkpoints showed buildup,
a partially cleared field, two black frames, and fresh growth.
The encoder also refused to overwrite either completed preview.

`Multiple` is the original saver’s mode label; `MultiPipes` is its saved
setting. Our working hypothesis is that more than one pipe tip can grow
before an earlier tip stops. Merely seeing several pipes on screen
does not distinguish that from Single, which leaves completed routes
visible. A positive witness is two identifiable tips each growing
twice, in the order `A → B → A → B` within one uninterrupted 250 ms
window. That would show interleaved growth, not necessarily two
updates in the same frame. An unreadable or negative run does not
disprove concurrency.

Investigate the label and version-specific evidence separately from
the capture method. Compare only observation paths that avoid the
already-failed Wine/Xvfb read boundaries. A guest display is an
option to evaluate because the failure is specific to observation,
not a new platform milestone or authorization to run any media. Pick
one candidate with a concrete way to qualify capture continuity,
then prove it on synthetic inputs and a fresh Single control before
spending the reserved Multiple run. Do not build a Multiple scheduler
from the name of the option alone.

The [offline trace check](osr2-reference.md#single-versus-multiple)
found interleaved connected segments on two distinct runs. That
supports the hypothesis at the level of submitted geometry, not
displayed growth. Keep it separate from the acceptance evidence.
The most promising materially different display path from this
regroup is DOSBox-X's internal display recorder on a verified
OSR2.0 guest. It samples before host window output, but its nominal
AVI frame rate does not prove a one-to-one match with completed
guest refreshes. The DOS-only preflight did not qualify Windows
capture. This path needs a separately authorized, licensed and
provenance-checked guest, per-refresh timestamps and completion
records, and a passing timed Win32/WGL fixture in the actual guest
mode. A guest result would be specific to that configuration; it
does not spend the reserved Wine run or automatically replace the
Wine comparison.

The state-preserving front RGB reader, its mock-GL checks, the synthetic
context-switch fixture, and the pairing tests are integrated. An advisor
confirmed that a normal-speed visual pass closes Single only and that
Multiple does not require explaining Wine's display discrepancy. Don't
repeat the synthetic controls until there's a new probe to qualify.

A fresh `git archive` of the integrated source, without `AGENTS.md` or
private reference files, ran all 960 tests successfully (3 skips) and
passed the render smoke check. The README recipe generated a 640×480
FFV1 demo; FFprobe decoded all 1,970 frames. The replay JSON and decoded
frame stream matched the frozen `20261206` candidate. Keep recordings
outside Git.

## Wave 1: Turn useful evidence into a candidate

| Lane | Owner | What changes a decision |
| --- | --- | --- |
| Route behavior | DeepSeek, then coordinator | Reproduce the seeded benchmark, then compare candidates on the same seeds and on a separate seed range. Keep the old rule if a better turn score comes at the cost of visibly worse density or frequent extreme first routes. |
| Generated lighting | DeepSeek, then coordinator | Make the existing fixed-function renderer usable with generated routes without changing geometry or timing. Compare it with the current preview at the same camera and seed; keep it opt-in until held-out references show a visible improvement. |
| Wine evidence | Coordinator | Reserve independent Single footage for the final review. Separately qualify one Multiple presentation diagnostic against the actual drawable and buffer; do not reuse Single's flush assumptions. |
| Finish criteria | Advisor, then coordinator | Check that the acceptance bar is observable and that an unreadable Multiple run cannot send Single back to the research phase. |

To reproduce the route-policy comparison on the calibration seed range:

```sh
python3 -m tools.benchmark_routes --seed-start 0 --seeds 200 \
  --straight-weight 4 --straight-weight 3 --indent 2
```

Use `--seed-start 200` for a separate generator sample. The command
compares policies on the same seeds and reads no Wine evidence. Its
numbers describe the generator, not the original's distribution.

Use the current replay, palette and route policy as controls. Before tuning,
name the calibration footage and the separate held-out footage in private
notes. Compare whole scenes for pace, apparent tube width, color and
highlight, density, and reset. Count route links and occupancy separately
from screen coverage. Use stock Wine footage for displayed pacing and the
timed observer only for state or pixel diagnostics. Don't compare two
different layouts as if their pixels should line up.

### Acceptance setup

- The baseline uses two scenes each from seeds `20261206` and `20261207`,
  with the current route and palette defaults. Use the existing preview
  camera, 30 fps, and the opt-in 11-pixel clear at 64 tiles per frame as
  the baseline playback settings, not as claims about the saver.
- Render at `640×480` for visual comparison and `960×540` to check that
  the same implementation works at a wider size. Regenerate each replay
  twice and compare event streams. Different seeds must change routes,
  not merely the colors.
- Use `glx-default-01` and the existing state captures for calibration.
  Reserve a fresh, whole stock Single launch, `single-finish-holdout-01`,
  for the final comparison. If it is used to change the candidate, it
  becomes a development run and no longer qualifies as held out.
- At normal playback speed, reject candidates with recurring seams or
  stale geometry, an incomplete or visibly wrong reset, or a consistent
  difference in buildup, palette, or pace large enough to change the
  experience. Report smaller differences without claiming exact fidelity.

The baseline replays for both seeds reproduced byte for byte on repeat
generation and followed different routes. The `20261207` wide movie
encoded 2,205 frames at 960×540. Decoded checkpoints confirmed a visible
tile clear, two black frames at the transition, and fresh growth. This
qualifies the wider baseline render, not the final appearance claim.

For the pacing comparison, the calibration recording's six near-empty
valleys fell at 21.400, 34.700, 54.617, 73.750, 95.900 and 106.367
seconds. The gaps are about 10.5–22.2 seconds. They are visible coverage
minima, not exact reset times. The two generated baselines take about
29.8 and 33.5 seconds to reach their first logical clear at 30 fps.
Compare a faster playback candidate with its clear timed separately so
the reset isn't accidentally sped up by the same factor. Do not infer
native cadence from this calibration recording.

For a preview-only A/B, render the same replay at `--fps 50` with
`--clear-tile-size 11 --clear-tiles-per-frame 32`, once as-is and once
with `--fixed-lighting`. This puts the first logical clear of seed
`20261206` at 17.9 seconds before the inserted tile frames. The lighting
option uses the observed light direction and provisional material colors
and highlights. Neither option changes routes or playback defaults.

### Candidate for held-out review

Keep the baseline route policy and use the same two seeds and sizes.
Enable `"shuffle_palette":true` in the replay config and use
`--fps 50 --fixed-lighting --clear-tile-size 11 --clear-tiles-per-frame 32`
for the movie. Palette shuffling uses a separate deterministic stream
and is not a claim about the original palette choice. The calibration
stills supported lit over flat rendering; the held-out review still has
to judge the whole cycle. Keep this config fixed while reviewing
`single-finish-holdout-01`.

The frozen candidate reproduced both event streams byte for byte. Relative
to the baseline, only replay RGB values changed, and both seeds opened
their second scene with a different color. Decoding all four movies at
selected checkpoints verified visible buildup, progressive removal, two
black frames, and new growth. The integrated suite passed 917 tests and
the smoke render passed. The public shader and PaperToy are unchanged.

The held-out stock recording delivered all 5,700 samples without repeated
timestamps or gaps over 25 ms. After startup it never sampled all black.
Four reset valleys were visible; three gaps between them were about
16.7–24.2 seconds, with a longer first buildup. Peak coverage across those
four completed scenes was about 31–52%; the four finished candidate scenes
at 640×480 were about 40–51%. The candidate's first growth-to-restart
cycles at that size were about 19.6 and 21.8 seconds.

A private contact sheet showed rounded tubes and directional highlights
in both, along with recognizable buildup, tile removal, and differently
colored restarts. The exact palette, camera view, and tile pattern did
not match. The candidate's fixed-rate links and explicit black frames
are approximations, not timing recovered from Wine. This review used
decoded times and visual checkpoints; an uninterrupted normal-speed
viewing comparison has not been signed off.

A full-frame timing audit compared consecutive decoded images in four
held-out growth intervals and four candidate intervals, excluding the
clear. The median time between changed samples was 17 ms in Wine and
20 ms in the candidate. The longest unchanged stretch in each interval
was 117–300 ms in Wine and 240–340 ms in the candidate. These are exact
image-change measurements at the files' respective sample rates, not
pipe-link timer measurements or proof that every change is perceptible.
At equal elapsed-time checkpoints, the two Wine scenes varied in how
quickly they filled the screen and reset, and so did the two candidate
seeds. The candidate had slightly longer short holds but did not show
a multi-second freeze. This narrows playback review to how the route
and clear pacing feel, rather than a suspected encoding stall.

The headless player did not qualify for that review. After the parallel
trial dropped frames, a sequential FFplay/Xvfb trial reached the expected
1× durations (39.40 s, 44.36 s, and 95.00 s) but FFplay still reported
99, 104, and 1,019 drops respectively. The requested SDL software renderer
was not confirmed in the log. This is a playback-environment limitation,
not evidence that frames are missing from the files or that the candidates
have incorrect growth timing. Use an interactive player for any future
visual sign-off rather than repeating the same headless test.

## Wave 2: Integrate and qualify Single

1. Freeze the candidate options before the held-out review. Compare at least
   two full generated seeds with held-out Wine scenes. Render at the
   reference 640×480 and one wider size. Check visible growth, continuity
   through occlusion, start caps, completed routes staying visible, clear
   reaching black, and the next layout differing from the previous one.
2. Run `make smoke` and `make test` with the existing validator. Exercise
   interrupted or failed encoding and existing-output refusal. If this
   wave changes an observer, also run `make observers` with its pinned
   inputs and qualify it on a synthetic fixture before trusting private
   captures.
3. Record which appearance or behavior claims held up and which remain
   provisional. A repeatable but visibly wrong reset, palette, or scene
   buildup is still a candidate problem. One-level RGB differences and an
   unknown original random-number generator are not blockers.
4. Leave a clean-checkout command path for generating and watching a
   candidate without any original files. Stop at a local handoff with
   tests, demo, and known limits; don't replace the public shader.

## Multiple decision gate

Only count growth on two separately identifiable tips in one uninterrupted
250 ms window, with four ordered interleaved extensions. The matched stock capture
could not establish it. The follow-up must first identify the presented
context and drawable, and qualify completion at the right write or swap.
Pair that display-buffer read with an X11 root sample before another
write, using Single as a positive control. A nonblack unswapped back
buffer is not evidence of presentation. Budget one diagnostic attempt;
if the completion check or control fails, mark it inconclusive.

The pinned Wine 11.0 source gives this diagnostic a more useful starting
point than the WGL API alone. `win32u` requests presentation when
`context_sync_drawables` successfully binds a different drawable or context.
The X11 driver handles that request in `x11drv_surface_flush`. Wine also
has a separate forced-swap path for front-buffer emulation; instrumenting
only app calls to `wglSwapBuffers` would miss it.

This matters in the existing traces. The Single trace shows one GLX
context and one client window. The Multiple trace shows four GLX contexts
using two distinct drawable/client-window identities under one Wine
window, with 4,206 driver bind records and 4,206 driver presentation
requests. There are no driver surface-swap records in either trace.
These are trace counts, not proof of completion, successful presentation,
or one drawable per pipe. Do not infer “no swaps” beyond the logged path.

Start at the driver bind and presentation boundary, recording which source
drawable was requested and which mapped client window it belongs to.
Qualify a bounded front read against the root sample on synthetic front,
unswapped back, swapped back, and context-switch controls. Count writes
or presentation requests from either drawable as potential changes to
that root rectangle. Reject unresolved mapping, overlapping brackets,
unknown buffer state, and incomplete logs rather than pairing by RGB.

### Diagnostic work split

- The synthetic fixture owns two WGL contexts and one window/DC. It
  acknowledges a successful bind separately from a color write. The same
  DC is the test input, not a claim that Wine will use one GLX drawable.
- The timing tests own a pure pairing rule for one root rectangle. They
  include conflicting writes from different source drawables, unknown
  completion, trace boundaries, and recovery at a later qualified write.
- The coordinator owns the source-pinned hook and private runs. In Wine
  11.0, `X11DRV_client_surface_present` can attach a client window directly
  or copy an offscreen surface to the top-level window. Record which path
  ran and the relevant source and destination identities. A front read and
  an X11 sample are independent observations, not interchangeable measures.

The capture order is synthetic controls, Single positive control, then at
most one Multiple run. Do not run the last step unless the same hook and
comparison pass the controls. Set time and record limits before launching;
without a qualified presentation boundary, stop and report the limitation.

The stock single-buffer context-switch control passed on pinned Wine/GLX.
One WGL window/DC produced two GLX drawables and two X11 client windows.
Each bare bind made the sampled root black; the following no-op left it
black, and a clear and marker write restored the intended color. All nine
root samples matched the expected RGB layout after classifying the two
bind samples as black. An invalid bind left the previous binding intact.
In a second stock run, a direct read of one pixel in the fixture's front
buffer returned red, blue, then red on three successive binds, while the
same root position was black every time. The root was byte-identical
before and after each of the nine front reads. The corresponding clears
and marker writes restored agreement. This demonstrates a presentation
discrepancy in the synthetic fixture, not its cause or its frequency in
the original saver. No original Multiple run was used for this control.

The bounded reader also compiled against real i686 Win32 GL declarations
and read the entire 320×240 synthetic client through Wine. In the
single-buffer control, three binds retained the expected colored front
images while the root was black. A previous trial saw the prior drawable
on the root instead of black. Clears and marks restored equality, and
root bytes stayed unchanged around each read. These are full-region hash
comparisons, not just a corner-pixel check.

The double-buffer control did **not** qualify the WGL read as a general
presentation witness. Back-only draws were absent from X11, and X11
showed the correct marker after the controlled swap, but the front
read's full-image hash stayed black both before and after that swap.
This was the app-facing WGL read path, not a confirmed physical GLX
front read at the driver boundary. Test the latter before claiming a
completion-qualified probe. Do not run Multiple on this result.

The follow-up mounted a separately built, hash-verified Wine 11.0
`winex11.so` only in the private fixture. The hook checked the current
GLX draw and read drawable and sampled physical `GL_FRONT`. Two
single-buffer binds retained colored fronts while X11 read black;
the separate clear and both mark checkpoints matched X11. The
double-buffer back-only write kept X11 unchanged. At the post-swap hook,
the driver still read an all-black front, while the later X11 sample
showed the correct blue field and white marker. That boundary does not
qualify as a presentation witness. The result does not prove where or
when the image became visible, or establish any original saver behavior.
The Multiple lane stopped at this control; the original saver was not
launched with the probe.

The next experiment reads root pixels after an X11 damage notification.
The notification is only a trigger, not proof that a complete image
reached the screen. First test an isolated synthetic X11 writer. Then
check the existing Wine fixture: the unswapped back write must not change
the visible crop, the swapped marker must match exactly, and bare binds
must remain distinguishable from clear and mark writes. A paced synthetic
burst must yield the baseline and all four distinct extensions in order
within 250 ms, without the writer waiting for each read. Use independent
write and read brackets; deliberately overlap one read to verify it is
rejected. If the observer misses an update, combines writes, or cannot
establish a complete bracket, stop before using the original saver.

In four 640×480 Xvfb bursts, the immediate-trigger prototype captured
all four exact extension images each time. It only produced a fully
bracketed four-extension witness twice (about 149–158 ms). In the
other two bursts, some reads started before the writer's `XSync`
returned, so they were correctly unscored despite matching the expected
pixels. All four deliberately split writes yielded a partial image
that the pairing rejected. The immediate trigger is not yet qualified
as a repeatable timing witness.

On the unmodified Wine build, the passive observer read the exact
blue-and-white destination after the synthetic swap. Neither a no-op
nor an unswapped back write produced a notification or changed the
root. For the synthetic single-buffer fixture, the observer also
matched the separate root reads after both bare binds, both clears,
and both marks. The clear and mark reads started before the fixture
acknowledgments, so pixel agreement alone does not qualify those read
brackets. The next synthetic check will try one delayed read alongside
the immediate read; it will still reject ambiguous brackets rather
than treating the delay itself as proof. No original run used this
observer.

Adding one confirmation read 5 ms after notification dequeue gave a
fully bracketed witness in eight of eight new 640×480 Xvfb bursts
(about 129–141 ms). The scorer refused the partial update each time.
The confirmation is a second candidate read, not a completion signal.
The revised Wine fixture pass found an exact sample after each changed
command's acknowledgment and before the next command. One no-op interval
contained unchanged notifications, so event count alone is not evidence
of a visible update.

The fresh, ten-second Single positive control failed on startup load.
The raw event observer reached its 280-read cap at about 6.13 s with
all-black pixels. Of those reads, 270 reported queued events (up to
1,193 at once). The periodic sampler first saw growth at about 7.46 s
and recorded 153 visible samples. There were no matching growth windows.
Increasing the record cap alone would not address the notification
backlog. No Multiple run was made.

To qualify a revised observer on Single, require two nonoverlapping
250 ms windows of sustained growth, with both readers seeing the same
baseline and at least four ordered, exact full-image matches that show
an identifiable advancing tip. Report gaps and backlog. That qualifies
visible coverage only: two root readers alone still cannot prove that a
paused partial write was complete. Keep the one Multiple attempt in
reserve until an independent completion trace can cover either drawable.

Start that trace on the synthetic fixture. Discover which X server
requests actually deliver the known marker on the direct GLX-window
path and on the offscreen path forced by a Win32 child window. Keep
uploads and destination copies separate from map, reparent, and
redirect operations that can expose an old image. A passive request
trace can name the operation, connection, and XID; it cannot prove
that the request finished or was the last operation in the frame.
If the trace identifies the relevant operations, the next control must
test a writer-side batch marker and a server fence on the writing
connection, or an equivalent server-side completion bracket. Do not
infer completion from another client's round trip or an empty trace.

The passive RECORD pilot identified both synthetic paths on this build.
The direct swap issued `MIT-SHM PutImage` to the attached GLX client
window; the damage-triggered read and independent periodic read both
saw the expected marker. The offscreen child swap issued a
`MIT-SHM PutImage` to its client window followed by `CopyArea` from
that window into the parent on the same X connection. The independent
root read saw the exact marker, but the damage observer recorded no
read for that swap. This is a second coverage failure for a
damage-only trigger, separate from the backlog on Single.
The passive trace observed a `GetInputFocus` request after the direct
upload but none after the child swap's copy in the captured interval.
It did not observe fence replies or bracket either operation's
execution. The next meaningful check is a server-side write bracket
or a same-connection fence after the identified destination write,
paired with a root sample that does not depend on XDamage.

With replies enabled in the tracer, the stock direct fixture produced
an unambiguous reply to the fence immediately following its shared-memory
upload on the same connection. The reply was recorded before the
independent root read, which matched the marker. A separate Xvfb test
proved that a reply with the same wire sequence on another connection
does not count. This bounds processing of the known direct fixture
write; it does not prove all writes in an original-saver frame are covered.

A private Wine build also passed the forced-offscreen fixture after
adding a same-connection `XSync` immediately after the destination copy.
The diagnostic identified the copy by source, destination, and request
sequence. The observer saw the matching fence reply before a separate
root sample that matched the expected swap image. No-op and back-only
writes still left the visible crop unchanged. The added wait also
changed which notifications were observed, so this is a synchronized
positive control, not evidence that stock offscreen runs have that
completion boundary or show the same timing.

Before using this approach on the original Multiple mode, qualify a
bounded observer that handles startup without using one full-root read
per notification, sees the offscreen destination even without a damage
event, and rejects gaps in write coverage. A passive Xvfb bracket around
the actual destination requests is the next candidate. Test it on both
Wine paths with a paced burst and a split write, then run the Single
positive control. The stock direct and synchronized offscreen proofs do
not by themselves open the Multiple gate.

The uninstrumented Xvfb-only build used X.Org 21.1.25, the same Nix
Damage patch as the full server, and explicit GLX and MIT-SHM support.
Stock Wine used llvmpipe and reproduced the direct fixture's
shared-memory upload, same-connection fence reply, and exact root
marker. That qualifies the baseline for the passive server patch;
it does not establish equivalence under all workloads.

The passive server patch then bracketed both stock Wine synthetic
swaps. The direct path requested a padded 320×256 upload to a
screen-backed window; the offscreen path uploaded to private backing
and copied 320×240 into the screen-backed parent. The ending root
images matched the whole expected 640×480 image, including black
outside the client crop. X11 request traces agreed with the server's
operation IDs and sequences. A separate 4,200-request test forced
overflow of the 4,096-record buffer and returned a sticky overflow
flag; that trace is not scorable.

Neither swap interval qualifies as complete coverage. Both had
unclassified requests before the independent read, and the root
`GetImage` request itself stays unknown because its Composite
validation may repaint. Work outside request dispatch is unproven.
Before another original launch, compare a bounded in-server
screen-pixmap snapshot taken *before* `GetImage` validation with the
normal root read. Include a control where validation changes the
pixels, and do not accept unexplained writes or buffer overflow.

The screen snapshot control confirmed the hazard: painting an
automatically redirected child immediately before a full-root read
left the old image in the framebuffer until `SourceValidate`
repainted it. The stored before/after RGB hashes differed, and the
read returned the new pixels. In both stock Wine swap fixtures, all
11 before/after pairs agreed within each fixture, and the final hash
matched the independent root read. That rules out a validation
repaint at those sampled endpoints only. The unrelated dispatches
and possible work outside dispatch still prevent a full write-coverage
claim. No new original capture was used.

The remaining fixture-only qualification uses one persistent,
independently paced root sampler and a bounded set of operation-end
screen snapshots. Do not start one read per damage notification.
The test must recover the same baseline and four connected,
alternating tip advances within 250 ms on both stock Wine paths,
after a black startup burst. A paused split write, an intervening
clear-and-restore, and reader-induced repaint must not count as an
advance. Overflow or a potentially visible unaccounted operation
invalidates the window. If either path fails, stop before another
original launch rather than expanding this into a general X server
tracer. If both pass, the separate Single control is still required.

**Stop reached.** The final stock-Wine burst completed all eight writer
phases on each path, with no per-frame reader acknowledgments. The
server observer armed successfully; its own GetImage validation check
found no changed endpoint hashes in these runs.

- **Direct:** The server captured the separate baseline and all four
  exact extensions. The persistent reader saw the four extensions
  but missed the baseline: the fixture's lazy context work left
  about 3 ms between the server's baseline snapshot and its next
  captured write. The trace also contains reparents between growth writes,
  so the matched growth frames alone do not establish continuity.
- **Offscreen:** The persistent reader again saw the four extensions
  but missed the baseline. The operation-end observer hit its
  16-image cap before the final extension. Before the cap, the
  destination temporarily returned to black or to a previous growth
  state between forward advances. Increasing the image cap would
  not remove those visible interruptions.

These are demonstrated failures on the synthetic fixtures, not a
finding about original Multiple behavior. Do not spend the original
attempt or repeat this observer with larger caps. Keep the Single
candidate available for local use; the 1× visual sign-off still needs
an approved private viewer.

If the diagnostic yields usable visible growth, use it to define a separate
Multiple implementation and verify it against another usable observation.
If it still cannot qualify the display or support a growth claim, report
the limit, leave Multiple unimplemented rather than guessing, and finish
the Single handoff.
