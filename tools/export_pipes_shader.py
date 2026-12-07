# SPDX-License-Identifier: GPL-3.0-only
"""Generate a self-contained PaperToy shader from one standalone Pipes scene."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import tempfile

from fidelity.generated_replay import build_events_from_config
from fidelity.generator import DIRECTIONS
from fidelity.replay import to_world
from fidelity.shader_tiles import build_tile_table


BODY = Path(__file__).resolve().parents[1] / "fidelity" / "seeded_wallpaper.glsl"
COLUMNS, ROWS, X_EXTENT = 64, 32, 2.5
FPS, HOLD, DISSOLVE, BLANK = 50, 0.25, 1.65, 0.10
MAX_PIECES = 4096
MAX_TILE_IDS = 65536
MAX_SOURCE_BYTES = 1_048_576  # Installed PaperToy validation/preview input limit.
TABLE_PAGE = 256  # Avoid large constructors and dynamic indexing on desktop drivers.
SHAPES = {"straight": 0, "elbow": 1, "round_cap": 2}


@dataclass(frozen=True)
class PackedPiece:
    words: tuple[int, int, int, int]
    bounds: tuple[tuple[float, ...], tuple[float, ...]]


def _fixed(value, scale, minimum, maximum, name):
    result = round(value * scale)
    if not minimum <= result <= maximum:
        raise ValueError(f"{name} cannot be encoded: {value}")
    return result


def pack_piece(event, palette_index):
    """Pack one generated piece and bound the actual quantized geometry."""
    shape = SHAPES[event["shape"]]
    origin = tuple(_fixed(v, 8, -512, 511, "position") for v in event["origin"])
    if any(abs(a / 8 - b) > 0.001 for a, b in zip(origin, event["origin"])):
        raise ValueError("piece is not on the supported fixed-point lattice")
    origin_word = sum((v + 512) << (10 * axis) for axis, v in enumerate(origin))
    decoded = tuple(v / 8 for v in origin)
    forward, up = tuple(event["forward"]), tuple(event["up"])
    frame = _fixed(event["frame"], 1, 0, 65535, "activation frame")
    if not 0 <= palette_index <= 255:
        raise ValueError("palette has too many colours")
    meta = (DIRECTIONS.index(forward) | (DIRECTIONS.index(up) << 3)
            | (shape << 6) | (palette_index << 8) | (frame << 16))
    radius = _fixed(event["radius"], 1024, 1, 65535, "radius")
    span = _fixed(event["span"], 1024, 1, 65535, "span")
    # Both cardinal projections of the elbow centerline are monotonic, so
    # the endpoint AABB plus the radial padding covers every intermediate ring.
    extent = span / 1024
    if shape == 2 and radius != span:
        raise ValueError("only spherical start caps are supported")
    local_end = ((0.0, 0.0, extent) if shape == 0 else
                 (extent, 0.0, extent) if shape == 1 else (0.0, 0.0, 0.0))
    end = to_world(decoded, forward, up, local_end)
    padding = radius / 1024 + 0.002
    box = (tuple(min(a, b) - padding for a, b in zip(decoded, end)),
           tuple(max(a, b) + padding for a, b in zip(decoded, end)))
    return PackedPiece((origin_word, meta, radius | (span << 16), 0), box)


def _array(element, name, values):
    return f"const {element} {name}[{len(values)}] = {element}[{len(values)}](\n" + \
        ",\n".join(f"    {value}" for value in values) + "\n);"


def _vec4(words):
    return "uvec4(" + ", ".join(f"0x{word:08x}u" for word in words) + ")"


def _chunks(values):
    values = tuple(values)
    return [(values[i:i + 4] + (0, 0, 0, 0))[:4]
            for i in range(0, max(len(values), 1), 4)]


def _paged_tables(name, function, values):
    """Expose a bounded lookup instead of a giant dynamically indexed array."""
    pages = [values[i:i + TABLE_PAGE] for i in range(0, len(values), TABLE_PAGE)]
    tables = [
        _array("uvec4", f"{name}_{i}", list(map(_vec4, page)))
        for i, page in enumerate(pages)
    ]
    tables += [
        f"uvec4 {function}(uint key) {{\n"
        "    int offset = int(key & 255u);\n"
        "    switch (int(key >> 8u)) {\n" +
        "".join(f"    case {i}: return {name}_{i}[offset];\n" for i in range(len(pages))) +
        "    default: return uvec4(0u);\n"
        "    }\n}"
    ]
    return tables


def _paired_ids(indices):
    return [indices[i] | ((indices[i + 1] if i + 1 < len(indices) else 0) << 16)
            for i in range(0, len(indices), 2)]


def build_shader(seed=20261206, *, mode="single"):
    events = build_events_from_config(
        {"seed": seed, "mode": mode, "scenes": 1, "shuffle_palette": True})
    if not 0 < len(events) <= MAX_PIECES or any(e["kind"] != "piece" for e in events):
        raise ValueError("shader needs one nonempty scene within the piece budget")
    palette = list(dict.fromkeys(tuple(event["rgb"]) for event in events))
    pieces = [pack_piece(event, palette.index(tuple(event["rgb"]))) for event in events]
    offsets, indices = build_tile_table(
        [piece.bounds for piece in pieces], columns=COLUMNS, rows=ROWS,
        x_extent=X_EXTENT)
    if len(indices) > MAX_TILE_IDS:
        raise ValueError("projected scene exceeds the shader tile budget")
    last_frame = events[-1]["frame"]
    max_candidates = max(b - a for a, b in zip(offsets, offsets[1:]))
    constants = [
        "// SPDX-License-Identifier: GPL-3.0-only",
        f"// Seeded 3D Pipes preview: seed {seed}, mode {mode}.",
        "// Generated by python3 -m tools.export_pipes_shader.",
        "// One layout is baked in; PaperToy needs only this file.",
        f"// {len(pieces)} pieces, up to {max_candidates} candidates per tile.",
        f"const int PIPE_COLUMNS = {COLUMNS};",
        f"const int PIPE_ROWS = {ROWS};",
        f"const int PIPE_LAST_FRAME = {last_frame};",
        f"const float PIPE_X_EXTENT = {X_EXTENT};",
        f"const float PIPE_FPS = {float(FPS)};",
        f"const float PIPE_HOLD_SECONDS = {HOLD};",
        f"const float PIPE_DISSOLVE_SECONDS = {DISSOLVE};",
        f"const float PIPE_BLANK_SECONDS = {BLANK};",
        f"const uint PIPE_TILE_ID_COUNT = {len(indices)}u;",
        _array("vec3", "PIPE_COLORS", [
            "vec3(" + ", ".join(map(str, color)) + ")" for color in palette]),
        *_paged_tables("PIPE_PIECES", "pipeReadPiece", [piece.words for piece in pieces]),
        *_paged_tables("PIPE_TILE_OFFSETS", "pipeOffsetBlock", _chunks(offsets)),
        *_paged_tables("PIPE_TILE_IDS", "pipeIDBlock", _chunks(_paired_ids(indices))),
        "uint pipeReadOffset(uint key) { return pipeOffsetBlock(key >> 2u)[int(key & 3u)]; }",
        "uint pipeReadTileID(uint key) {\n"
        "    uint word = pipeIDBlock(key >> 3u)[int((key >> 1u) & 3u)];\n"
        "    return (word >> ((key & 1u) * 16u)) & 65535u;\n"
        "}",
    ]
    source = "\n\n".join(constants) + "\n\n" + BODY.read_text(encoding="utf-8")
    if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError("generated source exceeds PaperToy's validation input limit")
    return source, {"pieces": len(pieces), "last_frame": last_frame,
                    "tile_entries": len(indices), "max_tile_candidates": max_candidates}


def export(path, *, seed=20261206, mode="single"):
    target = Path(path)
    if target.suffix != ".glsl":
        raise ValueError("output must have a .glsl extension")
    if os.path.lexists(target):
        raise FileExistsError(f"refusing to overwrite {target}")
    source, info = build_shader(seed, mode=mode)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Publish a complete file, without ever replacing another generator's
    # result if they ask for the same name at the same time.
    with tempfile.TemporaryDirectory(prefix=".pipes-shader-", dir=target.parent) as staging:
        temporary = Path(staging) / "wallpaper.glsl"
        temporary.write_text(source, encoding="utf-8")
        os.link(temporary, target)
    return info


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="a new .glsl file")
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--mode", choices=("single", "multiple"), default="single")
    args = parser.parse_args(argv)
    try:
        info = export(args.output, seed=args.seed, mode=args.mode)
    except (OSError, TypeError, ValueError) as error:
        parser.exit(1, f"export_pipes_shader: {error}\n")
    print(f"{args.output}: {info['pieces']} pieces, "
          f"up to {info['max_tile_candidates']} candidates per tile")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
