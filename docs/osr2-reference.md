# Windows 95 OSR2 3D Pipes reference

**Verified:** The English Windows 95 OSR2.0 OEM CD labeled `0796 / 000-45234`
has a documented archive candidate. Two mirrors agree byte for byte on its
Pipes cabinet. Static extraction identifies `SSPIPES.SCR` as version
`4.0.1362.1`, 168,304 bytes, matching the size and location in Microsoft’s
original OSR2 CD-ROM listing.
**Working reference:** the verified saver running under Wine. The Wine
observations below are not measurements from an OSR2 guest. Wine is
sufficient for the project; the guest procedure is retained only in case
a specific discrepancy warrants a cross-check. The public GLSL shader
and GIF are a baseline, not reference data.

The offline Setup trial reached the OEM license dialog and stopped without
accepting it. Static extraction is complete, but it cannot establish native
OpenGL output. Resume Setup only with a licensed copy and the license
decision made by its user, or capture an existing provenance-backed OSR2.0
installation.

## Exact source to check before capture

Use the English OEM disc labeled `0796 / 000-45234` (`WINDOWS95B`), not a disc
marked “With USB Support.” [EMS’s part-number list](http://emsps.com/OLDTOOLS/mswin95v.htm)
distinguishes those editions. The [Digital PC archive’s media index](https://ftp.zx.net.nz/pub/Media/Microsoft/01-README.txt)
and the [BitHistory archive item](https://archive.org/details/windows95boem_00045234)
identify the same OEM part number. BitHistory lists an ISO of 626,272,256 bytes
with SHA-1 `c5684b0eb2428e033db8e6fe0d2075d0c4631fc9`, also listed in the
[TASVideos setup guide](https://tasvideos.org/BizHawk/Dosbox). The complete
Digital PC mirror image matched that SHA-1 and size. Its locally computed
SHA-256 is `b4f39760e99b1f53d8de40bc1485463b91684a17265d89366fc5227cc1d99900`.
The image is kept under ignored `out/`, not in Git.

Read the ISO directory and cabinet byte ranges without booting either image.
Both mirrors returned the same 1,716,224-byte `WIN95/WIN95_17.CAB` at ISO
sector 25392 (2048 bytes per sector), SHA-256
`5bd906530b35c5b4518b7273a42f338d8668f8401812c9ebb785a028964feb3a`.
This cross-check covers the cabinet, not the full disc, and the mirrors may
share a source. `cabextract` 1.11 read the files from the Digital PC archive
cabinet ranges; versions below come from their Windows version resources.
No Microsoft code was run during static extraction or added to the repository.

| Cabinet | File | Bytes | File version | SHA-256 |
| --- | --- | ---: | --- | --- |
| `WIN95_17.CAB` | `SSPIPES.SCR` | 168304 | `4.0.1362.1` | `6c883892818726633e06df25de46668f20d3c9ef955031cb25a6b96fd8ae9ba7` |
| `WIN95_16.CAB` | `OPENGL32.DLL` | 733296 | `4.0.1379.1` | `dbc75a6f68f3b22910ad6155eb60bb9ff3e17e28fa6526d5f31ee22989d6c8a8` |
| `WIN95_16.CAB` | `GLU32.DLL` | 139712 | `4.0.1336.1` | `4e6f094190840392b3ad336185d564673a2ba8a27682cb0d3e658a61376483dc` |

## What the sources establish

| Source | What it establishes, and what it does not |
| --- | --- |
| Microsoft KB [Q155003](https://jeffpar.github.io/kbarchive/kb/155/Q155003/) and [Q253756](https://jeffpar.github.io/kbarchive/kb/253/Q253756/) (archived) | OSR2 shipped OpenGL support and screen savers. `950 B` alone does not identify OSR2.0: OSR2.1 also shows it, and even OSR2.5 can show it after USB Supplement removal. Check the OEM media or install history as well as System Properties, USB Supplement and relevant file versions. The OS build number is not the saver's file version. |
| Microsoft KB [Q158209](https://jeffpar.github.io/kbarchive/kb/158/Q158209/) (archived) | The CD listing gives `SSPIPES.SCR` as 168,304 bytes, dated 1996-08-24, in `WIN95_17.CAB`; `OPENGL32.DLL` and `GLU32.DLL` are listed in `WIN95_16.CAB`. This is the disc shipped to OEMs, not a guarantee for customized OEM discs. There is no file-version field or checksum in the listing. |
| [Tiplord's OSR2 guide](https://tiplord.com/sysupdate/osr2ss.html) | Names `3D Pipes.scr` and the `OPENGL32.DLL` and `GLU32.DLL` dependencies. This is period corroboration, not a file version or hash. Record the installed path and version from trusted media rather than relying on names or aliases. |
| Raymond Chen’s [origin story](https://devblogs.microsoft.com/oldnewthing/20240611-00/?p=109881) and [joint-mode follow-up](https://devblogs.microsoft.com/oldnewthing/20241224-00/?p=110675) | The original came from the NT 3.5 OpenGL team; Chen describes an NT 4.0 change to the mixed ball/elbow ratio and mentions teapots. Do not infer the OSR2 default joint mode, mix, or rare-event probability from NT history or the NT SDK sample. |
| Microsoft KB [Q197017](https://jeffpar.github.io/kbarchive/kb/197/Q197017/) (archived) | Lists `3d Pipes.scr` version `5.00.1679.1` on a clean **Windows 98** installation. The same filename does not establish an OSR2 match. |

The public clip [Windows 95 Screensaver – 3D PIPES (4K)](https://www.youtube.com/watch?v=I0hypYunmwI)
is a lead, not an accepted reference: the title does not identify the OSR
revision, saver binary, display mode, settings, or how it was recorded. No
measurements below come from it. Even a compressed clip with convincing
provenance is for composition, visible changes and rough timing if uncut and
known to play at real speed, not for RGB comparisons.

## Capture routes, in order of preference

1. **Known OEM installation or original OEM media.** Identify an existing
   OSR2.0 machine or obtain permission to use media from its owner. Microsoft
   [Q162608](https://jeffpar.github.io/kbarchive/kb/162/Q162608/) identifies the
   OEM CD-ROM and the OEM’s local installation cabinet folder as sources.
   Prefer a clean install where permitted, or a fresh user profile with the
   default settings established. Record the disc label and origin; where
   possible, read the cabinets and file version metadata without executing them
   and compare the installed saver’s SHA-256 with the copy from that media. A
   hash identifies bytes; it doesn't establish provenance on its own. A random
   ISO or prebuilt disk image is not a trusted substitute for OEM media.
   The `000-45234` checks above give us concrete values to compare against.
2. **Repeatable emulator capture from the same trusted media.** The DOSBox-X
   [install guide](https://github.com/joncampbell123/dosbox-x/wiki/Guide%3AInstalling-Windows-95)
   explicitly lists OSR2.0, and its [capture menu](https://github.com/joncampbell123/dosbox-x/wiki/DOSBox%E2%80%90X%E2%80%99s-Drop%E2%80%90Down-Menus#6-the-capture-menu)
   and [config reference](https://github.com/joncampbell123/dosbox-x/blob/master/dosbox-x.reference.full.conf)
   document AVI recording with lossless ZMBV. Select `avi-zmbv` and leave
   `skip encoding unchanged frames` off where supported. Try that first for a
   frame sequence; validate resolution, color and cadence before using it for
   analysis. [86Box 6.0](https://86box.readthedocs.io/en/v6.0/usage/toolbar.html)
   offers PNG checkpoints and an emulation speed readout; for timing, pair it
   with a validated continuous recorder. Neither setup has been tried on this
   saver. Run offline with no host shares, clipboard bridge or graphics
   passthrough. Record the tool version and hardware configuration.
3. **Capture from an owner or archivist.** Ask for the unedited recording and
   build, file, display and settings evidence from the same installation.
   Physical hardware is also useful as a timing cross-check. A lossy transcode
   or analog recording can show what happened, but cannot establish exact
   framebuffer colors. Do not run an unknown standalone `.scr` to fill the gap.

## First reference run

1. **Identify the run.** Log OEM/edition, language, OS build and update status;
   saver installed path, internal name if present, file version, size and
   SHA-256; and the OpenGL DLL versions. Record machine/emulator, CPU or cycle
   settings, display adapter/driver, resolution, color depth and refresh rate.
   Record the **guest** OpenGL renderer, not the host emulator’s output API.
   If a separate OpenGL probe reports `GL_RENDERER` and `GL_VERSION`, label
   that as probe evidence, not proof of the saver's own context. If the latter
   cannot be established, mark it unknown.
2. **Record the defaults first.** Save a screenshot of the settings before
   changing them. Start the recorder before a full-screen launch (not the
   thumbnail preview), then keep it running through at least five automatic
   clears and into the next scene. Repeat in elbow-only mode **if offered**,
   changing nothing else. Keep the guest mode and CPU settings fixed within
   each run. If timing varies, repeat at a second documented CPU speed or
   refresh rate, changing one variable at a time.
3. **Validate the capture.** Disable scaling, filters, overlays, frame skipping,
   fast-forward and any lossy color conversion. Record native RGB or a lossless
   equivalent that decodes to the same RGB samples. Verify the decoded size
   and color against a native PNG or known test pattern in the same video mode
   before relying on pixel values. Retain the original file, frame times, clock
   source, capture rate and any dropped/repeated frames. For example,
   `ffprobe -v error -select_streams v:0 -show_streams -show_frames run.avi`
   reports stream and frame metadata; it does not prove those frame times are
   guest or wall-clock times. For real-time claims, compare elapsed capture
   time with a host monotonic clock and check that emulation kept up.

## What the recording can verify

All entries are **unmeasured on native OSR2.0**. Report observations per run, and
keep interpretations separate. Keep private example frames with run ID, frame
number and timestamp for launch, early growth, pre-clear peak, clear and restart.

| Behavior | What to measure | What not to infer |
| --- | --- | --- |
| Growth and concurrency | Time from the first visible pipe to clear; intervals between visible tip advances; number of distinct tips advancing within a stated time window. Count sampled frames as well as seconds. | Occlusion and sampling can hide motion. Interleaved advances on adjacent frames are not simultaneous advances. One timing run does not identify the timer or rule out frame-rate dependence. |
| Routes and stops | Track visible runs and turns per pipe, and note the last visible advance and any end cap or nearby geometry. Mark ambiguous or hidden sections. | A stop near another pipe does not prove a collision rule. A 2D projection does not reveal every occupied cell or the exact routing algorithm. |
| Density and reset | Measure the fraction of the active image covered by pipes using a documented mask; report peak and last intact frame before clear. Time from first visible removal to first new growth and describe whether the transition was abrupt, progressive or blank between scenes. | Screen coverage is not lattice occupancy. Repeated timing or similar density does not prove a particular reset trigger. |
| Joints, camera and light | Record which joint choices exist, count visible elbows, balls and other joints with a denominator and an unknown category, and compare framing, projected axes, shading and highlight placement. | A small run cannot establish rare-event probabilities. One view cannot uniquely identify camera and lighting parameters. |
| Scene-to-scene variation | Compare first pipe, routes, colors, camera and density across automatic clears and across independent launches. | Different layouts do not establish the seed, PRNG, or even how the layouts were generated. |

Keep any original media, executables, extracted files and captures private and
out of Git (local scratch under ignored `out/` if needed). Record measurements
and provenance, not redistributed material. No example frames are available yet.

## Optional native RGB comparison

Use one named run. First replay the same observed route and match its growth
timing and silhouettes, independently of any attempt to reproduce the route
generator. Then render at the exact capture size and compare every aligned
frame’s decoded RGB bytes in the same row order. Only zero differing RGB
bytes qualifies for a byte-exact claim. A correctly aligned single frame
is a useful checkpoint, not a match for the whole run. This comparison
tests the captured display output, not whether OpenGL and GLSL used the
same internal math. It is not a project completion requirement.

For a fast still-frame check, pick a reference frame by frame index, export it
to RGB8 without resizing, and compare it with a candidate at the same size:

```sh
ffmpeg -v error -i out/osr2-private/run.avi -map 0:v:0 \
  -vf 'select=eq(n\,120)' -frames:v 1 -pix_fmt rgb24 out/reference-120.ppm
python3 compare_frame.py out/reference-120.ppm out/candidate-120.ppm
```

Here `120` is an example zero-based index, not a reference checkpoint. The
existing PaperToy helper is fixed at 384×216; use its output for baseline
regression tests, not for resizing a native OSR2 reference down to fit.

### Capture preflight

DOSBox-X `2026.10.01` (SDL2) ran in a network-isolated sandbox with a private
Xvfb display. The [capture profile](osr2-dosbox.conf) records the tested settings,
including fixed CPU cycles so later timing runs can repeat the configuration.
Its Linux default mapper used `F12+I` to toggle AVI and `F12+P`
for PNG. On the built-in DOS screen, the AVI decoded as ZMBV, 720×400, RGB
channels in `bgr0`. Eleven of its 27 decoded frames matched the PNG exactly
after both were exported as RGB8. The other frames differed at the blinking
cursor. This verifies the still-frame comparison path on that test mode, not
Windows video dimensions, color, or timing. Repeat with a static color
pattern in the actual guest mode before treating the AVI as a pixel reference.

For the first Windows pass, keep the verified ISO read-only, install to a
separate writable disk image, and use the DOSBox-X OSR2 guide above with
networking and host passthrough left off. Keep a clean snapshot before changing
saver settings. Start AVI capture after Windows is already in the chosen
display mode, but before launching the full-screen saver; a video-mode change
can split a DOSBox-X recording.

## Compatibility run: original saver under Wine

This is a separate source of behavioral evidence, not a Windows 95 guest
capture. The executable from the verified ISO matched the expected SHA-256
before it was launched under Wine 11.0 WoW64 in a network-isolated sandbox and
private 640×480 Xvfb display. No downloaded standalone `.scr` or Microsoft
OpenGL DLL was used. The clean Wine prefix's `/c` dialog showed **Single**,
**Traditional**, **Elbow**, **Solid**, and the resolution slider at **Min**.
These are observed fresh-prefix choices, not settings verified on native OSR2.
The default already selects elbows; a second elbow-only run would add no new
setting in this environment. The **Multiple** option is a separate test worth
running if the default and remembered behavior differ.

The fullscreen run on Wine's default EGL backend stayed black in the X11
capture even though an OpenGL trace showed draw and flush calls. Setting the
private Wine prefix's `HKCU\Software\Wine\X11 Driver\UseEGL` string to `N`
made the image visible. Wine reported Mesa llvmpipe 26.3.1 with a compatibility
profile. The [local capture guide](screensaver-capture.md) documents the
repeatable loop. The 640×480 capture does not establish a native Windows
rasterizer match.

In `glx-default-01` (125 seconds at a nominal 60 X11 samples per second, FFV1),
the original showed multiple changes of layout and color. Even with **Single**
selected, several differently colored pipes remained visible together in a
scene; this does not establish how many tips were growing at once.
Sampling every sixth captured frame, the largest observed coverage was
173,526 of 307,200 pixels (56.49%) at capture timestamp 93.2 s, counting pixels
with any nonzero RGB channel. The actual peak may fall between samples.
At 94.5 s, the dense scene was clearing in small rectangular patches. At
95.8 s only scattered patches remained; at 96.3 s a new pipe was visible.
These are observations for this Wine run, not estimates of native Windows
timing or proof of how the saver decides when to clear. The recording and
checkpoints are private, under `out/osr2-private/wine-capture/`.

### Single versus Multiple

Both runs used the same executable, Wine 11.0 GLX/llvmpipe, 640×480, and a
nominal 60 X11 samples per second. The settings dialog and its saved setting
confirmed that only **Pipes** changed; **Traditional**, **Elbow**, **Solid**
and **Min** stayed the same. The launches used different routes.

| Run | Peak among every sixth capture frame | What else we could verify |
| --- | --- | --- |
| `glx-default-01` (Single) | 56.49% (173,526 pixels) at 93.2 s | The first visible route grew before others appeared. Later finished pipes stayed in the image. Six near-empty valleys followed dense scenes at 21.4, 34.7, 54.6, 73.8, 95.9 and 106.4 s. A near-empty sample is not necessarily the exact reset frame. |
| `glx-multiple-01` (Multiple) | 89.77% (275,785 pixels) at 50.4 s | The peak frame is a dense pipe field, but 521 of 533 sampled frames between the first and last nonblack samples were black. A separate traced Multiple run reproduced intermittent black captures. |

The short Multiple trace calls full color/depth clears during growth and
switches between OpenGL contexts. The Single trace instead adds pipe geometry
between clears. That is a difference in rendering behavior. It does not explain
exactly which completed Multiple frames reached the X11 recorder, so do not
treat black samples as scene resets, interpret the two peaks as typical
densities, or infer tip concurrency from them. Switching Multiple to EGL for
a separate 14-second probe yielded zero nonblack samples and did not fix it.
One peak does establish that
this binary and settings can produce a considerably denser image than the
baseline was designed to target.

A bounded offline check of the existing Multiple trace found two
distinct straight runs during the first growth interval. The compiled
display lists give a five-unit starter and a seven-unit continuation.
Within each of two contexts, the continuation's transformed start
matched that context's starter endpoint. The submissions appeared in
the order A starter, B starter, A continuation, B continuation, over
about 11 ms of logged time and without a logged clear between them.
The two continuation calls have the same millisecond timestamp; their
order is the single tracing thread's log order. This is evidence of
interleaved *submitted geometry*, not four visible extensions, exact
display cadence, or the scheduler's behavior across a full scene.

A later all-frame scan of the same **Single** recording found 7,169
consecutive nonblack samples (frames 213 through 7,381), with no timestamp
gap over 25 ms anywhere in the recording. The full-scan peak was 56.58%.
Some visible pixels remained through those clears, so continuous nonblack
output does not mean one continuous scene. Use the continuity check to
locate footage for review, not to identify resets or moving tips.

The same scan of all 7,500 **Multiple** samples found 7,321 black frames
and no timestamp gap over 25 ms. The longest nonblack span was only three
frames (4,797 through 4,799), too short to qualify the four-extension
check. The full-scan peak was 95.04%, so the problem was not an entirely
black recording. Regular timestamps do not prove that the displayed
buffer was sampled at the right moment. Tip overlap in this run remains
unmeasurable, not absent.

An uninstrumented matched retry recorded 1,800 frames per mode at 640×480
and nominal 60 fps. The saved `MultiPipes` key was the only settings
difference; this confirms what was saved before launch, not a runtime
settings read. GLX was requested by the same private prefix for both runs.

| Run | Black frames | Long gaps / equal-time pairs | Longest nonblack span |
| --- | ---: | ---: | ---: |
| `glx-matched-single-04` | 55 | 2 / 2 | 891 frames |
| `glx-matched-multiple-04` | 1,713 | 0 / 0 | 4 frames |

The Single control showed sustained growth. Multiple's only four-frame
span contained two identical frames followed by a different identical pair,
leaving one image change between black frames. It cannot establish four
ordered extensions. Another stock retry is not the priority; compare the
saver's completed display buffer with X11 on the same run, without assuming
the Single-mode flush boundary applies to Multiple.

The follow-up [stopped at synthetic qualification](finish-plan.md#multiple-decision-gate):
even the raw physical GLX front read disagreed with X11 at the tested
post-swap boundary. No original Multiple capture was made with that probe,
and the existing footage still cannot establish tip concurrency.

### First exact component: the Single clear

`glx-single-trace-01` paired a lossless 640×480 capture with a Wine OpenGL call
log from the **same execution**. In the first growth phase, 1,172 groups
contained a display-list draw followed by a flush. Their median gap was
16 ms in this trace; these are observed draw groups, not necessarily displayed
frames or native timer ticks. Draw coordinates included a 7-unit grid
spanning 15 distinct X positions, 11 Y positions, and 15 Z positions (ignoring
a local 1-unit offset). That does not prove the full set of allowed cells,
but it rules out describing the observed geometry as the baseline’s 5×5×5 grid.

The first full reset after growth issued
8,560 distinct **6×6** color-clear rectangles: a 107×80 tile grid clipped at
the right edge. The blank-at-launch pass instead used **15×15** rectangles;
do not generalize the reset size to every mode or resolution.

[The reset replay](../replay_clear.py) starts with RGB8 frame 1170 and applies
the observed rectangles in order. We aligned prefixes by total lit-pixel
count, then checked the spatial layout and RGB bytes separately. **All 28
samples** from frames 1176 through 1338 (one every six capture frames) had
zero differing RGB bytes. For example, frame 1260 matched after 4,022 clears.
Frame 1344 drew new pixels and was excluded from the clear-only match.
This checks the compositing operation given the original starting frame and
rectangle order; it does not generate their order, replay the pipe geometry,
or verify native OSR2 output. The log, rectangle sequences, patches and
frames remain private.

For a full replay, use frame 52 of the same Single run for a straight and
unobscured elbow. Its 255 nonblack pixels extend from `(246, 166)` to
`(268, 209)`, inclusive, in top-down coordinates. Match projected endpoints,
width and silhouette before color; frames 57 and 60 have additional turns for
held-out checks. The Wine stack can supply this first development target;
a native OSR2 frame sequence is still required for a native bit-identical
claim.
