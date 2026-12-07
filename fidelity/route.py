# SPDX-License-Identifier: GPL-3.0-only
"""Turn an ordered, axis-aligned 3D polyline into replay pipe pieces.

This module is an independent, synthetic-only front end for the replay contract
in :mod:`fidelity.replay`. Given the node coordinates a caller already chose, it
returns the list of ``"piece"`` dictionaries that draw the same line:

* a straight run becomes one straight tube, and
* a right-angle corner becomes one elbow that joins the two straight runs
  tangent to tangent.

Nothing here reads traces, captures, or the original program, and nothing here
chooses where pipes go, so tests can build any polyline and check the pieces
without relying on host state.

Geometry and trimming
---------------------
At each corner the elbow's two cap planes sit one bend radius from the corner
node: at ``corner - bend * incoming`` and ``corner + bend * outgoing``. This
matches :func:`fidelity.mesh.elbow`, whose centreline starts on the flat plane
at local ``z = 0`` and ends on the flat plane at ``z = b``. The neighbouring
straight runs are trimmed back to those planes, so each run and its neighbouring
elbow share one cap plane with no overlap and no gap.

The elbow frame follows the replay conventions:

* ``forward = incoming`` and ``up = incoming cross outgoing``. The mesh turns
  from local +Z onto local +X, so local +Z must be the incoming travel and
  local +X (``up cross forward``) must be the outgoing travel. That fixes the
  frame exactly.
* ``origin`` is the start cap-plane centre ``corner - bend * incoming`` and
  ``span`` is the bend radius. Under this frame the mesh starts on the plane
  through ``origin`` normal to ``incoming`` and finishes on the plane through
  ``corner + bend * outgoing`` normal to ``outgoing``, exactly where the
  neighbouring straights are trimmed to.
* Straights use the first perpendicular axis for ``up``. The mesh's cap rings
  sit in the same planes as the neighbouring straight rings, but the elbow
  ring vertices are placed by the arc and do not line up with the straight's
  radial order. Both are uncapped tubes on one common circle, so the seam still
  closes.

A straight run keeps its full length on an open end. A run with a corner at both
ends must be longer than ``2 * bend_radius`` because the two join planes are that
far apart; a shorter run would make the elbows overlap. Consecutive duplicate
nodes are collapsed, and zero-length input, diagonal steps, immediate
backtracking, and invalid arguments are rejected.

The route ends are open: no end caps are drawn. ``start_cap_radius`` adds one
round cap centred on the first node, facing along the first link. A closed loop
that returns to its first node draws a ring of turns and leaves that one corner
open.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

_AXES = (0, 1, 2)
_TOLERANCE = 1e-9


# --- small validators ------------------------------------------------------

def _finite_number(name: str, value: Any) -> float:
    """Return ``value`` as a float, rejecting ``bool`` and non-numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _positive(name: str, value: Any, allow_zero: bool = False) -> float:
    """Return ``value`` as a finite scalar that is positive, or non-negative
    when ``allow_zero`` is set."""
    result = _finite_number(name, value)
    if allow_zero:
        if result < 0.0:
            raise ValueError(f"{name} must be non-negative, got {result!r}")
    elif result <= 0.0:
        raise ValueError(f"{name} must be positive, got {result!r}")
    return result


def _point(tag: str, value: Any) -> tuple:
    """Return one 3-component coordinate as a float tuple."""
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise TypeError(f"{tag} must be a list of 3 numbers, got {type(value).__name__}")
    if len(value) != 3:
        raise ValueError(f"{tag} must have 3 components, got {len(value)}")
    return tuple(_finite_number(f"{tag}[{i}]", item) for i, item in enumerate(value))


def _points(points: Any) -> list:
    """Return the validated node list with consecutive duplicates removed."""
    if isinstance(points, (str, bytes)):
        raise TypeError("points must be a list of 3-component coordinates, not text")
    try:
        raw = list(points)
    except TypeError as exc:
        raise TypeError("points must be a list of 3-component coordinates") from exc
    if len(raw) < 2:
        raise ValueError(f"points needs at least 2 nodes, got {len(raw)}")

    nodes: list = []
    for index, item in enumerate(raw):
        point = _point(f"points[{index}]", item)
        if not nodes or point != nodes[-1]:
            nodes.append(point)
    if len(nodes) < 2:
        raise ValueError("points collapses to a single node; the route has zero length")
    return nodes


def _rgb(rgb: Any) -> tuple:
    """Return an ``(r, g, b)`` tuple with every channel in ``[0, 1]``."""
    if isinstance(rgb, (str, bytes)) or not isinstance(rgb, (list, tuple)):
        raise TypeError(f"rgb must be a list of 3 channels, got {type(rgb).__name__}")
    if len(rgb) != 3:
        raise ValueError(f"rgb must have 3 channels, got {len(rgb)}")
    channels = tuple(_finite_number(f"rgb[{i}]", item) for i, item in enumerate(rgb))
    if not all(0.0 <= channel <= 1.0 for channel in channels):
        raise ValueError(f"rgb channels must be in [0, 1], got {list(channels)!r}")
    return channels


# --- vector helpers --------------------------------------------------------

def _sub(a: Sequence[float], b: Sequence[float]) -> tuple:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Sequence[float], b: Sequence[float]) -> tuple:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a: Sequence[float], k: float) -> tuple:
    return (a[0] * k, a[1] * k, a[2] * k)


def _cross(a: Sequence[float], b: Sequence[float]) -> tuple:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _clean(vector: Sequence[float]) -> tuple:
    """Normalise ``-0.0`` to ``0.0`` and drop sub-tolerance noise."""
    return tuple(0.0 if abs(component) < _TOLERANCE else float(component) for component in vector)


def _distance(a: Sequence[float], b: Sequence[float]) -> float:
    d = _sub(b, a)
    return math.sqrt(_dot(d, d))


def _cardinal(tag: str, vector: Sequence[float]) -> tuple:
    """Return ``vector`` as a signed unit axis, or raise for a diagonal step."""
    for axis in _AXES:
        component = vector[axis]
        if abs(component) >= _TOLERANCE:
            if any(abs(vector[other]) >= _TOLERANCE for other in _AXES if other != axis):
                raise ValueError(
                    f"{tag} is diagonal: {list(vector)!r}; every step must change exactly one axis"
                )
            sign = 1.0 if component > 0.0 else -1.0
            return tuple(sign if index == axis else 0.0 for index in _AXES)
    raise ValueError(f"{tag} has zero length; consecutive nodes must differ")


def _clean_number(value: float) -> float:
    """Return ``value`` with ``-0.0`` and sub-tolerance noise removed."""
    return 0.0 if abs(value) < _TOLERANCE else float(value)


def _perpendicular(tag: str, forward: Sequence[float]) -> tuple:
    """Return the first unit axis not used by ``forward`` as a perpendicular."""
    for axis in _AXES:
        if forward[axis] == 0.0:
            return tuple(1.0 if index == axis else 0.0 for index in _AXES)
    raise ValueError(f"{tag} is not an axis-aligned direction: {list(forward)!r}")


def _sign(component: float) -> float:
    """Return ``+1``, ``-1`` or ``0`` for one component already known to be an axis."""
    return 1.0 if component > 0.0 else -1.0 if component < 0.0 else 0.0


# --- route pieces ----------------------------------------------------------

def pipe_pieces(
    points: Any,
    *,
    radius: Any,
    bend_radius: Any,
    rgb: Any,
    start_cap_radius: Any = None,
) -> list:
    """Map an ordered axis-aligned polyline to replay ``"piece"`` dictionaries.

    Parameters
    ----------
    points:
        Ordered 3D node coordinates, each a 3-component list or tuple. Steps
        must be axis-aligned; consecutive duplicates are collapsed.
    radius:
        Positive tube radius, used for the straights, the elbows and any cap.
    bend_radius:
        Positive elbow centreline radius. It must be strictly greater than
        ``radius`` so the elbow wall does not fold through the bend centre;
        :func:`fidelity.mesh.elbow` enforces the same rule.
    rgb:
        ``[r, g, b]`` colour, each channel in ``[0, 1]``, used for every piece.
    start_cap_radius:
        ``None`` or zero for an open start; a positive value adds one round cap
        centred on the first node. It must be greater than ``radius`` so the
        cap sits on the tube end. The cap is spherical: its piece carries
        ``radius`` and ``span`` both equal to ``start_cap_radius``, while the
        straights and elbows keep the tube ``radius``.

    Returns
    -------
    list of dicts
        Each dict has ``kind="piece"`` plus ``shape``, ``origin``, ``forward``,
        ``up``, ``radius``, ``span`` and ``rgb``, ready for a caller that adds
        its own ``frame``. Shapes are ``"straight"``, ``"elbow"`` and, only when
        requested, a leading ``"round_cap"``.

    Raises
    ------
    TypeError
        For values of the wrong type: a non-sequence ``points``, a node that
        is not a 3-component sequence, or non-numeric numbers.
    ValueError
        For invalid numbers, colours or frames; zero-length or single-node
        input; diagonal steps; immediate backtracking; a straightened run too
        short to hold its two bend trims; or a route that draws nothing.
    """
    tube = _positive("radius", radius)
    bend = _positive("bend_radius", bend_radius)
    if tube >= bend:
        raise ValueError(
            f"radius ({radius!r}) must be smaller than bend_radius ({bend_radius!r}) "
            "so the elbow wall does not fold through the bend centre"
        )
    colour = _rgb(rgb)
    cap: float | None = None
    if start_cap_radius is not None:
        cap = _positive("start_cap_radius", start_cap_radius, allow_zero=True)
        if cap == 0.0:
            cap = None
        elif cap <= tube:
            raise ValueError(
                f"start_cap_radius ({start_cap_radius!r}) must be larger than radius "
                f"({radius!r}) for a cap on the tube end"
            )

    nodes = _points(points)
    runs = _run_plan(nodes, bend)

    pieces: list = []
    if cap is not None:
        pieces.append(_cap_piece(nodes[0], runs[0]["direction"], tube, cap, colour))
    for index, run in enumerate(runs):
        pieces.append(_straight_piece(run, tube, colour))
        if run["corner"] is not None:
            pieces.append(_elbow_piece(run["corner"], run["direction"], runs[index + 1]["direction"],
                                       tube, bend, colour))
    return pieces


def _run_plan(nodes: list, bend: float) -> list:
    """Group the polyline into straight runs joined by right-angle corners.

    Each run records its unit ``direction``, the span it keeps after the bend
    trims (``length``), its ``start`` point, and the type of join at its end:
    ``"open"`` for the last run or ``"elbow"`` with the corner node for the
    rest. Collinear links are folded into the run they continue.
    """
    directions: list = []
    lengths: list = []
    corners: list = []
    previous: tuple | None = None

    for index in range(len(nodes) - 1):
        tag = f"points[{index}] -> points[{index + 1}]"
        direction = _cardinal(tag, _sub(nodes[index + 1], nodes[index]))
        length = _distance(nodes[index], nodes[index + 1])
        if previous is not None:
            if _dot(previous, direction) < 0.0:
                raise ValueError(f"{tag} reverses the previous step; routes may not backtrack")
            if previous == direction:
                lengths[-1] += length
                continue
            corners.append(nodes[index])
        directions.append(direction)
        lengths.append(length)
        previous = direction

    if not directions:
        raise ValueError("points collapses to a single direction; the route has zero length")

    runs: list = []
    count = len(directions)
    for index, (direction, span) in enumerate(zip(directions, lengths)):
        start_trim = 0.0 if index == 0 else bend
        end_trim = 0.0 if index == count - 1 else bend
        kept = span - start_trim - end_trim
        if kept <= _TOLERANCE:
            raise ValueError(
                f"run {index} is {span!r} long and cannot hold bend trims of "
                f"{start_trim!r} and {end_trim!r}; space neighbouring corners at least "
                "twice the bend radius apart"
            )
        # A run starts at the first node, or one bend past the corner that
        # ends the run before it. ``corners`` has one entry per collapsed run
        # after the first, so index it by ``index - 1`` - not by the raw node
        # index, which only matches when every link is a separate run.
        if index == 0:
            start = nodes[0]
        else:
            start = _add(corners[index - 1], _scale(direction, bend))
        runs.append(
            {
                "direction": direction,
                "length": kept,
                "start": start,
                "corner": corners[index] if index < count - 1 else None,
            }
        )
    return runs


def _straight_piece(run: dict, tube: float, colour: tuple) -> dict:
    direction = run["direction"]
    return {
        "kind": "piece",
        "shape": "straight",
        "origin": _clean(run["start"]),
        "forward": direction,
        "up": _perpendicular("straight forward", direction),
        "radius": tube,
        "span": _clean_number(run["length"]),
        "rgb": colour,
    }


def _elbow_piece(corner, incoming, outgoing, tube, bend, colour) -> dict:
    """Build the frame for one 90 degree corner at ``corner``."""
    # The mesh turns from local +Z onto local +X, so the elbow frame must send
    # local +Z onto ``incoming`` and local +X onto ``outgoing``. The one frame
    # that does both for axis directions is ``forward = incoming`` and
    # ``up = incoming cross outgoing``; its local +X is then ``up cross
    # incoming`` = ``outgoing``. The arc centre sits on the local xz plane at
    # local ``(bend, 0, 0)``, so the start cap-plane centre is
    # ``corner - bend * incoming`` and the end cap-plane centre is
    # ``corner + bend * outgoing``.
    up = _cross(incoming, outgoing)
    if _dot(up, up) < 1.0:
        raise ValueError(f"elbow needs perpendicular directions, got {incoming!r} and {outgoing!r}")
    return {
        "kind": "piece",
        "shape": "elbow",
        "origin": _clean(_sub(corner, _scale(incoming, bend))),
        "forward": tuple(float(component) for component in incoming),
        "up": tuple(_sign(component) for component in up),
        "radius": tube,
        "span": float(bend),
        "rgb": colour,
    }


def _cap_piece(node, forward, tube: float, cap: float, colour: tuple) -> dict:
    # A cap radius is spherical, so it sets both the radial and the axial
    # extent. ``fidelity.mesh.round_cap`` scales x and y by ``radius`` and z by
    # ``span``, so equal values give a hemisphere of that radius; a cap radius
    # with the tube's radial value would draw an ellipsoid instead.
    return {
        "kind": "piece",
        "shape": "round_cap",
        "origin": node,
        "forward": forward,
        "up": _perpendicular("cap forward", forward),
        "radius": cap,
        "span": cap,
        "rgb": colour,
    }
