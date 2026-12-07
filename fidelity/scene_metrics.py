# SPDX-License-Identifier: GPL-3.0-only
"""Comparable shape metrics for one complete Single-mode lattice scene.

This is a pure measurement front end. Given the lattice size and the ordered
routes of a finished scene, :func:`measure_scene` returns one frozen
:class:`SceneMetrics` value. It reads nothing from disk, uses no randomness,
consults no clock, and does not know where a route came from, so the same
scene measured from the pure generator or from a decoded capture yields the
same numbers and two scenes can be compared on equal terms.

Input contract
--------------
* ``size`` is three positive integers: the node count on each axis. Node
  ``(x, y, z)`` is inside when ``0 <= x < size[0]`` and so on.
* ``routes`` is an ordered outer sequence of ordered node sequences. Each
  node is an iterable of exactly three integers. The generator's
  ``(x, y, z)`` tuples and the replay tool's ``[x, y, z]`` lists both work.
* Every route holds at least one node. Consecutive links change exactly one
  coordinate by exactly one, so the route is cardinal and never self-repeats.
  A route may revisit no node, and no two routes may share a node; every node
  is visited at most once per scene.
* Routes are applied oldest first. For each route, every node it will use is
  placed before its stops are read, so a tip is never judged blocked just
  because its own later nodes have not been drawn yet. A later route has not
  arrived at that moment and never changes an earlier route's numbers.

What is measured
----------------
``route_count`` and ``link_count`` count routes and their total links (a
route of ``n`` nodes has ``n - 1`` links). ``route_lengths`` keeps one entry
per route in route order. ``occupied_fraction`` is the distinct occupied
nodes divided by the lattice cell count.

``first_route_share`` is the links of route 0 divided by all links. It is
``None`` when the scene has no links (every route is one node), because the
share of an empty total is undefined. ``first_route_share_nodes`` gives the
same idea in nodes instead of links, so it stays defined for a one-node
first route.

``boundary_fraction`` counts distinct occupied nodes that touch at least one
face of the box, divided by the number of distinct occupied nodes. A scene
with no routes has nothing occupied, and the fraction is then ``None`` rather
than a division by zero.

``blocked_tips`` counts routes whose final node has no free in-box cardinal
neighbour once that route is placed. That includes the route's own nodes, so
a stopped route's tip sees its full body, and excludes every later route, so
a tip is never judged blocked just because a later route would sit beside it.
The check uses a single cardinal step from the tip, so an occupied diagonal
neighbour does not block it. A one-node route whose start is boxed in counts
as blocked; a route that could have continued but stopped anyway does not.

``conditional_turn`` is measured per link, for every route, for each link
after the first. The head is the node the link leaves from and the running
incoming direction is the direction of the last link taken. The previous
node is a revisit and is always excluded. The route's later nodes do not
exist yet, so the other legal alternatives are the free in-box cardinal
neighbours, checked against a walker that has placed the earlier routes and
this route up to and including the head. If only straight or only turning is
possible, the step is not counted. The heading still updates to the actual
step after every move.

The remaining heads are *free choices*, and the sample keeps those where a
continuation and at least one perpendicular alternative were both legal
before the step. That is the "both straight and a perpendicular alternative
were legal" condition. ``conditional_turn_numerator`` counts those sampled
choices whose link is perpendicular to the running direction, and
``conditional_turn_denominator`` counts all of them. ``conditional_turn`` is
their ratio, and ``None`` when the denominator is zero. A one-node route has
no incoming direction and enters no sample.

This rate describes the scene under these occupancy rules; it does not
identify how the original chooses between the available moves.

Nothing here claims to reproduce Windows. The metrics exist so a synthetic
scene and a decoded scene can be compared on the same definitions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "AXES",
    "DIRECTIONS",
    "Node",
    "SceneMetrics",
    "measure_scene",
]

AXES = (0, 1, 2)

# The six unit directions, in one stable order. Only test membership and
# neighbours use it; a direction's identity comes from its components.
DIRECTIONS = (
    (1, 0, 0), (-1, 0, 0),
    (0, 1, 0), (0, -1, 0),
    (0, 0, 1), (0, 0, -1),
)

Node = tuple


# --- results ---------------------------------------------------------------

@dataclass(frozen=True)
class SceneMetrics:
    """One complete scene's shape metrics, documented in the module docstring.

    Fractions are floats in ``[0, 1]``. ``conditional_turn`` and
    ``first_route_share`` are ``None`` exactly when their denominator is zero,
    and the matching ``*_numerator``/``*_denominator`` fields then make that
    explicit for a reader who needs the raw counts.
    """

    route_count: int
    link_count: int
    route_lengths: tuple
    occupied_nodes: int
    cells: int
    occupied_fraction: float
    first_route_share: float | None
    first_route_share_nodes: float | None
    boundary_nodes: int
    boundary_fraction: float | None
    blocked_tips: int
    conditional_turn_numerator: int
    conditional_turn_denominator: int
    conditional_turn: float | None

    def as_dict(self) -> dict:
        """Return the metrics as a plain dict for reports and JSON output."""
        return {
            "route_count": self.route_count,
            "link_count": self.link_count,
            "route_lengths": list(self.route_lengths),
            "occupied_nodes": self.occupied_nodes,
            "cells": self.cells,
            "occupied_fraction": self.occupied_fraction,
            "first_route_share": self.first_route_share,
            "first_route_share_nodes": self.first_route_share_nodes,
            "boundary_nodes": self.boundary_nodes,
            "boundary_fraction": self.boundary_fraction,
            "blocked_tips": self.blocked_tips,
            "conditional_turn_numerator": self.conditional_turn_numerator,
            "conditional_turn_denominator": self.conditional_turn_denominator,
            "conditional_turn": self.conditional_turn,
        }


# --- validators ------------------------------------------------------------

def _integer(name: str, value, *, minimum: int | None) -> int:
    """Return ``value`` as a plain int, rejecting ``bool`` and text digits."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    return value


def _sizes(size) -> tuple:
    """Return the three positive axis counts, rejecting anything else."""
    if isinstance(size, (str, bytes)) or not isinstance(size, Sequence):
        raise TypeError(
            f"size must be a sequence of 3 integers, got {type(size).__name__}"
        )
    if len(size) != 3:
        raise ValueError(f"size needs 3 entries, got {len(size)}")
    return tuple(_integer(f"size[{axis}]", value, minimum=1)
                 for axis, value in enumerate(size))


def _ordered(tag: str, value) -> list:
    """Materialise ``value`` as a list, refusing text as a node iterable."""
    if isinstance(value, (str, bytes)):
        raise TypeError(f"{tag} must be a sequence of nodes, not text")
    try:
        return list(value)
    except TypeError as exc:
        raise TypeError(f"{tag} must be a sequence of nodes") from exc


def _node(tag: str, raw, size: tuple) -> tuple:
    """Return one integer lattice node, rejecting bad types, bounds, and text."""
    if isinstance(raw, (str, bytes)):
        raise TypeError(f"{tag} must be a node of 3 integers, not text")
    try:
        values = list(raw)
    except TypeError as exc:
        raise TypeError(f"{tag} must be a node of 3 integers") from exc
    if len(values) != 3:
        raise ValueError(f"{tag} must have 3 coordinates, got {len(values)}")
    node = tuple(_integer(f"{tag}[{axis}]", value, minimum=None)
                 for axis, value in enumerate(values))
    for axis in AXES:
        if not 0 <= node[axis] < size[axis]:
            raise ValueError(
                f"{tag} {list(node)!r} is outside the lattice {list(size)!r}; "
                f"coordinate {axis} must be in [0, {size[axis] - 1}]"
            )
    return node


def _routes(routes, size: tuple) -> list:
    """Validate every route and return them as tuples of int nodes.

    Checks node types and bounds, one-node minimum, cardinal unit steps,
    per-route revisits, and scene-wide uniqueness, with a message that names
    the route and link responsible.
    """
    outer = _ordered("routes", routes)
    seen: dict = {}
    result: list = []
    for index, raw_route in enumerate(outer):
        try:
            raw_nodes = list(raw_route)
        except TypeError as exc:
            raise TypeError(
                f"routes[{index}] must be a sequence of nodes"
            ) from exc
        nodes = [_node(f"routes[{index}][{position}]", raw, size)
                 for position, raw in enumerate(raw_nodes)]
        if not nodes:
            raise ValueError(f"routes[{index}] is empty; a route needs one node")
        for position, node in enumerate(nodes):
            here = f"routes[{index}][{position}]"
            if node in seen:
                first = seen[node]
                kind = "revisit" if first[0] == index else "shared node"
                raise ValueError(
                    f"{here} {list(node)!r} is a {kind}; it is already used by "
                    f"routes[{first[0]}][{first[1]}]"
                )
            seen[node] = (index, position)
        for position, (head, tail) in enumerate(zip(nodes, nodes[1:]), start=1):
            changed = [axis for axis in AXES if head[axis] != tail[axis]]
            step = abs(tail[0] - head[0]) + abs(tail[1] - head[1]) + abs(
                tail[2] - head[2])
            if len(changed) != 1 or step != 1:
                raise ValueError(
                    f"routes[{index}][{position - 1}] -> routes[{index}]"
                    f"[{position}] is not a cardinal unit step: "
                    f"{list(head)!r} -> {list(tail)!r}"
                )
        result.append(tuple(nodes))
    return result


# --- geometry helpers ------------------------------------------------------

def _inside(node: tuple, size: tuple) -> bool:
    return all(0 <= node[axis] < size[axis] for axis in AXES)


def _neighbours(node: tuple) -> tuple:
    return tuple((node[0] + d[0], node[1] + d[1], node[2] + d[2])
                 for d in DIRECTIONS)


def _free_cardinals(node: tuple, size: tuple, occupied: set) -> list:
    """Return in-box cardinal neighbours of ``node`` that are unoccupied."""
    return [candidate for candidate in _neighbours(node)
            if _inside(candidate, size) and candidate not in occupied]


def _on_boundary(node: tuple, size: tuple) -> bool:
    return any(node[axis] in (0, size[axis] - 1) for axis in AXES)


def _direction(head: tuple, tail: tuple) -> tuple:
    return tuple(tail[axis] - head[axis] for axis in AXES)


# --- measurement -----------------------------------------------------------

def _turn_contribution(nodes: tuple, size: tuple, occupied: set,
                       incoming: tuple) -> tuple:
    """Score the turn samples for the links after the first in ``nodes``.

    ``occupied`` holds every node placed before this route started; each head
    and its own node are added as the walk advances, so the head sees its
    previous node but none of its later nodes. ``incoming`` is the first
    link's direction, so the second link is sampled too. The running direction
    is always the last link actually taken. Returns
    ``(numerator, denominator)``.
    """
    numerator = denominator = 0
    current = incoming
    placed = set(occupied)
    placed.add(nodes[0])
    for head, tail in zip(nodes[1:-1], nodes[2:], strict=True):
        placed.add(head)
        directions = {_direction(head, n) for n in _free_cardinals(head, size, placed)}
        chosen = _direction(head, tail)
        # Reversal is impossible: the last node is already occupied.
        if current in directions and len(directions) > 1:
            denominator += 1
            numerator += chosen != current
        current = chosen
    return numerator, denominator


def measure_scene(size, routes) -> SceneMetrics:
    """Measure one complete Single-mode scene from ``size`` and ``routes``.

    ``size`` is three positive integers. ``routes`` is an ordered iterable of
    ordered iterables of integer 0-based XYZ nodes. See the module docstring
    for the definitions. Raises ``TypeError`` for wrong types and ``ValueError`` for
    empty routes, out-of-box nodes, non-cardinal steps, or any node used
    twice.
    """
    faces = _sizes(size)
    scene = _routes(routes, faces)

    cells = faces[0] * faces[1] * faces[2]
    lengths = tuple(len(nodes) for nodes in scene)
    links = tuple(length - 1 for length in lengths)
    total_links = sum(links)
    total_nodes = sum(lengths)

    occupied: set = set()
    boundary = 0
    blocked_tips = 0
    numerator = denominator = 0

    for nodes in scene:
        first = nodes[0]
        last = nodes[-1]
        # Earlier routes are already placed. This route is judged as if its
        # own nodes were placed too: a tip with a free unoccupied neighbour is
        # not blocked yet, and a later route has not landed to change that.
        blocked = not _free_cardinals(last, faces, occupied | set(nodes))
        if blocked:
            blocked_tips += 1
        if len(nodes) >= 3:
            add_turns, add_choices = _turn_contribution(
                nodes, faces, occupied, _direction(first, nodes[1]))
            numerator += add_turns
            denominator += add_choices
        for node in nodes:
            if node not in occupied and _on_boundary(node, faces):
                boundary += 1
        occupied.update(nodes)

    occupied_nodes = len(occupied)
    first_links = links[0] if links else 0
    first_nodes = lengths[0] if lengths else 0

    return SceneMetrics(
        route_count=len(scene),
        link_count=total_links,
        route_lengths=lengths,
        occupied_nodes=occupied_nodes,
        cells=cells,
        occupied_fraction=occupied_nodes / cells,
        first_route_share=(first_links / total_links) if total_links else None,
        first_route_share_nodes=(first_nodes / total_nodes) if total_nodes else None,
        boundary_nodes=boundary,
        boundary_fraction=(boundary / occupied_nodes) if occupied_nodes else None,
        blocked_tips=blocked_tips,
        conditional_turn_numerator=numerator,
        conditional_turn_denominator=denominator,
        conditional_turn=(numerator / denominator) if denominator else None,
    )
