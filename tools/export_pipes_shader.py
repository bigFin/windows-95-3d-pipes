# SPDX-License-Identifier: GPL-3.0-only
"""Generate a self-contained PaperToy shader from seeded Pipes scenes."""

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
COLUMNS, ROWS, X_EXTENT = 32, 16, 2.5
FPS, HOLD, DISSOLVE, BLANK = 50, 0.25, 1.65, 0.10
DEFAULT_SCENES = 3
MAX_PIECES = 8192
MAX_TILE_BYTES = 65535  # Every offset, including the final sentinel, is 16 bits.
MAX_SOURCE_BYTES = 1_048_576  # Installed PaperToy validation/preview input limit.
TABLE_PAGE = 256  # Avoid large constructors and dynamic indexing on desktop drivers.
SHAPES = {"straight": 0, "elbow": 1, "round_cap": 2}


@dataclass(frozen=True)
class PackedPiece:
    words: tuple[int, int, int]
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
    return PackedPiece((origin_word, meta, radius | (span << 16)), box)


def _array(element, name, values):
    return f"const {element} {name}[{len(values)}] = {element}[{len(values)}](\n" + \
        ",\n".join(f"    {value}" for value in values) + "\n);"


def _vector(words):
    return f"uvec{len(words)}(" + ",".join(f"{word:#x}u" for word in words) + ")"


def _chunks(values):
    values = tuple(values)
    return [(values[i:i + 4] + (0, 0, 0, 0))[:4]
            for i in range(0, max(len(values), 1), 4)]


def _paged_tables(name, function, values):
    """Expose a bounded lookup instead of a giant dynamically indexed array."""
    pages = [values[i:i + TABLE_PAGE] for i in range(0, len(values), TABLE_PAGE)]
    element = f"uvec{len(values[0])}"
    tables = [
        _array(element, f"{name}_{i}", list(map(_vector, page)))
        for i, page in enumerate(pages)
    ]
    tables += [
        f"{element} {function}(uint key) {{\n"
        "    int offset = int(key & 255u);\n"
        "    switch (int(key >> 8u)) {\n" +
        "".join(f"    case {i}: return {name}_{i}[offset];\n" for i in range(len(pages))) +
        f"    default: return {element}(0u);\n"
        "    }\n}"
    ]
    return tables


def _pair_words(indices):
    return [indices[i] | ((indices[i + 1] if i + 1 < len(indices) else 0) << 16)
            for i in range(0, len(indices), 2)]


def _tile_stream(starts, ids, base, stream):
    """Encode increasing IDs as byte deltas; zero introduces a 16-bit delta."""
    offsets = []
    for first, end in zip(starts, starts[1:]):
        offsets.append(len(stream))
        previous = -1
        for index in ids[first:end]:
            index += base
            delta = index - previous
            if delta <= 255:
                stream.append(delta)
            else:
                stream.extend((0, delta & 255, delta >> 8))
            previous = index
    offsets.append(len(stream))
    return offsets


def _compact_pieces(pieces):
    sizes = list(dict.fromkeys(words[2] for words in pieces))
    if len(sizes) > 16 or any(words[1] >> 28 for words in pieces):
        raise ValueError("shader dimensions or activation frames exceed the piece format")
    words = [v for xyz, meta, size in pieces
             for v in (xyz, meta | (sizes.index(size) << 28))]
    return sizes, _chunks(words)


def _scene_pieces(events):
    scenes, start, previous = [[]], 0, -1
    for event in events:
        if event["frame"] < previous:
            raise ValueError("shader replay frames must be in draw order")
        previous = event["frame"]
        if event["kind"] == "clear":
            start = event["frame"] + 1
            scenes.append([])
        elif event["kind"] == "piece" and event["frame"] >= start:
            scenes[-1].append({**event, "frame": event["frame"] - start})
        else:
            raise ValueError("unexpected event in shader replay")
    if any(not scene for scene in scenes):
        raise ValueError("each shader scene needs at least one piece")
    return scenes


def _mode_data(seed, mode, scene_count):
    events = build_events_from_config(
        {"seed": seed, "mode": mode, "scenes": scene_count, "shuffle_palette": True})
    if sum(e["kind"] == "piece" for e in events) > MAX_PIECES:
        raise ValueError("generated layout exceeds the shader piece budget")
    palette = list(dict.fromkeys(tuple(e["rgb"]) for e in events if e["kind"] == "piece"))
    pieces, offsets, stream = [], [], bytearray()
    last_frames, ends = [], []
    elapsed = 0.0
    max_candidates = 0
    for scene in _scene_pieces(events):
        packed = [pack_piece(e, palette.index(tuple(e["rgb"]))) for e in scene]
        starts, ids = build_tile_table(
            [piece.bounds for piece in packed], columns=COLUMNS, rows=ROWS,
            x_extent=X_EXTENT)
        offsets.extend(_tile_stream(starts, ids, len(pieces), stream))
        if len(stream) > MAX_TILE_BYTES:
            raise ValueError("projected scenes exceed the shader tile byte budget")
        pieces.extend(piece.words for piece in packed)
        max_candidates = max(max_candidates, max(b - a for a, b in zip(starts, starts[1:])))
        last = scene[-1]["frame"]
        last_frames.append(last)
        elapsed += (last + 1) / FPS + HOLD + DISSOLVE + BLANK
        ends.append(elapsed)
    sizes, piece_blocks = _compact_pieces(pieces)
    tile_words = [int.from_bytes(stream[i:i + 4], "little")
                  for i in range(0, len(stream), 4)]
    data = [
        f"// {len(pieces)} pieces, up to {max_candidates} candidates per tile.",
        _array("int", "PIPE_LAST_FRAMES", list(map(str, last_frames))),
        _array("float", "PIPE_SCENE_ENDS", [f"{end:.6f}" for end in ends]),
        f"const uint PIPE_TILE_BYTE_COUNT = {len(stream)}u;",
        _array("uint", "PIPE_SIZES", [f"{size:#x}u" for size in sizes]),
        _array("vec3", "PIPE_COLORS", [
            "vec3(" + ", ".join(map(str, color)) + ")" for color in palette]),
        *_paged_tables("PIPE_PIECES", "pipePieceBlock", piece_blocks),
        *_paged_tables("PIPE_TILE_OFFSETS", "pipeOffsetBlock", _chunks(_pair_words(offsets))),
        *_paged_tables("PIPE_TILE_IDS", "pipeIDBlock", _chunks(tile_words)),
    ]
    return "\n\n".join(data), {"pieces": len(pieces), "last_frames": last_frames,
                               "scene_ends": ends, "tile_bytes": len(stream),
                               "max_tile_candidates": max_candidates}


def build_shader(seed=20261206, *, mode="single", scenes=DEFAULT_SCENES):
    if mode not in ("single", "multiple"):
        raise ValueError("mode must be single or multiple")
    if isinstance(scenes, bool) or not isinstance(scenes, int) or not 1 <= scenes <= 3:
        raise ValueError("scenes must be an integer from 1 to 3")
    single, single_info = _mode_data(seed, "single", scenes)
    multiple, multiple_info = _mode_data(seed, "multiple", scenes)
    constants = [
        "// SPDX-License-Identifier: GPL-3.0-only",
        f"// Seeded 3D Pipes: {scenes} layouts per mode, generated from seed {seed}.",
        "// Generated by python3 -m tools.export_pipes_shader.",
        "// Change 0 to 1 for Multiple, or 1 to 0 for Single.",
        f"#define PIPES_MULTIPLE {int(mode == 'multiple')}",
        f"const int PIPE_SCENES = {scenes};",
        f"const int PIPE_COLUMNS = {COLUMNS};",
        f"const int PIPE_ROWS = {ROWS};",
        "const int PIPE_TILE_STRIDE = PIPE_COLUMNS * PIPE_ROWS + 1;",
        f"const float PIPE_X_EXTENT = {X_EXTENT};",
        f"const float PIPE_FPS = {float(FPS)};",
        f"const float PIPE_HOLD_SECONDS = {HOLD};",
        f"const float PIPE_DISSOLVE_SECONDS = {DISSOLVE};",
        f"const float PIPE_BLANK_SECONDS = {BLANK};",
        "#if PIPES_MULTIPLE\n" + multiple + "\n#else\n" + single + "\n#endif",
        "uvec3 pipeReadPiece(uint id) {\n"
        "    uvec4 block = pipePieceBlock(id >> 1u);\n"
        "    uvec2 words = (id & 1u) == 0u ? block.xy : block.zw;\n"
        "    return uvec3(words.x, words.y & 0x0fffffffu, PIPE_SIZES[int(words.y >> 28u)]);\n"
        "}",
        "uint pipeReadOffset(uint key) {\n"
        "    uint word = pipeOffsetBlock(key >> 3u)[int((key >> 1u) & 3u)];\n"
        "    return (word >> ((key & 1u) * 16u)) & 65535u;\n"
        "}",
        "uint pipeReadTileByte(uint key) {\n"
        "    uint word = pipeIDBlock(key >> 4u)[int((key >> 2u) & 3u)];\n"
        "    return (word >> ((key & 3u) * 8u)) & 255u;\n"
        "}",
    ]
    source = "\n\n".join(constants) + "\n\n" + BODY.read_text(encoding="utf-8")
    if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError("generated source exceeds PaperToy's validation input limit")
    return source, {"single": single_info, "multiple": multiple_info, "scenes": scenes}


def export(path, *, seed=20261206, mode="single", scenes=DEFAULT_SCENES):
    target = Path(path)
    if target.suffix != ".glsl":
        raise ValueError("output must have a .glsl extension")
    if os.path.lexists(target):
        raise FileExistsError(f"refusing to overwrite {target}")
    source, info = build_shader(seed, mode=mode, scenes=scenes)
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
    parser.add_argument("--mode", choices=("single", "multiple"), default="single",
                        help="initial shader setting; both modes are embedded")
    parser.add_argument("--scenes", type=int, choices=range(1, 4), default=DEFAULT_SCENES,
                        help="number of layouts per mode (default: 3)")
    args = parser.parse_args(argv)
    try:
        info = export(args.output, seed=args.seed, mode=args.mode, scenes=args.scenes)
    except (OSError, TypeError, ValueError) as error:
        parser.exit(1, f"export_pipes_shader: {error}\n")
    print(f"{args.output}: {info['scenes']} layouts per mode; {args.mode} initially")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
