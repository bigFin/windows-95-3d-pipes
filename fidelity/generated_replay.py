# SPDX-License-Identifier: GPL-3.0-only
"""Bridge :class:`fidelity.generator.Generator` scenes to replay events.

This module is glue, not a new model. It takes the integer lattice scenes the
generator already produces (one :class:`fidelity.generator.Scene` at a time,
whose ``config.size`` is a ``(nx, ny, nz)`` node count and whose routes are
ordered integer ``Route.nodes``) and expands them into the ``"piece"`` and
``"clear"`` events :mod:`fidelity.replay` already validates. The public shader
is untouched; ``render_replay.py`` and the replay contract stay the consumers.

What it guarantees
------------------
* **Append-only visible growth.** With the default cadence each growth step
  adds one visible link (its straight, plus an elbow when it turns). Caps mark
  route starts, and a ``"clear"`` can empty the screen before the next scene.
  A caller may set a smaller ``frames`` to grow faster, but previously visible
  pieces stay in order and never vanish except at a whole-scene clear.
* **World endpoints stay where the lattice put them.** A straight's ends are
  trimmed only when an elbow is actually there. Two neighbouring links are
  drawn as separate one-link pieces (never merged into one long run), so the
  trim happens exactly where the route turns.
* **Determinism.** The same inputs give the same JSON. A new scene appends a
  ``"clear"`` and rebuilds from zero, so a reset never carries geometry
  forward.

Documented, deliberately simple choices (not measured against Windows)
---------------------------------------------------------------------
* **Geometry follows the Wine replay estimates.** The preview uses a radius
  of 1, a bend radius just above 1, and a fitted start-ball radius around
  1.53. Its flat palette and frame cadence are provisional. It does not
  read a capture or claim an exact match.
* **World placement.** Every 0-based lattice axis ``x`` is centred by
  subtracting ``(size - 1) / 2`` and then multiplied by ``SPACING``, so the
  default ``(15, 11, 15)`` box spans ``X, Z = -49..49`` and ``Y = -35..35``;
  the origin lands on a node only when that axis has an odd node count.
* **Cadence.** By default a scene grows over as many frame steps as it has
  links in total. Single starts each route after the preceding route stops.
  Multiple starts and extends routes in the order recorded by the generator.
  This is an approximation, not a claim about the original timing or schedule.
* **Palette order.** By default route ``i`` of every scene takes
  ``colors[i % len(colors)]``. Opt-in ``shuffle_palette=True`` permutes the
  caller's palette once per scene from a separate seeded generator, so the
  same route index can change colour between scenes. That is an approximation
  for the observable changing scene colour, not a recovery of the original
  colour order, and it never changes geometry, frames or the generator.

Only :func:`write_replay` touches the filesystem, and it refuses to overwrite.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import json
import math
import random
from pathlib import Path
from typing import Any

from fidelity import generator as _generator
from fidelity.replay import _validate_events

__all__ = [
    "DEFAULT_COLORS",
    "DEFAULT_RADIUS",
    "PALETTE_DOMAIN",
    "SPACING",
    "assert_append_only",
    "build_events",
    "build_events_from_config",
    "main",
    "palette_seed",
    "route_pieces",
    "write_replay",
]

AXES = (0, 1, 2)

# One lattice unit in world space. The default size box (15, 11, 15) spans
# X, Z = -49..49 and Y = -35..35 at this spacing, matching the observed box
# extents recorded by the generator's LatticeConfig docstring.
SPACING = 7.0

# Domain tag for the opt-in palette shuffle RNG. It keeps the shuffle stream
# apart from the generator's own scene stream, which is keyed only by
# ``(seed, scene number)``; the byte string names the domain explicitly so a
# future change to either stream cannot silently alias the other.
PALETTE_DOMAIN = b"fidelity.generated_replay.palette/v1"

# Checkpoint estimates; the tiny bend epsilon keeps the non-tangent mesh valid.
DEFAULT_RADIUS = 1.0
DEFAULT_BEND = 1.00001
DEFAULT_CAP = 1.530734
DEFAULT_COLORS = (
    (0.86, 0.86, 0.90),
    (0.20, 0.55, 0.95),
    (0.95, 0.35, 0.30),
    (0.30, 0.80, 0.40),
    (0.98, 0.80, 0.10),
    (0.75, 0.35, 0.90),
)


# --- validators ------------------------------------------------------------

def _number(name: str, value: Any, *, positive: bool = True) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if positive and result <= 0.0:
        raise ValueError(f"{name} must be positive, got {value!r}")
    return result


def _count(name: str, value: Any, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    return value


def _colors(colors: Any) -> tuple:
    if isinstance(colors, (str, bytes)) or not isinstance(colors, (list, tuple)):
        raise TypeError(
            f"colors must be a sequence of rgb triples, got {type(colors).__name__}"
        )
    if not colors:
        raise ValueError("colors must have at least one rgb triple")
    checked = []
    for index, entry in enumerate(colors):
        if isinstance(entry, (str, bytes)) or not isinstance(entry, (list, tuple)):
            raise TypeError(f"colors[{index}] must be an rgb triple")
        if len(entry) != 3:
            raise ValueError(f"colors[{index}] must have 3 channels, got {len(entry)}")
        channels = tuple(
            _number(f"colors[{index}][{channel}]", value, positive=False)
            for channel, value in enumerate(entry)
        )
        if not all(0.0 <= value <= 1.0 for value in channels):
            raise ValueError(
                f"colors[{index}] channels must be in [0, 1], got "
                f"{list(channels)!r}"
            )
        checked.append(channels)
    return tuple(checked)


def _options(radius, bend_radius, cap_radius, colors, spacing) -> tuple:
    tube = _number("radius", radius)
    bend = _number("bend_radius", bend_radius)
    if tube >= bend:
        raise ValueError(
            f"radius ({radius!r}) must be smaller than bend_radius "
            f"({bend_radius!r})"
        )
    cap = _number("cap_radius", cap_radius)
    if cap <= tube:
        raise ValueError(
            f"cap_radius ({cap_radius!r}) must be larger than radius "
            f"({radius!r}) so the cap sits on the tube end"
        )
    step = _number("spacing", spacing)
    if 2.0 * bend > step:
        # Two corners one link apart must share at most the link, so the two
        # trims may meet (bend == spacing / 2) but never overlap. A bent link
        # whose trims exactly fill it is a zero-length straight, which
        # :func:`route_pieces` rejects rather than emitting a negative span.
        raise ValueError(
            f"bend_radius ({bend_radius!r}) must be no more than half the "
            f"spacing ({spacing!r}) so neighbouring elbows cannot overlap"
        )
    return tube, bend, cap, _colors(colors), step


# --- lattice to world ------------------------------------------------------

def _world(node: Sequence[int], size: Sequence[int], spacing: float) -> tuple:
    """Centre one 0-based lattice node on the origin and scale by ``spacing``."""
    return tuple(
        (float(node[axis]) - (size[axis] - 1) / 2.0) * spacing for axis in AXES
    )


def _unit_step(a: tuple, b: tuple) -> tuple:
    """Return the signed unit axis from integer node ``a`` to ``b``."""
    delta = [b[axis] - a[axis] for axis in AXES]
    if any(value not in (-1, 0, 1) for value in delta):
        raise ValueError(f"step {list(a)!r} -> {list(b)!r} is not one lattice link")
    if sum(1 for value in delta if value != 0) != 1:
        raise ValueError(f"step {list(a)!r} -> {list(b)!r} is not a cardinal move")
    return tuple(float(value) for value in delta)


def _perpendicular(forward: tuple) -> tuple:
    """First unit axis not used by ``forward`` (the route compiler's rule)."""
    for axis in AXES:
        if forward[axis] == 0.0:
            return tuple(1.0 if index == axis else 0.0 for index in AXES)
    raise ValueError(f"not an axis-aligned direction: {list(forward)!r}")


def _cross(a: tuple, b: tuple) -> tuple:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _from(point: tuple, direction: tuple, k: float) -> tuple:
    return tuple(point[axis] + direction[axis] * k for axis in AXES)


def _clean(vector: tuple) -> tuple:
    return tuple(0.0 if abs(component) < 1e-12 else float(component)
                 for component in vector)


# --- route to pieces -------------------------------------------------------

def route_pieces(
    route: Any,
    size: Sequence[int],
    *,
    radius: float = DEFAULT_RADIUS,
    bend_radius: float = DEFAULT_BEND,
    cap_radius: float = DEFAULT_CAP,
    rgb: Sequence[float] = DEFAULT_COLORS[0],
    spacing: float = SPACING,
) -> list:
    """Expand one generator route into ordered, un-framed replay pieces.

    ``route`` is a :class:`fidelity.generator.Route` (anything with integer
    ``nodes``); ``size`` is the scene's ``config.size``. The result is a list
    of piece dicts with ``kind="piece"`` but no ``frame``, in draw order:
    a leading ``round_cap`` (unless the route has no link at all), then each
    link as a ``straight`` followed by an ``elbow`` when it turns.

    A straight keeps its full length at an open end and is trimmed one bend
    radius wherever an elbow sits, so the pieces line up with
    :func:`fidelity.route.pipe_pieces`. Trimming is decided per link, which is
    why the result emits one piece per link instead of merged runs.
    """
    pieces, _ = _route_pieces_and_links(
        route, size, radius=radius, bend_radius=bend_radius,
        cap_radius=cap_radius, rgb=rgb, spacing=spacing)
    return pieces


def _route_pieces_and_links(route: Any, size: Sequence[int], *, radius: float,
                            bend_radius: float, cap_radius: float,
                            rgb: Sequence[float],
                            spacing: float) -> tuple:
    """Return ``(pieces, boundaries)`` for one route.

    ``boundaries[i]`` is the number of pieces emitted after link ``i`` (not
    counting the leading cap), so ``boundaries[0]`` is that link's piece count
    and ``boundaries[-1]`` equals ``len(pieces) - cap_count``. Validation and
    geometry are shared with :func:`route_pieces`.
    """
    tube, bend, cap, colour, step = _options(
        radius, bend_radius, cap_radius, (rgb,), spacing)
    colour = colour[0]

    nodes = [tuple(_count("node coordinate", component, minimum=0) for component in node)
             for node in route.nodes]
    if not nodes:
        raise ValueError("route has no nodes")
    size = tuple(_count("lattice axis", face, minimum=1) for face in size)
    if len(size) != 3 or any(face < 1 for face in size):
        raise ValueError(f"size must be three positive counts, got {size!r}")
    for node in nodes:
        if len(node) != 3 or any(not 0 <= node[axis] < size[axis] for axis in AXES):
            raise ValueError(f"node {list(node)!r} is outside size {list(size)!r}")

    world = [_world(node, size, step) for node in nodes]
    directions = [_unit_step(nodes[index], nodes[index + 1])
                  for index in range(len(nodes) - 1)]

    pieces: list = []
    if not directions:
        # A one-node route has no travel direction. Point the cap along +X so
        # the piece is still valid; nothing else can be drawn.
        pieces.append(_cap_piece(world[0], (1.0, 0.0, 0.0), cap, colour))
        return pieces, []

    pieces.append(_cap_piece(world[0], directions[0], cap, colour))
    boundaries: list = []
    drawn = 0
    count = len(directions)
    for index, direction in enumerate(directions):
        start = world[index]
        # A turn exists at a node only when the next link changes axis; a
        # collinear continuation is a straight run with no elbow to trim for.
        end_turn = index + 1 < count and directions[index + 1] != direction
        start_turn = index > 0 and directions[index - 1] != direction
        start_trim = bend if start_turn else 0.0
        end_trim = bend if end_turn else 0.0
        kept = step - start_trim - end_trim
        if kept < 0.0:
            raise ValueError(
                f"link {index} of {step!r} cannot keep trims of {start_trim!r} "
                f"and {end_trim!r}"
            )
        if kept > 0.0:
            pieces.append({
                "kind": "piece",
                "shape": "straight",
                "origin": _clean(_from(start, direction, start_trim)),
                "forward": direction,
                "up": _perpendicular(direction),
                "radius": tube,
                "span": float(kept),
                "rgb": colour,
            })
            drawn += 1
        # The corner at this link's end is drawn with the arriving link, so it
        # appears with that link's straight. When the trims exactly fill the
        # link (two neighbouring elbows meet at bend == spacing / 2) no
        # straight is emitted and the elbow alone draws the bend.
        if end_turn:
            corner = world[index + 1]
            pieces.append(_elbow_piece(corner, direction, directions[index + 1],
                                       tube, bend, colour))
            drawn += 1
        boundaries.append(drawn)
    return pieces, boundaries


def _elbow_piece(corner: tuple, incoming: tuple, outgoing: tuple,
                 radius: float, bend: float, colour: tuple) -> dict:
    """One 90 degree corner, framed exactly as :func:`fidelity.route` does.

    The elbow mesh turns local +Z onto local +X, so ``forward = incoming`` and
    ``up = incoming cross outgoing`` send local +X onto ``outgoing``. Its start
    cap plane is ``corner - bend * incoming`` and its end cap plane is
    ``corner + bend * outgoing``; the neighbouring straights are trimmed to the
    same planes.
    """
    up = _cross(incoming, outgoing)
    if sum(component * component for component in up) < 1.0:
        raise ValueError(
            f"elbow needs perpendicular directions, got {list(incoming)!r} and "
            f"{list(outgoing)!r}"
        )
    return {
        "kind": "piece",
        "shape": "elbow",
        "origin": _clean(_from(corner, incoming, -bend)),
        "forward": incoming,
        # Sign per component; a zero component must stay zero, not become -1.
        "up": tuple(
            1.0 if component > 0.0 else -1.0 if component < 0.0 else 0.0
            for component in up
        ),
        "radius": radius,
        "span": bend,
        "rgb": colour,
    }


def _cap_piece(node: tuple, forward: tuple, radius: float, colour: tuple) -> dict:
    """One spherical start cap; ``radius`` and ``span`` are both its radius."""
    return {
        "kind": "piece",
        "shape": "round_cap",
        "origin": _clean(node),
        "forward": forward,
        "up": _perpendicular(forward),
        "radius": radius,
        "span": radius,
        "rgb": colour,
    }


# --- route growth timeline -------------------------------------------------

def _route_plan(route: Any, size: tuple, tube: float, bend: float, cap: float,
                colour: tuple, step: float) -> dict:
    """Precompute one route's pieces and the piece count after each link.

    ``offsets[0]`` counts the cap alone; ``offsets[i]`` is the number of pieces
    visible once link ``i`` (1-based) has appeared, cap included. The last
    entry is the whole route. A bent link can be a straight plus an elbow, or
    (at ``bend == spacing / 2``) just an elbow when the trims fill the link.
    Growth only ever *adds* pieces.
    """
    pieces, boundaries = _route_pieces_and_links(
        route, size, radius=tube, bend_radius=bend, cap_radius=cap,
        rgb=colour, spacing=step)
    cap_visible = 1 if pieces and pieces[0]["shape"] == "round_cap" else 0
    # ``boundaries`` counts link pieces only, so adding the cap gives the total
    # pieces visible after each link; the pre-growth state is just the cap.
    offsets = [cap_visible] + [cap_visible + boundary for boundary in boundaries]
    return {
        "pieces": pieces,
        "offsets": offsets,
        "links": len(boundaries),
    }


def palette_seed(seed: int, number: int) -> str:
    """Return the explicit, stable RNG key for one scene's palette shuffle.

    ``random.Random`` accepts ``str``, ``bytes`` or ``bytearray`` and hashes
    it with SHA-512, so the key does not depend on a Python release's choice
    for integer ``random.seed(a)``. The leading domain tag separates this
    stream from the generator's own ``(seed, scene number)`` stream, and the
    decimal fields are unpadded and labelled, so ``(seed=1, number=23)`` and
    ``(seed=12, number=3)`` cannot collide.

    ``number`` is the scene number :meth:`fidelity.generator.Generator.scene`
    returns, so ``scene(0)``, ``scene(1)``, ... each get a distinct key even
    for the same generator seed, and a scene's palette never depends on how
    many scenes were built before it.
    """
    return f"{PALETTE_DOMAIN.decode('ascii')}:seed={int(seed)}:scene={int(number)}"


def _route_colours(colours: tuple, *, seed: int, number: int,
                   shuffle: bool) -> tuple:
    """Return the palette one scene assigns by route index.

    With ``shuffle`` false the caller's palette comes back untouched. With it
    true a fresh :class:`random.Random` keyed by :func:`palette_seed` builds
    one independent permutation at the scene's own length. Using
    ``random.shuffle`` on an index list rather than a private mixing function
    means the result depends only on the documented
    ``random.Random(seed).shuffle`` order, exactly as
    :func:`fidelity.generated_clear.tile_order` does.

    The false branch still takes ``seed`` and ``number`` so the signature
    stays one shape; a caller may pass any integers unknown to it because
    the permutation is not computed.
    """
    if not shuffle:
        return colours
    rng = random.Random(palette_seed(seed, number))
    order = list(range(len(colours)))
    rng.shuffle(order)
    return tuple(colours[index] for index in order)


def _scene_plans(scene: Any, tube: float, bend: float, cap: float,
                 colours: tuple, step: float, *, shuffle_palette: bool = False
                 ) -> list:
    if shuffle_palette:
        # Only the opt-in path needs the scene's seed and number, so a minimal
        # stand-in with just ``routes`` and ``config`` keeps working by default.
        palette = _route_colours(colours, seed=scene.seed, number=scene.number,
                                 shuffle=shuffle_palette)
    else:
        palette = colours
    size = tuple(scene.config.size)
    return [
        _route_plan(route, size, tube, bend, cap,
                    palette[route.index % len(palette)], step)
        for route in scene.routes
    ]


def _emit_scene(plans: list, start: int, steps: int):
    """Schedule all links in route order, with no cap for a future route."""
    total = sum(plan["links"] for plan in plans)
    ordinal = 0
    frame = start
    for index, plan in enumerate(plans):
        pieces, offsets = plan["pieces"], plan["offsets"]
        if index == 0 or not plan["links"]:
            cap_frame = frame
        else:
            cap_frame = start + ((ordinal + 1) * steps + total - 1) // total
        for piece in pieces[:offsets[0]]:
            yield _framed(piece, cap_frame)
        for lo, hi in zip(offsets, offsets[1:]):
            ordinal += 1
            frame = start + (ordinal * steps + total - 1) // total
            for piece in pieces[lo:hi]:
                yield _framed(piece, frame)


def _emit_growth(plans: list, growth: tuple, start: int, steps: int, total: int):
    """Project Multiple's growth ledger onto the scene-wide link clock."""
    ordinal = 0
    frame = start
    for route_index, progress in growth:
        plan = plans[route_index]
        pieces, offsets = plan["pieces"], plan["offsets"]
        if progress:
            ordinal += 1
            frame = start + (ordinal * steps + total - 1) // total
            lo, hi = offsets[progress - 1], offsets[progress]
        else:
            # Caps before any links share the opening frame. After that, a
            # start shares the next link's frame, or stays at the final link's
            # frame when only cap-only routes remain in the ledger.
            if 0 < ordinal < total:
                frame = start + ((ordinal + 1) * steps + total - 1) // total
            lo, hi = 0, offsets[0]
        for piece in pieces[lo:hi]:
            yield _framed(piece, frame)


# --- event assembly --------------------------------------------------------

def build_events(
    generator: _generator.Generator,
    *,
    scenes: int = 2,
    frames: int | None = None,
    spacing: float = SPACING,
    clear_between_scenes: bool = True,
    start_frame: int = 0,
    radius: float = DEFAULT_RADIUS,
    bend_radius: float = DEFAULT_BEND,
    cap_radius: float = DEFAULT_CAP,
    colors: Sequence[Sequence[float]] = DEFAULT_COLORS,
    shuffle_palette: bool = False,
) -> list:
    """Return replay events for ``scenes`` scenes of one generator.

    ``generator`` is a :class:`fidelity.generator.Generator`; each scene is
    rebuilt from the seed and scene number, so the same generator settings and
    replay options give the same events no matter what the generator's own
    counter was before the call. ``scenes`` is the number to emit; ``frames``
    sets each scene's synthetic growth steps (``None`` uses its total links).
    Multiple keeps ledger order even when updates share a frame.
    ``clear_between_scenes``
    inserts a ``"clear"`` frame before each scene after the first; ``start_frame``
    shifts every frame so a caller can append to a longer timeline.

    ``shuffle_palette`` defaults to false, which keeps the fixed
    ``colors[route.index % len(colors)]`` assignment and the default event
    bytes unchanged. When true, each scene permutes the caller's palette once,
    keyed by :func:`palette_seed` from the generator seed and that scene's
    number, and then uses the same route-index assignment on the permuted
    palette. Only ``rgb`` values can differ: geometry, frame numbers, the
    ``"clear"`` events and the generator's own routes are untouched. This is
    an approximation for an observable scene-to-scene colour change, not a
    recovered original colour order.

    Growth is append-only: each scene frame only adds pieces, and only a
    ``"clear"`` removes any. The result is validated with
    :func:`assert_append_only` before it is returned.
    """
    if not isinstance(generator, _generator.Generator):
        raise TypeError(
            f"generator must be a Generator, got {type(generator).__name__}"
        )
    scenes = _count("scenes", scenes, minimum=1)
    if frames is not None:
        frames = _count("frames", frames, minimum=1)
    start_frame = _count("start_frame", start_frame, minimum=0)
    if not isinstance(clear_between_scenes, bool):
        raise TypeError("clear_between_scenes must be a boolean")
    if not isinstance(shuffle_palette, bool):
        raise TypeError("shuffle_palette must be a boolean")
    tube, bend, cap, colours, step = _options(
        radius, bend_radius, cap_radius, colors, spacing)

    events: list = []
    frame = start_frame
    local = _generator.Generator(generator.seed, generator.config, generator.policy,
                                 mode=generator.mode)
    for number in range(scenes):
        built = local.scene()
        plans = _scene_plans(built, tube, bend, cap, colours, step,
                             shuffle_palette=shuffle_palette)
        total_links = sum(plan["links"] for plan in plans)
        steps = frames if frames is not None else max(total_links, 1)
        if number > 0 and clear_between_scenes:
            events.append({"frame": frame, "kind": "clear"})
            frame += 1
        growth = getattr(built, "growth", None)
        if growth is None:
            events.extend(_emit_scene(plans, frame, steps))
        else:
            events.extend(_emit_growth(plans, growth, frame, steps, total_links))
        frame += steps + 1
    assert_append_only(events)
    return events


def build_events_from_config(config: Mapping, **overrides: Any) -> list:
    """Build events from a JSON-style mapping like the CLI's input file.

    Accepted keys: ``seed`` (required), ``mode`` (``"single"`` by default or
    ``"multiple"``), ``size`` (three node counts),
    ``start_margin`` and ``max_pipes`` (lattice bounds), ``scenes``,
    ``frames``, ``spacing``, ``clear_between_scenes``, ``radius``,
    ``bend_radius``, ``cap_radius``, ``colors`` and ``shuffle_palette`` (a
    JSON boolean, false when absent). A ``policy`` key is not
    accepted, because the module always uses the generator's documented
    default turn policy; the parent may later expose a weighting knob without
    changing this bridge. ``overrides`` win over mapping values.
    """
    if not isinstance(config, Mapping):
        raise TypeError(f"config must be a mapping, got {type(config).__name__}")
    allowed = {
        "seed", "size", "scenes", "frames", "spacing", "clear_between_scenes",
        "radius", "bend_radius", "cap_radius", "colors", "start_margin",
        "max_pipes", "shuffle_palette", "mode",
    }
    extra = set(config) - allowed
    if extra:
        raise ValueError(f"unexpected config keys: {sorted(extra)}")
    if "seed" not in config:
        raise ValueError("config is missing 'seed'")

    lattice = _generator.LatticeConfig(
        size=config.get("size", (15, 11, 15)),
        start_margin=config.get("start_margin", 0),
        max_pipes=config.get("max_pipes", 5),
    )
    gen = _generator.Generator(config["seed"], config=lattice,
                               mode=config.get("mode", "single"))
    options = {
        "scenes": config.get("scenes", 2),
        "frames": config.get("frames"),
        "spacing": config.get("spacing", SPACING),
        "clear_between_scenes": config.get("clear_between_scenes", True),
        "radius": config.get("radius", DEFAULT_RADIUS),
        "bend_radius": config.get("bend_radius", DEFAULT_BEND),
        "cap_radius": config.get("cap_radius", DEFAULT_CAP),
        "colors": config.get("colors", DEFAULT_COLORS),
        "shuffle_palette": config.get("shuffle_palette", False),
    }
    options.update(overrides)
    return build_events(gen, **options)


# --- self-check ------------------------------------------------------------

def assert_append_only(events: Sequence[Mapping]) -> None:
    """The shared schema has only append and clear operations, in frame order."""
    _validate_events(events)


# --- output ----------------------------------------------------------------

def write_replay(events: Sequence[Mapping], path: str | Path) -> Path:
    """Write ``events`` as new replay JSON, refusing to overwrite ``path``."""
    target = Path(path)
    body = {"events": [_framed_like(event) for event in events]}
    text = json.dumps(body, separators=(",", ":"))
    try:
        with target.open("x", encoding="utf-8") as handle:
            handle.write(text)
    except FileExistsError as error:
        raise FileExistsError(
            f"refusing to overwrite existing file: {target}") from error
    return target


def _framed(piece: Mapping, frame: int) -> dict:
    """Copy one piece and attach its frame in the replay's field order."""
    return {
        "frame": frame,
        "kind": "piece",
        "shape": piece["shape"],
        "origin": list(piece["origin"]),
        "forward": list(piece["forward"]),
        "up": list(piece["up"]),
        "radius": float(piece["radius"]),
        "span": float(piece["span"]),
        "rgb": [float(channel) for channel in piece["rgb"]],
    }


def _framed_like(event: Mapping) -> dict:
    if event["kind"] == "clear":
        return {"frame": int(event["frame"]), "kind": "clear"}
    return _framed(event, int(event["frame"]))


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: read a JSON input file and write one new replay file."""
    parser = argparse.ArgumentParser(
        prog="fidelity.generated_replay",
        description="Emit replay JSON from the generator's scenes.",
    )
    parser.add_argument("config", type=Path,
                        help="JSON input with at least 'seed'")
    parser.add_argument("output", type=Path,
                        help="new replay JSON path; must not exist")
    args = parser.parse_args(argv)
    try:
        try:
            raw = json.loads(args.config.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"{args.config}: invalid JSON: {error}") from error
        events = build_events_from_config(raw)
        target = write_replay(events, args.output)
    except (OSError, TypeError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(f"{target}: {len(events)} events")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
