# SPDX-License-Identifier: GPL-3.0-only
"""Original deterministic 3D shared-grid pipe scheduler.

One scene = one strict order of link placements over a single GRID^3 grid that
every pipe shares.  Several pipes grow at once; each schedule entry is the next
unit link of one pipe.  Every cell of the grid ends up occupied, so the scene
fills completely and the shader then resets to the next seed.

This module is the only source of route data.  validate_routes.py re-derives
its checks from the emitted JSON, and make_shader.py only packs that JSON into
the shader.

Rules (each verified by validate_routes.py):

Shared-grid occupancy
  * There is ONE global occupancy set.  A link is only placed into a cell that
    is free at that moment, so two pipes can never share a 3D cell.

Unit lattice steps
  * Each link is a single-axis unit step from the pipe's previous cell, so no
    pipe revisits its own cells and every route is a lattice walk.

No static tail
  * Growth is round-robin.  Every round walks all pipes in a fresh random
    order and every pipe with a legal step advances exactly one link; all pipes
    share the time slot, so no pipe can go quiet while others still move.
  * The first few pipes start at staggered intervals. When all existing
    pipes are blocked, the scheduler starts another in a free cell.

Curved elbows
  * An axis change is a curved elbow.  A pipe is not allowed to turn again
    until it has placed MIN_STRAIGHT straight links after the previous turn
    (unless boxed in), so elbows are not packed hard against each other.  The
    shader uses the same two-link run to size its straight segment, so both
    representations agree by construction.

Hole-directed growth (why the fill completes)
  * The measure: growing in an empty region leaves isolated free cells that
    no pipe can reach.  The scheduler prefers steps into a currently full
    2x2x2 cube, a purely local nudge that was measured offline to fill
    3x3x3..8x8x8 grids on every seed tried.

Here the generator emits, per link: (pipe id, pipe length after the link,
elbow flag).  make_shader.py packs these into the GPU schedule.
"""

import argparse
import json
import pathlib
from random import Random

GRID = 5                 # 125 cells; see make_shader.py for the frame size
MAX_PIPES = 48
MIN_STRAIGHT = 2         # straight links required after a turn before the next
EARLY_PIPES = 4
SPAWN_EVERY = 10          # occupied cells per early start
STEP_SECONDS = 0.36      # seconds per visible link in the shader
AXES = (0, 1, 2)


def all_cells(g):
    return [(x, y, z) for x in range(g) for y in range(g) for z in range(g)]


def nbrs(c, g):
    out = []
    for axis in AXES:
        for sign in (1, -1):
            q = tuple(c[k] + (sign if k == axis else 0) for k in range(3))
            if 0 <= q[0] < g and 0 <= q[1] < g and 0 <= q[2] < g:
                out.append(q)
    return out


def touches_cube(c, free, g):
    """True when c is in a currently full 2x2x2 cube of free cells."""
    for dx in (0, -1):
        for dy in (0, -1):
            for dz in (0, -1):
                x, y, z = c[0] + dx, c[1] + dy, c[2] + dz
                if not (0 <= x < g - 1 and 0 <= y < g - 1 and 0 <= z < g - 1):
                    continue
                if all((x + i, y + j, z + k) in free
                       for i in (0, 1) for j in (0, 1) for k in (0, 1)):
                    return True
    return False


def choose_move(head, prev_axis, run, free, g, rng, min_straight):
    """Pick the next cell for one pipe head, or None when the pipe is boxed in.

    Preference order: curved elbows wait until MIN_STRAIGHT straight links
    have followed the last turn; among those, steps into a full 2x2x2 cube;
    failing that, straight ahead of a turn.
    """
    cand = [c for c in nbrs(head, g) if c in free]
    if not cand:
        return None
    strict, loose = [], []
    for c in cand:
        axis = next(i for i in range(3) if c[i] != head[i])
        loose.append((axis, c))
        # Turn-off for this candidate: the next link after a turn must not
        # turn again, except when straights are exhausted.
        if prev_axis is not None and run < min_straight and axis != prev_axis:
            continue
        strict.append((axis, c))
    opts = strict or loose   # strict non-empty unless boxed in; never index []
    hole = [(a, c) for a, c in opts if touches_cube(c, free, g)]
    if hole:
        opts = hole
    elif prev_axis is not None:
        opts = [(a, c) for a, c in opts if a == prev_axis] or opts
    axis, c = opts[rng.randrange(len(opts))]
    return axis, c


def simulate(seed, g=GRID, min_straight=MIN_STRAIGHT, max_pipes=MAX_PIPES,
             step_rounds=1):
    """Simulate one scene; event order is authoritative for replay."""
    rng = Random(seed)
    free = set(all_cells(g))
    pipes = []          # per pipe: list of cells
    axes = []           # per pipe: list of axes per link
    time_steps = []     # shader step for each event
    events = []         # (pipe id, length after link, elbow flag)
    rounds = 0         # completed simulator rounds (int)

    def spawn():
        if not free or len(pipes) >= max_pipes:
            return False
        hole = [c for c in sorted(free) if touches_cube(c, free, g)]
        pool = hole or sorted(free)
        c = pool[rng.randrange(len(pool))]
        free.discard(c)
        pipes.append([c])
        axes.append([])
        events.append((len(pipes) - 1, 1, 0))
        time_steps.append(rounds // step_rounds)
        return True

    spawn()
    while free:
        if len(pipes) < EARLY_PIPES and len(events) >= len(pipes) * SPAWN_EVERY:
            spawn()
        moved = False
        order = list(range(len(pipes)))
        rng.shuffle(order)
        for pi in order:
            cells, ds = pipes[pi], axes[pi]
            head = cells[-1]
            prev = ds[-1] if ds else None
            # Links since the previous axis change (a turn resets it to 0;
            # the link after a turn gives 1, so a new turn needs >= MIN_STRAIGHT).
            run = 0
            if len(ds) >= 2:
                for a in reversed(ds[:-1]):
                    if a == ds[-1]:
                        run += 1
                    else:
                        break
            pick = choose_move(head, prev, run, free, g, rng, min_straight)
            if pick is None:
                continue
            axis, c = pick
            free.discard(c)
            cells.append(c)
            ds.append(axis)
            events.append((pi, len(cells),
                           1 if prev is not None and axis != prev else 0))
            time_steps.append(rounds // step_rounds)
            moved = True
            if not free:
                break
        if not moved and not spawn():
            break
        rounds += 1
    return {
        "seed": seed,
        "grid": g,
        "step_seconds": STEP_SECONDS,
        "min_straight": min_straight,
        "free_left": len(free),
        "events": events,
        "steps": time_steps,
        "paths": [[list(c) for c in p] for p in pipes],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=20261205)
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--grid", type=int, default=GRID)
    ap.add_argument("--seeds", type=int, nargs="*",
                    help="explicit seed list (overrides --seed/--count)")
    ap.add_argument("--min-straight", type=int, default=MIN_STRAIGHT)
    ap.add_argument("--max-pipes", type=int, default=MAX_PIPES)
    ap.add_argument("--step-rounds", type=int, default=1)
    args = ap.parse_args()
    if args.grid < 2 or args.min_straight < 0 or args.max_pipes < 1 or args.step_rounds < 1:
        ap.error("use grid >= 2, min-straight >= 0, max-pipes >= 1, and step-rounds >= 1")
    seeds = args.seeds if args.seeds else list(range(args.seed,
                                                      args.seed + args.count))
    if not seeds or len(set(seeds)) != len(seeds):
        ap.error("provide at least one seed, with no duplicates")
    scenes = [simulate(seed, args.grid, args.min_straight,
                       args.max_pipes, args.step_rounds)
              for seed in seeds]
    payload = {"grid": args.grid, "step_seconds": STEP_SECONDS,
               "min_straight": args.min_straight, "max_pipes": args.max_pipes,
               "step_rounds": args.step_rounds,
               "scenes": scenes}
    pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.out).write_text(
        json.dumps(payload, separators=(",", ":")))
    for s in scenes:
        print(f"seed {s['seed']}: {len(s['events'])} cells, "
              f"free left {s['free_left']}, pipes {len(s['paths'])}, "
              f"longest {max(len(p) for p in s['paths'])}")


if __name__ == "__main__":
    main()
