// SPDX-License-Identifier: GPL-3.0-only
// Procedural 3D Pipes, liquid glass. Paste into PaperToy as-is (GLSL 330).
// The studio weave supplies the same layout, timing, and first-surface hits.
// Change this seed to get a different sequence of generated layouts.
#define PIPES_SEED 20261207u

const float PIPES_CYCLE = 14.0;
const float PIPES_GROW = 12.0;
const float PIPES_CLEAR = 1.4;
const float PIPES_STEP = 6.0;
const float PIPES_RADIUS = 0.78;
const float PIPES_BEND = 1.4;
const int PIPES_TICKS = 192;
const int PIPES_ROUTES = 8;
const ivec3 PIPES_DIR[6] = ivec3[6](
    ivec3(1,0,0), ivec3(-1,0,0), ivec3(0,1,0),
    ivec3(0,-1,0), ivec3(0,0,1), ivec3(0,0,-1));
const vec3 PIPES_COLORS[7] = vec3[7](
    vec3(0.84,0.035,0.04), vec3(0.045,0.27,0.94), vec3(0.04,0.68,0.13),
    vec3(0.94,0.69,0.025), vec3(0.60,0.13,0.82), vec3(0.05,0.73,0.78),
    vec3(0.74,0.74,0.77));

uint pipesMix(uint h) {
    // lowbias32, Chris Wellons (public domain).
    h ^= h >> 16u;
    h *= 0x7feb352du;
    h ^= h >> 15u;
    h *= 0x846ca68bu;
    return h ^ (h >> 16u);
}

bool pipesBox(vec3 eye, vec3 inverseRay, vec3 lo, vec3 hi, float closest) {
    vec3 a = (lo - eye) * inverseRay;
    vec3 b = (hi - eye) * inverseRay;
    vec3 nearT = min(a, b);
    vec3 farT = max(a, b);
    return max(1.0, max(nearT.x, max(nearT.y, nearT.z))) <=
           min(closest, min(farT.x, min(farT.y, farT.z)));
}

bool pipesSphere(vec3 eye, vec3 ray, vec3 center, inout float best, inout vec3 normal) {
    vec3 offset = eye - center;
    float a = dot(ray, ray);
    vec3 crossRay = cross(offset, ray);
    float disc = a * PIPES_RADIUS * PIPES_RADIUS - dot(crossRay, crossRay);
    if (disc < 0.0) return false;
    float hit = (-dot(offset, ray) - sqrt(disc)) / a;
    if (hit < 1.0 || hit > best) return false;
    best = hit;
    normal = normalize(offset + hit * ray);
    return true;
}

bool pipesTube(vec3 eye, vec3 ray, vec3 start, vec3 end, inout float best, inout vec3 normal) {
    vec3 axis = end - start;
    float span = length(axis);
    axis /= span;
    vec3 offset = eye - start;
    float longitudinal = dot(offset, axis), slope = dot(ray, axis);
    vec3 across = offset - longitudinal * axis;
    vec3 rayAcross = ray - slope * axis;
    float a = dot(rayAcross, rayAcross);
    vec3 crossRay = cross(across, rayAcross);
    float disc = a * PIPES_RADIUS * PIPES_RADIUS - dot(crossRay, crossRay);
    if (a <= 0.00000001 || disc < 0.0) return false;
    float hit = (-dot(across, rayAcross) - sqrt(disc)) / a;
    float z = longitudinal + hit * slope;
    if (hit < 1.0 || hit > best || z < 0.0 || z > span) return false;
    best = hit;
    normal = normalize(across + hit * rayAcross);
    return true;
}

bool pipesShape(vec3 eye, vec3 ray, vec3 inverseRay, vec3 center,
                int incoming, int outgoing, inout float best, inout vec3 normal) {
    vec3 a = incoming < 0 ? vec3(0.0) : vec3(PIPES_DIR[incoming]);
    vec3 b = outgoing < 0 ? vec3(0.0) : vec3(PIPES_DIR[outgoing]);
    vec3 entry = center - (PIPES_STEP * 0.5) * a;
    vec3 exitPoint = center + (PIPES_STEP * 0.5) * b;
    if (!pipesBox(eye, inverseRay, min(min(entry, exitPoint), center) - PIPES_RADIUS,
                                  max(max(entry, exitPoint), center) + PIPES_RADIUS, best))
        return false;
    bool hit = false;
    if (incoming < 0) hit = pipesSphere(eye, ray, center, best, normal);
    if (incoming < 0 && outgoing < 0) return hit;
    if (incoming < 0 || outgoing < 0 || incoming == outgoing)
        return pipesTube(eye, ray, entry, exitPoint, best, normal) || hit;

    vec3 x = center - PIPES_BEND * a;
    vec3 y = center + PIPES_BEND * b;
    if (pipesTube(eye, ray, entry, x, best, normal)) hit = true;
    // Eight chords follow a quarter circle; round their joins to avoid gaps.
    vec3 arcCenter = x + PIPES_BEND * b;
    vec3 prior = x;
    bool arcHit = false;
    for (int i = 1; i <= 8; ++i) {
        float angle = float(i) * 0.1963495408;
        vec3 point = i == 8 ? y : arcCenter + PIPES_BEND * (a * sin(angle) - b * cos(angle));
        if (pipesTube(eye, ray, prior, point, best, normal)) arcHit = true;
        if (pipesSphere(eye, ray, prior, best, normal)) arcHit = true;
        prior = point;
    }
    if (pipesSphere(eye, ray, y, best, normal)) arcHit = true;
    if (arcHit) {
        // Use the nearest point on the circular centerline for shading.
        // The chords still determine depth and silhouette, but their joins
        // no longer put ridges in the specular highlight.
        vec3 relative = eye + best * ray - arcCenter;
        vec3 radial = max(dot(relative, a), 0.0) * a
                    - max(-dot(relative, b), 0.0) * b;
        normal = normalize(relative - PIPES_BEND * normalize(radial));
        hit = true;
    }
    if (pipesTube(eye, ray, y, exitPoint, best, normal)) hit = true;
    return hit;
}


struct WQScene {
    uvec2 transforms;
    uvec2 chambers;
    uvec4 wins0;
    uvec4 wins1;
};

uint wqFrameSeed(float cycle) {
    uint lo = uint(mod(cycle, 65536.0));
    uint hi = uint(mod(floor(cycle / 65536.0), 65536.0));
    return pipesMix(PIPES_SEED + lo + hi * 65536u);
}

const uvec2 wqRanks[11] = uvec2[11](
    uvec2(0x9e618f70u, 0xbc43ad52u), uvec2(0x76c1efd0u, 0x94a385b2u),
    uvec2(0xbe81af90u, 0x5463cd72u), uvec2(0x7e416f50u, 0x9cab8d32u),
    uvec2(0xd827ef10u, 0xba45c936u), uvec2(0x3e892f10u, 0x5c6b4d7au),
    uvec2(0x92c3a1b0u, 0x76ef85d4u), uvec2(0x72ab8190u, 0x54ef63dcu),
    uvec2(0xb6a18790u, 0xf4e3c5d2u), uvec2(0x78c1a9b0u, 0xf4e365d2u),
    uvec2(0xd2a9c1b0u, 0xf465e378u)
);
const uvec2 wqPoints[11] = uvec2[11](
    uvec2(0x159dc840u, 0x26aefb73u), uvec2(0x76aec840u, 0x23159dfbu),
    uvec2(0x9dfec840u, 0x26ab7315u), uvec2(0x73159840u, 0x26aecdfbu),
    uvec2(0x48cd9510u, 0x237bfea6u), uvec2(0x9dfb7310u, 0x26aec845u),
    uvec2(0xfea84620u, 0xcd95137bu), uvec2(0x7bfea620u, 0xcd984513u),
    uvec2(0x26aec840u, 0xfd9b7513u), uvec2(0x7baec840u, 0xfd951326u),
    uvec2(0x9dcea620u, 0xfb731548u)
);

// Network transform: 2 bits per chain->world axis, then 1 flip bit per axis.
// Four chamber bytes per network: short flips, long flip, short swap, motif id.
// Window: start[6:0], stop[13:7], reverse[14], route[17:15], first tick[25:18].
// Local motif entries are nibbles, eight per word: rank by flat or flat by rank.
int wqNibble(uvec2 bits, int i) {
    return int((bits[i >> 3] >> (4 * (i & 7))) & 15u);
}

uint wqDescriptor(uint chambers, int chamber) {
    return (chambers >> (8 * chamber)) & 255u;
}

int wqCornerMask(uint descriptor) {
    // The long axis flip toggles both bits of the long coordinate.
    return int((descriptor & 4u) * 3u | (descriptor & 3u));
}

int wqRank(uint chambers, ivec3 q) {
    int chamber = q.x < 2 ? q.y >> 1 : 2 + (q.z >> 1);
    uint d = wqDescriptor(chambers, chamber);
    int longCoord = chamber < 2 ? q.z : q.y;
    int shortA = q.x & 1;
    int shortB = (chamber < 2 ? q.y : q.z) & 1;
    int shorts = (d & 8u) != 0u ? 2 * shortB + shortA : 2 * shortA + shortB;
    int packedPoint = (4 * longCoord + shorts) ^ wqCornerMask(d);
    return 16 * chamber + wqNibble(wqRanks[d >> 4u], packedPoint);
}

ivec3 wqPoint(uint chambers, int rank) {
    int chamber = rank >> 4;
    uint d = wqDescriptor(chambers, chamber);
    int packedPoint = wqNibble(wqPoints[d >> 4u], rank & 15) ^ wqCornerMask(d);
    int longCoord = packedPoint >> 2;
    int shortA = (packedPoint >> 1) & 1;
    int shortB = packedPoint & 1;
    if ((d & 8u) != 0u) {
        int t = shortA;
        shortA = shortB;
        shortB = t;
    }
    return chamber < 2
        ? ivec3(shortA, 2 * chamber + shortB, longCoord)
        : ivec3(2 + shortA, longCoord, 2 * (chamber - 2) + shortB);
}

int wqDirection(ivec3 delta, ivec3 axes, ivec3 flips) {
    int axis = delta.x != 0 ? 0 : (delta.y != 0 ? 1 : 2);
    return 2 * axes[axis] + (int(delta[axis] < 0) ^ flips[axis]);
}

// Cell coordinates are 0..7. Descriptors are set once per ray.
// Returns drawing tick 0..192, or -1 with all outputs -1 on a miss.
// Directions are travel vectors in [+X,-X,+Y,-Y,+Z,-Z] order:
// incoming = cell - previous, outgoing = next - cell. Endpoints use -1.
int weaveQuery(WQScene desc, ivec3 cell, out int incoming, out int outgoing, out int route) {
    incoming = -1;
    outgoing = -1;
    route = -1;
    if (any(lessThan(cell, ivec3(0)))
        || any(greaterThanEqual(cell, ivec3(8)))) return -1;

    ivec3 odd = cell & ivec3(1);
    int parity = int(odd.x + odd.y + odd.z >= 2);
    ivec3 mismatch = odd ^ ivec3(parity); // zero or one nonzero component
    ivec3 lower = (cell - ivec3(parity) - mismatch) / 2;
    bool midpoint = mismatch.x + mismatch.y + mismatch.z != 0;
    int worldAxis = mismatch.y + 2 * mismatch.z;
    if (midpoint && (lower[worldAxis] < 0 || lower[worldAxis] >= 3)) return -1;

    uint t = desc.transforms[parity];
    uint chambers = desc.chambers[parity];
    ivec3 axes = ivec3(int(t & 3u), int((t >> 2u) & 3u), int((t >> 4u) & 3u));
    ivec3 flips = ivec3(int((t >> 6u) & 1u), int((t >> 7u) & 1u), int((t >> 8u) & 1u));
    ivec3 q = ivec3(lower[axes.x], lower[axes.y], lower[axes.z]) ^ (flips * 3);
    int first = wqRank(chambers, q);
    int rank = 2 * first;
    int midpointNegative = 0;
    if (midpoint) {
        int chainAxis = axes.x == worldAxis ? 0 : (axes.y == worldAxis ? 1 : 2);
        ivec3 upper = q;
        upper[chainAxis] += 1 - 2 * flips[chainAxis];
        int second = wqRank(chambers, upper);
        if (abs(second - first) != 1) return -1;
        rank = 2 * min(first, second) + 1;
        midpointNegative = int(second < first);
    }

    uvec4 windows = parity == 0 ? desc.wins0 : desc.wins1;
    int offset = int(rank >= int(windows[1] & 127u))
               + int(rank >= int(windows[2] & 127u))
               + int(rank >= int(windows[3] & 127u));
    uint w = windows[offset];
    int start = int(w & 127u);
    int stop = int((w >> 7u) & 127u);
    if (rank < start || rank >= stop) return -1;

    int reverse = int((w >> 14u) & 1u);
    int index = reverse != 0 ? stop - 1 - rank : rank - start;
    if (midpoint) {
        int direction = 2 * worldAxis + (midpointNegative ^ reverse);
        if (index > 0) incoming = direction;
        if (index + 1 < stop - start) outgoing = direction;
    } else {
        int step = 1 - 2 * reverse;
        if (index > 0) incoming = wqDirection(q - wqPoint(chambers, first - step), axes, flips);
        if (index + 1 < stop - start)
            outgoing = wqDirection(wqPoint(chambers, first + step) - q, axes, flips);
    }
    route = int((w >> 15u) & 7u);
    return int(w >> 18u) + index;
}
// GLSL 330 snippet. Declare or define uint pipesMix(uint) before including it.
//
// A corner below is in the unswapped chamber frame, packed as
// 4 * long + 2 * shortA + shortB (shortA is chain X).
uint wqNetworkOuterDelta(uint roll) {
    // Six of eight choices flip just one short axis, as in the synthetic
    // generator's preference. Long-only and body-diagonal ports also occur.
    return roll < 6u ? 1u << (roll & 1u) : (roll == 6u ? 12u : 15u);
}

uint wqNetworkChamber(uint start, uint delta, uint roll) {
    // A short-only delta must point along the first motif short axis.
    // The other two port classes allow either short-axis ordering.
    uint swap = delta < 4u ? uint(delta == 1u) : roll & 1u;
    uint shorts = start & 3u;
    if (swap != 0u) shorts = ((shorts & 1u) << 1u) | (shorts >> 1u);
    // lookup.glsl flattens MOTIFS in port order: (0,1,0), (3,0,0), (3,1,1).
    uint choice = roll >> 1u;
    uint motif = delta < 4u ? choice % 6u
               : delta == 12u ? 6u + (choice & 1u)
                              : 8u + choice % 3u;
    return shorts | ((start >> 1u) & 4u) | (swap << 3u) | (motif << 4u);
}

// parity must be 0 or 1. The transform maps chain axes to world axes.
// Full-grid points have three matching parity bits at vertices and two at
// midpoints, so other transforms/ports cannot cause a cross-network collision.
void wqBuildNetwork(uint sceneSeed, int parity, out uint transform, out uint chambers) {
    uint key = sceneSeed ^ (parity == 0 ? 0x243f6a88u : 0x85a308d3u);
    uint frame = pipesMix(key);
    uint bits = pipesMix(key ^ 0x13198a2eu);
    uint a = (frame & 65535u) % 3u;
    uint b = (a + 1u + ((frame >> 16u) & 1u)) % 3u;
    uint c = 3u - a - b;
    transform = a | (b << 2u) | (c << 4u) | (((frame >> 17u) & 7u) << 6u);

    // Chambers 0/1 split at chain Y, 2/3 at chain Z. Each bridge's
    // two ports share a roll; their local encodings differ only on the
    // short coordinate that resets at the adjacent chamber's origin.
    uint end0 = (bits & 3u) == 3u ? 13u : 3u;
    uint end2 = ((bits >> 2u) & 3u) == 3u ? 3u : 13u;
    uint start1 = end0 ^ 1u;
    uint start3 = end2 ^ 1u;
    // The middle bridge always leaves (1,3,0) and enters (2,3,0)
    // in chain coordinates: packed end1 = 3, packed start2 = 12.
    uint delta0 = wqNetworkOuterDelta((bits >> 4u) & 7u);
    uint delta3 = wqNetworkOuterDelta((bits >> 7u) & 7u);
    chambers = wqNetworkChamber(end0 ^ delta0, delta0, (bits >> 10u) & 31u)
             | (wqNetworkChamber(start1, start1 ^ 3u, (bits >> 15u) & 31u) << 8u)
             | (wqNetworkChamber(12u, 12u ^ end2, (bits >> 20u) & 31u) << 16u)
             | (wqNetworkChamber(start3, delta3, (bits >> 25u) & 31u) << 24u);
}

// Runtime window descriptors for two 127-rank parity chains. Requires
// pipesMix(uint) before this snippet. Each hash is salted by feature.

// Use one byte per bounded draw, without a variable divide or rejection.
uint wqWindowRange(uint bits, uint lo, uint hi) {
    return lo + (((bits & 255u) * (hi - lo + 1u)) >> 8u);
}

uvec4 wqWindowLengths(uint bits, uint budget, bool four) {
    // Divide the budget between the first two routes and the remaining one
    // or two, leaving enough for every route to be in [14, 46].
    uint rightCount = four ? 2u : 1u;
    uint rightCap = 46u * rightCount;
    uint left = wqWindowRange(bits, max(28u + rightCap, budget) - rightCap,
                              min(92u, budget - 14u * rightCount));
    uint right = budget - left;
    uint a = wqWindowRange(bits >> 8u, max(60u, left) - 46u,
                          min(46u, left - 14u));
    uint c = four ? wqWindowRange(bits >> 16u, max(60u, right) - 46u,
                                  min(46u, right - 14u)) : right;
    return uvec4(a, left - a, c, right - c);
}

uint wqWindowGap(uint bits, uint spare, uint after) {
    // Each remaining gap can hold at most 15 spare ranks. Reserve enough
    // capacity for the rest before selecting this gap.
    return wqWindowRange(bits, spare - min(spare, 15u * after), min(spare, 15u));
}

uvec4 wqWindowStarts(uint bits, uint budget, bool four, uvec4 lengths) {
    // Reserve one rank for every interior gap, then split the remaining
    // spare ranks across the gaps, including both ends.
    uint spare = 127u - budget - (four ? 3u : 2u);
    uint after = four ? 4u : 3u;
    uint a = wqWindowGap(bits, spare, after);
    spare -= a;
    uint b = wqWindowGap(bits >> 8u, spare, after - 1u);
    spare -= b;
    uint c = wqWindowGap(bits >> 16u, spare, after - 2u);
    spare -= c;
    uint d = four ? wqWindowGap(bits >> 24u, spare, 1u) : spare;
    uint s1 = a + lengths.x + 1u + b;
    uint s2 = s1 + lengths.y + 1u + c;
    return uvec4(a, s1, s2, s2 + lengths.z + uint(four) + d);
}

uvec4 wqWindowPack(uvec4 start, uvec4 lengths, uvec4 ticks, uint phase,
                    uint reverseBits, bool four) {
    uvec4 routes = uvec4(0u, 2u, 4u, 6u) + phase;
    uvec4 reverse = (uvec4(reverseBits) >> uvec4(0u, 1u, 2u, 3u)) & 1u;
    uvec4 words = start | ((start + lengths) << 7u) | (reverse << 14u)
                | (routes << 15u) | (ticks << 18u);
    if (!four) words.w = 127u | (127u << 7u);
    return words;
}

void wqBuildWindows(uint sceneSeed, out uvec4 wins0, out uvec4 wins1) {
    uint counts = pipesMix(sceneSeed ^ 0x82e40ae9u);
    bool four0 = (counts & 1u) != 0u;
    bool four1 = (counts & 2u) != 0u;
    uint budget0 = wqWindowRange(pipesMix(sceneSeed ^ 0xa0f2ec75u), 86u, 107u);
    uint budget1 = 193u - budget0;

    uvec4 len0 = wqWindowLengths(pipesMix(sceneSeed ^ 0x7152fd67u), budget0, four0);
    uvec4 len1 = wqWindowLengths(pipesMix(sceneSeed ^ 0xcb90a539u), budget1, four1);
    uvec4 pos0 = wqWindowStarts(pipesMix(sceneSeed ^ 0x4ca051b5u), budget0, four0, len0);
    uvec4 pos1 = wqWindowStarts(pipesMix(sceneSeed ^ 0xd7b28f17u), budget1, four1, len1);
    uint reverses = pipesMix(sceneSeed ^ 0xf3be02cdu);

    // Start with the larger network when counts differ so even the seventh
    // route alternates. For equal counts a seed bit chooses the first network.
    bool oddFirst = four0 == four1 ? (counts & 4u) != 0u : four1;
    uvec4 pair = len0 + len1;
    uvec4 ticks = uvec4(0u, pair.x, pair.x + pair.y, pair.x + pair.y + pair.z);
    wins0 = wqWindowPack(pos0, len0, ticks + (oddFirst ? len1 : uvec4(0u)),
                         uint(oddFirst), reverses, four0);
    wins1 = wqWindowPack(pos1, len1, ticks + (oddFirst ? uvec4(0u) : len0),
                         uint(!oddFirst), reverses >> 4u, four1);
}

WQScene wqMake(uint sceneSeed, float cycle) {
    WQScene d;
    wqBuildNetwork(sceneSeed, 0, d.transforms.x, d.chambers.x);
    wqBuildNetwork(sceneSeed, 1, d.transforms.y, d.chambers.y);
    wqBuildWindows(sceneSeed, d.wins0, d.wins1);
    return d;
}

// Orthonormal panel frames in scene space (+X right, +Y up, +Z toward eye).
const vec3 STUDIO_KEY = vec3(-0.390072365, 0.280051954, 0.877162729);
const vec3 STUDIO_KEY_SHORT = vec3(0.916414297, 0.210775288, 0.340233176);
const vec3 STUDIO_KEY_LONG = vec3(-0.089601261, 0.936560025, -0.338861230);
const vec3 STUDIO_STRIP = vec3(0.570399419, -0.310217228, 0.760532559);
const vec3 STUDIO_STRIP_SHORT = vec3(0.179824365, -0.856306501, -0.484151189);
const vec3 STUDIO_STRIP_LONG = vec3(0.801441015, 0.412921842, -0.432652115);

// Analytic environment lobe: a softened rectangle in the panel's tangent
// plane. The core and edge half extents are tangents of angular half widths
// (short, long). Move the projection denominator into the thresholds.
// This approximates a blurred softbox, not a fitted LTC polygon integral.
float studioPanel(vec3 r, vec3 aim, vec3 shortAxis, vec3 longAxis,
                  vec2 core, vec2 edge) {
    float facing = dot(r, aim);
    if (facing <= 0.0) return 0.0;
    vec2 uv = abs(vec2(dot(r, shortAxis), dot(r, longAxis)));
    vec2 aperture = 1.0 - smoothstep(core * facing, edge * facing, uv);
    return aperture.x * aperture.y;
}

vec3 studioReflection(vec3 r) {
    float key = studioPanel(r, STUDIO_KEY, STUDIO_KEY_SHORT, STUDIO_KEY_LONG,
                            vec2(0.16, 0.42), vec2(0.48, 0.82));
    float strip = studioPanel(r, STUDIO_STRIP, STUDIO_STRIP_SHORT, STUDIO_STRIP_LONG,
                              vec2(0.08, 0.32), vec2(0.27, 0.77));
    return key * vec3(3.1, 2.7, 2.25) + strip * vec3(0.56, 0.83, 1.20);
}

const float GLASS_IOR = 1.30; // Set to 1.0 to straighten the transmission ray.
const bool GLASS_DEBUG_TRANSMISSION = false; // Flat target color; navy marks front-only hits.
const float GLASS_REACH = 20.0;
const int GLASS_SLABS = 5; // ceil((20 + 2 * 3.782) / 6)
const float GLASS_HALO = 0.5 * PIPES_STEP + PIPES_RADIUS + 0.002;

// A local tube axis for straight sections and elbows; zero means a sphere.
vec3 glassAxis(vec3 hit, vec3 center, int incoming, int outgoing) {
    if (incoming < 0) {
        if (outgoing < 0) return vec3(0.0);
        vec3 b = vec3(PIPES_DIR[outgoing]);
        return dot(hit - center, b) < 0.0 ? vec3(0.0) : b;
    }
    vec3 a = vec3(PIPES_DIR[incoming]);
    if (outgoing < 0 || incoming == outgoing) return a;
    vec3 b = vec3(PIPES_DIR[outgoing]);
    vec3 relative = hit - (center + PIPES_BEND * (b - a));
    vec3 axis = max(-dot(relative, b), 0.0) * a + max(dot(relative, a), 0.0) * b;
    return dot(axis, axis) > 0.00001 ? normalize(axis) : a;
}

// Bend at entry, then solve the far intersection of a smaller local
// osculating cylinder (sphere for a cap). This spends only a fraction of
// the true chord inside the glass, and approximates elbows with their local
// axis. It is not a wall/air/wall simulation. Using both Snell interfaces
// keeps a head-on ray straight and makes off-axis rays converge.
bool glassExit(vec3 hit, vec3 ray, vec3 n, vec3 axis,
               out vec3 exitPoint, out vec3 exitRay) {
    exitPoint = hit;
    exitRay = vec3(0.0);
    vec3 i = normalize(ray);
    if (dot(i, n) >= -0.001) return false;
    vec3 inside = refract(i, n, 1.0 / GLASS_IOR);
    // Approximate elbow normals can disagree slightly with the tangent.
    // Orthogonalize the tangent to retain the same cross-section normal.
    axis -= dot(axis, n) * n;
    if (dot(axis, axis) > 0.00001) axis = normalize(axis);
    else axis = vec3(0.0);
    vec3 crossRay = inside - dot(inside, axis) * axis;
    float speed2 = dot(crossRay, crossRay);
    if (speed2 < 0.08) return false;
    float chord = -2.0 * dot(n, crossRay) / speed2;
    const float effectiveRadius = 0.64 * PIPES_RADIUS;
    float insideDistance = chord * effectiveRadius;
    if (insideDistance <= 0.0 || insideDistance > 2.10) return false;
    vec3 backNormal = normalize(n + chord * crossRay);
    exitRay = refract(inside, -backNormal, GLASS_IOR);
    // With a single forward traversal we omit near-horizontal, reflected
    // and backward rays. The studio reflections still light those pixels.
    if (exitRay.z >= -0.42) return false;
    exitPoint = hit + insideDistance * inside;
    return true;
}

// Query the same route index on the transformed (exit origin, exit ray).
// For each reachable padded z slab, project its clipped ray interval onto
// XY and visit only the cells whose padded boxes overlap that projection.
bool glassTrace(WQScene desc, vec3 exitPoint, vec3 ray, int visible,
                int emittingRoute, out int targetRoute, out vec3 n) {
    // The shared shape routines require t >= 1. Shift the parameter origin
    // so t = 1 is one small step after the approximated exit point.
    vec3 eye = exitPoint + (0.025 - 1.0) * ray;
    vec3 inverseRay = mix(vec3(1.0), vec3(-1.0), lessThan(ray, vec3(0.0)))
                    / max(abs(ray), vec3(0.0000001));
    float best = 1.0 + GLASS_REACH;
    int winningTick = -1;
    targetRoute = -1;
    n = vec3(0.0);
    int startZ = min(7, int(floor((eye.z + ray.z + GLASS_HALO) / PIPES_STEP + 3.5)));
    for (int slab = 0; slab < GLASS_SLABS; ++slab) {
        int z = startZ - slab;
        if (z < 0) break;
        float centerZ = (float(z) - 3.5) * PIPES_STEP;
        float nearT = max(1.0, (centerZ + GLASS_HALO - eye.z) * inverseRay.z);
        float farT = min(best, (centerZ - GLASS_HALO - eye.z) * inverseRay.z);
        if (nearT > best) break;
        if (nearT > farT) continue;
        vec2 a = eye.xy + nearT * ray.xy, b = eye.xy + farT * ray.xy;
        ivec2 lo = max(ivec2(0), ivec2(ceil((min(a, b) - GLASS_HALO) / PIPES_STEP + 3.5 - 0.001)));
        ivec2 hi = min(ivec2(7), ivec2(floor((max(a, b) + GLASS_HALO) / PIPES_STEP + 3.5 + 0.001)));
        for (int y = lo.y; y <= hi.y; ++y) {
            for (int x = lo.x; x <= hi.x; ++x) {
                ivec3 cell = ivec3(x, y, z);
                vec3 center = (vec3(cell) - 3.5) * PIPES_STEP;
                if (!pipesBox(eye, inverseRay, center - GLASS_HALO, center + GLASS_HALO, best)) continue;
                int incoming, outgoing, route;
                int tick = weaveQuery(desc, cell, incoming, outgoing, route);
                if (tick < 0 || tick > visible || route == emittingRoute) continue;
                if (tick == visible) outgoing = -1;
                float distance = best;
                vec3 hitNormal = n;
                if (pipesShape(eye, ray, inverseRay, center, incoming, outgoing, distance, hitNormal)
                    && (distance < best || (distance == best && tick > winningTick))) {
                    best = distance;
                    winningTick = tick;
                    targetRoute = route;
                    n = hitNormal;
                }
            }
        }
    }
    return targetRoute >= 0;
}

vec3 glassShade(vec3 palette, vec3 n, vec3 ray, vec3 target, vec3 targetNormal,
                vec3 exitRay, bool transmitted) {
    vec3 i = normalize(ray);
    float nv = clamp(-dot(i, n), 0.0, 1.0);
    float grazing = 1.0 - nv;
    float grazing2 = grazing * grazing;
    float f0 = (GLASS_IOR - 1.0) / (GLASS_IOR + 1.0);
    f0 *= f0;
    float fresnel = f0 + (1.0 - f0) * grazing2 * grazing2 * grazing;
    // A low absorption-color floor keeps separated tubes readable. Panels
    // and the narrow Fresnel rim carry the shape, not a diffuse paint layer.
    float facingKey = max(dot(n, STUDIO_KEY), 0.0);
    vec3 floorColor = (vec3(0.065, 0.074, 0.085) + 0.24 * palette)
                    * (0.64 + 0.36 * facingKey);
    vec3 radiance = floorColor * floorColor;
    if (transmitted) {
        float key = max(dot(targetNormal, STUDIO_KEY), 0.0);
        float strip = max(dot(targetNormal, STUDIO_STRIP), 0.0);
        vec3 behind = (0.10 + 0.74 * target) * (0.43 + 0.45 * key + 0.12 * strip);
        vec3 lensTint = mix(vec3(0.78), palette, 0.38);
        vec3 rearPanels = studioReflection(reflect(exitRay, targetNormal));
        radiance += (1.0 - fresnel) * lensTint
                  * (behind * behind + 0.044 * rearPanels);
    }
    vec3 rim = mix(vec3(0.16, 0.22, 0.29), palette, 0.29);
    radiance += fresnel * (rim * (0.72 + 0.28 * facingKey)
                         + studioReflection(reflect(i, n)));
    return sqrt(min(radiance, vec3(1.0)));
}

void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    fragColor = vec4(0.0, 0.0, 0.0, 1.0);
    float time = max(iTime, 0.0);
    float cycle = floor(time / PIPES_CYCLE);
    float phase = time - cycle * PIPES_CYCLE;
    if (phase >= PIPES_GROW + PIPES_CLEAR) return;
    uint sceneSeed = wqFrameSeed(cycle);
    vec2 p = (2.0 * fragCoord - iResolution.xy) / iResolution.y;
    if (phase >= PIPES_GROW) {
        uvec2 tile = uvec2(ivec2(floor(p * 32.0)) + ivec2(65536));
        uint threshold = pipesMix(sceneSeed ^ (tile.x * 2246822519u) ^ (tile.y * 3266489917u));
        if (float(threshold & 65535u) < (phase - PIPES_GROW) * (65536.0 / PIPES_CLEAR)) return;
    }
    vec3 eye = vec3(0.0, 0.0, 38.0);
    vec3 ray = vec3(p, -1.0);
    vec3 inverseRay = mix(vec3(1.0), vec3(-1.0), lessThan(ray, vec3(0.0)))
                    / max(abs(ray), vec3(0.0000001));
    const vec3 latticeBounds = vec3(3.5 * PIPES_STEP + PIPES_RADIUS + 0.002);
    if (!pipesBox(eye, inverseRay, -latticeBounds, latticeBounds, 100.0)) return;
    int visible = min(192, int(phase * (192.0 / PIPES_GROW)));
    float best = 100.0;
    vec3 normal = vec3(0.0);
    int firstColor = int(sceneSeed % 7u);
    vec2 cellGuard = (PIPES_STEP * 0.5 + PIPES_RADIUS + 0.001) * (1.0 + abs(p));

    WQScene desc = wqMake(sceneSeed, cycle);
    int winningTick = -1;
    int winningRoute = -1;
    int winningIn = -1, winningOut = -1;
    vec3 winningCenter = vec3(0.0);
    // Each cell is considered once, at its own z-center layer. The ray can
    // reach a cell's shape anywhere in its padded cube, not just at its center.
    const float halo = 0.5 * PIPES_STEP + PIPES_RADIUS + 0.002;
    for (int z = 7; z >= 0; --z) {
        float depth = eye.z - (float(z) - 3.5) * PIPES_STEP;
        if (depth - halo > best + 0.002) break;
        vec2 a = p * (depth - halo), b = p * (depth + halo);
        ivec2 lo = max(ivec2(0), ivec2(ceil((min(a, b) - halo) / PIPES_STEP + 3.5 - 0.001)));
        ivec2 hi = min(ivec2(7), ivec2(floor((max(a, b) + halo) / PIPES_STEP + 3.5 + 0.001)));
        for (int y = lo.y; y <= hi.y; ++y) {
            for (int x = lo.x; x <= hi.x; ++x) {
                ivec3 cell = ivec3(x, y, z);
                vec3 center = (vec3(cell) - 3.5) * PIPES_STEP;
                if (!all(lessThanEqual(abs(center.xy - p * (eye.z - center.z)), cellGuard))) continue;
                int incoming, outgoing, route;
                int tick = weaveQuery(desc, cell, incoming, outgoing, route);
                if (tick < 0 || tick > visible) continue;
                if (tick == visible) outgoing = -1;
                float distance = best;
                vec3 hitNormal = normal;
                if (pipesShape(eye, ray, inverseRay, center, incoming, outgoing, distance, hitNormal)
                    && (distance < best || (distance == best && tick > winningTick))) {
                    best = distance;
                    winningTick = tick;
                    normal = hitNormal;
                    winningRoute = route;
                    winningIn = incoming;
                    winningOut = outgoing;
                    winningCenter = center;
                }
            }
        }
    }
    if (winningRoute >= 0) {
        vec3 hit = eye + best * ray;
        vec3 axis = glassAxis(hit, winningCenter, winningIn, winningOut);
        vec3 exitPoint, exitRay;
        vec3 targetNormal = vec3(0.0), targetColor = vec3(0.0);
        int targetRoute;
        bool transmitted = false;
        if (glassExit(hit, ray, normal, axis, exitPoint, exitRay)) {
            transmitted = glassTrace(desc, exitPoint, exitRay, visible,
                                     winningRoute, targetRoute, targetNormal);
            if (transmitted) targetColor = PIPES_COLORS[(firstColor + 3 * targetRoute) % 7];
        }
        if (GLASS_DEBUG_TRANSMISSION) {
            fragColor.rgb = transmitted ? targetColor : vec3(0.035, 0.045, 0.085);
        } else {
            vec3 color = PIPES_COLORS[(firstColor + 3 * winningRoute) % 7];
            fragColor.rgb = glassShade(color, normal, ray, targetColor, targetNormal,
                                       exitRay, transmitted);
        }
    }
}
