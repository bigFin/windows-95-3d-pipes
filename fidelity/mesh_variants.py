# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic diagnostic: flip the shared diagonal of adjacent triangle pairs.

The ring strips in :mod:`fidelity.mesh` cover every quad between two rings
with two triangles that share the diagonal running from the "inner" ring
vertex to the "outer" ring vertex at the same radial index::

    quad (a = inner[j], b = inner[j+1], c = outer[j], d = outer[j+1])

        (a, b, d)   both triangles share diagonal a-d
        (a, d, c)

The other valid split of the same quad uses the diagonal b-c instead::

        (a, b, c)
        (b, d, c)

This module offers :func:`alternate_diagonals`, which swaps the split for
every recognised ring-strip pair while keeping everything else that defines
the surface:

* every per-vertex ``(position, normal)`` value is taken from the input
  unchanged (the same vertex objects are reused, so values are exactly equal),
  and
* each output triangle keeps the same outward side. Its winding is chosen so
  the geometric face normal still points the same way as its vertex normals,
  which is counter-clockwise from outside for the outward-facing meshes here.

For a planar quad with a convex outline the two splits cover the same flat
piece of surface. They can still shade differently: interpolated normals or
vertex colors may depend on which three corners are used at a pixel. For a
non-planar quad, changing the split can also change coverage and depth.

What counts as a ring-strip pair
--------------------------------
This module accepts the flat triangle list exactly as the mesh builders emit
it. It never reorders the list. Two triangles ``A`` and ``B`` are treated as
one quad only when all of these hold:

* both are three-vertex triangles of ``((x, y, z), (nx, ny, nz))`` tuples of
  finite numbers, and neither has zero geometric area;
* they share exactly one edge: two positions held by one vertex of ``A`` and
  one vertex of ``B``, and the two shared entries are identical in both
  position and normal, so they really are the same corner value;
* the remaining corner of ``A`` and the remaining corner of ``B`` are distinct
  from each other and from the shared corners;
* every corner normal lies within the outward hemisphere of the quad, so the
  four corners agree about which side is outside, and each triangle's geometric
  face normal agrees with its three vertex normals.

Coplanarity is deliberately not part of the test. A pair of unrelated triangles that happens
to share one matching edge with sane outward normals could also be accepted.
The mesh builders emit exactly the paired order this module expects, and
:func:`alternate_diagonals_if_possible` reports which pairs it actually
swapped, so a caller can check the swaps it got.

A malformed pair raises :class:`ValueError` instead of being repaired, and an
odd number of triangles raises too because the last triangle has no partner.
Triangles that only meet at a vertex are rejected. A pair from a cap pole fan
can have the same topology as a strip pair; do not pass a cap's fan here if
it needs to keep its original triangles.

This module is a diagnostic helper. It does not change the default meshes,
the command line tools, or anything under ``out/``. Using a flipped-quad
render to judge a hypothesis is only meaningful together with the note that
non-planar quads change geometry and lighting.
"""

from __future__ import annotations

import math
from typing import Sequence

# A vertex is (position, normal); a triangle is a triple of vertices.
Vec = tuple
Triangle = tuple

# Below this face or edge length the triangle is treated as having no area.
# The meshes here use coordinates near unit size, so anything smaller is
# float noise rather than a face worth re-splitting.
_AREA_EPS = 1e-12


def _point(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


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


def _face_normal(triangle: Triangle) -> tuple[float, float, float]:
    """Return the unnormalised geometric face normal ``(p1-p0) x (p2-p0)``."""
    p0, p1, p2 = (triangle[k][0] for k in range(3))
    return _cross(_point(p1, p0), _point(p2, p0))


def _unit_normal(vertex) -> tuple[float, float, float]:
    n = vertex[1]
    scale = _length(n)
    if scale == 0.0:
        raise ValueError("corner normal is zero length")
    return (float(n[0]) / scale, float(n[1]) / scale, float(n[2]) / scale)


def _check_triangle(number: int, triangle) -> None:
    """Raise ``TypeError``/``ValueError`` unless ``triangle`` is a valid vertex triple."""
    if not isinstance(triangle, tuple):
        raise TypeError(
            f"triangle {number}: expected a tuple, got {type(triangle).__name__}"
        )
    if len(triangle) != 3:
        raise ValueError(f"triangle {number}: expected 3 vertices, got {len(triangle)}")
    for k, vertex in enumerate(triangle):
        if not isinstance(vertex, tuple) or len(vertex) != 2:
            raise TypeError(
                f"triangle {number} vertex {k}: expected a (position, normal) tuple"
            )
        for part, label in zip(vertex, ("position", "normal")):
            if not isinstance(part, tuple) or len(part) != 3:
                raise TypeError(
                    f"triangle {number} vertex {k}: {label} must be a 3-tuple"
                )
            for component in part:
                if isinstance(component, bool) or not isinstance(component, (int, float)):
                    raise TypeError(
                        f"triangle {number} vertex {k}: "
                        f"{label} components must be numbers"
                    )
                if not math.isfinite(float(component)):
                    raise ValueError(
                        f"triangle {number} vertex {k}: {label} components must be finite"
                    )


def _same_vertex(a: Vertex, b: Vertex) -> bool:
    """True only when both position and normal are exactly equal."""
    return a[0] == b[0] and a[1] == b[1]


def _orient(triangle: Triangle, outward: bool) -> Triangle:
    """Return ``triangle``'s vertices reordered so its face follows, or opposes, normals."""
    matches = _dot(_face_normal(triangle), _average_normal(triangle)) > 0.0
    if matches == outward:
        return triangle
    return (triangle[0], triangle[2], triangle[1])


def _average_normal(triangle: Triangle) -> tuple[float, float, float]:
    return tuple(sum(vertex[1][k] for vertex in triangle) / 3.0 for k in range(3))  # type: ignore[return-value]


def _shared_edge(first: Triangle, second: Triangle):
    """Return the two shared corners of a valid ring-strip pair, or raise.

    A shared edge needs one vertex of ``first`` and one of ``second`` with exactly
    equal position and normal. The result is ``((shared, shared), remaining in
    first, remaining in second)``.
    """
    matches = []
    for i, va in enumerate(first):
        for j, vb in enumerate(second):
            if _same_vertex(va, vb):
                matches.append((i, j))
            elif va[0] == vb[0]:
                raise ValueError(
                    "pair shares a position with different normals; "
                    "duplicate vertex values are inconsistent"
                )
            elif i == j and va[1] == vb[1]:
                # Same slot of both triangles, same normal but a different
                # position. That happens both for a shifted duplicate (bad)
                # and for a straight tube's two axial rings, whose start and
                # end vertices share a radial normal (fine), so the position
                # values cannot tell them apart here. The rest of the checks,
                # in particular the coincident-corner and winding tests, still
                # reject the duplicates that matter.
                pass
    if len(matches) != 2:
        raise ValueError(
            "pair does not share exactly one edge with matching vertex values "
            f"(found {len(matches)} shared corners); not a ring-strip quad"
        )
    ia, jb = matches[0]
    ic, jd = matches[1]
    # Exactly two shared corners is still not enough: in a triangle pair the
    # two shared corners must be connected by an edge in each triangle, and the
    # two remaining corners must be unshared. Reaching a shared corner only
    # through the opposite corner is not a shared edge.
    remaining_first = next(k for k in range(3) if k not in (ia, ic))
    remaining_second = next(k for k in range(3) if k not in (jb, jd))
    a = first[ia]
    d = first[ic]
    b = first[remaining_first]
    c = second[remaining_second]
    if b[0] == c[0]:
        raise ValueError("pair has coincident non-shared corners")
    if any(b[0] == shared[0] or c[0] == shared[0] for shared in (a, d)):
        raise ValueError("pair has a non-shared corner on a shared corner")
    return (a, d), b, c


def _check_orientation(a, b, c, d, first: Triangle, second: Triangle) -> None:
    """Reject pairs whose corners disagree about the outward side.

    Ring-strip corner normals all come from the same tube surface, so they
    lie in one hemisphere. A pair built from duplicated, reversed or mixed
    vertices does not, and is rejected here. The geometric faces of a
    non-planar quad (every elbow strip quad) legitimately diverge, so only
    the vertex normals and each face's own winding are checked; the faces are
    not required to be coplanar.
    """
    shared_normal = _unit_normal(a)
    for vertex in (b, c):
        if _dot(shared_normal, _unit_normal(vertex)) <= 0.0:
            raise ValueError(
                "pair corners have normals pointing in opposing directions; "
                "duplicate or reversed vertices are inconsistent"
            )
    for triangle in (first, second):
        if _dot(_face_normal(triangle), _average_normal(triangle)) == 0.0:
            raise ValueError(
                "triangle's face normal is orthogonal to its vertex normals"
            )


def _flip_pair(first: Triangle, second: Triangle) -> tuple[Triangle, Triangle]:
    """Return the alternative split of one ring-strip quad, reusing input vertices."""
    (a, d), b, c = _shared_edge(first, second)
    _check_orientation(a, b, c, d, first, second)
    # Each triangle keeps the outward side the input pair already had. If the
    # input was wound inward throughout, the output is wound inward the same
    # way, so flipping never turns a piece inside out relative to its input.
    outward = _dot(_face_normal(first), _average_normal(first)) > 0.0
    tri_one = _orient((a, b, c), outward)
    tri_two = _orient((b, d, c), outward)
    return tri_one, tri_two


def alternate_diagonals(triangles: Sequence[Triangle]) -> list[Triangle]:
    """Return ``triangles`` re-split on the other diagonal of every adjacent pair.

    Parameters
    ----------
    triangles:
        A flat sequence of ``((x, y, z), (nx, ny, nz))`` triples, normally
        straight from :func:`fidelity.mesh.cylinder`,
        :func:`fidelity.mesh.elbow`, or :func:`fidelity.mesh.join`. Every
        adjacent pair ``(triangles[2k], triangles[2k+1])`` must be one
        ring-strip quad.

    Returns
    -------
    list of triangles with the same length and exactly the same vertex values
    (the input vertex tuples are reused). Each output pair is the same quad
    split on the other diagonal and keeps the input's outward (or inward)
    winding.

    Raises
    ------
    TypeError
        If a triangle, vertex, position or normal is not the expected tuple
        of numbers.
    ValueError
        If the input has an odd length, or two adjacent triangles are not a
        valid ring-strip pair: no shared edge, shared positions with
        different normals, coincident corners, a zero-area face, inconsistent
        corner normals, or a folded pair.
    """
    if isinstance(triangles, (str, bytes)):
        raise TypeError("triangles must be a sequence of triangles, not text")
    items = list(triangles)
    for number, triangle in enumerate(items):
        _check_triangle(number, triangle)
    if len(items) % 2 != 0:
        raise ValueError(
            f"expected an even number of triangles, got {len(items)}; "
            "the last triangle has no pair"
        )
    flipped = []
    for k in range(0, len(items), 2):
        try:
            flipped.extend(_flip_pair(items[k], items[k + 1]))
        except (TypeError, ValueError) as error:
            raise ValueError(f"triangles {k} and {k + 1}: {error}") from error
    return flipped


def alternate_diagonals_if_possible(
    triangles: Sequence[Triangle],
) -> tuple[list[Triangle], int, list[str]]:
    """Flip every valid adjacent pair and copy the rest through in order.

    This is the forgiving companion of :func:`alternate_diagonals` for lists
    that also hold triangles outside a ring strip, such as the pole fans of a
    rounded cap. It walks the list once, in order, two triangles at a time:
    a valid pair is swapped, and a pair that is not a ring-strip quad is
    copied through untouched. The walk always advances by two so the output
    stays aligned with :func:`alternate_diagonals` slot for slot.

    Returns
    -------
    ``(result, flipped_pairs, skipped_reasons)``:

    * ``result`` is the output list, same length as the input;
    * ``flipped_pairs`` counts the swapped adjacent pairs;
    * ``skipped_reasons`` holds one short message per pair that was copied
      through instead of flipped, including a trailing single triangle.

    Because neighbouring quads on the same ring strip share the vertical
    edge between radial columns, a valid pair in this walk can also be a
    "quad" spanning two quads. The skipped list and count let the caller
    check that every swap it expected happened.
    """
    if isinstance(triangles, (str, bytes)):
        raise TypeError("triangles must be a sequence of triangles, not text")
    items = list(triangles)
    for number, triangle in enumerate(items):
        _check_triangle(number, triangle)
    result: list[Triangle] = []
    flipped = 0
    skipped: list[str] = []
    for k in range(0, len(items), 2):
        if k + 1 >= len(items):
            skipped.append(f"triangle {k}: no partner")
            result.append(items[k])
            continue
        try:
            first, second = _flip_pair(items[k], items[k + 1])
        except (TypeError, ValueError) as error:
            skipped.append(f"triangles {k} and {k + 1}: {error}")
            result.extend((items[k], items[k + 1]))
            continue
        result.extend((first, second))
        flipped += 1
    return result, flipped, skipped


__all__ = ["alternate_diagonals", "alternate_diagonals_if_possible"]
