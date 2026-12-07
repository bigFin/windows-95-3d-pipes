# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic growth fixtures shared by the offscreen renderer tests.

These helpers build small scenes with known geometry so a test can predict
which pixels a triangle covers and which colour wins a depth test. Nothing
here opens a GL context; the helpers only return validated Python data in the
form :func:`fidelity.offscreen.render` and
:func:`fidelity.offscreen.render_growth` expect.

The camera in the fixtures is the one the existing renderer tests already use:
an orthographic box with world x and y in ``[-2, 2]``, geometry at negative z,
and the camera at the origin. The projection and the two draw builders live
here so ``test_fidelity_offscreen`` and ``test_fidelity_stream`` share them and
the growth tests prove the stream matches the very same ``render`` output the
older tests check.
"""

from __future__ import annotations


def orthographic(left, right, bottom, top, near, far):
    """Return a column-major orthographic projection, as ``glLoadMatrixf`` wants."""
    sx = 2.0 / (right - left)
    sy = 2.0 / (top - bottom)
    sz = -2.0 / (far - near)
    tx = -(right + left) / (right - left)
    ty = -(top + bottom) / (top - bottom)
    tz = -(far + near) / (far - near)
    return [
        sx, 0.0, 0.0, 0.0,
        0.0, sy, 0.0, 0.0,
        0.0, 0.0, sz, 0.0,
        tx, ty, tz, 1.0,
    ]


def quad(x0, y0, x1, y1, z, normal=(0.0, 0.0, 1.0)):
    """Two counter-clockwise triangles forming an axis-aligned quad at depth ``z``."""
    def vertex(x, y):
        return ((x, y, z), normal)

    return [
        (vertex(x0, y0), vertex(x1, y0), vertex(x0, y1)),
        (vertex(x1, y0), vertex(x1, y1), vertex(x0, y1)),
    ]


def quad_with_normal(x0, y0, x1, y1, z, *xyz):
    """Two counter-clockwise triangles at depth ``z`` with normal ``xyz`` per vertex."""
    def vertex(x, y):
        return ((x, y, z), tuple(xyz))

    return [
        (vertex(x0, y0), vertex(x1, y0), vertex(x0, y1)),
        (vertex(x1, y0), vertex(x1, y1), vertex(x0, y1)),
    ]


def pixel(rgb, width, x, y):
    """Return the ``(r, g, b)`` byte triple at top-down image position ``(x, y)``."""
    start = (y * width + x) * 3
    return tuple(rgb[start:start + 3])


# World x in [-2, 2], y in [-2, 2]; camera at the origin looking down -Z, so
# geometry sits at negative z. glOrtho's near/far are eye-space distances along
# -Z; with near=0, far=2 the visible eye z is (-2, 0], matching world z in the
# same range at distance 0.
NEAR_PROJECTION = orthographic(-2.0, 2.0, -2.0, 2.0, 0.0, 2.0)
IDENTITY_CAMERA_DISTANCE = 0.0
