"""Emit an original GLSL Pipes prototype from routes.json (offline).

Input : out/routes.json (from src/gen_routes.py)
Output: proto/pipes-shared.glsl  -- single-mainImage shader, all data inline
        out/shader_config.json   -- facts about the generated shader, used by
                                    render_frame.py and the freeze table

Relationship to the GPL "Classic Pipes - Long Elbows" reference
---------------------------------------------------------------
That shader is GPL and was consulted for comparison.  This generator keeps the
common screensaver geometry vocabulary (tilted orthographic projection, tubes
swept along lattice spines, quarter-circle elbow arcs, three-light shading and
the open-background convention) so comparison renders are meaningful.  Nothing
else is reused: the scheduler, the data layout, the timing and every line of
emitted shader are written for this prototype, and the routes come from
src/gen_routes.py, an independent generator.  No Microsoft source, binaries,
textures or assets are used.  The shader's dissolve hash is lowbias32 by Chris
Wellons, released into the public domain (UNLICENSE) via hash-prospector.

What the emitted shader does
----------------------------
* One shared 5x5x5 occupancy.  Each scene fills the whole lattice with pipes
  that never share a cell.  The routes and their exact placement order were
  computed offline; the shader replays that order.
* Two inline arrays:
      ROUTE[i] = uvec4 with 32 x 3-bit unit steps (words 0..2 and the low 6
                 bits of word 3) and the segment's start cell in word 3 bits
                 6..11, so one packet is one 32-link run of one pipe.
      LINK[i]  = uint per (scene, pipe slot): scene id, the slot's first
                 schedule index, and how many of its links are shown by the
                 end of the scene.
* Timing comes only from iTime: one link per STEP_SECONDS in schedule order,
  then a hold, then a cell-by-cell dissolve, then the next scene starts.

Freezing a frame for reference comparison
----------------------------------------
The shader has no feedback, so a frame is a pure function of
(iTime, pixel, iResolution).  To compare against another renderer later:

  * pick scene S and link k in it; the shader time is
        T = S * (STEP_COUNT*STEP_SECONDS + HOLD_SECONDS + DISSOLVE_SECONDS)
            + k*STEP_SECONDS
    with STEP_COUNT written to out/shader_config.json.  `python3 make_shader.py
    --freeze S k` prints that exact decimal T.
  * render the unmodified shader at a fixed iTime.  The packaged PaperToy
    preview helper compiles it (`--preview-glsl`, reached through
    render_frame.py); a frozen copy is made by replacing every use of the
    uniform `iTime` and/or setting iTime directly in a wrapper;
  * save the raw RGBA buffer, not a PNG: every preview run with llvmpipe and
    the same input produced byte-identical output in the earlier checks, so
    the buffer itself is the comparison artefact.
"""

import argparse
import json
import pathlib
from decimal import Decimal

GRID = 5
SUPPORTED_GRID = 7            # 3 bits per start axis; larger grids would wrap
MAX_SCENES = 16               # Keep generated tables bounded.
MAX_SLOTS = 256
MAX_EVENT_INDEX = 65536       # LINK packs event indices into 16 bits
LINKS_PER_ROUTE = 32          # 32 x 3-bit steps per route packet
START_BITS = 3                # start-cell pack: 3 bits per axis
START_CELL_BIT = 6            # start-cell pack lives in bits 6..14 of word 3
START_CELL_MASK = (1 << (3 * START_BITS)) - 1

SPACING = 1.30                # lattice units between adjacent cells
START_OFFSET = -2.0           # world offset on x and z so the grid sits centred

# Isometric-like camera: grid axes run along the three screen directions,
# so the shared lattice reads as one tilted box (the reference's look uses a
# different oblique angle; this one is chosen for this prototype's 5x5x5 fill).
RIGHT = (0.901747945, 0.0, -0.432262240)
UP = (-0.142930679, 0.943750883, -0.298169569)
FRONT = (0.407947870, 0.330657332, 0.851025419)
VIEW_SPAN = 8.0
VIEW_CENTER = (0.0, 0.95)
RADIUS = 0.143
BEND = 0.365
QUARTER = 1.570796327

STEP_SECONDS = 0.36           # per visible link; ~45 s per scene at 125 links
HOLD_SECONDS = 0.85
DISSOLVE_SECONDS = 0.80
DISSOLVE_BLOCKS = 72
GAP = 0.02                    # shrink each link tip so meeting joints never pop

KEY = (-0.456, 0.608, 0.649)
FILL = (0.715, -0.573, 0.401)

PAINT = [
    (0.82, 0.095, 0.05), (0.08, 0.65, 0.18), (0.10, 0.28, 0.83),
    (0.92, 0.66, 0.09), (0.65, 0.10, 0.57), (0.07, 0.69, 0.70),
    (0.87, 0.35, 0.08), (0.56, 0.37, 0.77),
]

DIR_CODE = {(1, 0, 0): 0, (-1, 0, 0): 1, (0, 1, 0): 2,
            (0, -1, 0): 3, (0, 0, 1): 4, (0, 0, -1): 5}


def world(path):
    """Grid cell -> world position (same for every pipe: one shared lattice)."""
    return [(SPACING * (c[0] + START_OFFSET), SPACING * c[1],
             SPACING * (c[2] + START_OFFSET)) for c in path]


def cell_of(point):
    """Inverse of world(): world point -> grid cell, rejecting off-lattice."""
    cell = []
    for v, off in ((point[0], START_OFFSET), (point[1], 0.0),
                   (point[2], START_OFFSET)):
        raw = v / SPACING - off
        n = int(round(raw))
        if abs(raw - n) > 1e-6:
            raise ValueError(f"point {tuple(point)} is not on the cell lattice")
        cell.append(n)
    return tuple(cell)


def pack_start(cell):
    """3 bits per axis, contiguous from START_CELL_BIT; refuse out-of-range."""
    for axis, v in enumerate(cell):
        if not 0 <= v <= SUPPORTED_GRID:
            raise ValueError(
                f"start cell {cell} axis {axis}={v} does not fit "
                f"{START_BITS} bits (need 0..{SUPPORTED_GRID})")
    return ((cell[0] | (cell[1] << START_BITS) | (cell[2] << (2 * START_BITS)))
            << START_CELL_BIT)


def unpack_start(words):
    """Inverse of pack_start() for one packed route packet."""
    pack = (words[3] >> START_CELL_BIT) & START_CELL_MASK
    return tuple((pack >> (START_BITS * axis)) & ((1 << START_BITS) - 1)
                 for axis in range(3))


def cell_delta(a, b):
    """Unit lattice step a -> b, rejected if it is not a single-axis +-1 move."""
    d = tuple(b[i] - a[i] for i in range(3))
    if d not in DIR_CODE:
        raise ValueError(f"link {a} -> {b} is not a unit lattice step")
    return d


def pack_route(pts, first):
    """Pack 32 direction codes from pts[first..]; returns (4 words, end point).

    A packet is self-describing: the directions are the unit lattice steps
    between consecutive path points, so decoding needs no earlier packet.
    """
    words = [0, 0, 0, 0]
    words[3] |= pack_start(cell_of(pts[first]))
    prev = pts[first]
    for link in range(LINKS_PER_ROUTE):
        idx = first + link
        if idx + 1 >= len(pts):
            break
        nxt = pts[idx + 1]
        code = DIR_CODE[cell_delta(cell_of(prev), cell_of(nxt))]
        w, s = divmod(link, 10)
        words[w] |= code << (3 * s)
        prev = nxt
    return words, prev


def unpack_route(words, start_cell, links):
    """Decode `links` direction codes; returns (cells after start, end cell)."""
    cell = list(start_cell)
    cells = []
    for link in range(links):
        w, s = divmod(link, 10)
        code = (words[w] >> (3 * s)) & 7
        delta = next((d for d, c in DIR_CODE.items() if c == code), None)
        if delta is None:
            raise ValueError(f"link {link} holds no direction code")
        cell = [cell[i] + delta[i] for i in range(3)]
        cells.append(tuple(cell))
    return cells, tuple(cell)


def pipe_schedule(events, pipe_count):
    """Per pipe, global event indices of its links, in schedule order.

    Each pipe's spawn event (its first event) creates no cylinder and is
    dropped, but the global indices are kept so timing stays exact even when
    pipes are interleaved or spawned late.
    """
    schedule = [[] for _ in range(pipe_count)]
    for k, (pid, _ln, _el) in enumerate(events):
        if not 0 <= pid < pipe_count:
            raise ValueError(f"event {k} names pipe {pid}, only {pipe_count} exist")
        schedule[pid].append(k)
    for pid, indices in enumerate(schedule):
        if not indices:
            raise ValueError(f"pipe {pid} has no spawn event")
        schedule[pid] = indices[1:]
    return schedule


def build(routes):
    """Pack a routes.json into the flat GPU tables.

    Timing.  One fixed scene length: STEP_COUNT*STEP_SECONDS + HOLD_SECONDS +
    DISSOLVE_SECONDS, where STEP_COUNT is the largest event count of any scene.
    A scene's k-th event is fully shown when the scene clock reaches
    (k+1)*STEP_SECONDS; the link itself draws from 0 to 1 across that step, so
    at clock t a link is done when its index*STEP_SECONDS < t - STEP_SECONDS and
    the current link's fraction is (t - index*STEP_SECONDS)/STEP_SECONDS.
    Interleaved or late-spawned pipes therefore follow the global `events`
    order exactly, and every scene ends with a full hold.

    Tables, flat and indexed by slot*SCENES + scene (the order returned
    here is exactly the order emitted into the shader):
      LINK[a]    = uvec4(firstEvent | visible<<16,
                         firstSegment,
                         scene | segmentCount<<16,
                          eventOffset)
                   firstEvent   = global event index of the pipe's first link
                   visible      = number of links the pipe ever shows
                   firstSegment = first ROUTE packet index of this pipe
                   scene        = scene id (8 bits)
                   segmentCount = number of 32-link route packets it uses
                   An .x of all ones means the slot is unused in that scene.
       EVENT[eventOffset + i] is the scene event index of link i.
    """
    scenes = routes["scenes"]
    if not scenes:
        raise SystemExit("routes file has no scenes")
    if len(scenes) > MAX_SCENES:
        raise SystemExit(f"{len(scenes)} scenes do not fit the 8-bit scene id "
                         f"(max {MAX_SCENES})")
    step_count = max(len(scene["events"]) for scene in scenes)
    if step_count >= MAX_EVENT_INDEX:
        raise SystemExit(f"{step_count} events exceed the {MAX_EVENT_INDEX} "
                         "that fit the 16-bit LINK event fields")
    scene_slots = max(len(scene["paths"]) for scene in scenes)
    if scene_slots > MAX_SLOTS:
        raise SystemExit(f"a scene has {scene_slots} pipes (max {MAX_SLOTS})")

    route_words, event_values, meta = [], [], []
    valid = {}            # (scene, slot) -> packed LINK quad
    segment_total = 0
    for si, scene in enumerate(scenes):
        paths = scene["paths"]
        events = scene["events"]
        schedule = pipe_schedule(events, len(paths))
        for slot in range(MAX_SLOTS):
            if slot >= len(paths):
                continue
            indices = schedule[slot]
            pts = world(paths[slot])
            if not indices:
                if len(pts) > 1:
                    raise SystemExit(f"scene {si} pipe {slot} has a route but "
                                     "no link events")
                continue
            first_event, visible = indices[0], len(indices)
            if visible >= MAX_EVENT_INDEX:
                raise SystemExit(f"scene {si} pipe {slot} shows {visible} links")
            packets = (visible + LINKS_PER_ROUTE - 1) // LINKS_PER_ROUTE
            if len(pts) - 1 != visible:
                raise SystemExit(f"scene {si} pipe {slot}: {visible} links but "
                                 f"{len(pts) - 1} route steps")
            first_segment = segment_total
            for first in range(0, visible, LINKS_PER_ROUTE):
                words, _ = pack_route(pts, first)
                route_words.extend(words)
                segment_total += 1
            event_offset = len(event_values)
            event_values.extend(indices)
            valid[(si, slot)] = ((first_event & 0xFFFF)
                                 | ((visible & 0xFFFF) << 16),
                                 first_segment,
                                 (si & 0xFF) | ((packets & 0xFFFF) << 16),
                                  event_offset)
        meta.append({"seed": scene["seed"], "steps": step_count,
                     "links": len(events), "pipes": len(paths)})

    link_values = [valid.get((si, slot), (0xFFFFFFFF, 0, 0, 0))
                   for slot in range(scene_slots) for si in range(len(scenes))]
    return route_words, link_values, event_values, meta, scene_slots


def word(v):
    return f"0x{v & 0xFFFFFFFF:08x}u"


def emit_glsl(route_words, link_values, event_values, max_slots, meta):
    lines = []
    add = lines.append
    add("// SPDX-License-Identifier: GPL-3.0-only")
    add("// Original GLSL Pipes re-creation for the Windows 95 3D Pipes screensaver.")
    add("// Generated by make_shader.py from src/gen_routes.py output; do not edit.")
    add("// Routes, schedule and data layout are this project's own offline output.")
    add(f"const vec3 RIGHT = vec3({RIGHT[0]:.9f}, {RIGHT[1]:.9f}, {RIGHT[2]:.9f});")
    add(f"const vec3 UP    = vec3({UP[0]:.9f}, {UP[1]:.9f}, {UP[2]:.9f});")
    add(f"const vec3 FRONT = vec3({FRONT[0]:.9f}, {FRONT[1]:.9f}, {FRONT[2]:.9f});")
    add(f"const float RADIUS = {RADIUS};")
    add(f"const float BEND = {BEND};")
    add(f"const float VIEW_SPAN = {VIEW_SPAN};")
    add(f"const vec2 VIEW_CENTER = vec2({VIEW_CENTER[0]}, {VIEW_CENTER[1]});")
    add(f"const float QUARTER = {QUARTER};")
    add(f"const float STEP_SECONDS = {STEP_SECONDS};")
    add(f"const float HOLD_SECONDS = {HOLD_SECONDS};")
    add(f"const float DISSOLVE_SECONDS = {DISSOLVE_SECONDS};")
    add(f"const float SPACING = {SPACING};")
    add(f"const vec3 START_OFFSET = vec3({START_OFFSET}, 0.0, {START_OFFSET});")
    add(f"const float GAP = {GAP};")
    add(f"const int DISSOLVE_BLOCKS = {DISSOLVE_BLOCKS};")
    add(f"const int SCENES = {len(meta)};")
    add(f"const int SLOTS = {max_slots};")
    add(f"const int STEP_COUNT = {max(m['steps'] for m in meta)};")
    add(f"const float SCENE_SECONDS = {STEP_SECONDS} * float(STEP_COUNT)"
        f" + {HOLD_SECONDS} + {DISSOLVE_SECONDS};")
    add("const vec3 KEY = vec3(" + ", ".join(f"{v}" for v in KEY) + ");")
    add("const vec3 FILL_LIGHT = vec3(" + ", ".join(f"{v}" for v in FILL) + ");")
    add("const vec3 PAINT[8] = vec3[8](")
    add("    " + ",\n    ".join(
        "vec3(" + ", ".join(f"{v}" for v in c) + ")" for c in PAINT))
    add(");")
    add("")
    add(f"const uvec4 ROUTE[{len(route_words)//4}] = uvec4[{len(route_words)//4}](")
    add(",\n".join(
        "    uvec4(" + ", ".join(word(w) for w in route_words[i:i+4]) + ")"
        for i in range(0, len(route_words), 4)))
    add(");")
    add("")
    add("// LINK[slot*SCENES + scene] = uvec4(firstEvent|visible<<16,")
    add("//   firstSegment, scene|segmentCount<<16, eventOffset). An .x of all ones")
    add("//   means the slot is unused in that scene.")
    add(f"const uvec4 LINK[{len(link_values)}] = uvec4[{len(link_values)}](")
    add(",\n".join("    uvec4(" + ", ".join(word(v) for v in quad) + ")"
                   for quad in link_values))
    add(");")
    add("")
    add("// EVENT holds the scene event index of each link in a pipe.")
    add(f"const uint EVENT[{len(event_values)}] = uint[{len(event_values)}](")
    add(",\n".join("    " + ", ".join(word(v) for v in event_values[i:i+8])
                   for i in range(0, len(event_values), 8)))
    add(");")
    add(GLSL_BODY)
    return "\n".join(lines).rstrip() + "\n"


GLSL_BODY = r"""
uint shuffle(uint x) {
    // lowbias32 by Chris Wellons (public domain, UNLICENSE):
    // https://github.com/skeeto/hash-prospector/blob/master/UNLICENSE
    x ^= x >> 16u;
    x *= 0x7feb352du;
    x ^= x >> 15u;
    x *= 0x846ca68bu;
    return x ^ (x >> 16u);
}

vec2 project(vec3 p) { return vec2(dot(p, RIGHT), dot(p, UP)); }

// One 3-bit direction: axis = d>>1, sign = (d&1) ? -1 : +1.
vec3 direction(uint d) {
    uint axis = d >> 1u;
    return (1.0 - 2.0 * float(d & 1u)) *
           vec3(axis == 0u ? 1.0 : 0.0, axis == 1u ? 1.0 : 0.0, axis == 2u ? 1.0 : 0.0);
}

vec3 routeStart(uvec4 route) {
    // Start cell: 3 bits per axis, contiguous from bit 6 (see pack_start).
    uint pack = (route.w >> 6u) & 511u;
    return SPACING * vec3(float(pack & 7u), float((pack >> 3u) & 7u),
                          float((pack >> 6u) & 7u)) + START_OFFSET;
}

uvec4 segment(int firstSegment, int b) {
    return ROUTE[firstSegment + b];
}

vec3 lightPipe(vec3 n, vec3 paint) {
    vec3 v = vec3(dot(n, RIGHT), dot(n, UP), dot(n, FRONT));
    float direct = max(dot(v, KEY), 0.0);
    float bounce = max(dot(v, FILL_LIGHT), 0.0);
    float gloss = pow(max(dot(v, normalize(KEY + vec3(0, 0, 1))), 0.0), 31.0);
    return paint * (0.13 + 0.75 * direct + 0.22 * bounce) + 0.72 * gloss;
}

vec3 closestSpine(vec3 q, vec3 a, vec3 b, vec3 center, vec3 u, vec3 v, vec2 sweep) {
    if (sweep.y == 0.0) {
        vec3 d = b - a;
        return a + d * clamp(dot(q - a, d) / max(dot(d, d), 1e-8), 0.0, 1.0);
    }
    vec2 q2 = vec2(dot(q - center, u), dot(q - center, v));
    if (q2.x > 0.0 && q2.y >= 0.0 && q2.y * sweep.x <= q2.x * sweep.y) {
        vec2 dir = normalize(q2);
        return center + BEND * (dir.x * u + dir.y * v);
    }
    return q2.x >= dot(q2, sweep) ? a : b;
}

float sphereFront(vec2 pixel, vec3 center, vec2 projected) {
    vec2 delta = pixel - projected;
    float disc = RADIUS * RADIUS - dot(delta, delta);
    return disc >= 0.0 ? dot(center, FRONT) + sqrt(disc) : -100.0;
}

float straightFront(vec2 pixel, vec3 rayBase, vec3 a, vec3 b, vec2 pa, vec2 pb) {
    float z = max(sphereFront(pixel, a, pa), sphereFront(pixel, b, pb));
    float lineLength = length(b - a);
    if (lineLength <= 1e-5) return z;
    vec3 axis = (b - a) / lineLength;
    float zero = dot(a, FRONT);
    vec3 q = rayBase + FRONT * zero - a;
    vec3 flatDir = FRONT - axis * dot(FRONT, axis);
    vec3 flatQ = q - axis * dot(q, axis);
    float quadratic = dot(flatDir, flatDir);
    float linear = dot(flatDir, flatQ);
    float disc = linear * linear - quadratic * (dot(flatQ, flatQ) - RADIUS * RADIUS);
    if (disc >= 0.0 && quadratic > 1e-5) {
        float front = (-linear + sqrt(disc)) / quadratic;
        float axial = dot(q + FRONT * front, axis);
        if (axial >= 0.0 && axial <= lineLength) z = max(z, zero + front);
    }
    return z;
}

void tube(vec2 pixel, vec3 a, vec3 b, vec3 center, vec3 u, vec3 v, vec2 sweep,
          vec3 paint, inout float depth, inout vec3 color) {
    float pad = RADIUS + (sweep.y == 0.0 ? 0.001 : 0.109);
    vec2 aa = project(a), bb = project(b);
    if (any(lessThan(pixel, min(aa, bb) - pad)) ||
        any(greaterThan(pixel, max(aa, bb) + pad))) return;
    float z = max(dot(a, FRONT), dot(b, FRONT)) + pad;
    float back = max(depth, min(dot(a, FRONT), dot(b, FRONT)) - pad);
    vec3 rayBase = RIGHT * pixel.x + UP * pixel.y;
    if (z <= back) return;
    if (sweep.y == 0.0) {
        z = straightFront(pixel, rayBase, a, b, aa, bb);
        if (z > depth) {
            vec3 q = rayBase + FRONT * z;
            depth = z;
            color = lightPipe(normalize(q - closestSpine(q, a, b, center, u, v, sweep)), paint);
        }
        return;
    }
    for (int march = 0; march < 30 && z > back; ++march) {
        vec3 q = rayBase + FRONT * z;
        vec3 radial = q - closestSpine(q, a, b, center, u, v, sweep);
        float distanceToTube = length(radial) - RADIUS;
        if (distanceToTube < 0.00065) {
            depth = z;
            color = lightPipe(normalize(radial), paint);
            return;
        }
        z -= distanceToTube;
    }
}

// Direction code of link `index` inside one 32-link route packet.
vec3 routeDirAt(uvec4 route, int index) {
    uint d = (route[(index / 10) % 4] >> uint(3 * (index % 10))) & 7u;
    return direction(d);
}

// One pipe link as a straight run plus an optional quarter-circle elbow.
//   cell    grid point before trimming the previous elbow
//   d       direction of this link
//   elbow   true when the next link turns
//   e       direction of the next link (used only when elbow is true)
//   shown   fraction of the link shown so far, 0..1
void drawLink(vec2 pixel, vec3 cell, vec3 d, bool bentStart, bool elbow, vec3 e,
              float shown, vec3 paint, inout float depth, inout vec3 color) {
    vec3 a = cell + (bentStart ? BEND * d : vec3(0));
    vec3 next = cell + SPACING * d;
    vec3 b = elbow ? next - BEND * d : next;
    float lineLength = length(b - a);
    float fullLength = lineLength + (elbow ? QUARTER * BEND : 0.0);
    float lengthGrown = shown * fullLength;
    float reach = min(lengthGrown, lineLength);
    if (reach > GAP) {
        vec3 tip = a + (reach - GAP) * d;
        tube(pixel, a, tip, vec3(0), vec3(0), vec3(0), vec2(1, 0),
             paint, depth, color);
    }
    if (elbow && lengthGrown > lineLength + GAP) {
        vec3 center = b + BEND * e;
        float angle = min((lengthGrown - lineLength) / BEND, QUARTER);
        vec2 sweep = vec2(max(cos(angle), 0.0), sin(angle));
        vec3 ending = center + BEND * (-e * sweep.x + d * sweep.y);
        tube(pixel, b, ending, center, -e, d, sweep, paint, depth, color);
    }
}

// Replay one pipe slot at `sceneClock` seconds into its scene.
//
// A pipe's links are its events in the scene's global schedule order, one
// event per STEP_SECONDS.  Every link before the current one is fully drawn;
// the current link grows from 0 to 1 across its step.  Because packets repeat
// the cell they start from, a packet is decoded on its own, and a link at a
// packet boundary peeks the next packet for its following direction.
void drawPipe(vec2 pixel, int slot, int scene, uvec4 info, float sceneClock,
              inout float depth, inout vec3 color) {
    if (info.x == 0xFFFFFFFFu) return;
    if (int(info.z & 0xFFu) != scene) return;
    int firstEvent = int(info.x & 0xFFFFu);
    int visible = int(info.x >> 16u);
    int firstSegment = int(info.y & 0xFFFFu);
    int segmentCount = int(info.z >> 16u);
    if (visible <= 0) return;
    float clock = sceneClock / STEP_SECONDS;
    if (clock <= float(firstEvent)) return;
    int eventOffset = int(info.w);
    vec3 paint = PAINT[slot & 7];
    bool bentStart = false;
    for (int b = 0; b < segmentCount; ++b) {
        int base = b * 32;
        if (clock <= float(EVENT[eventOffset + base])) break;
        uvec4 route = segment(firstSegment, b);
        int end = min(base + 32, visible);
        vec3 cell = routeStart(route);
        for (int k = 0; k < 32 && base + k < end; ++k) {
            int index = base + k;
            float shown = clamp(clock - float(EVENT[eventOffset + index]), 0.0, 1.0);
            if (shown <= 0.0) return;
            vec3 d = routeDirAt(route, k);
            vec3 e = d;
            if (index + 1 < visible) {
                e = k == 31 ? routeDirAt(segment(firstSegment, b + 1), 0)
                            : routeDirAt(route, k + 1);
            }
            bool elbow = any(notEqual(d, e));
            drawLink(pixel, cell, d, bentStart, elbow, e, shown, paint, depth, color);
            bentStart = elbow;
            cell += SPACING * d;
        }
    }
}

void mainImage(out vec4 outColor, in vec2 pixel) {
    float cycle = SCENE_SECONDS;
    int scene = int(floor(iTime / cycle));
    float t = iTime - float(scene) * cycle;
    // Freeze/preview hook: a negative iTime picks a fixed scene instead.
    if (iTime < 0.0) {
        scene = int(-iTime) - 1;
        t = float(STEP_COUNT) * STEP_SECONDS;   // fully grown still
    }
    scene = scene % SCENES;
    float growSeconds = float(STEP_COUNT) * STEP_SECONDS;
    if (t >= growSeconds + HOLD_SECONDS &&
        t < growSeconds + HOLD_SECONDS + DISSOLVE_SECONDS) {
        uint seed = shuffle(uint(scene) + 107u);
        uvec2 block = uvec2(floor(float(DISSOLVE_BLOCKS) * pixel / iResolution.y));
        float cutoff = float(shuffle(seed + block.x * 773u + block.y * 1987u) & 65535u)
                       / 65536.0;
        if (cutoff < (t - growSeconds - HOLD_SECONDS) / DISSOLVE_SECONDS) {
            outColor = vec4(0, 0, 0, 1);
            return;
        }
    }
    float span = max(VIEW_SPAN * SPACING, VIEW_SPAN * 1.42 * SPACING
                     * iResolution.y / iResolution.x);
    vec2 p = (pixel - 0.5 * iResolution.xy) * span / iResolution.y + VIEW_CENTER;
    float depth = -100.0;
    vec3 color = vec3(0.0);
    if (scene < 0) scene += SCENES;
    for (int slot = 0; slot < SLOTS; ++slot) {
        drawPipe(p, slot, scene, LINK[slot * SCENES + scene], t, depth, color);
    }
    outColor = vec4(color, 1.0);
}
"""


def scene_seconds(meta):
    """Exact decimal length of one scene: every scene has the same length."""
    return (Decimal(max(m["steps"] for m in meta)) * Decimal(str(STEP_SECONDS))
            + Decimal(str(HOLD_SECONDS)) + Decimal(str(DISSOLVE_SECONDS)))


def scene_start(meta, index):
    """Exact decimal start time of a scene (string arithmetic, no float drift)."""
    step = Decimal(str(STEP_SECONDS))
    return Decimal(index) * scene_seconds(meta), step


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--routes", default="out/routes.json")
    ap.add_argument("--out", default="proto/pipes-shared.glsl")
    ap.add_argument("--config", default="out/shader_config.json")
    ap.add_argument("--freeze", nargs=2, type=int, metavar=("SCENE", "LINK"),
                    help="print the exact iTime that shows LINK links of SCENE")
    ap.add_argument("--freeze-all", action="store_true",
                    help="print a freeze table for every scene at 0, 25, 50, "
                         "75 and 100 percent growth")
    args = ap.parse_args()
    routes = json.loads(pathlib.Path(args.routes).read_text())
    grid = routes.get("grid", GRID)
    if not 1 <= grid <= SUPPORTED_GRID:
        raise SystemExit(f"grid {grid} unsupported: this shader stores each "
                         f"start axis in {START_BITS} bits, so the grid must "
                         f"be 1..{SUPPORTED_GRID}")
    route_words, link_values, event_values, meta, max_slots = build(routes)
    glsl = emit_glsl(route_words, link_values, event_values, max_slots, meta)
    pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.out).write_text(glsl)
    config = {
        "grid": grid, "spacing": SPACING, "start_offset": START_OFFSET,
        "step_seconds": STEP_SECONDS, "hold_seconds": HOLD_SECONDS,
        "dissolve_seconds": DISSOLVE_SECONDS, "dissolve_blocks": DISSOLVE_BLOCKS,
        "radius": RADIUS, "bend": BEND, "gap": GAP,
        "routes": len(route_words) // 4, "slots": max_slots,
        "scenes": meta,
        "step_count": max(m["steps"] for m in meta),
        "scene_seconds": float(scene_seconds(meta)),
        "route_packets": [route_words[i:i + 4]
                          for i in range(0, len(route_words), 4)],
        "event_indices": event_values,
    }
    pathlib.Path(args.config).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.config).write_text(json.dumps(config, indent=1))

    if args.freeze:
        scene, link = args.freeze
        if not 0 <= scene < len(meta):
            raise SystemExit(f"scene must be 0..{len(meta) - 1}")
        start, step = scene_start(meta, scene)
        if not 0 <= link <= meta[scene]["links"]:
            raise SystemExit(f"link must be 0..{meta[scene]['links']}")
        print(f"scene {scene} (seed {meta[scene]['seed']}), link {link}")
        print(f"iTime = {start + step * link}")
    if args.freeze_all:
        for si, m in enumerate(meta):
            start, step = scene_start(meta, si)
            vals = [m["links"] * p // 100 for p in (0, 25, 50, 75, 100)]
            print(f"scene {si} seed {m['seed']}: " + ", ".join(
                f"{p}%={int(round(float(start + step * k)))}s"
                for p, k in zip((0, 25, 50, 75, 100), vals)))
    print(f"wrote {args.out} ({len(glsl)} bytes, {len(route_words)//4} route "
          f"packets, {len(meta)} scenes, {max_slots} slots)")


if __name__ == "__main__":
    main()
