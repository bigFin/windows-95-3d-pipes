// SPDX-License-Identifier: GPL-3.0-only
// Procedural 3D Pipes, block experiment. Paste into PaperToy as-is.
// Change this seed to get a different sequence of generated layouts.
#define PIPES_SEED 20261207u

const float PIPES_CYCLE = 14.0;
const float PIPES_GROW = 12.0;
const float PIPES_CLEAR = 1.4;
const float PIPES_STEP = 5.0;
const float PIPES_RADIUS = 0.78;
const float PIPES_BEND = 1.4;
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
    // Four chords follow a quarter circle; round their joins to avoid gaps.
    vec3 arcCenter = x + PIPES_BEND * b;
    vec3 prior = x;
    for (int i = 1; i <= 4; ++i) {
        float angle = float(i) * 0.3926990817;
        vec3 point = i == 4 ? y : arcCenter + PIPES_BEND * (a * sin(angle) - b * cos(angle));
        if (pipesTube(eye, ray, prior, point, best, normal)) hit = true;
        if (pipesSphere(eye, ray, prior, best, normal)) hit = true;
        prior = point;
    }
    if (pipesSphere(eye, ray, y, best, normal)) hit = true;
    if (pipesTube(eye, ray, y, exitPoint, best, normal)) hit = true;
    return hit;
}

// Requires pipesMix(uint) and PIPES_DIR in +X, -X, +Y, -Y, +Z, -Z order.
uint pipesLocalNext(inout uint state) {
    state = pipesMix(state + 0x9e3779b9u);
    return state;
}

int pipesLocalId(ivec3 p) {
    return p.x + 3 * p.y + 9 * p.z;
}

ivec3 pipesLocalPoint(int id) {
    return ivec3(id % 3, (id / 3) % 3, id / 9);
}

bool pipesLocalInGrid(ivec3 p) {
    return all(greaterThanEqual(p, ivec3(0))) && all(lessThan(p, ivec3(3)));
}

int pipesLocalRoute(int entryFace, int exitFace, uint seed, out int nodes[27]) {
    if (entryFace < -1 || entryFace > 5 || exitFace < -1 || exitFace > 5 ||
        (entryFace >= 0 && entryFace == exitFace)) {
        return 0;
    }

    ivec3 start = ivec3(1);
    ivec3 end = ivec3(1);
    if (entryFace >= 0) start += PIPES_DIR[entryFace];
    if (exitFace >= 0) end += PIPES_DIR[exitFace];
    if (entryFace == -1 && exitFace == -1) {
        // The center is the sole strictly interior node. Use a seeded non-port
        // edge node for the other endpoint so the route still has two ends.
        uint choice = pipesLocalNext(seed) % 24u;
        ivec3 offset = ivec3((choice & 1u) == 0u ? -1 : 1,
                             (choice & 2u) == 0u ? -1 : 1, 0);
        int axis = int(choice / 8u);
        if (axis == 1) offset = offset.xzy;
        if (axis == 2) offset = offset.zxy;
        if ((choice & 4u) == 0u) start += offset;
        else end += offset;
    }

    // Randomly pick among axes that still differ. Each step reduces the
    // distance to the endpoint, so this initial path cannot revisit a node.
    ivec3 p = start;
    nodes[0] = pipesLocalId(p);
    int count = 1;
    uint used = 1u << uint(nodes[0]);
    for (int step = 0; step < 6; ++step) {
        ivec3 d = end - p;
        int axes = int(d.x != 0) + int(d.y != 0) + int(d.z != 0);
        if (axes == 0) break;
        int rank = int(pipesLocalNext(seed) % uint(axes));
        for (int axis = 0; axis < 3; ++axis) {
            if (d[axis] == 0) continue;
            if (rank == 0) {
                p[axis] += d[axis] > 0 ? 1 : -1;
                break;
            }
            --rank;
        }
        int id = pipesLocalId(p);
        nodes[count++] = id;
        used |= 1u << uint(id);
    }

    // Replace A -> B with A -> A+offset -> B+offset -> B. Try all edges
    // and perpendicular offsets from seeded starting indices before giving up.
    int attempts = 2 + int(pipesLocalNext(seed) % 3u);
    for (int pass = 0; pass < attempts; ++pass) {
        int edges = count - 1;
        int edgeStart = int(pipesLocalNext(seed) % uint(edges));
        int dirStart = int(pipesLocalNext(seed) % 6u);
        bool inserted = false;
        for (int i = 0; i < edges && !inserted; ++i) {
            int edge = (edgeStart + i) % edges;
            ivec3 a = pipesLocalPoint(nodes[edge]);
            ivec3 b = pipesLocalPoint(nodes[edge + 1]);
            ivec3 along = b - a;
            for (int j = 0; j < 6; ++j) {
                int dir = (dirStart + j) % 6;
                if (along[dir / 2] != 0) continue;
                ivec3 a2 = a + PIPES_DIR[dir];
                ivec3 b2 = b + PIPES_DIR[dir];
                if (!pipesLocalInGrid(a2) || !pipesLocalInGrid(b2)) continue;
                int first = pipesLocalId(a2);
                int second = pipesLocalId(b2);
                uint added = (1u << uint(first)) | (1u << uint(second));
                if ((used & added) != 0u) continue;
                for (int k = count - 1; k > edge; --k) nodes[k + 2] = nodes[k];
                nodes[edge + 1] = first;
                nodes[edge + 2] = second;
                used |= added;
                count += 2;
                inserted = true;
                break;
            }
        }
        if (!inserted) break;
    }
    return count;
}

const int PIPES_BLOCK_TICKS = 38;
const int PIPES_BLOCK_ROUTES = 7;
const ivec3 PIPES_BLOCK_DIMS = ivec3(4, 3, 4);
const vec3 PIPES_BLOCK_HALF = vec3(4.0, 3.0, 4.0) * 1.5 * PIPES_STEP;

int pipesBlockIndex(ivec3 block) {
    return block.x + 4 * block.y + 12 * block.z;
}

int pipesBlockNext(ivec3 block, int heading, uint bits, uvec2 used) {
    int first = int(bits % 6u);
    int stride = (bits & 8u) == 0u ? 1 : 5;
    bool straight = heading >= 0 && ((bits >> 4u) & 7u) < 3u;
    for (int k = 0; k < 7; ++k) {
        if (k == 0 && !straight) continue;
        int dir = k == 0 ? heading : (first + (k - 1) * stride) % 6;
        if (heading >= 0 && (dir == (heading ^ 1) || (k != 0 && straight && dir == heading)))
            continue;
        ivec3 next = block + PIPES_DIR[dir];
        if (any(lessThan(next, ivec3(0))) || any(greaterThanEqual(next, PIPES_BLOCK_DIMS)))
            continue;
        int id = pipesBlockIndex(next);
        if ((used[id >> 5] & (1u << uint(id & 31))) == 0u) return dir;
    }
    return -1;
}

ivec3 pipesBlockNode(int node) {
    return ivec3(node % 3, (node / 3) % 3, node / 9);
}

int pipesBlockHeading(int delta) {
    int axis = abs(delta) == 1 ? 0 : abs(delta) == 3 ? 1 : 2;
    return 2 * axis + int(delta < 0);
}

bool pipesDrawBlock(vec3 eye, vec3 ray, vec3 inverseRay, vec3 center,
                    int heading, int outgoing, uint seed, float progress,
                    inout float best, inout vec3 normal) {
    // The generator only knows the block’s ports, not the pixel or time.
    int cells[27];
    int count = pipesLocalRoute(heading < 0 ? -1 : (heading ^ 1), outgoing, seed, cells);
    int visible = min(count - 1, int(progress * float(count)));
    vec2 guard = (0.5 * PIPES_STEP + PIPES_RADIUS + 0.001) * (1.0 + abs(ray.xy));
    bool hit = false;
    for (int i = 0; i <= visible; ++i) {
        int id = cells[i];
        vec3 point = center + (vec3(pipesBlockNode(id)) - 1.0) * PIPES_STEP;
        if (any(greaterThan(abs(point.xy - ray.xy * (eye.z - point.z)), guard))) continue;
        int inDir = i == 0 ? heading : pipesBlockHeading(id - cells[i - 1]);
        int outDir = -1;
        if (i < visible) outDir = pipesBlockHeading(cells[i + 1] - id);
        else if (progress >= 1.0) outDir = outgoing;
        if (pipesShape(eye, ray, inverseRay, point, inDir, outDir, best, normal)) hit = true;
    }
    return hit;
}

void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    fragColor = vec4(0.0, 0.0, 0.0, 1.0);
    float time = max(iTime, 0.0);
    float scene = floor(time / PIPES_CYCLE);
    float phase = time - scene * PIPES_CYCLE;
    if (phase >= PIPES_GROW + PIPES_CLEAR) return;
    uint sceneSeed = pipesMix(PIPES_SEED + uint(mod(scene, 65536.0))
                               + uint(mod(floor(scene / 65536.0), 65536.0)) * 65536u);
    vec2 p = (2.0 * fragCoord - iResolution.xy) / iResolution.y;
    if (phase >= PIPES_GROW) {
        uvec2 tile = uvec2(ivec2(floor(p * 32.0)) + ivec2(65536));
        uint threshold = pipesMix(sceneSeed ^ (tile.x * 2246822519u) ^ (tile.y * 3266489917u));
        if (float(threshold & 65535u) < (phase - PIPES_GROW) * (65536.0 / PIPES_CLEAR)) return;
    }
    vec3 eye = vec3(0.0, 0.0, 46.0);
    vec3 ray = vec3(p, -1.0);
    vec3 inverseRay = mix(vec3(1.0), vec3(-1.0), lessThan(ray, vec3(0.0)))
                    / max(abs(ray), vec3(0.0000001));
    vec3 halfBox = PIPES_BLOCK_HALF + PIPES_RADIUS;
    if (!pipesBox(eye, inverseRay, -halfBox, halfBox, 100.0)) return;
    float visible = min(float(PIPES_BLOCK_TICKS), phase * (float(PIPES_BLOCK_TICKS) / PIPES_GROW));
    uint seed = sceneSeed;
    uvec2 used = uvec2(0u);
    int tick = 0;
    float best = 100.0;
    vec3 normal = vec3(0.0);
    vec3 color = vec3(0.0);
    int firstColor = int(seed % 7u);
    // Early projected block bounds avoid generating local paths on most rays.
    float blockGuard = 1.5 * PIPES_STEP + PIPES_RADIUS + 0.001;
    vec2 guard = blockGuard * (1.0 + abs(p));
    for (int route = 0; route < PIPES_BLOCK_ROUTES && float(tick) <= visible; ++route) {
        seed = pipesMix(seed + 0x9e3779b9u);
        int offset = int(seed % 48u);
        int start = -1;
        for (int i = 0; i < 48; ++i) {
            int id = (offset + 17 * i) % 48; // coprime, so probes cover the grid
            if ((used[id >> 5] & (1u << uint(id & 31))) == 0u) {
                start = id;
                break;
            }
        }
        if (start < 0) break;
        ivec3 block = ivec3(start % 4, (start / 4) % 3, start / 12);
        int heading = -1;
        int limit = 4 + int((seed >> 10u) % 10u);
        for (int step = 0; step < limit && tick < PIPES_BLOCK_TICKS && float(tick) <= visible; ++step) {
            int id = pipesBlockIndex(block);
            used[id >> 5] |= 1u << uint(id & 31);
            seed = pipesMix(seed + 0x9e3779b9u);
            int next = step + 1 == limit || tick + 1 == PIPES_BLOCK_TICKS
                     ? -1 : pipesBlockNext(block, heading, seed, used);
            vec3 center = (vec3(block) + 0.5) * (3.0 * PIPES_STEP) - PIPES_BLOCK_HALF;
            if (all(lessThanEqual(abs(center.xy - p * (eye.z - center.z)), guard)) &&
                pipesBox(eye, inverseRay, center - blockGuard, center + blockGuard, best) &&
                pipesDrawBlock(eye, ray, inverseRay, center, heading, next,
                               pipesMix(sceneSeed ^ (uint(id) * 2654435761u)),
                               min(1.0, visible - float(tick)), best, normal))
                color = PIPES_COLORS[(firstColor + 3 * route) % 7];
            ++tick;
            if (next < 0) break;
            block += PIPES_DIR[next];
            heading = next;
        }
    }
    if (best < 100.0) {
        vec3 light = normalize(vec3(0.48, 0.50, 0.8));
        vec3 halfway = normalize(light + vec3(0.0, 0.0, 1.0));
        float diffuse = max(dot(normal, light), 0.0);
        float shine = diffuse > 0.0 ? pow(max(dot(normal, halfway), 0.0), 32.0) : 0.0;
        fragColor.rgb = clamp(color * (0.22 + diffuse) + shine * vec3(0.42,0.39,0.36),
                              0.0, 1.0);
    }
}
