# SPDX-License-Identifier: GPL-3.0-only
"""Independent simple triangulated tube geometry.

This module builds the two primitives the Pipes screensaver needs for its first
fidelity wave: a straight tube along +Z and a 90 degree elbow that turns from
travel along +Z to travel along +X inside the xz plane. The maths here is
written from scratch and is not derived from the original program; it is a
clean-room reference the coordinator can compare silhouettes and widths
against.

Coordinate and shape conventions
--------------------------------
* Units are arbitrary and left to the caller. The measured tube radius and grid
  spacing are supplied as arguments, so this module makes no claim about the
  original tessellation.
* A straight tube starts with its cap-plane centre at ``(0, 0, 0)`` and extends
  ``length`` along +Z, ending at ``(0, 0, length)``.
* An elbow starts with its cap-plane centre at ``(0, 0, 0)`` tangent to +Z and
  finishes at ``(bend_radius, 0, bend_radius)`` tangent to +X. Its centreline
  is a quarter circle of radius ``bend_radius`` in the xz plane.
* Both shapes are uncapped: there is no disc across either end. The renderer
  that consumes them is expected to butt neighbouring pieces together.
* Triangles are returned as a list of triangles; each triangle is a tuple of
  three vertices; each vertex is ``(position, normal)`` where both are
  ``(x, y, z)`` tuples of floats. Normal winding matches the surface normal so
  that a counter-clockwise front face (OpenGL default) shows the outside.

Seam orientation
----------------
Every ring shares the same radial parameterisation: ring vertex ``j`` is offset
from the centreline by ``radius * (cos(theta_j) * right + sin(theta_j) * up)``
where ``theta_j = 2*pi*j/sides``. For the straight tube ``right = +X`` and
``up = +Y``. For the elbow the ``right`` direction is the constant +Y axis and
``up`` is the in-plane outward radial direction. Both primitives place ring
``j = 0`` on their centreline in the same rotational sense, so a straight joined
to an elbow at either end meets with matching radial seam orientation. The
joiner in :func:`join` relies on this: it stitches triangle strips between two
rings whose vertices share radial index.

Tangent elbow
-------------
:func:`tangent_elbow` is the tight limit of the elbow with ``bend_radius`` equal
to the tube radius. The inside of its inner wall collapses: where
``cos(theta_j) = -cos(phi)`` the in-plane offset from the ring centre is
exactly zero, so those vertices coincide while keeping each one's own outward
normal. It reuses the elbow's ring maths and omits exactly the zero-area
triangles the collapse creates rather than moving any vertex. It sits beside
:func:`elbow` without changing it; a caller has to ask for the tangent elbow by
name.
"""

from __future__ import annotations

import math
from typing import Sequence

# A vertex is (position, normal); both are (x, y, z) float tuples.
Vec = tuple


def _validate_count(name: str, value: int, minimum: int) -> int:
    """Return ``value`` if it is an ``int`` of at least ``minimum``.

    ``bool`` is rejected even though it is an ``int`` subclass, because passing
    ``True`` for a triangle count is almost always a mistake.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value}")
    return value


def _validate_positive(name: str, value: float, allow_zero: bool = False) -> float:
    """Return ``value`` as a float after checking it is finite and positive."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if allow_zero:
        if number < 0.0:
            raise ValueError(f"{name} must be non-negative, got {value!r}")
    elif number <= 0.0:
        raise ValueError(f"{name} must be positive, got {value!r}")
    return number


# 2-D rotation helpers keep the trig explicit and avoid hidden array maths.
def _circle(sides: int) -> list[tuple[float, float]]:
    """Return ``sides`` unit (c, s) pairs around a circle, starting at +right."""
    return [
        (math.cos(2.0 * math.pi * j / sides), math.sin(2.0 * math.pi * j / sides))
        for j in range(sides)
    ]


def _sub(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a: Sequence[float], k: float) -> tuple[float, float, float]:
    return (a[0] * k, a[1] * k, a[2] * k)


def _cross(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _length(a: Sequence[float]) -> float:
    return math.sqrt(_dot(a, a))


def _normalize(a: Sequence[float]) -> tuple[float, float, float]:
    n = _length(a)
    if n == 0.0:
        raise ValueError("cannot normalize a zero-length vector")
    return (a[0] / n, a[1] / n, a[2] / n)


def _triangles_between_rings(
    inner: Sequence[tuple[Vec, Vec]],
    outer: Sequence[tuple[Vec, Vec]],
    outward_sign: float = 1.0,
) -> list[tuple[tuple[Vec, Vec], tuple[Vec, Vec], tuple[Vec, Vec]]]:
    """Stitch a triangle strip between two closed rings of (position, normal).

    ``inner`` and ``outer`` must have the same length and matching radial
    order. Each quad is split into two triangles. The vertex order of each
    triangle is chosen so its geometric face normal agrees with the average of
    its vertex normals, which keeps the winding counter-clockwise from outside
    even where the ring frame twists (as on the elbow). ``outward_sign`` is
    kept for callers that intentionally need the reversed side but the default
    self-correcting behaviour is what both primitives use.
    """
    count = len(inner)
    triangles = []
    for j in range(count):
        j_next = (j + 1) % count
        a = inner[j]
        b = inner[j_next]
        c = outer[j]
        d = outer[j_next]
        # Two triangles covering the quad a-b-d-c.
        for tri in ((a, b, d), (a, d, c)):
            if _face_matches_normals(tri) * outward_sign < 0.0:
                tri = (tri[0], tri[2], tri[1])
            triangles.append(tri)
    return triangles


def _face_matches_normals(tri: tuple) -> float:
    """Return the sign of (face normal) dot (average vertex normal)."""
    (p0, n0), (p1, n1), (p2, n2) = tri
    face = _cross(_sub(p1, p0), _sub(p2, p0))
    avg = (
        (n0[0] + n1[0] + n2[0]) / 3.0,
        (n0[1] + n1[1] + n2[1]) / 3.0,
        (n0[2] + n1[2] + n2[2]) / 3.0,
    )
    dot = _dot(face, avg)
    return 1.0 if dot >= 0.0 else -1.0


def _ring_probe(ring: Sequence[tuple[Vec, Vec]]) -> None:
    """Sanity-check a cap ring before stitching it.

    ``join`` trusts both rings to be complete circles whose per-index normals
    correspond to the same outward surface. It checks the normals are unit
    length and that radial neighbours are distinct, raising a clear error
    instead of producing degenerate faces.
    """
    if len(ring) < 3:
        raise ValueError("a ring needs at least three vertices")
    for position, normal in ring:
        if abs(_length(normal) - 1.0) > 1e-6:
            raise ValueError("join: ring has a non-unit normal")
    for j in range(len(ring)):
        p0 = ring[j][0]
        p1 = ring[(j + 1) % len(ring)][0]
        if _length(_sub(p1, p0)) == 0.0:
            raise ValueError("join: ring has coincident neighbours")


def cylinder(
    radius: float,
    length: float,
    sides: int = 16,
    *,
    axial_steps: int = 1,
) -> list[tuple[tuple[Vec, Vec], tuple[Vec, Vec], tuple[Vec, Vec]]]:
    """Build an uncapped straight tube along +Z, centred on the Z axis.

    Parameters
    ----------
    radius:
        Tube radius, positive and finite.
    length:
        Tube length along +Z, positive and finite. The tube spans z in
        ``[0, length]``.
    sides:
        Number of radial segments, at least 3.
    axial_steps:
        Number of longitudinal strips between the two caps, at least 1. Rings
        are placed at ``z = length * i / axial_steps`` for ``i`` in
        ``0..axial_steps``. With the default of 1 the tube is one strip between
        ``z = 0`` and ``z = length`` and the output matches the plain two-ring
        tube exactly. Higher values only subdivide the length; the surface,
        normals, seam orientation, and winding direction are unchanged. The
        count is a caller choice: this module makes no claim about how many
        strips the original program used.

    Returns
    -------
    list of triangles, each ``((x, y, z), (nx, ny, nz))`` triples. Normals are
    unit length and point radially outward. Winding is counter-clockwise when
    viewed from outside.
    """
    r = _validate_positive("radius", radius)
    length = _validate_positive("length", length)
    sides = _validate_count("sides", sides, 3)
    axial_steps = _validate_count("axial_steps", axial_steps, 1)

    circle = _circle(sides)
    # Ring heights run from the origin to `length`. The default single strip
    # keeps the original two-ring construction exactly: the start offset is used
    # as-is and each end vertex is the start offset translated by one shared
    # `(0, 0, length)` axis tuple. That preserves both the vertex values and the
    # tuple sharing of the previous implementation, so default output is
    # identical, not merely equal. Extra strips subdivide the same length evenly,
    # each level using its own shared axis tuple the same way.
    rings: list[list[tuple[Vec, Vec]]] = []
    if axial_steps == 1:
        start_ring = []
        end_ring = []
        end_axis = (0.0, 0.0, length)
        for cos_t, sin_t in circle:
            normal = (cos_t, sin_t, 0.0)
            offset = (r * cos_t, r * sin_t, 0.0)
            start_ring.append((offset, normal))
            end_ring.append((_add(offset, end_axis), normal))
        rings = [start_ring, end_ring]
    else:
        for i in range(axial_steps + 1):
            axis = (0.0, 0.0, length * i / axial_steps)
            ring = []
            for cos_t, sin_t in circle:
                normal = (cos_t, sin_t, 0.0)
                offset = (r * cos_t, r * sin_t, 0.0)
                ring.append((_add(offset, axis), normal))
            rings.append(ring)

    # Each strip faces outward when its second ring is further along +Z; its
    # triangle edges follow the circle in the +theta (counter-clockwise) sense.
    triangles: list[tuple] = []
    for inner, outer in zip(rings, rings[1:]):
        triangles.extend(_triangles_between_rings(inner, outer))
    return triangles


def _elbow_frame(bend: float, phi: float) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return the centreline centre and in-plane outward radial at ``phi``.

    Both the standard elbow and the tangent elbow share this quarter-circle:
    ``centre = (bend - bend*cos(phi), 0, bend*sin(phi))`` with radial
    ``(cos(phi), 0, -sin(phi))``. Keeping it in one helper means the tangent
    elbow is the same ring maths as :func:`elbow`, not a second formula that
    could drift away from it.
    """
    cos_p = math.cos(phi)
    sin_p = math.sin(phi)
    centre = (bend - bend * cos_p, 0.0, bend * sin_p)
    radial = (cos_p, 0.0, -sin_p)
    return centre, radial


def _elbow_rings(
    radius: float,
    bend: float,
    sides: int,
    steps: int,
) -> list[list[tuple[Vec, Vec]]]:
    """Return ``steps + 1`` elbow rings using the documented arc and seam order.

    Each ring vertex is ``centre(phi) + radius * normal`` for the same unit
    normal the standard elbow uses (outward radial in the xz plane plus the
    shared +Y axis), so a tangent elbow shares this ring layout with
    :func:`elbow`; only the centreline radius differs.
    """
    circle = _circle(sides)
    right_axis = (0.0, 1.0, 0.0)
    rings: list[list[tuple[Vec, Vec]]] = []
    for i in range(steps + 1):
        phi = (math.pi / 2.0) * i / steps
        centre, radial = _elbow_frame(bend, phi)
        ring = []
        for j, (cos_t, sin_t) in enumerate(circle):
            normal = _normalize(
                _add(_scale(radial, cos_t), _scale(right_axis, sin_t))
            )
            # The tangent elbow has one shared inside point on every ring.
            position = ((bend, 0.0, 0.0) if bend == radius and j == 0 else
                        _add(centre, _scale(normal, radius)))
            ring.append((position, normal))
        rings.append(ring)
    return rings


def elbow(
    radius: float,
    bend_radius: float,
    sides: int = 16,
    steps: int = 8,
) -> list[tuple[tuple[Vec, Vec], tuple[Vec, Vec], tuple[Vec, Vec]]]:
    """Build an uncapped 90 degree elbow from +Z travel to +X travel.

    The centreline is a quarter circle in the xz plane centred at
    ``(bend_radius, 0, 0)``::

        C(phi) = (bend_radius - bend_radius*cos(phi), 0, bend_radius*sin(phi))

    for ``phi`` in ``[0, pi/2]``. At ``phi = 0`` the centre is the origin and the
    tangent is +Z; at ``phi = pi/2`` the centre is ``(bend_radius, 0, bend_radius)``
    and the tangent is +X. The in-plane radial direction at ``phi`` is
    ``(cos(phi), 0, -sin(phi))``, perpendicular to the tangent throughout
    the bend. The other ring axis is the shared +Y axis.

    Parameters
    ----------
    radius:
        Tube radius, positive and finite. Must be less than ``bend_radius`` so
        the inner wall does not pass through the bend centre or self-intersect.
    bend_radius:
        Radius of the centreline quarter circle, positive and finite.
    sides:
        Number of radial segments, at least 3.
    steps:
        Number of spanwise steps along the arc, at least 1.

    Returns
    -------
    list of triangles in the same layout as :func:`cylinder`. Normals follow
    the outward surface (away from the centreline).
    """
    r = _validate_positive("radius", radius)
    bend = _validate_positive("bend_radius", bend_radius)
    sides = _validate_count("sides", sides, 3)
    steps = _validate_count("steps", steps, 1)
    if r >= bend:
        raise ValueError(
            f"radius ({radius!r}) must be smaller than bend_radius ({bend_radius!r}) "
            "so the inner wall does not fold through the bend centre"
        )

    # Build every ring first so later faces can reuse shared vertices.
    rings = _elbow_rings(r, bend, sides, steps)

    triangles: list[tuple] = []
    for i in range(steps):
        triangles.extend(_triangles_between_rings(rings[i], rings[i + 1]))
    return triangles


def _tangent_elbow_strip(
    inner: Sequence[tuple[Vec, Vec]],
    outer: Sequence[tuple[Vec, Vec]],
) -> list[tuple]:
    """Stitch one tangent-elbow ring strip on the ``b-c`` diagonal.

    Quad corners follow :func:`_triangles_between_rings`: ``a = inner[j]``,
    ``b = inner[j+1]``, ``c = outer[j]``, ``d = outer[j+1]``. The alternate
    split is ``a-b-c`` plus ``b-d-c``; both halves contain the diagonal ``b-c``.

    A triangle with two corners at the collapsed position has no area.
    Omit it without applying a scale-dependent area threshold.
    """
    count = len(inner)
    triangles = []
    for j in range(count):
        j_next = (j + 1) % count
        a = inner[j]
        b = inner[j_next]
        c = outer[j]
        d = outer[j_next]
        for tri in ((a, b, c), (b, d, c)):
            if len({v[0] for v in tri}) != 3:
                continue
            if _face_matches_normals(tri) < 0.0:
                tri = (tri[0], tri[2], tri[1])
            triangles.append(tri)
    return triangles


def tangent_elbow(
    radius: float,
    sides: int = 16,
    steps: int = 8,
) -> list[tuple[tuple[Vec, Vec], tuple[Vec, Vec], tuple[Vec, Vec]]]:
    """Build an uncapped 90 degree elbow whose bend radius equals its tube radius.

    This is the limit of :func:`elbow` as the centreline radius decreases to
    the tube radius. The inside vertex at radial index 0 lies at the bend
    centre ``(radius, 0, 0)`` on every ring. Those vertices share an exact
    position but keep their own normals.

    Geometry
    --------
    Ring ``i`` (``i = 0..steps``) is at ``phi = (pi/2) * i / steps``. Its
    centreline centre and outward normal are the same as :func:`elbow` uses::

        centre(phi) = (radius - radius*cos(phi), 0, radius*sin(phi))
        normal_j    = normalize(radial(phi)*cos(theta_j) + +Y*sin(theta_j))
        position_j  = centre(phi) + radius * normal_j

    so vertex ``j``'s normal is still the true outward surface normal even where
    its position collapses; the shared +Y seam, the radial index order, and the
    start/end cap rings still line up with :func:`cylinder`, :func:`elbow`,
    :func:`ring_at` and :func:`join`. The start ring is exactly
    the straight tube's start ring; the end ring is the tangent ring at
    ``(radius, 0, radius)`` facing +X.

    Triangulation
    -------------
    Each ring-strip quad is split on the alternate ``b-c`` diagonal (separate
    render diagnostics chose it; see ``mesh_variants`` for the generic tool)
    rather than the ``a-d`` diagonal :func:`elbow` uses. Each half is kept and
    oriented on its own. The quads on either side of the collapsed vertex
    each lose one half per strip, because that half has two corners at the
    bend centre. This leaves ``2 * steps * (sides - 1)`` triangles, two fewer
    per strip than :func:`elbow`. No radius epsilon is used.

    Parameters
    ----------
    radius:
        Tube radius, positive and finite. It is also the bend radius.
    sides:
        Number of radial segments, at least 3. The inside vertex is present
        for every side count.
    steps:
        Number of strips along the arc, at least 1. Defaults match
        :func:`elbow`.

    Returns
    -------
    list of triangles in the same ``((position), (normal))`` layout as the other
    builders. Normals are unit length and point outward; winding is
    counter-clockwise seen from outside.
    """
    r = _validate_positive("radius", radius)
    sides = _validate_count("sides", sides, 3)
    steps = _validate_count("steps", steps, 1)

    rings = _elbow_rings(r, r, sides, steps)
    triangles: list[tuple] = []
    for inner, outer in zip(rings, rings[1:]):
        triangles.extend(_tangent_elbow_strip(inner, outer))
    return triangles


def ring_at(
    centre: Sequence[float],
    tangent: Sequence[float],
    radius: float,
    sides: int = 16,
    up_hint: Sequence[float] | None = None,
) -> list[tuple[Vec, Vec]]:
    """Build one closed cap ring of (position, normal) pairs for joining.

    The ring lies in the plane whose normal is ``tangent`` and faces outward.
    Radial index 0 lies along ``up_hint`` projected perpendicular to the
    tangent, which lets a caller line a straight's +X seam up with an elbow's
    shared +Y seam. When ``up_hint`` is omitted, +Y is used unless the tangent
    is nearly parallel to it, in which case +X is used.

    This is the ring a caller hands to :func:`join` so neighbouring pieces meet
    at coincident positions and normals.
    """
    r = _validate_positive("radius", radius)
    sides = _validate_count("sides", sides, 3)
    tangent_unit = _normalize(tuple(float(v) for v in tangent))

    hint = up_hint
    if hint is None:
        hint = (0.0, 1.0, 0.0) if abs(tangent_unit[1]) < 0.99 else (1.0, 0.0, 0.0)
    hint_unit = _normalize(tuple(float(v) for v in hint))
    # Project the hint perpendicular to the tangent to get the first radial axis.
    radial0 = _sub(hint_unit, _scale(tangent_unit, _dot(hint_unit, tangent_unit)))
    radial0 = _normalize(radial0)
    radial1 = _cross(tangent_unit, radial0)

    centre = tuple(float(v) for v in centre)
    ring = []
    for cos_t, sin_t in _circle(sides):
        normal = _normalize(_add(_scale(radial0, cos_t), _scale(radial1, sin_t)))
        position = _add(centre, _scale(normal, r))
        ring.append((position, normal))
    return ring


def round_cap(radius, span, sides=16, steps=8):
    """Build a rounded start centered at the origin, with axial radius span."""
    radius = _validate_positive("radius", radius)
    span = _validate_positive("span", span)
    sides = _validate_count("sides", sides, 3)
    steps = _validate_count("steps", steps, 2)

    def vertex(x, y, z):
        return ((radius * x, radius * y, span * z),
                _normalize((x / radius, y / radius, z / span)))

    rings = []
    for i in range(1, steps):
        angle = math.pi * i / steps
        normals = [(math.sin(angle) * x, math.sin(angle) * y, math.cos(angle))
                   for x, y in _circle(sides)]
        rings.append([vertex(*normal) for normal in normals])
    triangles = []
    for a, b in zip(rings, rings[1:]):
        triangles.extend(_triangles_between_rings(a, b))
    for z, ring in ((1, rings[0]), (-1, rings[-1])):
        pole = vertex(0, 0, z)
        for i in range(sides):
            a, b = ring[i], ring[(i + 1) % sides]
            triangles.append((pole, a, b) if z > 0 else (pole, b, a))
    return triangles


def join(
    ring_a: Sequence[tuple[Vec, Vec]],
    ring_b: Sequence[tuple[Vec, Vec]],
) -> list[tuple]:
    """Stitch two matching cap rings into a closed tube segment of triangles.

    Both rings must have the same length and radial order and must already be
    outward-facing and correspond index-for-index, so that radial index ``j``
    of one ring meets radial index ``j`` of the other. This is exactly the seam
    the primitives share: an elbow's start ring matches a straight tube's start
    ring, so a straight placed end to end with an elbow joins without a twist.

    The result is useful as a test fixture: joining a piece's start and end
    rings produces the same outward surface as that piece, and joining a
    straight's cap ring with an elbow's cap ring confirms the seam lines up.
    """
    if len(ring_a) != len(ring_b):
        raise ValueError(
            f"join: rings have different vertex counts ({len(ring_a)} vs {len(ring_b)})"
        )
    _ring_probe(ring_a)
    _ring_probe(ring_b)
    # Both rings must face the same way at matching indices. A ring whose
    # normals are inverted, or whose order is reversed, fails this alignment.
    count = len(ring_a)
    for j in range(count):
        na = ring_a[j][1]
        nb = ring_b[j][1]
        if _dot(na, nb) <= 0.0:
            raise ValueError(
                "join: rings do not correspond index-for-index (reversed or "
                "inward-facing ring); pass matching outward rings"
            )
    return _triangles_between_rings(ring_a, ring_b)


__all__ = ["cylinder", "elbow", "join", "ring_at", "tangent_elbow"]
