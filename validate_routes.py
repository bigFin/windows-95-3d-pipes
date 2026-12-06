# SPDX-License-Identifier: GPL-3.0-only
"""Replay route events independently; verify occupied cells, elbows, and seeds."""

import argparse
import json
import subprocess
import sys
import tempfile
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
DATA = ROOT / "out" / "routes.json"


def check_scene(scene, grid):
    errors = []
    paths = [list(map(tuple, path)) for path in scene["paths"]]
    min_straight = scene.get("min_straight", 2)
    seen = set()
    lengths = [0] * len(paths)
    directions = [None] * len(paths)
    runs = [0] * len(paths)

    def in_bounds(cell):
        return len(cell) == 3 and all(0 <= v < grid for v in cell)

    for index, (pid, ln, flag) in enumerate(scene["events"]):
        if not 0 <= pid < len(paths) or not 1 <= ln <= len(paths[pid]):
            return errors + [f"event {index} does not name a route cell"]
        if ln != lengths[pid] + 1:
            return errors + [f"event {index} skips or repeats a route cell"]
        cell = paths[pid][ln - 1]
        if not in_bounds(cell) or cell in seen:
            return errors + [f"event {index} has a reused or out-of-bounds cell: {cell}"]
        turn = False
        if ln > 1:
            head = paths[pid][ln - 2]
            direction = tuple(b - a for a, b in zip(head, cell))
            if sum(map(abs, direction)) != 1:
                return errors + [f"event {index} has a non-unit step: {head} -> {cell}"]
            prev = directions[pid]
            turn = prev is not None and direction != prev
            if turn and runs[pid] < min_straight:
                ahead = tuple(a + b for a, b in zip(head, prev))
                if in_bounds(ahead) and ahead not in seen:
                    errors.append(f"event {index} turns early with {ahead} still free")
            runs[pid] = runs[pid] + 1 if direction == prev else 0
            directions[pid] = direction
        if flag != int(turn):
            errors.append(f"event {index} elbow flag {flag} != {int(turn)}")
        seen.add(cell)
        lengths[pid] = ln

    if [len(p) for p in paths] != lengths:
        errors.append("final event lengths differ from route lengths")
    if len(seen) != grid ** 3 or scene.get("free_left", 0) != 0:
        errors.append(f"only {len(seen)} of {grid ** 3} cells occupied")
    return errors


def growth_stats(scene):
    """A start occupies a cell but does not draw a visible link."""
    events = scene["events"]
    visible = [i for i, (_, ln, _) in enumerate(events) if ln > 1]
    early_pipes = {pid for pid, ln, _ in events[:len(events) // 4] if ln > 1}
    return {"cells": len(events), "links": len(visible),
            "early_pipes": len(early_pipes),
            "longest_pipe": max((len(path) - 1 for path in scene["paths"]), default=0)}


def regenerate(gen, tmp, data):
    seeds = [str(s["seed"]) for s in data["scenes"]]
    subprocess.run([sys.executable, str(gen), "--out", str(tmp),
                    "--grid", str(data["grid"]),
                    "--min-straight", str(data["min_straight"]),
                    "--max-pipes", str(data["max_pipes"]),
                    "--step-rounds", str(data["step_rounds"]),
                    "--seeds", *seeds],
                   check=True, capture_output=True)
    return pathlib.Path(tmp).read_bytes()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(DATA),
                    help="routes JSON to check (default: out/routes.json)")
    ap.add_argument("--root", default=str(ROOT),
                    help="repo root holding src/gen_routes.py for the "
                         "regeneration check (default: this repo)")
    args = ap.parse_args()
    data_path = pathlib.Path(args.data)
    gen = pathlib.Path(args.root).resolve() / "src" / "gen_routes.py"
    data = json.loads(data_path.read_text())
    grid = data["grid"]
    errors = []
    for scene in data["scenes"]:
        errors += [f"seed {scene['seed']}: {e}"
                   for e in check_scene(scene, grid)]
    # Stable seeds: same input -> byte-identical file.
    with tempfile.TemporaryDirectory() as d:
        again = regenerate(gen, pathlib.Path(d) / "again.json", data)
    if again != data_path.read_bytes():
        errors.append("regenerating identical seeds changed the output")
    # Different seeds -> different scenes.
    if len({json.dumps(s["paths"]) for s in data["scenes"]}) != len(
            data["scenes"]):
        errors.append("two seeds produced the same scene")

    stats = [growth_stats(s) for s in data["scenes"]]
    for scene, st in zip(data["scenes"], stats):
        print(f"seed {scene['seed']}: {st['cells']} cells, {st['links']} links, "
              f"longest pipe {st['longest_pipe']}, "
              f"visible pipes after 25% of placements: {st['early_pipes']}, "
              f"pipes {len(scene['paths'])}")

    if errors:
        for e in errors:
            print("FAIL:", e)
        sys.exit(1)
    print("PASS: unit steps, unique cells, bounds, elbow flags, events, full fill, stable seeds")


if __name__ == "__main__":
    main()
