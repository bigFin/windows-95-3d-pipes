# SPDX-License-Identifier: GPL-3.0-only
"""Independent OpenGL-style perspective camera for the Pipes fidelity wave.

The camera looks down -Z in eye space, like a default OpenGL program that has
pushed the model-view matrix back with ``glTranslatef(0, 0, -distance)`` and
never rotated it. A world point therefore lands at ``(x, y, z - distance)`` in
eye space. Everything else follows the OpenGL 1.x definitions written down from
scratch:

* projection: the standard symmetric perspective matrix,
* viewport: ``glViewport(0, 0, width, height)`` on a framebuffer whose rows are
  stored bottom-up,
* window coordinates: ``glDepthRange`` of 0..1 by default,
* clipping: ``-w < x, y, z < w``, i.e. between the near and far planes and
  inside the left, right, bottom and top planes.

Public surface used by the coordinator
--------------------------------------
``project(point, *, width, height, fov_y, near, far, distance)``
    returns ``(x, y, depth)`` in top-down pixel coordinates or ``None`` when the
    point is clipped by the frustum.
``projection_matrix(width, height, fov_y, near, far)``
    returns the GL perspective matrix as a flat tuple of 16 floats in
    column-major order, ready for ``glLoadMatrixf`` / ``glUniformMatrix4fv``
    with ``transpose=GL_FALSE``.
``point_depth(point, *, near, far, distance)``
    returns only the normalized (GL window-space) depth of a point, without
    the viewport. The window depth of a point depends only on the projection,
    never on the viewport size.

Conventions the coordinator should know about
---------------------------------------------
* Pixel coordinates are continuous positions, not indices. The centre of the
  image is ``(width / 2, height / 2)``; a rendered framebuffer pixel stored at
  row ``r`` has its centre at ``y = r + 0.5``, so the returned ``y`` can be
  turned into a row index with ``math.floor(y)`` (subject to the usual
  OpenGL rule that a sample exactly on the edge of primitive decides in or out
  by its fill rules).
* ``x = 0`` is the left edge and ``x == width`` is the right edge.
* The y axis points down on purpose: the OpenGL window origin is the
  bottom-left corner, and a top-down image is ``y = height - y_gl``, which puts
  ``y_gl == height`` at ``y == 0`` and ``y_gl == 0`` at ``y == height``.
* ``fov_y`` is the full vertical field of view in degrees, as in
  ``gluPerspective``; ``aspect`` is ``width / height``. With a 4:3 viewport and
  equal ``fov_y`` the visible horizontal field of view is also 4:3.
* ``near`` and ``far`` are positive distances along the view axis.
* The result is ``None`` for a point on or behind the near plane, on or behind
  the far plane, or outside the left/right/bottom/top planes. OpenGL treats a
  point exactly on the near or far clip plane as clipped; a point exactly on a
  side plane maps to a window edge coordinate (0 or ``width`` / ``height``) and
  is kept, which matches the half-open rasterization rule. If the coordinator
  needs the opposite tie-break, it should compare with the near/far values
  before calling, but for rasterization of synthetic fixtures the difference
  only affects points exactly on the plane.

Nothing here reads captures, the ``out/`` directory, or any other repository
state; it is a pure function of its arguments.
"""

from __future__ import annotations

import math


def _check_scalar(name: str, value, *, positive: bool = False) -> float:
    """Validate a numeric argument and return it as ``float``.

    ``bool`` is rejected even though it is an ``int`` subclass, because it is
    almost certainly a mistake to pass ``True`` as a near plane.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a real number, got {type(value).__name__}")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if positive and value <= 0.0:
        raise ValueError(f"{name} must be positive, got {value!r}")
    return value


def _check_size(name: str, value) -> int:
    """Validate a viewport dimension and return it as ``int``."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


def _check_point(point) -> tuple[float, float, float]:
    """Validate an ``(x, y, z)`` point and return it as three floats."""
    try:
        x, y, z = point
    except (TypeError, ValueError):
        raise ValueError(
            f"point must be three numbers (x, y, z), got {point!r}"
        ) from None
    return (_check_scalar("point x", x), _check_scalar("point y", y),
            _check_scalar("point z", z))


def _check_frustum(width, height, fov_y, near, far) -> tuple[int, int, float, float, float]:
    """Validate the viewport and frustum arguments shared by both entry points."""
    width = _check_size("width", width)
    height = _check_size("height", height)
    fov_y = _check_scalar("fov_y", fov_y)
    if not 0.0 < fov_y < 180.0:
        raise ValueError(f"fov_y must be in (0, 180) degrees, got {fov_y!r}")
    near = _check_scalar("near", near, positive=True)
    far = _check_scalar("far", far, positive=True)
    if not near < far:
        raise ValueError(f"far ({far!r}) must be greater than near ({near!r})")
    return width, height, fov_y, near, far


def frustum_angles(width, height, fov_y) -> tuple[float, float]:
    """Return ``(half_fov_x, half_fov_y)`` in radians for a viewport.

    ``width`` and ``height`` only enter through the aspect ratio, exactly like
    ``gluPerspective``. Used by the tests and by the coordinator when it wants
    to check the visible extent at a known distance without projecting a
    specific point.
    """
    width = _check_size("width", width)
    height = _check_size("height", height)
    fov_y = _check_scalar("fov_y", fov_y)
    if not 0.0 < fov_y < 180.0:
        raise ValueError(f"fov_y must be in (0, 180) degrees, got {fov_y!r}")
    half_y = math.radians(fov_y) / 2.0
    half_x = math.atan(math.tan(half_y) * width / height)
    return half_x, half_y


def projection_matrix(width, height, fov_y, near, far) -> tuple[float, ...]:
    """The GL perspective matrix as 16 column-major floats.

    The matrix maps eye space (looking down -Z) to clip space. It is the same
    matrix ``gluPerspective(fov_y, width / height, near, far)`` builds:

        f = 1 / tan(fov_y / 2)
        m[0]  = f / aspect
        m[5]  = f
        m[10] = (far + near) / (near - far)
        m[11] = -1
        m[14] = 2 * far * near / (near - far)

    with every other entry zero. Floats are returned as a plain tuple so the
    coordinator can hand them to a GL ctypes binding without conversion.
    """
    width, height, fov_y, near, far = _check_frustum(width, height, fov_y, near, far)
    aspect = width / height
    f = 1.0 / math.tan(math.radians(fov_y) / 2.0)
    return (
        f / aspect, 0.0, 0.0, 0.0,
        0.0, f, 0.0, 0.0,
        0.0, 0.0, (far + near) / (near - far), -1.0,
        0.0, 0.0, 2.0 * far * near / (near - far), 0.0,
    )


def eye_depth(point, *, distance: float) -> float:
    """Return the positive distance in front of the camera for ``point``.

    The camera sits at ``(0, 0, distance)`` looking towards -Z, so a point on
    the eye-space near plane at distance ``d`` (that is, ``z = distance - d``)
    has an eye depth of ``d``. Negative values are behind the camera.
    """
    distance = _check_scalar("distance", distance)
    _, _, z = _check_point(point)
    return distance - z


def _window_depth(eye: float, near: float, far: float) -> float:
    """Map a positive eye depth (distance in front of the camera) to GL window depth.

    GL computes clip ``z = m10 * -eye + m14`` and ``w = eye``, then
    ``(clip_z / w + 1) / 2``. With ``m10 = (far + near) / (near - far)`` and
    ``m14 = 2 * far * near / (near - far)`` that reduces to
    ``1/2 - (far + near) / (2 * (near - far)) + far * near / ((near - far) * eye)``,
    which is 0 at ``eye == near`` and 1 at ``eye == far`` and grows with
    distance. The window offset is kept so the result is the window depth
    directly.
    """
    return (0.5 - far / ((near - far) * 2.0) - near / ((near - far) * 2.0)
            + far * near / ((near - far) * eye))


def point_depth(point, *, near, far, distance) -> float:
    """Normalized GL window depth of ``point``, without the viewport.

    Eye-space ``z = world_z - distance``. For a point ``d`` units in front of
    the camera (``d = distance - z``) GL computes clip ``z = m[10] * -d + m[14]``
    and ``w = d``, then the window depth ``(clip_z / w + 1) / 2``, which
    simplifies to
    ``1/2 - (far + near) / (2 * (near - far)) + far * near / ((near - far) * d)``.
    Raises ``ValueError`` unless the point is strictly between the near and far
    planes, matching the clip test in ``project``.
    """
    near = _check_scalar("near", near, positive=True)
    far = _check_scalar("far", far, positive=True)
    if not near < far:
        raise ValueError(f"far ({far!r}) must be greater than near ({near!r})")
    depth = eye_depth(point, distance=distance)
    if not near < depth < far:
        raise ValueError(
            f"point is at eye depth {depth!r}, outside the open interval "
            f"({near!r}, {far!r})")
    return _window_depth(depth, near, far)


def _clip_to_window(clip: tuple[float, float, float, float]) -> tuple[float, float, float, float] | None:
    """Apply the GL clip test to a clip-space point and divide by w.

    Returns ``(x_ndc, y_ndc, depth_window)`` or ``None`` when clipped. The
    near/far test is strict (a point exactly on the plane is clipped, as in
    OpenGL); the side test is inclusive so a point exactly on a side plane maps
    to the corresponding window edge instead of being dropped. Points behind
    the camera have negative ``w`` and fail the side test, so they are never
    un-projected through a negative divide.
    """
    x, y, z, w = clip
    if not (abs(x) <= w and abs(y) <= w and -w < z < w):
        return None
    return x / w, y / w, (z / w + 1.0) / 2.0


def project(point, *, width, height, fov_y, near, far, distance):
    """Project one world point to ``(x, y, depth)`` or ``None`` if clipped.

    ``x`` and ``y`` are continuous top-down pixel positions in a
    ``width`` x ``height`` viewport; ``depth`` is the normalized GL window
    depth in ``[0, 1]``. See the module docstring for the tie-break rules.

    This function is the reference implementation: it walks the same steps GL
    takes (model-view translate, projection matrix, clip test, perspective
    divide, viewport and depth-range transform). The intent is that the
    coordinator can compare a renderer against it even when the renderer uses
    a different matrix library.
    """
    width, height, fov_y, near, far = _check_frustum(width, height, fov_y, near, far)
    distance = _check_scalar("distance", distance)
    x, y, z = _check_point(point)

    # Model-view: translate back by distance. Only z changes for a
    # zero-rotation camera.
    eye_z = z - distance

    # Clip space: apply the projection matrix. The matrix multiplies the
    # point on the right, so clip.x = f / aspect * eye.x, clip.z = m[10] *
    # eye.z + m[14], and clip.w = -eye.z (the m[11] entry times eye.z).
    aspect = width / height
    f = 1.0 / math.tan(math.radians(fov_y) / 2.0)
    m10 = (far + near) / (near - far)
    m14 = 2.0 * far * near / (near - far)
    clip = (
        (f / aspect) * x,
        f * y,
        m10 * eye_z + m14,
        -eye_z,
    )

    window = _clip_to_window(clip)
    if window is None:
        return None
    ndc_x, ndc_y, depth = window

    # Viewport: x_win = width / 2 * ndc_x + width / 2, likewise in y, then
    # flip the bottom-left GL origin to top-down. Using width * (ndc_x + 1) / 2
    # keeps the exact centre at width / 2.
    pixel_x = width * (ndc_x + 1.0) / 2.0
    pixel_y = height * (1.0 - ndc_y) / 2.0
    return pixel_x, pixel_y, depth


def _mat4_mul_point(matrix, point) -> tuple[float, float, float, float]:
    """Multiply a 4x4 column-major matrix by an ``(x, y, z, w)`` column.

    Only used by the tests to prove ``projection_matrix`` and ``project`` agree;
    it is not needed at runtime by a GL client (GL does this multiply).
    """
    x, y, z, w = point
    m = matrix
    return (
        m[0] * x + m[4] * y + m[8] * z + m[12] * w,
        m[1] * x + m[5] * y + m[9] * z + m[13] * w,
        m[2] * x + m[6] * y + m[10] * z + m[14] * w,
        m[3] * x + m[7] * y + m[11] * z + m[15] * w,
    )


def project_via_matrix(point, *, width, height, fov_y, near, far, distance):
    """``project`` again, but going through ``projection_matrix`` and a 4x4 multiply.

    The coordinator can use this to show that the matrix it uploads and the
    scalar function produce the same coordinates. It returns the same
    ``(x, y, depth)`` or ``None``.
    """
    width, height, fov_y, near, far = _check_frustum(width, height, fov_y, near, far)
    distance = _check_scalar("distance", distance)
    x, y, z = _check_point(point)
    matrix = projection_matrix(width, height, fov_y, near, far)
    clip = _mat4_mul_point(matrix, (x, y, z - distance, 1.0))
    window = _clip_to_window(clip)
    if window is None:
        return None
    ndc_x, ndc_y, depth = window
    return width * (ndc_x + 1.0) / 2.0, height * (1.0 - ndc_y) / 2.0, depth
