# SPDX-License-Identifier: GPL-3.0-only
"""Clean-room replay of the fixed-function OpenGL lighting pipeline.

The offscreen renderer in :mod:`fidelity.offscreen` deliberately keeps its
lighting independent of OpenGL. This module does the opposite for one narrow,
well-defined question: given a mesh with normals, one material, and one light
whose position is supplied **already in eye space**, what colours does the
native fixed-function pipeline (:data:`GL_LIGHTING` with :data:`GL_LIGHT0`)
produce? It drives the very same Mesa software context through
:class:`fidelity.offscreen._GL` but uses the GL lighting machinery itself rather
than approximating it in Python, so the result is whatever the driver's fixed
function pipeline computes.

Why this exists
---------------
The Windows 95 3D Pipes screensaver used fixed-function OpenGL lighting. To
compare a candidate reconstruction against it we need a trustworthy reference
for "what does native GL lighting do with this material and light". The parent
pipeline owns turning measured pixels into candidate lights and materials; this
module only replays the GL half and reports pixels.

Contract
--------
The entry point is::

    rgb, renderer = render_fixed(width, height, projection, distance, draws,
                                 *, light, material, depth_compare="lequal")

and, for several materials in one frame::

    rgb, renderer = render_fixed_batches(width, height, projection, distance,
                                         batches, *, light, depth_compare="lequal")

``render_fixed_batches`` takes ordered ``(bare_triangles, material)`` pairs and
shares one projection, camera, light, clear, depth buffer, and native GL context
across the whole call. It clears the frame once, draws each batch in order with
its own material, and changes only the material between batches. A later batch
occludes an earlier one where its geometry is nearer, and an equally deep later
batch replaces an earlier one under the default ``"lequal"`` test, so it matches
:func:`fidelity.offscreen.render`. An empty batch draws nothing and an empty
``batches`` iterable renders an all-black frame. `render_fixed` is the
single-material special case; it is built on the same batch path, so its output
is unchanged.

For several frames that only ever grow between clears there is a stream::

    for rgb, renderer in render_fixed_growth(width, height, projection,
                                             distance, updates, *,
                                             light, depth_compare="lequal"):
        ...

``updates`` is an iterable of ``(clear_before, batches)`` pairs, one per frame,
and ``batches`` uses the same ordered ``(bare_triangles, material)`` shape
``render_fixed_batches`` takes. The stream keeps one GL target, one depth
buffer, and one light setup for its whole life: it configures the camera,
projection, and light once, clears once before the first frame, then draws only
the batches each update supplies. ``clear_before`` clears colour and depth
before that frame's draws; the initial clear means a first frame with
``clear_before`` false starts black. ``batches`` may be empty (a repeat frame)
and ``updates`` may be empty (yielding nothing). Because the camera and light
are set once and a clear touches only colour and depth, a cleared frame is
byte-identical to a fresh :func:`render_fixed_batches` call over exactly the
batches drawn since that clear. The caller lists those batches in the same
order in both cases.

The shared arguments mean the same thing for both entry points:

* ``width``, ``height``: positive integer framebuffer size in pixels.
* ``projection``: 16 floats, column-major, loaded verbatim into
  :data:`GL_PROJECTION`.
* ``distance``: a number. The camera is the same as :func:`fidelity.offscreen.render`:
  the eye sits at the origin looking down ``-Z`` and a world point ``(x, y, z)``
  becomes eye space ``(x, y, z - distance)``.
* ``draws`` (single) or the triangles of each batch: an iterable of triangles,
  each triangle three vertices, each vertex ``(world_xyz, normal_xyz)``. Unlike
  the unlit renderer the normals are *used*: they feed :func:`glNormal3f` and
  therefore GL lighting. Unlike :func:`fidelity.offscreen.render`, a draw is
  **not** an ``(triangles, rgb)`` pair. Pass bare meshes (for example the output
  of :func:`fidelity.mesh.cylinder`). If you have ``(mesh, rgb)`` pairs from the
  existing pipeline, pass ``[mesh for mesh, _rgb in pairs]``.
* ``material`` (single) or each batch's material: a :class:`Material` instance
  (or the tuple it wraps). Its ambient, diffuse, and specular are RGBA colours
  and ``shininess`` is the GL exponent. ``GL_COLOR_MATERIAL`` is **not**
  enabled, so the per-vertex colour never overrides the material.
* ``light``: a :class:`Light` instance (or the tuple it wraps). Its
  ``position`` is **already in eye space**: the module sets the light while the
  model-view matrix is identity so GL stores the position verbatim in eye
  space, then restores the camera translation. Passing a world-space position
  would be double-transformed; the tests include a positional check for that.
* ``depth_compare``: ``"less"`` or ``"lequal"`` (default), matching
  :func:`fidelity.offscreen.render`.

Ambient, diffuse, and specular are four-component RGBA; the alpha channel is
accepted because ``glMaterialfv``/``glLightfv`` read an alpha, but only RGB
affects the rendered pixels here. GL clamps negatives to zero when the arrays
are set, which the input validation mirrors by rejecting negative components.

``Light.model_ambient`` sets the scene-wide ambient term separately from
``Light.ambient``, the ambient contribution of light 0. It defaults to black
so a caller can isolate one light without inheriting OpenGL's default gray.

The result is ``(top-down RGB8 bytes, renderer_string)`` with the same byte
layout as :func:`fidelity.offscreen.render`.

State safety
------------
The module borrows the process-wide context from
:class:`fidelity.offscreen._Session` exactly like ``render`` does. Every call
sticks to the same ownership discipline:

* It validates all input (sizes, projection, distance, draws, light, material,
  depth mode) **before** claiming the context, so a malformed call never blocks
  a later render.
* After validation it claims the context through ``_Session.claim()``. While it
  owns the context it records the current states of the lighting-related GL
  enables, matrices, light, and material, switches them to its replay state,
  draws, and then restores each one in a ``finally`` block. That finally runs on
  success, on a driver error, and on any exception raised mid-draw, so the
  default renderer always sees a clean context afterwards.
* Restoration is explicit and unconditional: the module does not rely on GL to
  remember anything for it. ``GL_LIGHTING`` and ``GL_LIGHT0`` are disabled again,
  the light-model ambient, light 0, material, shade model, and matrix mode are
  put back, and the saved model-view and projection matrices are reloaded.

``render_fixed_growth`` follows the same rules but holds the context for its
whole life like :func:`fidelity.offscreen.render_growth`:

* The camera, projection, light, and lighting state are configured once, when
  the first frame is requested, after the stream has claimed the context and
  bound its one target. The lighting snapshot is taken at that moment and
  restored once, when the stream ends however it ends (normal completion,
  ``close()``, a ``throw`` through the generator, or an error).
* Because a clear sets the viewport, depth test, and depth function but never
  the matrices or the light, ``clear_before`` cannot move the camera, shift the
  light, or disable lighting: those are set once and only the colour and depth
  buffers are cleared.
* Configuration and each update are validated as they are reached, before the
  clear or any draw for that frame. A malformed later update therefore raises
  after earlier frames were yielded, and the ``finally`` still restores state
  and releases the context so the next render starts clean.
* While the stream is suspended between frames it owns the context, so calling
  :func:`render_fixed`, :func:`render_fixed_batches`, another
  ``render_fixed_growth``, ``fidelity.offscreen.render``, or
  ``fidelity.offscreen.render_growth`` raises :class:`RenderBusy` before any GL
  work. Exhaust or close the stream first.

Because the context is shared and not thread-safe, all GL calls must run on one
thread, the same rule :mod:`fidelity.offscreen` documents.
* After validation it claims the context through ``_Session.claim()``. While it
  owns the context it records the current states of the lighting-related GL
  enables, matrices, light, and material, switches them to its replay state,
  draws, and then restores each one in a ``finally`` block. That finally runs on
  success, on a driver error, and on any exception raised mid-draw, so the
  default renderer always sees a clean context afterwards.
* Restoration is explicit and unconditional: the module does not rely on GL to
  remember anything for it. ``GL_LIGHTING`` and ``GL_LIGHT0`` are disabled again,
  the light-model ambient, light 0, material, shade model, and matrix mode are
  put back, and the saved model-view and projection matrices are reloaded.

Because the context is shared and not thread-safe, all GL calls must run on one
thread, the same rule :mod:`fidelity.offscreen` documents. A :class:`RenderBusy`
raised while a growth stream owns the context propagates unchanged, before any
state is touched.

This module makes no claim that the supplied lighting is what the original
screensaver used; it only runs the native pipeline for whatever parameters the
caller measures.
"""

from __future__ import annotations

import ctypes
import math
from collections.abc import Iterable
from dataclasses import dataclass

from . import offscreen

__all__ = [
    "Light",
    "Material",
    "NoGLPath",
    "RenderBusy",
    "render_fixed",
    "render_fixed_batches",
    "render_fixed_growth",
]

NoGLPath = offscreen.NoGLPath
RenderBusy = offscreen.RenderBusy

# --- GL enums this module touches (self-contained, like offscreen) -----------

_GL_FALSE = 0
_GL_TRUE = 1
_GL_TRIANGLES = 0x0004
_GL_LESS = 0x0201
_GL_LEQUAL = 0x0203
_GL_DEPTH_TEST = 0x0B71
_GL_CULL_FACE = 0x0B44
_GL_BACK = 0x0405
_GL_CCW = 0x0901
_GL_FRONT = 0x0404
_GL_PROJECTION = 0x1701
_GL_MODELVIEW = 0x1700
_GL_SHADE_MODEL = 0x0B54
_GL_SMOOTH = 0x1D01
_GL_LIGHTING = 0x0B50
_GL_LIGHT0 = 0x4000
_GL_COLOR_MATERIAL = 0x0B57
_GL_LIGHT_MODEL_AMBIENT = 0x0B53
_GL_LIGHT_MODEL_TWO_SIDE = 0x0B52
_GL_MATRIX_MODE = 0x0BA0
_GL_MODELVIEW_MATRIX = 0x0BA6
_GL_PROJECTION_MATRIX = 0x0BA7
_GL_POSITION = 0x1203
_GL_AMBIENT = 0x1200
_GL_DIFFUSE = 0x1201
_GL_SPECULAR = 0x1202
_GL_EMISSION = 0x1600
_GL_SHININESS = 0x1601
_GL_AMBIENT_AND_DIFFUSE = 0x1602
_GL_RENDERER = 0x1F01
_GL_NO_ERROR = 0
_GL_INVALID_ENUM = 0x0500

# Light 0 is a directional source in GL unless position.w is nonzero. A
# positional light uses w = 1; a directional light uses w = 0. The caller states
# which with Light.positional so a world-space vector is never silently treated
# as a point light.
_POSITIONAL_W = 1.0
_DIRECTIONAL_W = 0.0


# --- immutable validated inputs ---------------------------------------------


@dataclass(frozen=True)
class Light:
    """One GL light (light 0) with an eye-space position and RGB(A) colours.

    ``position`` is three eye-space floats. When ``positional`` is true the light
    is a point light at that eye-space location (GL position ``w = 1``);
    otherwise the three values are a direction ``w = 0`` directional light.
    ``ambient``, ``diffuse``, and ``specular`` are RGBA component sequences,
    each a non-negative finite triple or quadruple. ``ambient`` here is the
    light's own ambient colour, distinct from :attr:`Material.ambient`.
    """

    position: tuple[float, float, float]
    ambient: tuple[float, ...]
    diffuse: tuple[float, ...]
    specular: tuple[float, ...]
    positional: bool = True
    model_ambient: tuple[float, ...] = (0.0, 0.0, 0.0, 1.0)

    def __post_init__(self):
        object.__setattr__(self, "position", _validate_vector("light position", self.position))
        object.__setattr__(self, "ambient", _validate_colour("light ambient", self.ambient))
        object.__setattr__(self, "diffuse", _validate_colour("light diffuse", self.diffuse))
        object.__setattr__(self, "specular", _validate_colour("light specular", self.specular))
        object.__setattr__(self, "model_ambient",
                           _validate_colour("light model ambient", self.model_ambient))
        if not isinstance(self.positional, bool):
            raise TypeError(
                f"light positional must be a bool, got {type(self.positional).__name__}"
            )

    @classmethod
    def from_args(cls, value) -> Light:
        """Coerce a :class:`Light` or its positional tuple into a validated light."""
        if isinstance(value, Light):
            return value
        try:
            count = len(value)
            fields = tuple(value)
        except TypeError:
            raise TypeError(
                "light must be a Light or "
                "(position, ambient, diffuse, specular[, positional[, model_ambient]])"
            ) from None
        if count in (4, 5, 6):
            return cls(*fields)
        raise ValueError(
            "light must have 4 to 6 values "
            f"(position, ambient, diffuse, specular[, positional[, model_ambient]]), got {count}"
        )


@dataclass(frozen=True)
class Material:
    """One GL material with RGB(A) ambient, diffuse, specular and a shininess.

    ``ambient``, ``diffuse``, and ``specular`` are RGBA component sequences of
    non-negative finite numbers. ``shininess`` is a non-negative GL exponent;
    unlike a physically tiny value it is passed straight through, so the
    caller's measured number reaches the driver unchanged. ``emission``
    defaults to black, meaning the material emits nothing.
    """

    ambient: tuple[float, ...]
    diffuse: tuple[float, ...]
    specular: tuple[float, ...]
    shininess: float
    emission: tuple[float, ...] = (0.0, 0.0, 0.0, 1.0)

    def __post_init__(self):
        object.__setattr__(self, "ambient", _validate_colour("material ambient", self.ambient))
        object.__setattr__(self, "diffuse", _validate_colour("material diffuse", self.diffuse))
        object.__setattr__(self, "specular", _validate_colour("material specular", self.specular))
        object.__setattr__(self, "emission", _validate_colour("material emission", self.emission))
        shininess = _validate_finite("shininess", self.shininess)
        if not 0.0 <= shininess <= 128.0:
            raise ValueError(f"shininess must be in OpenGL's range [0, 128], got {shininess!r}")
        object.__setattr__(self, "shininess", shininess)

    @classmethod
    def from_args(cls, value) -> Material:
        """Coerce a :class:`Material` or its positional tuple into a validated one."""
        if isinstance(value, Material):
            return value
        try:
            count = len(value)
            fields = tuple(value)
        except TypeError:
            raise TypeError(
                "material must be a Material or "
                "(ambient, diffuse, specular, shininess[, emission])"
            ) from None
        if count == 4:
            return cls(*fields)
        if count == 5:
            return cls(*fields)
        raise ValueError(
            "material must have 4 or 5 values "
            f"(ambient, diffuse, specular, shininess[, emission]), got {count}"
        )


# --- validation --------------------------------------------------------------


def _floats(value, what: str) -> list[float]:
    try:
        numbers = [float(v) for v in value]
    except TypeError:
        raise TypeError(f"{what} must be a sequence of numbers") from None
    for number in numbers:
        if not math.isfinite(number):
            raise ValueError(f"non-finite number in {what}: {number!r}")
    return numbers


def _validate_finite(name: str, value) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number, got bool")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return number


def _validate_vector(name: str, value) -> tuple[float, float, float]:
    numbers = _floats(value, name)
    if len(numbers) != 3:
        raise ValueError(f"{name} must have 3 values, got {len(numbers)}")
    return numbers[0], numbers[1], numbers[2]


def _validate_colour(name: str, value) -> tuple[float, ...]:
    """Return a 3- or 4-tuple of RGBA components, all finite and non-negative."""
    numbers = _floats(value, name)
    if len(numbers) not in (3, 4):
        raise ValueError(
            f"{name} must have 3 or 4 values, got {len(numbers)}"
        )
    for component in numbers:
        if component < 0.0:
            raise ValueError(
                f"{name} components must be non-negative, got {component!r}"
            )
    if len(numbers) == 3:
        numbers = numbers + [1.0]
    return tuple(numbers)


def _validate_size(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


def _validate_projection(projection) -> list[float]:
    matrix = _floats(projection, "projection")
    if len(matrix) != 16:
        raise ValueError(f"projection must have 16 values, got {len(matrix)}")
    return matrix


def _validate_distance(distance) -> float:
    return _validate_finite("distance", distance)


def _validate_depth(depth_compare) -> int:
    if depth_compare == "less":
        return _GL_LESS
    if depth_compare == "lequal":
        return _GL_LEQUAL
    raise ValueError("depth_compare must be 'less' or 'lequal'")


def _validate_draws(draws: Iterable) -> list[list[tuple[tuple, tuple]]]:
    """Flatten ``draws`` into validated triangles of ``(position, normal)`` pairs.

    ``draws`` is an iterable of triangles; each triangle holds three vertices,
    each vertex a ``(position, normal)`` pair of 3-component finite vectors.
    This matches :func:`fidelity.offscreen.render`'s per-draw triangle shape but
    without the ``(triangles, rgb)`` wrapper: one material colours the whole
    call, so a per-draw colour would be meaningless. Pass bare meshes (such as
    :func:`fidelity.mesh.cylinder`), concatenated if there are several.
    """
    try:
        raw = list(draws)
    except TypeError:
        raise ValueError("draws must be an iterable of triangles") from None
    triangles: list[list[tuple[tuple, tuple]]] = []
    for triangle in raw:
        try:
            vertices = list(triangle)
        except TypeError:
            raise ValueError(
                "each draw must be a triangle (an iterable of vertices)"
            ) from None
        if len(vertices) != 3:
            raise ValueError(
                f"a triangle needs 3 vertices, got {len(vertices)}"
            )
        checked: list[tuple[tuple, tuple]] = []
        for vertex in vertices:
            try:
                position, normal = vertex
            except (TypeError, ValueError):
                raise ValueError(
                    "each vertex must be a (position, normal) pair"
                ) from None
            point = _floats(position, "vertex position")
            offset = _floats(normal, "vertex normal")
            if len(point) != 3 or len(offset) != 3:
                raise ValueError("positions and normals must have 3 values")
            checked.append((tuple(point), tuple(offset)))
        triangles.append(checked)
    return triangles


def _validate_batches(batches) -> list[tuple[list[list[tuple[tuple, tuple]]], Material]]:
    """Flatten ``batches`` into ordered ``(triangles, Material)`` pairs.

    ``batches`` is an iterable of ``(bare_triangles, material)`` pairs, where
    ``bare_triangles`` has the same shape :func:`render_fixed` accepts for
    ``draws`` and ``material`` is a :class:`Material` or its tuple. Empty
    batches are allowed and draw nothing; an empty batch list is allowed and
    renders an all-black frame. Every batch is validated here, before the GL
    context is claimed, so a bad material in the last batch never leaves a
    half-drawn frame.
    """
    try:
        raw = list(batches)
    except TypeError:
        raise ValueError(
            "batches must be an iterable of (triangles, material) pairs"
        ) from None
    checked = []
    for index, batch in enumerate(raw):
        try:
            triangles, material = batch
        except (TypeError, ValueError):
            raise ValueError(
                f"batch {index} must be a (triangles, material) pair"
            ) from None
        checked.append(
            (_validate_draws(triangles), Material.from_args(material))
        )
    return checked


class _Request:
    """A fully validated render request, ready to run against a live context.

    ``batches`` holds ordered ``(triangles, material)`` pairs. The single
    material renderer builds a one-element list from its ``material`` argument,
    so both entry points share the same drawing path.
    """

    __slots__ = (
        "batches", "depth_func", "distance", "height", "light", "matrix",
        "width",
    )

    def __init__(self, width, height, matrix, distance, batches, light,
                 depth_func):
        self.width = width
        self.height = height
        self.matrix = matrix
        self.distance = distance
        self.batches = batches
        self.light = light
        self.depth_func = depth_func


def _validate_request(width, height, projection, distance, batches, light,
                      depth_compare) -> _Request:
    """Validate every argument without touching GL so errors precede any claim."""
    width = _validate_size("width", width)
    height = _validate_size("height", height)
    matrix = _validate_projection(projection)
    distance = _validate_distance(distance)
    triangle_batches = _validate_batches(batches)
    checked_light = Light.from_args(light)
    depth_func = _validate_depth(depth_compare)
    return _Request(width, height, matrix, distance, triangle_batches,
                    checked_light, depth_func)


# --- GL plumbing -------------------------------------------------------------


class _FixedContext:
    """Thin typed-glue wrapper around a live :class:`fidelity.offscreen._GL`.

    All entry points are fetched through ``gl.cmd`` (the same mechanism the
    unlit renderer uses) and cached for the life of the wrapper. Every method
    here is a direct GL call; the orchestration and state save/restore live in
    :func:`_draw_fixed`.
    """

    def __init__(self, gl):
        c = ctypes
        self.gl = gl
        self._enable = gl.cmd("glEnable", None, c.c_uint)
        self._disable = gl.cmd("glDisable", None, c.c_uint)
        self._is_enabled = gl.cmd("glIsEnabled", c.c_ubyte, c.c_uint)
        self._matrix_mode = gl.cmd("glMatrixMode", None, c.c_uint)
        self._load_identity = gl.cmd("glLoadIdentity", None)
        self._load_matrixf = gl.cmd(
            "glLoadMatrixf", None, c.POINTER(c.c_float)
        )
        self._translatef = gl.cmd("glTranslatef", None, c.c_float, c.c_float, c.c_float)
        self._push_matrix = gl.cmd("glPushMatrix", None)
        self._pop_matrix = gl.cmd("glPopMatrix", None)
        self._get_floatv = gl.cmd(
            "glGetFloatv", None, c.c_uint, c.POINTER(c.c_float)
        )
        self._get_integerv = gl.cmd(
            "glGetIntegerv", None, c.c_uint, c.POINTER(c.c_int)
        )
        self._get_booleanv = gl.cmd(
            "glGetBooleanv", None, c.c_uint, c.POINTER(c.c_ubyte)
        )
        # Light and material parameters are not global state: they are read with
        # glGetLightfv / glGetMaterialfv. glGetFloatv raises GL_INVALID_ENUM for
        # GL_POSITION, GL_AMBIENT, and friends.
        self._get_lightfv = gl.cmd(
            "glGetLightfv", None, c.c_uint, c.c_uint, c.POINTER(c.c_float)
        )
        self._get_materialfv = gl.cmd(
            "glGetMaterialfv", None, c.c_uint, c.c_uint, c.POINTER(c.c_float)
        )
        self._get_error = gl.cmd("glGetError", c.c_uint)
        self._shade_model = gl.cmd("glShadeModel", None, c.c_uint)
        self._light_model = gl.cmd(
            "glLightModelfv", None, c.c_uint, c.POINTER(c.c_float)
        )
        self._lightfv = gl.cmd(
            "glLightfv", None, c.c_uint, c.c_uint, c.POINTER(c.c_float)
        )
        self._materialfv = gl.cmd(
            "glMaterialfv", None, c.c_uint, c.c_uint, c.POINTER(c.c_float)
        )
        self._normal3f = gl.cmd("glNormal3f", None, c.c_float, c.c_float, c.c_float)
        self._begin = gl.cmd("glBegin", None, c.c_uint)
        self._end = gl.cmd("glEnd", None)
        self._vertex3f = gl.cmd("glVertex3f", None, c.c_float, c.c_float, c.c_float)
        self._cull_face = gl.cmd("glCullFace", None, c.c_uint)
        self._front_face = gl.cmd("glFrontFace", None, c.c_uint)
        self._depth_func = gl.cmd("glDepthFunc", None, c.c_uint)
        self._clear_color = gl.cmd(
            "glClearColor", None, c.c_float, c.c_float, c.c_float, c.c_float
        )
        self._clear = gl.cmd("glClear", None, c.c_uint)
        self._viewport = gl.cmd(
            "glViewport", None, c.c_int, c.c_int, c.c_int, c.c_int
        )
        self._finish = gl.cmd("glFinish", None)
        self._pixel_storei = gl.cmd("glPixelStorei", None, c.c_uint, c.c_int)
        self._read_pixels = gl.cmd(
            "glReadPixels", None,
            c.c_int, c.c_int, c.c_int, c.c_int,
            c.c_uint, c.c_uint, c.c_void_p,
        )

    # -- state queries and setters -------------------------------------------

    def enabled(self, cap: int) -> bool:
        return bool(self._is_enabled(cap))

    def set_enabled(self, cap: int, on: bool) -> None:
        (self._enable if on else self._disable)(cap)

    def get_floats(self, enum: int, count: int) -> list[float]:
        buffer = (ctypes.c_float * count)()
        self._get_floatv(enum, buffer)
        return list(buffer)

    def get_light_floats(self, pname: int, count: int) -> list[float]:
        buffer = (ctypes.c_float * count)()
        self._get_lightfv(_GL_LIGHT0, pname, buffer)
        return list(buffer)

    def get_material_floats(self, pname: int, count: int) -> list[float]:
        # Only the front material changes in this single-sided replay.
        buffer = (ctypes.c_float * count)()
        self._get_materialfv(_GL_FRONT, pname, buffer)
        return list(buffer)

    def get_int(self, enum: int) -> int:
        value = ctypes.c_int(0)
        self._get_integerv(enum, ctypes.byref(value))
        return value.value

    def get_bool(self, enum: int) -> bool:
        """Read a boolean state that is a light-model parameter, not a capability.

        ``GL_LIGHT_MODEL_TWO_SIDE`` and ``GL_COLOR_MATERIAL`` are queryable this
        way; ``glIsEnabled`` raises ``GL_INVALID_ENUM`` for light-model
        parameters, so the snapshot uses this for two-side.
        """
        value = ctypes.c_ubyte(0)
        self._get_booleanv(enum, ctypes.byref(value))
        return bool(value.value)

    def check_error(self) -> int:
        """Return the next pending GL error, or :data:`_GL_NO_ERROR`."""
        return self._get_error()

    def raise_on_error(self, where: str) -> None:
        error = self.check_error()
        if error != _GL_NO_ERROR:
            raise RuntimeError(f"GL error {hex(error)} while {where}")

    def matrix_mode(self, mode: int) -> None:
        self._matrix_mode(mode)

    def load_identity(self) -> None:
        self._load_identity()

    def load_matrix(self, values) -> None:
        self._load_matrixf((ctypes.c_float * 16)(*values))

    def translate(self, x: float, y: float, z: float) -> None:
        self._translatef(x, y, z)

    def push_matrix(self) -> None:
        self._push_matrix()

    def pop_matrix(self) -> None:
        self._pop_matrix()

    def shade_model(self, mode: int) -> None:
        self._shade_model(mode)

    def light_model(self, pname: int, values4) -> None:
        self._light_model(pname, (ctypes.c_float * 4)(*values4))

    def light_model_two_side(self, on: bool) -> None:
        # Two-side is a light-model parameter set with glLightModeli, not an
        # enableable capability, so glEnable would raise GL_INVALID_ENUM.
        self.gl.cmd("glLightModeli", None, ctypes.c_uint, ctypes.c_int)(
            _GL_LIGHT_MODEL_TWO_SIDE, _GL_TRUE if on else _GL_FALSE
        )

    def light(self, pname: int, values) -> None:
        self._lightfv(_GL_LIGHT0, pname, (ctypes.c_float * len(values))(*values))

    def material(self, pname: int, values4) -> None:
        self._materialfv(_GL_FRONT, pname, (ctypes.c_float * 4)(*values4))

    def normal(self, n) -> None:
        self._normal3f(n[0], n[1], n[2])

    def triangle_begin(self) -> None:
        self._begin(_GL_TRIANGLES)

    def triangle_end(self) -> None:
        self._end()

    def vertex(self, p) -> None:
        self._vertex3f(p[0], p[1], p[2])

    def begin_clear(self, width: int, height: int, depth_func: int) -> None:
        self._viewport(0, 0, width, height)
        self._disable(0x0BE2)  # GL_BLEND off, matching offscreen.begin_frame
        self._enable(_GL_DEPTH_TEST)
        self._enable(_GL_CULL_FACE)
        self._cull_face(_GL_BACK)
        self._front_face(_GL_CCW)
        self._depth_func(depth_func)
        self.clear()

    def clear(self) -> None:
        """Clear colour and depth only.

        The viewport, depth test, cull state, and depth function are set by
        :meth:`begin_clear`; a growth stream calls that once and then calls
        :meth:`clear` for each ``clear_before`` update, so a clear never resets
        the camera or light.
        """
        self._clear_color(0.0, 0.0, 0.0, 1.0)
        self._clear(offscreen._GL_COLOR_BUFFER_BIT | offscreen._GL_DEPTH_BUFFER_BIT)

    def finish(self) -> None:
        self._finish()

    def read_rgb(self, width: int, height: int) -> bytes:
        # Reuse the offscreen reader so byte layout stays identical.
        return self.gl.read_rgb(width, height)

    def renderer_string(self) -> str:
        return self.gl.string(_GL_RENDERER)


def _as4(values: tuple[float, ...]) -> tuple[float, float, float, float]:
    """Return an RGBA 4-tuple from the validated 3- or 4-tuple."""
    return (values[0], values[1], values[2], values[3])


class _Snapshot:
    """The lighting-relevant GL state captured before a call mutates it."""

    __slots__ = (
        "cap_color_material",
        "cap_light0",
        "cap_lighting",
        "cap_two_side",
        "light_ambient",
        "light_diffuse",
        "light_model_ambient",
        "light_positional",
        "light_specular",
        "material_ambient",
        "material_diffuse",
        "material_emission",
        "material_shininess",
        "material_specular",
        "matrix_mode",
        "modelview",
        "projection",
        "shade_model",
    )

    @classmethod
    def capture(cls, ctx: _FixedContext) -> _Snapshot:
        snap = cls()
        snap.cap_lighting = ctx.enabled(_GL_LIGHTING)
        snap.cap_light0 = ctx.enabled(_GL_LIGHT0)
        snap.cap_color_material = ctx.enabled(_GL_COLOR_MATERIAL)
        # Two-side is a light-model parameter (queryable with glGetBooleanv),
        # not an enableable capability, so glIsEnabled would raise here.
        snap.cap_two_side = ctx.get_bool(_GL_LIGHT_MODEL_TWO_SIDE)
        snap.shade_model = ctx.get_int(_GL_SHADE_MODEL)
        snap.light_model_ambient = ctx.get_floats(_GL_LIGHT_MODEL_AMBIENT, 4)
        snap.light_positional = ctx.get_light_floats(_GL_POSITION, 4)
        snap.light_ambient = ctx.get_light_floats(_GL_AMBIENT, 4)
        snap.light_diffuse = ctx.get_light_floats(_GL_DIFFUSE, 4)
        snap.light_specular = ctx.get_light_floats(_GL_SPECULAR, 4)
        snap.material_ambient = ctx.get_material_floats(_GL_AMBIENT, 4)
        snap.material_diffuse = ctx.get_material_floats(_GL_DIFFUSE, 4)
        snap.material_specular = ctx.get_material_floats(_GL_SPECULAR, 4)
        snap.material_shininess = ctx.get_material_floats(_GL_SHININESS, 1)[0]
        snap.material_emission = ctx.get_material_floats(_GL_EMISSION, 4)
        # Remember which matrix mode the caller left active, then read both
        # matrices. GL_MATRIX_MODE is its own enum, distinct from the mode
        # values themselves.
        snap.matrix_mode = ctx.get_int(_GL_MATRIX_MODE)
        ctx.matrix_mode(_GL_MODELVIEW)
        snap.modelview = ctx.get_floats(_GL_MODELVIEW_MATRIX, 16)
        ctx.matrix_mode(_GL_PROJECTION)
        snap.projection = ctx.get_floats(_GL_PROJECTION_MATRIX, 16)
        ctx.matrix_mode(snap.matrix_mode)
        return snap

    def restore(self, ctx: _FixedContext) -> None:
        """Put every captured value back; called from a ``finally`` block."""
        ctx.set_enabled(_GL_LIGHTING, self.cap_lighting)
        ctx.set_enabled(_GL_LIGHT0, self.cap_light0)
        ctx.set_enabled(_GL_COLOR_MATERIAL, False)
        ctx.light_model_two_side(self.cap_two_side)
        ctx.shade_model(self.shade_model)
        ctx.light_model(_GL_LIGHT_MODEL_AMBIENT, self.light_model_ambient)
        # Re-setting light and material while the matrices are identity would
        # re-transform a positional light; the transform happened when the light
        # was first set (identity at that moment), so write the stored eye-space
        # values back under identity as well for a byte-identical round trip.
        ctx.matrix_mode(_GL_MODELVIEW)
        ctx.load_identity()
        ctx.light(_GL_POSITION, self.light_positional)
        ctx.light(_GL_AMBIENT, self.light_ambient)
        ctx.light(_GL_DIFFUSE, self.light_diffuse)
        ctx.light(_GL_SPECULAR, self.light_specular)
        ctx.material(_GL_AMBIENT, self.material_ambient)
        ctx.material(_GL_DIFFUSE, self.material_diffuse)
        ctx.material(_GL_SPECULAR, self.material_specular)
        # glMaterialfv for shininess takes a single float; use a 1-array.
        ctx.gl.cmd("glMaterialf", None, ctypes.c_uint, ctypes.c_uint, ctypes.c_float)(
             _GL_FRONT, _GL_SHININESS, self.material_shininess
        )
        ctx.material(_GL_EMISSION, self.material_emission)
        ctx.set_enabled(_GL_COLOR_MATERIAL, self.cap_color_material)
        # Restore both matrices exactly as they were, then the active mode.
        ctx.matrix_mode(_GL_MODELVIEW)
        ctx.load_matrix(self.modelview)
        ctx.matrix_mode(_GL_PROJECTION)
        ctx.load_matrix(self.projection)
        ctx.matrix_mode(self.matrix_mode)


def _apply_material(ctx: _FixedContext, material: Material) -> None:
    """Set the front face's ambient, diffuse, specular, shininess, emission."""
    ctx.material(_GL_AMBIENT, _as4(material.ambient))
    ctx.material(_GL_DIFFUSE, _as4(material.diffuse))
    ctx.material(_GL_SPECULAR, _as4(material.specular))
    ctx.gl.cmd("glMaterialf", None, ctypes.c_uint, ctypes.c_uint, ctypes.c_float)(
        _GL_FRONT, _GL_SHININESS, material.shininess
    )
    ctx.material(_GL_EMISSION, _as4(material.emission))


def _apply_lighting_state(ctx: _FixedContext, light: Light, distance: float,
                          projection) -> None:
    """Switch GL into this module's replay state (caller keeps the snapshot).

    The material is set later, once per batch, so the light, matrices, and
    enables are configured here and only the material changes between batches.
    """
    # Colour material must be off or per-vertex colour would override the
    # material; two-sided lighting is off so backfaces (which are culled anyway)
    # never contribute a different ambient; smooth shading matches the
    # per-vertex normals the mesh supplies.
    ctx.set_enabled(_GL_COLOR_MATERIAL, False)
    ctx.light_model_two_side(False)
    ctx.shade_model(_GL_SMOOTH)

    # Projection first, then model view. The light position is an eye-space
    # value, so it must be set while the model-view matrix is identity: GL
    # transforms glLightfv(GL_POSITION) by the current model-view at call time.
    ctx.matrix_mode(_GL_PROJECTION)
    ctx.load_identity()
    ctx.load_matrix(projection)

    ctx.matrix_mode(_GL_MODELVIEW)
    ctx.load_identity()

    ctx.light_model(_GL_LIGHT_MODEL_AMBIENT, _as4(light.model_ambient))
    w = _POSITIONAL_W if light.positional else _DIRECTIONAL_W
    ctx.light(_GL_POSITION, (*light.position, w))
    ctx.light(_GL_AMBIENT, _as4(light.ambient))
    ctx.light(_GL_DIFFUSE, _as4(light.diffuse))
    ctx.light(_GL_SPECULAR, _as4(light.specular))

    # Only now translate the camera. The light already sits in eye space; a
    # later glLightfv would apply this translation again (double transform), so
    # nothing here re-sets the light after the translation.
    ctx.translate(0.0, 0.0, -float(distance))

    ctx.set_enabled(_GL_LIGHTING, True)
    ctx.set_enabled(_GL_LIGHT0, True)


def _draw_triangles(ctx: _FixedContext, triangles) -> None:
    ctx.triangle_begin()
    try:
        for triangle in triangles:
            for position, normal in triangle:
                ctx.normal(normal)
                ctx.vertex(position)
    finally:
        ctx.triangle_end()


def _draw_batches(ctx: _FixedContext, batches) -> None:
    """Draw ordered ``(triangles, material)`` batches into one shared frame."""
    for triangles, material in batches:
        _apply_material(ctx, material)
        _draw_triangles(ctx, triangles)


def _run(ctx: _FixedContext, request: _Request) -> tuple[bytes, str]:
    """Draw the request on a bound target and return the snapshot bytes."""
    snapshot = _Snapshot.capture(ctx)
    try:
        _apply_lighting_state(ctx, request.light, request.distance, request.matrix)
        ctx.raise_on_error("applying lighting state")
        ctx.begin_clear(request.width, request.height, request.depth_func)
        _draw_batches(ctx, request.batches)
        ctx.raise_on_error("drawing lit triangles")
        ctx.finish()
        return ctx.read_rgb(request.width, request.height), ctx.renderer_string()
    finally:
        snapshot.restore(ctx)


def _render_request(request: _Request) -> tuple[bytes, str]:
    """Claim the shared context, bind the target, run, and always release."""
    gl = offscreen._Session.claim()
    try:
        ctx = _FixedContext(gl)
        gl.bind_target(request.width, request.height)
        return _run(ctx, request)
    finally:
        offscreen._Session.release()


def render_fixed(width, height, projection, distance, draws, *, light, material,
                 depth_compare="lequal"):
    """Render ``draws`` through native GL lighting and return ``(RGB8, renderer)``.

    See the module docstring for the full contract. All arguments are validated
    before the shared context is claimed, so a malformed call raises
    ``TypeError``/``ValueError`` and never blocks a later render. The context's
    lighting-related state is captured before the call and restored in a
    ``finally`` block on success or error. Raises :class:`NoGLPath` when no
    offscreen software GL path is available and :class:`RenderBusy` when a
    growth stream from :mod:`fidelity.offscreen` still owns the context.

    ``draws`` is an iterable of triangles (each three ``(position, normal)``
    vertices), matching :func:`fidelity.offscreen.render`'s per-draw triangle
    shape but **without** the ``(triangles, rgb)`` wrapper: the single
    ``material`` supplies colour, so pass bare meshes such as
    :func:`fidelity.mesh.cylinder` or the meshes lifted from ``(mesh, rgb)``
    pairs. ``light`` and ``material`` accept :class:`Light`/:class:`Material`
    instances or the equivalent tuples.
    """
    request = _validate_request(width, height, projection, distance,
                                [(draws, material)], light, depth_compare)
    return _render_request(request)


def render_fixed_batches(width, height, projection, distance, batches, *,
                         light, depth_compare="lequal"):
    """Render ordered ``(bare_triangles, material)`` batches and return pixels.

    This is the multi-material companion of :func:`render_fixed`. The camera,
    projection, light, and depth buffer are shared by the whole call: the
    frame is cleared once, every batch is drawn into that same clear and depth
    buffer in order, and only the material changes between batches. A later
    batch therefore occludes an earlier one where its geometry is nearer, and
    an equally deep later batch replaces an earlier one under the default
    ``"lequal"`` depth test, matching :func:`fidelity.offscreen.render`.

    ``batches`` is an iterable of ``(triangles, material)`` pairs. Triangles
    are the bare shape :func:`render_fixed` takes for ``draws``; ``material``
    is a :class:`Material` or its tuple. An empty batch draws nothing and an
    empty ``batches`` iterable yields an all-black frame.

    Like :func:`render_fixed`, every argument and every batch is validated
    before the shared context is claimed, so a bad second batch fails without
    drawing a first. Context state is restored in a ``finally`` block on
    success or error, and the context is always released. Raises
    :class:`NoGLPath`, :class:`RenderBusy`, ``TypeError``, or ``ValueError`` as
    :func:`render_fixed` does.
    """
    request = _validate_request(width, height, projection, distance, batches,
                                light, depth_compare)
    return _render_request(request)


def _validate_update(update) -> tuple[bool, list[tuple[list, Material]]]:
    """Return ``(clear_before, validated_batches)`` for one stream update.

    ``update`` is a ``(clear_before, batches)`` pair. ``clear_before`` must be a
    real ``bool`` (0/1 are rejected because accepting them would let a typo
    silently decide whether a frame resets the scene), and ``batches`` must be
    iterable with the same ``(bare_triangles, material)`` shape
    :func:`render_fixed_batches` takes. Both are checked here, before the frame
    clears or draws anything.
    """
    try:
        clear_before, batches = update
    except (TypeError, ValueError):
        raise ValueError(
            "each update must be a (clear_before, batches) pair"
        ) from None
    if not isinstance(clear_before, bool):
        raise TypeError(
            "clear_before must be a bool, got "
            f"{type(clear_before).__name__}"
        )
    try:
        # Probe for iteration without consuming: the stream draws lazily, so a
        # non-iterable batches value must fail here rather than mid-frame.
        iter(batches)
    except TypeError:
        raise ValueError(
            "batches must be an iterable of (triangles, material) pairs"
        ) from None
    return clear_before, _validate_batches(batches)


def render_fixed_growth(width, height, projection, distance, updates, *,
                        light, depth_compare="lequal"):
    """Yield ``(RGB8, renderer)`` per update, drawing only new lit batches.

    This is the append-only companion of :func:`render_fixed_batches`, matching
    :func:`fidelity.offscreen.render_growth` for the native lighting pipeline.
    ``updates`` yields ``(clear_before, batches)`` pairs, one per frame, where
    ``batches`` is the ordered ``(bare_triangles, material)`` list
    :func:`render_fixed_batches` takes. The one target, depth buffer, camera,
    projection, and light are configured once; the colour and depth buffers are
    cleared once before the first frame and again before any frame whose
    ``clear_before`` is true. A cleared frame is byte-identical to a fresh
    :func:`render_fixed_batches` over the batches drawn since that clear.

    The camera, light, and lighting arguments are validated when the first
    frame is requested rather than when this generator function is called; each
    update is validated as it is reached, before that frame clears or draws.
    The generator owns the offscreen context from its first frame until it
    ends: calling any other render while it is suspended raises
    :class:`RenderBusy`. Its lighting snapshot is restored and the context
    released in a ``finally`` block on normal completion, ``close()``, a
    ``throw`` through the generator, and any error (including a malformed later
    update), so a later render starts clean. Raises :class:`NoGLPath`,
    :class:`RenderBusy`, ``TypeError``, or ``ValueError`` as the other entry
    points do.
    """
    request = _validate_request(width, height, projection, distance, (),
                                light, depth_compare)
    try:
        frame_iterator = iter(updates)
    except TypeError:
        raise ValueError("updates must be an iterable of update pairs") from None
    del updates

    gl = offscreen._Session.claim()
    try:
        ctx = _FixedContext(gl)
        # The lighting snapshot is taken once so this stream restores the state
        # the context had before it started, not its own per-frame replay state.
        # Capture before binding or drawing so a failure still restores it.
        snapshot = _Snapshot.capture(ctx)
        try:
            gl.bind_target(request.width, request.height)
            _apply_lighting_state(ctx, request.light, request.distance,
                                  request.matrix)
            ctx.raise_on_error("applying lighting state")
            ctx.begin_clear(request.width, request.height, request.depth_func)
            ctx.raise_on_error("clearing the growth target")
            for update in frame_iterator:
                clear_before, batches = _validate_update(update)
                if clear_before:
                    ctx.clear()
                _draw_batches(ctx, batches)
                ctx.raise_on_error("drawing lit growth batches")
                ctx.finish()
                yield (ctx.read_rgb(request.width, request.height),
                       ctx.renderer_string())
        finally:
            snapshot.restore(ctx)
    finally:
        offscreen._Session.release()
