// SPDX-License-Identifier: GPL-3.0-only
// Body for the seeded replay wallpaper. The exporter prepends the packed
// arrays and timing constants. An ES host must set highp float and int before
// those declarations: each uint word may use all 32 bits.

const vec2 PIPE_RING[8] = vec2[8](
    vec2(1.0, 0.0), vec2(0.7071067812, 0.7071067812),
    vec2(0.0, 1.0), vec2(-0.7071067812, 0.7071067812),
    vec2(-1.0, 0.0), vec2(-0.7071067812, -0.7071067812),
    vec2(0.0, -1.0), vec2(0.7071067812, -0.7071067812)
);
const vec2 PIPE_BEND[5] = vec2[5](
    vec2(1.0, 0.0), vec2(0.9238795325, 0.3826834324),
    vec2(0.7071067812, 0.7071067812), vec2(0.3826834324, 0.9238795325),
    vec2(0.0, 1.0)
);

vec3 pipeDirection(uint code) {
    float signOfAxis = (code & 1u) == 0u ? 1.0 : -1.0;
    uint axis = code >> 1u;
    return signOfAxis * vec3(axis == 0u, axis == 1u, axis == 2u);
}

// Clip in view Z, not distance along a unit ray. The world ray is (p,-1),
// so its parameter is already view Z even at the corners of a wide viewport.
bool pipeDepth(float t, float closest) {
    return t >= 1.0 && t < 299.0 && t <= closest;
}

bool pipeBounds(vec3 o, vec3 d, vec3 lo, vec3 hi, float closest) {
    float nearT = 1.0;
    float farT = closest;
    for (int i = 0; i < 3; ++i) {
        if (d[i] == 0.0) {
            if (o[i] < lo[i] || o[i] > hi[i]) return false;
        } else {
            float t0 = (lo[i] - o[i]) / d[i];
            float t1 = (hi[i] - o[i]) / d[i];
            nearT = max(nearT, min(t0, t1));
            farT = min(farT, max(t0, t1));
        }
    }
    return nearT <= farT;
}

// Analytic intersection of the eight straight wall faces. Clip only against
// the cross-section slabs first; testing the axial extent afterwards keeps
// both ends open. Using the same eight radial vertices as the elbow makes
// their rims meet without a cylindrical lip.
bool pipeStraight(vec3 o, vec3 d, float radius, float span,
                  inout float t, out vec3 normal) {
    float entry = -1.0;
    float exitT = t;
    // Each pair of opposite faces has a normal half-way between vertices.
    float apothem = radius * PIPE_BEND[1].x;
    for (int i = 0; i < 4; ++i) {
        vec2 face = PIPE_BEND[1].x * PIPE_RING[i]
                  + PIPE_BEND[1].y * vec2(-PIPE_RING[i].y, PIPE_RING[i].x);
        float start = dot(o.xy, face);
        float slope = dot(d.xy, face);
        if (slope == 0.0) {
            if (abs(start) > apothem) return false;
        } else {
            float a = (-apothem - start) / slope;
            float b = (apothem - start) / slope;
            entry = max(entry, min(a, b));
            exitT = min(exitT, max(a, b));
        }
    }
    if (entry > exitT || !pipeDepth(entry, t)) return false;
    vec3 hit = o + entry * d;
    if (hit.z < 0.0 || hit.z > span) return false;
    t = entry;
    normal = vec3(normalize(hit.xy), 0.0);
    return true;
}

// The generated cap is a sphere (radius == span); retaining the axial radius
// also supports the replay's round-cap convention when the two differ.
bool pipeCap(vec3 o, vec3 d, float radius, float span,
             inout float t, out vec3 normal) {
    vec3 axes = vec3(radius, radius, span);
    vec3 scaledO = o / axes;
    vec3 scaledD = d / axes;
    float a = dot(scaledD, scaledD);
    vec3 perpendicular = cross(scaledO, scaledD);
    float discriminant = a - dot(perpendicular, perpendicular);
    if (discriminant < 0.0) return false;
    float hit = (-dot(scaledO, scaledD) - sqrt(discriminant)) / a;
    if (!pipeDepth(hit, t)) return false;
    t = hit;
    normal = normalize((scaledO + hit * scaledD) / axes);
    return true;
}

bool pipeTriangle(vec3 o, vec3 d, vec3 a, vec3 b, vec3 c,
                  vec3 na, vec3 nb, vec3 nc, inout float t, inout vec3 normal) {
    vec3 ab = b - a;
    vec3 ac = c - a;
    vec3 p = cross(d, ac);
    float det = dot(ab, p);
    // Match the replay's back-face culling, and skip collapsed triangles.
    if (det <= 0.0) return false;
    float edge = 0.000001 * det;
    vec3 v = o - a;
    float u = dot(v, p);
    if (u < -edge || u > det + edge) return false;
    vec3 q = cross(v, ab);
    float w = dot(d, q);
    if (w < -edge || u + w > det + edge) return false;
    float dist = dot(ac, q) / det;
    if (!pipeDepth(dist, t)) return false;
    t = dist;
    normal = normalize(na + (u * (nb - na) + w * (nc - na)) / det);
    return true;
}

vec3 pipeElbowNormal(vec2 arc, vec2 ring) {
    return vec3(arc.x * ring.x, ring.y, -arc.y * ring.x);
}

// The four-step, eight-sided open elbow from fidelity/mesh.py. Reconstruct
// the two rings of each strip in its own frame rather than storing triangles
// for every piece. No caps or overlapping capsule ends at the seams.
bool pipeElbow(vec3 o, vec3 d, float radius, float span,
               inout float t, out vec3 normal) {
    normal = vec3(0.0);
    if (!pipeBounds(o, d, vec3(-radius, -radius, 0.0),
                    vec3(span, radius, span + radius), t)) return false;
    bool hit = false;
    for (int step = 0; step < 4; ++step) {
        vec2 arc0 = PIPE_BEND[step];
        vec2 arc1 = PIPE_BEND[step + 1];
        vec3 c0 = span * vec3(1.0 - arc0.x, 0.0, arc0.y);
        vec3 c1 = span * vec3(1.0 - arc1.x, 0.0, arc1.y);
        vec3 na = pipeElbowNormal(arc0, PIPE_RING[0]);
        vec3 nc = pipeElbowNormal(arc1, PIPE_RING[0]);
        // tangent_elbow() puts all inside vertices at this exact point.
        vec3 a = span == radius ? vec3(span, 0.0, 0.0) : c0 + radius * na;
        vec3 c = span == radius ? a : c1 + radius * nc;
        for (int side = 0; side < 8; ++side) {
            vec2 ring = PIPE_RING[(side + 1) & 7];
            vec3 nb = pipeElbowNormal(arc0, ring);
            vec3 nd = pipeElbowNormal(arc1, ring);
            vec3 b = c0 + radius * nb;
            vec3 e = c1 + radius * nd;
            if (span == radius && side == 7) {
                b = vec3(span, 0.0, 0.0);
                e = b;
            }
            // The tangent mesh uses the opposite quad diagonal.
            if (span == radius) {
                if (side != 0 && pipeTriangle(o, d, a, b, c, na, nb, nc, t, normal)) hit = true;
                if (side != 7 && pipeTriangle(o, d, b, e, c, nb, nd, nc, t, normal)) hit = true;
            } else {
                if (pipeTriangle(o, d, a, b, e, na, nb, nd, t, normal)) hit = true;
                if (pipeTriangle(o, d, a, e, c, na, nd, nc, t, normal)) hit = true;
            }
            a = b;
            c = e;
            na = nb;
            nc = nd;
        }
    }
    return hit;
}

float pipeDissolveThreshold(vec2 p, uint scene) {
    // Small square blocks on the height plane, independent of the CSR bins.
    ivec2 cell = ivec2(floor(32.0 * p));
    // Offset the signed coordinates before converting to uint. Mix in uint
    // space so the tile pattern is stable across resolutions and time.
    uvec2 key = uvec2(cell + ivec2(65536));
    uint bits = key.x * 2246822519u ^ key.y * 3266489917u ^ scene * 2654435761u;
    bits ^= bits >> 15u;
    bits *= 668265263u;
    bits ^= bits >> 13u;
    return float(bits & 65535u) / 65536.0;
}

vec3 pipeShade(vec3 normal, vec3 base) {
    vec3 light = normalize(vec3(90.0, 90.0, 150.0));
    vec3 halfway = normalize(light + vec3(0.0, 0.0, 1.0));
    float diffuse = max(dot(normal, light), 0.0);
    float specular = diffuse > 0.0 ? pow(max(dot(normal, halfway), 0.0), 32.0) : 0.0;
    return clamp(base * (0.20 + diffuse) + specular * vec3(0.35, 0.32, 0.28),
                 0.0, 1.0);
}

void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    fragColor = vec4(0.0, 0.0, 0.0, 1.0);
    float cycleEnd = PIPE_SCENE_ENDS[PIPE_SCENES - 1];
    float cycleTime = mod(max(iTime, 0.0), cycleEnd);
    // Roundoff in mod can leave the result just outside the cycle.
    if (cycleTime < 0.0) cycleTime += cycleEnd;
    if (cycleTime >= cycleEnd) cycleTime = 0.0;

    int scene = 0;
    float sceneStart = 0.0;
    for (int next = 1; next < PIPE_SCENES; ++next) {
        float sceneEnd = PIPE_SCENE_ENDS[next - 1];
        if (cycleTime < sceneEnd) break;
        scene = next;
        sceneStart = sceneEnd;
    }
    if (cycleTime >= PIPE_SCENE_ENDS[scene] - PIPE_BLANK_SECONDS) return;

    float time = cycleTime - sceneStart;
    float lastFrame = float(PIPE_LAST_FRAMES[scene]);
    float grow = (lastFrame + 1.0) / PIPE_FPS;
    float dissolveAt = grow + PIPE_HOLD_SECONDS;

    vec2 p = (2.0 * fragCoord - iResolution.xy) / iResolution.y;
    if (abs(p.x) > PIPE_X_EXTENT || abs(p.y) > 1.0) return;
    if (time >= dissolveAt &&
        pipeDissolveThreshold(p, uint(scene)) < (time - dissolveAt) / PIPE_DISSOLVE_SECONDS) return;

    uint frame = uint(min(floor(time * PIPE_FPS), lastFrame));
    ivec2 dims = ivec2(PIPE_COLUMNS, PIPE_ROWS);
    vec2 grid = (0.5 + 0.5 * p / vec2(PIPE_X_EXTENT, 1.0)) * vec2(dims);
    ivec2 cell = clamp(ivec2(grid), ivec2(0), dims - 1);
    uint tile = uint(cell.y * PIPE_COLUMNS + cell.x);
    // Each scene owns its offset block, including the final tile's sentinel.
    // Offset values already index the shared tile-ID table.
    uint offset = uint(scene * PIPE_TILE_STRIDE) + tile;
    uint first = pipeReadOffset(offset);
    uint end = min(pipeReadOffset(offset + 1u), PIPE_TILE_BYTE_COUNT);

    vec3 ray = vec3(p, -1.0);
    float closest = 299.0;
    uint winner = 0u;
    uint colour = 0u;
    vec3 surface = vec3(0.0);
    uint id = 0xffffffffu; // The first delta is the ID plus one.
    for (uint i = first; i < end;) {
        uint deltaID = pipeReadTileByte(i++);
        if (deltaID == 0u) {
            uint low = pipeReadTileByte(i++);
            deltaID = low | (pipeReadTileByte(i++) << 8u);
        }
        id += deltaID;
        uvec3 piece = pipeReadPiece(id);
        if (piece.y >> 16u > frame) break; // All later IDs activate no earlier.
        vec3 origin = (vec3(uvec3(piece.x, piece.x >> 10u, piece.x >> 20u) & 1023u) - 512.0)
                    * 0.125;
        vec3 fwd = pipeDirection(piece.y & 7u);
        vec3 up = pipeDirection((piece.y >> 3u) & 7u);
        vec3 right = cross(up, fwd);
        vec3 delta = vec3(0.0, 0.0, 75.0) - origin;
        vec3 o = vec3(dot(delta, right), dot(delta, up), dot(delta, fwd));
        vec3 d = vec3(dot(ray, right), dot(ray, up), dot(ray, fwd));
        float radius = float(piece.z & 65535u) / 1024.0;
        float span = float(piece.z >> 16u) / 1024.0;
        uint shape = (piece.y >> 6u) & 3u;
        float t = closest;
        vec3 n;
        bool hit = false;
        if (shape == 0u) hit = pipeStraight(o, d, radius, span, t, n);
        if (shape == 1u) hit = pipeElbow(o, d, radius, span, t, n);
        if (shape == 2u) hit = pipeCap(o, d, radius, span, t, n);
        // IDs are replay indices; even reordered CSR rows pick the later draw.
        if (hit && (t < closest || (t == closest && id > winner))) {
            closest = t;
            winner = id;
            colour = (piece.y >> 8u) & 255u;
            surface = right * n.x + up * n.y + fwd * n.z;
        }
    }
    if (closest < 299.0) fragColor.rgb = pipeShade(surface, PIPE_COLORS[int(colour)]);
}
