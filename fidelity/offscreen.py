# SPDX-License-Identifier: GPL-3.0-only
"""Offscreen fixed-function OpenGL renderer for Pipes fidelity tests.

This module renders a small synthetic scene through the same style of
fixed-function OpenGL pipeline the original Windows 95 3D Pipes screensaver
used (immediate-mode triangles, a projection matrix, a depth test). It exists
so the geometry and camera workers can check silhouettes and depth before any
application lighting is guessed. It does *not* try to reproduce the saver's
lighting, colour rules, or tessellation.

Pipeline
--------
The renderer uses Mesa's software rasteriser (``llvmpipe``) through EGL on the
surfaceless platform. No window, display server, or host configuration is
needed. The trusted pieces are found at runtime:

* ``libEGL.so.1`` from libglvnd, the vendor dispatcher.
* The Mesa software device that ``eglQueryDevicesEXT`` reports as
  ``EGL_MESA_device_software``.
* The GL 2.1 compatibility context it provides (Mesa 26.3 on this host, so the
  reported GL version is 4.6 compatibility, which still exposes the fixed
  function entry points used here).

Everything is drawn into a framebuffer object with an RGBA8 colour
renderbuffer and a 24-bit depth renderbuffer, then read back with
``glReadPixels`` and converted to tightly packed top-down RGB8. GL reports rows
bottom up; this module flips them so row 0 is the top of the image.

Contract
--------
:func:`render` has the signature::

    rgb, renderer = render(width, height, projection, distance, draws,
                           *, light_direction=None, material=None)

* ``width``, ``height``: positive integer framebuffer size in pixels.
* ``projection``: 16 floats, column-major, exactly what ``glLoadMatrixf``
  expects. They are loaded verbatim into ``GL_PROJECTION``; this module makes
  no assumption about field of view, aspect, or clipping planes.
* ``distance``: a number. The model-view matrix is identity except for a
  translation of ``-distance`` along world +Z, applied after the fixed-function
  model-view convention. A world point ``(x, y, z)`` becomes eye-space
  ``(x, y, z - distance)``, and fixed-function views the scene along the
  negative Z axis (the conventional OpenGL camera look direction). Therefore
  geometry is in front of the camera when ``z - distance < 0``, that is
  ``z < distance``, and the projection's near/far planes apply to
  ``z - distance``. With ``distance = 0`` the caller may simply place geometry
  at negative z, which is the fixed-function default.
* ``draws``: an iterable of ``(triangles, rgb)`` pairs. ``triangles`` is an
  iterable of triangles; each triangle is three vertices; each vertex is
  ``(world_xyz, normal_xyz)``. ``rgb`` is a float triple interpreted as the
  current colour in linear 0..1 space, exactly as ``glColor3f`` would take it.
  Normals are accepted and validated but unused unless ``light_direction`` is
  supplied; with no lighting options the output is exactly unlit.

Lighting (optional, experimental)
---------------------------------
``light_direction`` is a nonzero XYZ vector; it is normalised and treated as a
directional light ``L``. Without ``material`` the retained behaviour is a plain
per-vertex diffuse term: the colour is ``rgb * max(N dot L, 0)``.

``material`` is an optional ``(ambient, specular, shininess)`` tuple of three
non-negative finite scalars, and requires ``light_direction``. With it, each
vertex's RGB is computed independently of OpenGL's lighting pipeline:

    base_rgb * (ambient + max(N dot L, 0))
        + specular * max(N dot normalize(L + V), 0) ** shininess

where ``N`` is the supplied normal (assumed unit length, as produced by
:mod:`mesh`) and ``V`` is the fixed eye-space view direction ``(0, 0, 1)``
towards the eye; the model-view matrix here is only a Z translation, so ``V``
is the same for every vertex. The specular term is skipped when ``N dot L <= 0``,
when ``L + V`` is degenerate (facing away or exactly along ``-L``), or when
``specular`` is zero. The result is clamped per channel to 0..1 in linear space
before conversion to display bytes.

This is an experimental, independently chosen lighting model. It does not claim
to match the original screensaver's lighting.

The return value is ``(rgb_bytes, renderer_string)`` where ``rgb_bytes`` is
``width * height * 3`` bytes in top-down row order and ``renderer_string`` is
the ``glGetString(GL_RENDERER)`` text.

Backfaces are drawn culled (``GL_CCW`` front, ``GL_BACK`` culled) to match the
winding convention in :mod:`mesh`. The depth test is ``GL_LESS`` and the colour
buffer is cleared to black with every call, so repeated calls with the same
inputs are byte-for-byte repeatable.

When no working GL path is found, :func:`render` raises :class:`NoGLPath` with
a message listing what was tried. Callers that want to skip tests should catch
that exception rather than testing for hardware themselves.

Append-only growth stream
-------------------------
:func:`render_growth` renders a scene that only ever grows between clears.
Instead of redrawing every triangle on every frame, it keeps one framebuffer
and adds only the triangles drawn since the previous frame::

    for rgb, renderer in render_growth(width, height, projection, distance, updates):
        ...

``updates`` is an iterable of ``(clear_before, new_draws)`` pairs, one per
frame, using the same ``new_draws`` shape as :func:`render`. ``clear_before``
clears colour and depth before that frame's draws; the framebuffer is also
cleared once before the first frame, so a first frame with ``clear_before``
false starts black. ``new_draws`` may be empty (a repeat frame) and
``updates`` may be empty. The generator produces one ``(rgb, renderer)`` pair
per update. Tests compare those bytes with :func:`render` given every draw
since the last clear. The caller supplies the same order in both cases.
Depth values are quantized by the renderer. For equal quantized depths,
``"lequal"`` (the default) accepts the later fragment, while ``"less"``
keeps the earlier one.

Draws are also streamed, not deduplicated: a draw listed again is drawn again.
That is idempotent for opaque geometry at distinct depths, and matches what a
full redraw listing it twice would do.

Ownership and lifecycle
-----------------------
The generator owns one GL context and one framebuffer for its whole life and
*is* the only supported way to use it: calling :func:`render` (or starting a
second ``render_growth``) while an unfinished stream exists raises
:class:`RenderBusy` before any GL work. Input is fully validated before the
stream claims the context, so malformed input never blocks later renders.
Closing the generator (``generator.close()``, breaking a ``for``, or garbage
collection), normal completion, and any error inside the stream all release
the target through ``try/finally`` and clear the busy flag, so the next
:func:`render` starts on a fresh framebuffer. If the consumer abandons the
generator without reading to the end, the GL object stays busy until Python
finalises the generator; on CPython that is immediate, on other
implementations it happens at the next collection. No threads: every GL call
must happen on one thread and no locking is provided. EGL contexts are bound
per thread, so one stream per thread is the supported pattern and sharing a
context between threads is not.
"""

from __future__ import annotations

import ctypes
import math
import os
from collections.abc import Iterable

__all__ = ["NoGLPath", "RenderBusy", "render", "render_growth"]

# --- EGL and GL constants (kept here so the module is self-contained) --------

_EGL_PLATFORM_DEVICE_EXT = 0x313F
_EGL_SURFACE_TYPE = 0x3033
_EGL_PBUFFER_BIT = 0x0001
_EGL_RENDERABLE_TYPE = 0x3040
_EGL_OPENGL_BIT = 0x0008
_EGL_RED_SIZE = 0x3024
_EGL_GREEN_SIZE = 0x3023
_EGL_BLUE_SIZE = 0x3022
_EGL_ALPHA_SIZE = 0x3021
_EGL_NONE = 0x3038
_EGL_CONTEXT_MAJOR_VERSION = 0x3098
_EGL_CONTEXT_MINOR_VERSION = 0x30FB
_EGL_CONTEXT_OPENGL_PROFILE_MASK = 0x30FD
_EGL_CONTEXT_OPENGL_COMPATIBILITY_PROFILE_BIT = 0x0002
_EGL_OPENGL_API = 0x30A2
_EGL_EXTENSIONS = 0x3055

_GL_DEPTH_BUFFER_BIT = 0x0100
_GL_COLOR_BUFFER_BIT = 0x4000
_GL_TRIANGLES = 0x0004
_GL_PROJECTION = 0x1701
_GL_MODELVIEW = 0x1700
_GL_RGBA = 0x1908
_GL_UNSIGNED_BYTE = 0x1401
_GL_LESS = 0x0201
_GL_LEQUAL = 0x0203
_GL_DEPTH_TEST = 0x0B71
_GL_CULL_FACE = 0x0B44
_GL_BACK = 0x0405
_GL_CCW = 0x0901
_GL_RENDERER = 0x1F01
_GL_FRAMEBUFFER = 0x8D40
_GL_RENDERBUFFER = 0x8D41
_GL_COLOR_ATTACHMENT0 = 0x8CE0
_GL_DEPTH_ATTACHMENT = 0x8D00
_GL_FRAMEBUFFER_COMPLETE = 0x8CD5
_GL_RGBA8 = 0x8058
_GL_DEPTH_COMPONENT24 = 0x81A6
_GL_PACK_ALIGNMENT = 0x0D05

# Point the loader at the trusted Mesa stack. Mesa prints a harmless warning to
# stderr ("Not allowed to force software rendering when API explicitly selects a
# hardware device") because we name the software device explicitly; the renderer
# string still reports llvmpipe and rendering succeeds. These variables are set
# only when the caller has not chosen a value, so an operator can override them.
_DRIVER_PATH = "/run/opengl-driver/lib"
_DRI_PATH = "/run/opengl-driver/lib/dri"
_LIBGLVND_DIRS = (
    "/nix/store/mm4v6w3wj8wi5qc6rwdrb2rkqs08whp9-libglvnd-1.7.0/lib",
    "/usr/lib",
    "/usr/lib64",
)


class NoGLPath(RuntimeError):
    """Raised when no usable offscreen fixed-function GL path could be set up."""


class RenderBusy(RuntimeError):
    """Raised when :func:`render` or a second stream runs while a growth stream owns GL.

    A :func:`render_growth` generator keeps one context and framebuffer alive
    between yields. The only supported use is to drive that generator to the
    end (or close it) before calling :func:`render` again; this exception says
    the caller tried to interleave the two.
    """


def _prepare_environment() -> None:
    """Point the loader at the trusted Mesa stack without clobbering the caller."""
    # NixOS exposes Mesa here; elsewhere let Mesa use its own driver search path.
    if os.path.isdir(_DRI_PATH):
        os.environ.setdefault("LIBGL_DRIVERS_PATH", _DRI_PATH)
    # llvmpipe is Mesa's pure-software rasteriser. Selecting it keeps output
    # independent of any GPU the caller happens to have.
    os.environ.setdefault("GALLIUM_DRIVER", "llvmpipe")
    current = [p for p in os.environ.get("LD_LIBRARY_PATH", "").split(":") if p]
    for directory in (_DRIVER_PATH, *_LIBGLVND_DIRS):
        if directory not in current and os.path.isdir(directory):
            current.append(directory)
    if current:
        os.environ["LD_LIBRARY_PATH"] = ":".join(current)


def _load_egl() -> ctypes.CDLL:
    """Load the EGL dispatcher, reporting every path that was tried."""
    attempts: list[str] = []
    for name in _LIBGLVND_DIRS:
        candidate = os.path.join(name, "libEGL.so.1")
        if os.path.exists(candidate):
            attempts.append(candidate)
    attempts.append("libEGL.so.1")
    errors = []
    for attempt in attempts:
        try:
            return ctypes.CDLL(attempt)
        except OSError as error:
            errors.append(f"{attempt}: {error}")
    raise NoGLPath("could not load libEGL.so.1; tried: " + "; ".join(errors))


def _proc(egl: ctypes.CDLL, name: str):
    """Return the address of an EGL or GL entry point from the dispatcher."""
    address = egl.eglGetProcAddress(name.encode("ascii"))
    return address


def _function(egl: ctypes.CDLL, name: str, restype, *argtypes):
    """Bind a GL entry point by name through ``eglGetProcAddress``."""
    address = _proc(egl, name)
    if not address:
        return None
    prototype = ctypes.CFUNCTYPE(restype, *argtypes)
    return prototype(address)


def _egl_error(egl: ctypes.CDLL) -> str:
    return hex(egl.eglGetError())


def _iter_floats(value) -> list[float]:
    """Materialise a float sequence and reject non-numeric or non-finite input."""
    numbers = [float(v) for v in value]
    for number in numbers:
        if not math.isfinite(number):
            raise ValueError(f"non-finite number in input: {number!r}")
    return numbers


class _GL:
    """A live surfaceless GL 2.1 compatibility context plus its entry points.

    Instances are created by :meth:`open`; nothing here opens a window or
    touches an X/Wayland display. All framebuffer sizing happens through the
    bound framebuffer object created by :meth:`bind_target`.
    """

    def __init__(self, egl, display, context):
        self._egl = egl
        self._display = display
        self._context = context
        self._cmds = {}

    # -- construction ---------------------------------------------------------

    @classmethod
    def open(cls) -> _GL:
        _prepare_environment()
        egl = _load_egl()
        egl.eglGetProcAddress.restype = ctypes.c_void_p
        egl.eglGetProcAddress.argtypes = [ctypes.c_char_p]
        egl.eglGetError.restype = ctypes.c_uint

        vp = ctypes.c_void_p
        c_uint = ctypes.c_uint
        c_int = ctypes.c_int
        c_int_p = ctypes.POINTER(c_int)

        query_devices = _function(
            egl, "eglQueryDevicesEXT", c_uint, c_int,
            ctypes.POINTER(vp), c_int_p,
        )
        get_display = _function(
            egl, "eglGetPlatformDisplayEXT", vp, c_uint, vp,
            ctypes.POINTER(vp),
        )
        if not query_devices or not get_display:
            raise NoGLPath(
                "EGL_EXT_platform_device unsupported by this libEGL "
                "(eglGetPlatformDisplayEXT or eglQueryDevicesEXT missing)"
            )

        count = c_int(0)
        if not query_devices(0, None, ctypes.byref(count)) or count.value <= 0:
            raise NoGLPath(
                "no EGL devices reported by eglQueryDevicesEXT "
                f"(eglGetError {_egl_error(egl)})"
            )
        devices = (vp * count.value)()
        if not query_devices(count.value, devices, ctypes.byref(count)):
            raise NoGLPath(
                "eglQueryDevicesEXT failed while listing devices "
                f"(eglGetError {_egl_error(egl)})"
            )

        # Prefer the Mesa software device by name; fall back to the last device
        # if no name matches, because Mesa's device may report no vendor string.
        query_device_string = _function(
            egl, "eglQueryDeviceStringEXT", ctypes.c_char_p, vp, c_int,
        )
        order = list(range(count.value))
        software = order
        if query_device_string:
            software = [
                index for index in order
                if b"EGL_MESA_device_software" in (
                    query_device_string(devices[index], _EGL_EXTENSIONS) or b""
                )
            ]
        if not software:
            raise NoGLPath(
                "no EGL_MESA_device_software device found; available devices "
                "do not include a software renderer"
            )

        egl.eglInitialize.argtypes = [vp, c_int_p, c_int_p]
        egl.eglInitialize.restype = c_uint
        egl.eglBindAPI.argtypes = [c_uint]
        egl.eglBindAPI.restype = c_uint
        egl.eglChooseConfig.argtypes = [vp, c_int_p, ctypes.POINTER(vp), c_int, c_int_p]
        egl.eglChooseConfig.restype = c_uint
        egl.eglCreateContext.argtypes = [vp, vp, vp, c_int_p]
        egl.eglCreateContext.restype = vp
        egl.eglMakeCurrent.argtypes = [vp, vp, vp, vp]
        egl.eglMakeCurrent.restype = c_uint
        egl.eglQueryString.argtypes = [vp, c_int]
        egl.eglQueryString.restype = ctypes.c_char_p

        failures: list[str] = []
        for index in software:
            device = devices[index]
            display = get_display(_EGL_PLATFORM_DEVICE_EXT, device, None)
            if not display:
                failures.append(f"device {index}: eglGetPlatformDisplayEXT failed")
                continue
            major, minor = c_int(0), c_int(0)
            if not egl.eglInitialize(display, ctypes.byref(major), ctypes.byref(minor)):
                failures.append(
                    f"device {index}: eglInitialize failed (eglGetError "
                    f"{_egl_error(egl)})"
                )
                continue
            try:
                context = cls._create_context(egl, display, vp, c_int)
            except NoGLPath as error:
                failures.append(f"device {index}: {error}")
                continue
            if not context:
                failures.append(f"device {index}: eglCreateContext failed")
                continue
            # EGL_KHR_surfaceless_context lets a context bind with no surface.
            if not egl.eglMakeCurrent(display, None, None, context):
                failures.append(
                    f"device {index}: eglMakeCurrent(null surface) failed "
                    f"(eglGetError {_egl_error(egl)})"
                )
                continue
            return cls(egl, display, context)

        raise NoGLPath("no software GL context could be made current: "
                       + "; ".join(failures))

    @staticmethod
    def _create_context(egl, display, vp, c_int):
        """Choose a config and create a GL 2.1 compatibility context."""
        config_attribs = (c_int * 13)(
            _EGL_SURFACE_TYPE, _EGL_PBUFFER_BIT,
            _EGL_RENDERABLE_TYPE, _EGL_OPENGL_BIT,
            _EGL_RED_SIZE, 8,
            _EGL_GREEN_SIZE, 8,
            _EGL_BLUE_SIZE, 8,
            _EGL_ALPHA_SIZE, 8,
            _EGL_NONE,
        )
        config = vp()
        num = c_int(0)
        if not egl.eglChooseConfig(display, config_attribs,
                                    ctypes.byref(config), 1, ctypes.byref(num)) \
                or num.value < 1:
            raise NoGLPath("eglChooseConfig found no RGBA8 config")
        if not egl.eglBindAPI(_EGL_OPENGL_API):
            raise NoGLPath("eglBindAPI(EGL_OPENGL_API) failed")
        context_attribs = (c_int * 7)(
            _EGL_CONTEXT_MAJOR_VERSION, 2,
            _EGL_CONTEXT_MINOR_VERSION, 1,
            _EGL_CONTEXT_OPENGL_PROFILE_MASK,
            _EGL_CONTEXT_OPENGL_COMPATIBILITY_PROFILE_BIT,
            _EGL_NONE,
        )
        return egl.eglCreateContext(display, config, None, context_attribs)

    # -- GL entry points ------------------------------------------------------

    def cmd(self, name, restype, *argtypes):
        """Return a cached GL function pointer, raising if it is unavailable."""
        if name not in self._cmds:
            function = _function(self._egl, name, restype, *argtypes)
            if function is None:
                raise NoGLPath(f"GL entry point {name} not available")
            self._cmds[name] = function
        return self._cmds[name]

    def string(self, enum) -> str:
        value = self.cmd("glGetString", ctypes.c_char_p, ctypes.c_uint)(enum)
        return value.decode("ascii", "replace") if value else ""

    # -- framebuffer ----------------------------------------------------------

    def bind_target(self, width: int, height: int) -> None:
        """Allocate an RGBA8 + depth24 framebuffer object of the given size."""
        c_uint_p = ctypes.POINTER(ctypes.c_uint)
        gen_fb = self.cmd("glGenFramebuffers", None, ctypes.c_int, c_uint_p)
        bind_fb = self.cmd("glBindFramebuffer", None, ctypes.c_uint, ctypes.c_uint)
        gen_rb = self.cmd("glGenRenderbuffers", None, ctypes.c_int, c_uint_p)
        bind_rb = self.cmd("glBindRenderbuffer", None, ctypes.c_uint, ctypes.c_uint)
        rb_storage = self.cmd(
            "glRenderbufferStorage", None,
            ctypes.c_uint, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
        )
        fb_rb = self.cmd(
            "glFramebufferRenderbuffer", None,
            ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
        )
        check = self.cmd("glCheckFramebufferStatus", ctypes.c_uint, ctypes.c_uint)

        fb = ctypes.c_uint(0)
        gen_fb(1, ctypes.byref(fb))
        bind_fb(_GL_FRAMEBUFFER, fb.value)
        color = ctypes.c_uint(0)
        gen_rb(1, ctypes.byref(color))
        bind_rb(_GL_RENDERBUFFER, color.value)
        rb_storage(_GL_RENDERBUFFER, _GL_RGBA8, width, height)
        fb_rb(_GL_FRAMEBUFFER, _GL_COLOR_ATTACHMENT0, _GL_RENDERBUFFER, color.value)
        depth = ctypes.c_uint(0)
        gen_rb(1, ctypes.byref(depth))
        bind_rb(_GL_RENDERBUFFER, depth.value)
        rb_storage(_GL_RENDERBUFFER, _GL_DEPTH_COMPONENT24, width, height)
        fb_rb(_GL_FRAMEBUFFER, _GL_DEPTH_ATTACHMENT, _GL_RENDERBUFFER, depth.value)
        status = check(_GL_FRAMEBUFFER)
        if status != _GL_FRAMEBUFFER_COMPLETE:
            raise NoGLPath(f"framebuffer incomplete (status {hex(status)})")

    def set_projection(self, matrix: list[float]) -> None:
        c_float = ctypes.c_float
        self.cmd("glMatrixMode", None, ctypes.c_uint)(_GL_PROJECTION)
        self.cmd("glLoadIdentity", None)()
        array = (c_float * 16)(*matrix)
        self.cmd("glLoadMatrixf", None, ctypes.POINTER(c_float))(array)

    def set_camera(self, distance: float) -> None:
        self.cmd("glMatrixMode", None, ctypes.c_uint)(_GL_MODELVIEW)
        self.cmd("glLoadIdentity", None)()
        self.cmd("glTranslatef", None, *([ctypes.c_float] * 3))(
            0.0, 0.0, -float(distance)
        )

    def begin_frame(self, depth_func: int) -> None:
        enable = self.cmd("glEnable", None, ctypes.c_uint)
        self.cmd("glDisable", None, ctypes.c_uint)(0x0BE2)  # GL_BLEND off
        enable(_GL_DEPTH_TEST)
        enable(_GL_CULL_FACE)
        self.cmd("glCullFace", None, ctypes.c_uint)(_GL_BACK)
        self.cmd("glFrontFace", None, ctypes.c_uint)(_GL_CCW)
        self.cmd("glDepthFunc", None, ctypes.c_uint)(depth_func)
        self.cmd("glClearColor", None, *([ctypes.c_float] * 4))(
            0.0, 0.0, 0.0, 1.0
        )
        self.cmd("glClear", None, ctypes.c_uint)(
            _GL_COLOR_BUFFER_BIT | _GL_DEPTH_BUFFER_BIT
        )

    def draw_triangles(self, triangles, rgb, light=None, material=None) -> None:
        gl_begin = self.cmd("glBegin", None, ctypes.c_uint)
        gl_end = self.cmd("glEnd", None)
        gl_color = self.cmd("glColor3f", None, *([ctypes.c_float] * 3))
        gl_vertex = self.cmd("glVertex3f", None, *([ctypes.c_float] * 3))
        gl_color(rgb[0], rgb[1], rgb[2])
        gl_begin(_GL_TRIANGLES)
        for triangle in triangles:
            for position, normal in triangle:
                if material is not None:
                    gl_color(*_shade_vertex(rgb, normal, light, material))
                elif light is not None:
                    diffuse = min(1.0, max(0.0, sum(a * b for a, b in zip(normal, light))))
                    gl_color(*(channel * diffuse for channel in rgb))
                gl_vertex(position[0], position[1], position[2])
        gl_end()

    def read_rgb(self, width: int, height: int) -> bytes:
        """Read the bound framebuffer as tightly packed top-down RGB8."""
        self.cmd("glPixelStorei", None, ctypes.c_uint, ctypes.c_int)(
            _GL_PACK_ALIGNMENT, 1
        )
        row_bytes = width * 4
        buffer = (ctypes.c_ubyte * (row_bytes * height))()
        self.cmd("glReadPixels", None,
                 ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                 ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p)(
            0, 0, width, height, _GL_RGBA, _GL_UNSIGNED_BYTE,
            ctypes.cast(buffer, ctypes.c_void_p),
        )
        raw = bytes(buffer)
        top_down = b"".join(raw[start:start + row_bytes]
                            for start in range(len(raw) - row_bytes, -1, -row_bytes))
        out = bytearray(width * height * 3)
        for channel in range(3):
            out[channel::3] = top_down[channel::4]
        return bytes(out)


def _validate_size(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


def _validate_projection(projection) -> list[float]:
    matrix = _iter_floats(projection)
    if len(matrix) != 16:
        raise ValueError(f"projection must have 16 values, got {len(matrix)}")
    return matrix


def _validate_material(material) -> tuple[float, float, float]:
    """Return ``(ambient, specular, shininess)`` after checking each is finite and non-negative."""
    try:
        values = _iter_floats(material)
    except TypeError:
        raise TypeError(
            "material must be a (ambient, specular, shininess) tuple"
        ) from None
    if len(values) != 3:
        raise ValueError(
            f"material must have 3 values, got {len(values)}"
        )
    for name, value in zip(("ambient", "specular", "shininess"), values):
        if value < 0.0:
            raise ValueError(f"material {name} must be non-negative, got {value!r}")
    return values[0], values[1], values[2]


# Fixed eye-space direction towards the viewer for the experimental lighting
# model. The model-view matrix is only a Z translation, so every vertex shares it.
_VIEW_DIRECTION = (0.0, 0.0, 1.0)


def _shade_vertex(rgb, normal, light, material):
    """Return the clamped per-vertex RGB under the experimental material model."""
    ambient, specular, shininess = material
    n_dot_l = sum(a * b for a, b in zip(normal, light))
    diffuse = ambient + max(n_dot_l, 0.0)
    highlight = 0.0
    if specular != 0.0 and n_dot_l > 0.0:
        half = tuple(a + b for a, b in zip(light, _VIEW_DIRECTION))
        half_length = math.hypot(*half)
        if half_length > 0.0:
            n_dot_h = sum(a * (b / half_length) for a, b in zip(normal, half))
            highlight = specular * max(n_dot_h, 0.0) ** shininess
    return tuple(
        min(1.0, max(0.0, channel * diffuse + highlight)) for channel in rgb
    )


def _validate_draws(draws: Iterable):
    """Yield ``(triangles, rgb)`` pairs after checking their shape."""
    for draw in draws:
        try:
            triangles, rgb = draw
        except (TypeError, ValueError):
            raise ValueError(
                "each draw must be a (triangles, rgb) pair"
            ) from None
        colour = _iter_floats(rgb)
        if len(colour) != 3:
            raise ValueError(f"draw colour must have 3 values, got {len(colour)}")
        checked = []
        for triangle in triangles:
            points = []
            for vertex in triangle:
                try:
                    position, normal = vertex
                except (TypeError, ValueError):
                    raise ValueError(
                        "each vertex must be a (position, normal) pair"
                    ) from None
                point = _iter_floats(position)
                offset = _iter_floats(normal)
                if len(point) != 3 or len(offset) != 3:
                    raise ValueError("positions and normals must have 3 values")
                points.append((point, offset))
            if len(points) != 3:
                raise ValueError(f"a triangle needs 3 vertices, got {len(points)}")
            checked.append(points)
        yield checked, colour


def _validate_distance(distance) -> float:
    try:
        distance = float(distance)
    except (TypeError, ValueError):
        raise ValueError("distance must be a single number") from None
    if not math.isfinite(distance):
        raise ValueError(f"distance must be finite, got {distance!r}")
    return distance


def _validate_light(light_direction, material):
    """Return ``(normalised_light, material_values)`` after checking both options."""
    light = None
    if light_direction is not None:
        direction = _iter_floats(light_direction)
        if len(direction) != 3 or not (length := math.hypot(*direction)):
            raise ValueError("light_direction must be a nonzero XYZ vector")
        light = tuple(axis / length for axis in direction)
    material_values = None
    if material is not None:
        material_values = _validate_material(material)
        if light is None:
            raise ValueError("material requires light_direction")
    return light, material_values


class _Scene:
    """Validated camera plus lighting shared by :func:`render` and the stream."""

    __slots__ = ("depth_func", "distance", "height", "light", "material", "matrix", "width")

    def __init__(self, width, height, matrix, distance, light, material, depth_func):
        self.width = width
        self.height = height
        self.matrix = matrix
        self.distance = distance
        self.light = light
        self.material = material
        self.depth_func = depth_func

    def prepare(self, gl: _GL) -> None:
        """Bind a fresh target for the scene size and load its camera state."""
        gl.bind_target(self.width, self.height)
        gl.cmd("glViewport", None,
               ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)(
            0, 0, self.width, self.height
        )
        gl.set_projection(self.matrix)
        gl.set_camera(self.distance)

    def clear(self, gl: _GL) -> None:
        gl.begin_frame(self.depth_func)

    def draw(self, gl: _GL, prepared) -> None:
        for triangles, rgb in prepared:
            gl.draw_triangles(triangles, rgb, self.light, self.material)

    def snapshot(self, gl: _GL) -> tuple[bytes, str]:
        gl.cmd("glFinish", None)()
        return gl.read_rgb(self.width, self.height), gl.string(_GL_RENDERER)


def _scene(width, height, projection, distance, light_direction, material, depth_compare) -> _Scene:
    """Validate the camera and lighting arguments without touching GL."""
    width = _validate_size("width", width)
    height = _validate_size("height", height)
    matrix = _validate_projection(projection)
    distance = _validate_distance(distance)
    light, material_values = _validate_light(light_direction, material)
    if depth_compare not in ("less", "lequal"):
        raise ValueError("depth_compare must be 'less' or 'lequal'")
    depth_func = _GL_LESS if depth_compare == "less" else _GL_LEQUAL
    return _Scene(width, height, matrix, distance, light, material_values, depth_func)


class _Session:
    """Process-wide cached GL context, reused to avoid re-initialising Mesa."""

    _gl: _GL | None = None
    _error: NoGLPath | None = None
    _tried = False
    # Set while a render_growth generator holds the cached context and its
    # framebuffer. Not a lock: it only rejects interleaved use on the one thread.
    _busy = False

    @classmethod
    def get(cls) -> _GL:
        if cls._gl is not None:
            return cls._gl
        if cls._tried and cls._error is not None:
            raise cls._error
        cls._tried = True
        try:
            cls._gl = _GL.open()
        except NoGLPath as error:
            cls._error = error
            raise
        return cls._gl

    @classmethod
    def claim(cls) -> _GL:
        """Take sole ownership of the shared context for a growth stream."""
        if cls._busy:
            raise RenderBusy(
                "an unfinished render_growth generator owns the offscreen "
                "context; exhaust or close it before calling render() or "
                "starting another stream"
            )
        gl = cls.get()
        cls._busy = True
        return gl

    @classmethod
    def release(cls) -> None:
        cls._busy = False


def render(width, height, projection, distance, draws, *, light_direction=None,
           material=None, depth_compare="lequal"):
    """Render ``draws`` offscreen and return ``(top-down RGB8, renderer)``.

    When supplied, ``light_direction`` enables an experimental directional
    diffuse term calculated from the world-space vertex normals. ``material``,
    an optional ``(ambient, specular, shininess)`` tuple of non-negative
    scalars, replaces that diffuse-only term with the independent per-vertex
    ambient/diffuse/specular model described in the module docstring and
    requires ``light_direction``. With neither option the output is exactly
    unlit. The default ``depth_compare="lequal"`` lets an equal-depth
    fragment replace the earlier one. Set ``"less"`` to preserve it.

    Every call allocates its own framebuffer and draws a full redraw, so it can
    never inherit pixels or depth left behind by an earlier call or a finished
    growth stream. See the module docstring for the coordinate and data
    conventions. Raises :class:`NoGLPath` when no offscreen software GL path is
    available, :class:`RenderBusy` when a growth stream still owns the context,
    and ``ValueError``/``TypeError`` for malformed input.
    """
    scene = _scene(width, height, projection, distance, light_direction, material, depth_compare)
    prepared = list(_validate_draws(draws))
    gl = _Session.claim()
    try:
        scene.prepare(gl)
        scene.clear(gl)
        scene.draw(gl, prepared)
        return scene.snapshot(gl)
    finally:
        _Session.release()


def _validate_update(update):
    """Return ``(clear_before, prepared_draws)`` for one stream frame."""
    try:
        clear_before, new_draws = update
    except (TypeError, ValueError):
        raise ValueError(
            "each update must be a (clear_before, new_draws) pair"
        ) from None
    if not isinstance(clear_before, bool):
        raise TypeError(
            "clear_before must be a bool, got "
            f"{type(clear_before).__name__}"
        )
    try:
        # Probe for iteration without consuming: drawing reads the stream
        # lazily, so a non-iterable must fail here rather than mid-frame.
        iter(new_draws)
    except TypeError:
        raise ValueError(
            "new_draws must be an iterable of (triangles, rgb) pairs"
        ) from None
    return clear_before, _validate_draws(new_draws)


def render_growth(width, height, projection, distance, updates, *,
                  light_direction=None, material=None, depth_compare="lequal"):
    """Yield ``(top-down RGB8, renderer)`` per update, drawing only new geometry.

    ``updates`` yields ``(clear_before, new_draws)`` pairs, one per frame; see
    the "Append-only growth stream" section of the module docstring for the
    full contract. The camera and lighting arguments match :func:`render` and
    are validated when the first frame is requested rather than when this
    generator function is called. The generator holds the offscreen context
    from its first frame until it ends, so call :func:`render` and start a
    second stream only after it is closed or exhausted; an interleaved call
    raises :class:`RenderBusy`.

    Any error, including malformed frame data discovered while iterating,
    closes and releases the context before it propagates, so a later
    :func:`render` starts clean. Each frame's draws are checked as they are
    reached instead of buffering the whole update list, because a long
    growth run is exactly what this entry point is for.
    """
    scene = _scene(width, height, projection, distance, light_direction, material, depth_compare)
    try:
        frame_iterator = iter(updates)
    except TypeError:
        raise ValueError("updates must be an iterable of update pairs") from None
    del updates

    gl = _Session.claim()
    try:
        scene.prepare(gl)
        scene.clear(gl)  # Clear once, before any frame, like render().
        for update in frame_iterator:
            clear_before, prepared = _validate_update(update)
            if clear_before:
                scene.clear(gl)
            scene.draw(gl, prepared)
            yield scene.snapshot(gl)
    finally:
        _Session.release()
