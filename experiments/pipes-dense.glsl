// SPDX-License-Identifier: GPL-3.0-only
// Procedural 3D Pipes, compact Single-mode experiment. Paste into PaperToy as-is.
// Each pipe grows until blocked, apart from the final visible tip at the scene limit.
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

const ivec3 PIPES_GRID = ivec3(8, 7, 5);
const int PIPES_PLANE = PIPES_GRID.x * PIPES_GRID.y;
const uint PIPES_VOLUME = uint(PIPES_PLANE * PIPES_GRID.z);
const vec3 PIPES_CENTER = (vec3(PIPES_GRID) - 1.0) * 0.5;
const int PIPES_OFFSET[6] = int[6](1, -1, PIPES_GRID.x, -PIPES_GRID.x,
                                  PIPES_PLANE, -PIPES_PLANE);

ivec3 pipesCell(int id) {
    return ivec3(id % PIPES_GRID.x, (id / PIPES_GRID.x) % PIPES_GRID.y, id / PIPES_PLANE);
}

bool pipesOpen(int id, ivec3 cell, int dir, in uint used[16]) {
    // Only the coordinate along this move can cross a grid face.
    int axis = dir >> 1;
    if (cell[axis] == ((dir & 1) == 0 ? PIPES_GRID[axis] - 1 : 0)) return false;
    int next = id + PIPES_OFFSET[dir];
    return (used[next >> 5] & (1u << uint(next & 31))) == 0u;
}

int pipesNext(int id, ivec3 cell, int heading, uint randomBits, in uint used[16]) {
    bool straight = heading >= 0 && ((randomBits >> 4u) & 7u) < 3u;
    if (straight && pipesOpen(id, cell, heading, used)) return heading;
    int dir = int(randomBits % 6u);
    int stride = (randomBits & 8u) == 0u ? 1 : -1;
    int back = heading < 0 ? -1 : (heading ^ 1);
    for (int k = 0; k < 6; ++k) {
        if (dir != back && (!straight || dir != heading) && pipesOpen(id, cell, dir, used))
            return dir;
        dir += stride;
        if (dir == 6) dir = 0;
        if (dir == -1) dir = 5;
    }
    return -1;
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

void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    fragColor = vec4(0.0, 0.0, 0.0, 1.0);
    float time = max(iTime, 0.0);
    float scene = floor(time / PIPES_CYCLE);
    float phase = time - scene * PIPES_CYCLE;
    if (phase >= PIPES_GROW + PIPES_CLEAR) return;
    // Split the scene number into two limbs before conversion to uint.
    // In practice the host's float clock loses frame precision much earlier.
    uint seed = pipesMix(PIPES_SEED + uint(mod(scene, 65536.0))
                          + uint(mod(floor(scene / 65536.0), 65536.0)) * 65536u);
    vec2 p = (2.0 * fragCoord - iResolution.xy) / iResolution.y;
    if (phase >= PIPES_GROW) {
        uvec2 tile = uvec2(ivec2(floor(p * 32.0)) + ivec2(65536));
        uint threshold = pipesMix(seed ^ (tile.x * 2246822519u) ^ (tile.y * 3266489917u));
        if (float(threshold & 65535u) < (phase - PIPES_GROW) * (65536.0 / PIPES_CLEAR)) return;
    }
    vec3 eye = vec3(0.0, 0.0, 38.0);
    vec3 ray = vec3(p, -1.0);
    vec3 inverseRay = mix(vec3(1.0), vec3(-1.0), lessThan(ray, vec3(0.0)))
                    / max(abs(ray), vec3(0.0000001));
    // Links stop at the centers of the outer cells; they never extend
    // half a step past a grid face. Pad the center bounds for the tube.
    const vec3 latticeBounds = PIPES_CENTER * PIPES_STEP + PIPES_RADIUS + 0.002;
    if (!pipesBox(eye, inverseRay, -latticeBounds, latticeBounds, 100.0)) return;
    int visible = min(PIPES_TICKS, int(phase * (float(PIPES_TICKS) / PIPES_GROW)));
    uint used[16];
    for (int i = 0; i < 16; ++i) used[i] = 0u;
    int tick = 0;
    float best = 100.0;
    vec3 normal = vec3(0.0);
    vec3 color = vec3(0.0);
    int firstColor = int(seed % 7u);
    // Project each cell's conservative cube onto this ray before decoding
    // its shape. This skips geometry work, not the shared occupancy walk.
    vec2 cellGuard = (PIPES_STEP * 0.5 + PIPES_RADIUS + 0.001) * (1.0 + abs(p));
    for (int route = 0; route < PIPES_ROUTES && tick <= visible; ++route) {
        int start = -1;
        for (int attempt = 0; attempt < 12; ++attempt) {
            seed = pipesMix(seed + 0x9e3779b9u);
            int candidate = int(seed % PIPES_VOLUME);
            if ((used[candidate >> 5] & (1u << uint(candidate & 31))) == 0u) {
                start = candidate;
                break;
            }
        }
        if (start < 0) {
            // The seed is still the last draw. Scan from the following cell
            // without drawing again, so the next direction uses the same RNG.
            int candidate = int(seed % PIPES_VOLUME);
            for (int k = 1; k < int(PIPES_VOLUME); ++k) {
                ++candidate;
                if (candidate == int(PIPES_VOLUME)) candidate = 0;
                if ((used[candidate >> 5] & (1u << uint(candidate & 31))) == 0u) {
                    start = candidate;
                    break;
                }
            }
        }
        if (start < 0) break;
        int id = start;
        int heading = -1;
        while (tick <= visible) {
            ivec3 cell = pipesCell(id);
            used[id >> 5] |= 1u << uint(id & 31);
            seed = pipesMix(seed + 0x9e3779b9u);
            int next = tick == visible
                     ? -1 : pipesNext(id, cell, heading, seed, used);
            vec3 center = (vec3(cell) - PIPES_CENTER) * PIPES_STEP;
            if (all(lessThanEqual(abs(center.xy - p * (eye.z - center.z)), cellGuard)) &&
                pipesShape(eye, ray, inverseRay, center, heading, next, best, normal))
                color = PIPES_COLORS[(firstColor + 3 * route) % 7];
            ++tick;
            if (next < 0) break;
            id += PIPES_OFFSET[next];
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
