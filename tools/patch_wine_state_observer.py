#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Generate an opt-in, source-pinned OpenGL state observer patch for Wine 11.0.

What this produces
------------------
A unified diff against an exactly pinned copy of the Wine 11.0 release sources.
Applied to that tree, it adds a small read-only observer in one file,
``dlls/opengl32/unix_thunks.c``, that reports a fixed set of *effective* legacy
fixed-function state after a successful ``glFlush``. It writes at most one
bounded line per flush to a dedicated Wine debug channel, and writes nothing at
all unless that channel is switched on with ``WINEDEBUG=+wso_state``.

Why ``glFlush`` only
--------------------
An earlier draft hooked ``glCallList``, ``glDrawArrays``, ``glDrawElements``,
``glFinish`` and ``wglSwapBuffers`` too. The parent's source review rejected
that: ``glCallList`` is legal both inside ``glBegin``/``glEnd`` and while a
list is being compiled, so those sites had no well-defined post-call state to
report, and a hard-coded ``FALSE`` passed into a "safety" gate did not make them
safe. ``glFinish`` and a swap do not help either, and ``glDrawArrays``/
``glDrawElements`` are the wrong boundary for the parent's replay.

This patch therefore hooks exactly two thunks: the native ``gl_glFlush`` and the
Wow64 ``wow64_gl_glFlush``. Nothing else is touched.

Why a patch at all
------------------
The 32-bit program reaches OpenGL through Wine's ``opengl32.dll`` thunks. On a
WoW64 build the call enters ``wow64_gl_glFlush`` in
``dlls/opengl32/unix_thunks.c``. That shim does not resolve OpenGL names at run
time; it takes an explicit function table from the thread's TEB
(``funcs = teb->glTable``). Wine fills that table with its own X11/EGL driver
functions, so an ``LD_PRELOAD`` library has nothing to interpose on: there is no
name lookup and no PLT call. The only reliable observation point is inside Wine,
at the thunk that receives the call.

The explicit scope
------------------
Records are only meaningful for a compatibility-profile application whose
``glFlush`` calls are legal, that is, not inside ``glBegin``/``glEnd`` and not
while a display list is being compiled. The observer cannot prove that from
inside the thunk, and it does not try to. This patch makes no claim of safety
for a misbehaving caller; the parent audits the full trace of the application
under test and asserts that every flush in it is legal. The observer's own job
is narrower: report the legacy fixed-function state that a legal flush sees,
without touching geometry, lists, buffers, or error state.

What is read
------------
Every read is a ``glGet*`` query marked legal on a compatibility (legacy)
context, taken through ``teb->glTable``:

* ``glGetFloatv(GL_PROJECTION_MATRIX)``: the projection in effect;
* ``glGetFloatv(GL_LIGHT_MODEL_AMBIENT)``;
* ``glGetLightfv(GL_LIGHT0, GL_AMBIENT | GL_DIFFUSE | GL_SPECULAR)``;
* ``glGetLightfv(GL_LIGHT0, GL_POSITION)``: effective eye-space position;
* ``glGetMaterialfv(GL_FRONT, GL_AMBIENT | GL_DIFFUSE | GL_SPECULAR)``;
* ``glGetMaterialfv(GL_FRONT, GL_SHININESS)``;
* ``glGetIntegerv(GL_DEPTH_FUNC)``.

No texture-object query is made. An earlier draft gated on
``GL_TEXTURE_BINDING_2D``/``GL_TEXTURE_BINDING_RECTANGLE``, but texture binding
does not change what these ``glGet*`` calls return, and
``GL_TEXTURE_BINDING_RECTANGLE`` itself can raise ``GL_INVALID_ENUM`` on a
driver without rectangle textures.

Each record is one line of a fixed shape, described by ``RECORD_FORMAT`` and
parsed by ``parse_record``. It carries a ``seq`` counter that starts at 1 and
increases by one per record, and a fixed remaining budget (4096 by default) that
only ever decreases.

Output buffers
--------------
Every array that a query writes is initialised before the query, so a driver
that (despite the query being legal) returns without writing still produces a
defined record instead of stack garbage.

Error-state preservation
------------------------
Wine keeps the program's pending OpenGL error in ``ctx->base.error``; its own
thunks call the driver's ``p_glGetError`` directly and post into that field. The
observer never reads or writes either field. Its ``glGet*`` calls are all legal
on a compatibility context, so on a conforming driver they raise no error and
the program's own error state is left untouched. If a driver did raise an error
for one of them, that error would surface to the program as its own; this is
called out in ``limits that remain``.

How to use it
-------------
The generator never builds, installs, or runs Wine. It reads a source tree and
writes patch text::

    python3 tools/patch_wine_state_observer.py --pin
    python3 tools/patch_wine_state_observer.py --check-source PATH
    python3 tools/patch_wine_state_observer.py --root PATH --out PATCH
    python3 tools/patch_wine_state_observer.py --root PATH --apply
    python3 tools/patch_wine_state_observer.py --verify-patch PATCH --root PATH

``--pin`` prints the tag, commit, and the identity of the one target file.
``--check-source`` compares the tree to the pinned SHA-256 (and, with
``--check-git``, to the Git blob id) and fails closed on any difference.
``--root PATH`` emits the patch against a verified pinned tree. ``--apply``
writes the patched file in place (after ``--check-source`` passes); use
``--dry-run`` to render and verify without writing. ``--verify-patch`` is
fail-closed: the patch must apply cleanly to a copy of the pinned tree with
``git apply --check`` (or ``patch --dry-run`` when ``git`` is absent) and must
reproduce byte-for-byte the text this generator predicts.

Files touched
-------------
* ``dlls/opengl32/unix_thunks.c`` only: a forward declaration and the observer
  definition, plus one call after each of the two ``glFlush`` thunks' driver
  call.

Nothing else changes: no header, no ``unix_wgl.c``, no spec entry, no Makefile.

Limits that remain
------------------
* Not compiled or run against Wine here, and no Wine binary is available on
  this machine. The patch text is checked for an exact anchor, the emitted file
  is syntax-checked against the pinned include tree, and the generated record
  line is compiled and executed with the host C compiler. Building Wine and
  taking a real observer-off/on capture against the fixture are the parent's
  step.
* The patch touches one exact anchor in ``unix_thunks.c``. A different release,
  a local edit, or a distro backport changes that anchor and the generator
  refuses to emit anything.
* A driver that raises an error for a fixed-function query would leak that error
  to the program. The parent's capture run is where this would show up; the
  observer does not try to mask it.
* The observer does not compare successive records or suppress repeats; a fixed
  budget of 4096 records bounds the output. Repeat suppression would need state
  the observer deliberately does not carry.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

PIN_COMMIT = "db11d0fe6a169c457e23d007e20404643d067aa8"
PIN_TAG = "wine-11.0"
PIN_DESCRIPTION = f"Wine 11.0 (tag {PIN_TAG}, commit {PIN_COMMIT})"

# The one file the patch changes. Both identity checks are pinned because the
# parent builds Wine from an official release tarball, not a git checkout:
#
# * ``PINNED_SHA256`` is the SHA-256 of the whole file in the official release
#   tarball (the value the parent supplied). This is the default check.
# * ``PINNED_BLOB`` is the Git blob object id (SHA-1 over b"blob <len>\0" plus
#   the bytes) at the pinned commit, cross-checked against the public tag, e.g.
#   ``git ls-tree wine-11.0 -- dlls/opengl32/unix_thunks.c``. Used by
#   ``--check-git`` for a git checkout.
TARGET_PATH = "dlls/opengl32/unix_thunks.c"
PINNED_SHA256 = "c8c39f5caf9e2e1058bfb7baf8f872e84ed29478e45c9bd4d2ef5f537d8a5552"
PINNED_BLOB = "cac9ef8d9999b6219acaeb021fc67594ec0d9020"

DEBUG_CHANNEL = "wso_state"  # Wine caps channel names at 14 chars + NUL
BUDGET = 4096                # fixed record budget; no environment override
RECORD_PREFIX = "WSO"

# The record shape, as the printf format plus the names a reader needs. Tests
# parse generated records against this and assert the fixed shape. Nine
# significant digits round-trip any IEEE-754 binary32 value, which is the
# precision these queries return, and the whole line fits in Wine's 1024-byte
# debug buffer (worst case measured below).
RECORD_FORMAT = (
    "WSO seq=%lu left=%lu site=%s proj=[%.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g] "
    "la=[%.9g %.9g %.9g %.9g] ld=[%.9g %.9g %.9g %.9g] ls=[%.9g %.9g %.9g %.9g] lp=[%.9g %.9g %.9g %.9g] "
    "lma=[%.9g %.9g %.9g %.9g] ma=[%.9g %.9g %.9g %.9g] md=[%.9g %.9g %.9g %.9g] ms=[%.9g %.9g %.9g %.9g] "
    "sh=%.9g df=%d"
)

# Short wire tokens to the descriptive name parse_record returns.
RECORD_TOKENS = {
    "proj": "projection",
    "la": "light0_ambient",
    "ld": "light0_diffuse",
    "ls": "light0_specular",
    "lp": "light0_position",  # GL reports this already in eye space
    "lma": "light_model_ambient",
    "ma": "material_ambient",
    "md": "material_diffuse",
    "ms": "material_specular",
}

SITES = ("glFlush",)


class PatchError(RuntimeError):
    """The input or the source does not satisfy the pinned, fail-closed contract."""


def git_blob_id(data: bytes) -> str:
    header = b"blob " + str(len(data)).encode("ascii") + b"\x00"
    return hashlib.sha1(header + data).hexdigest()


# ---------------------------------------------------------------------------
# Injected C. Everything lives in unix_thunks.c: the forward declaration and
# the observer definition, plus one call after each glFlush driver call. No
# other file changes, so the emitted diff touches exactly one path.
# ---------------------------------------------------------------------------


# Inserted right after the debug channel so the call in gl_glFlush resolves; the
# definition is appended at end of file, after null_opengl_funcs.
OBSERVER_FORWARD_DECL = r'''
/* opt-in OpenGL state observer (tools/patch_wine_state_observer.py) */
static void observer_on_flush( TEB *teb );
'''

OBSERVER_C = r'''
/* ---- opt-in OpenGL state observer (tools/patch_wine_state_observer.py) ---- *
 *
 * Read-only report of the effective legacy fixed-function state after a
 * successful glFlush. Off unless WINEDEBUG=+wso_state is set. Never touches
 * geometry, display-list contents, buffer data, or process memory. Every query
 * pointer comes from the driver table in teb->glTable.
 *
 * Scope: this is only meaningful for a compatibility-profile application whose
 * glFlush calls are legal (not inside glBegin/glEnd, not while compiling a
 * list). The observer cannot prove that from here and does not claim to; the
 * parent audits the trace.
 *
 * Appended after null_opengl_funcs, whose address identifies "no real context
 * is current". unix_thunks.c cannot see the private struct context, so this
 * uses Wine's own invariant instead: every thunk dereferences teb->glTable, and
 * that table is &null_opengl_funcs exactly when no driver context is current.
 */

WINE_DECLARE_DEBUG_CHANNEL(wso_state);

#define OBSERVER_BUDGET __OBSERVER_BUDGET__
#define OBSERVER_FORMAT __OBSERVER_FORMAT__

static unsigned long observer_sent;

static void observer_on_flush( TEB *teb )
{
    const struct opengl_funcs *funcs = teb->glTable;
    GLfloat proj[16] = { 0 };
    GLfloat la[4] = { 0 }, ld[4] = { 0 }, ls[4] = { 0 }, lp[4] = { 0 };
    GLfloat lma[4] = { 0 }, ma[4] = { 0 }, md[4] = { 0 }, ms[4] = { 0 };
    GLfloat shininess = 0.0f;
    GLint depth_func = 0;

    if (!TRACE_ON(wso_state)) return;
    if (!teb->glCurrentRC || !funcs || funcs == &null_opengl_funcs) return;
    if (observer_sent >= OBSERVER_BUDGET) return;
    if (!funcs->p_glGetFloatv || !funcs->p_glGetIntegerv ||
        !funcs->p_glGetLightfv || !funcs->p_glGetMaterialfv)
        return;

    funcs->p_glGetFloatv( GL_PROJECTION_MATRIX, proj );
    funcs->p_glGetFloatv( GL_LIGHT_MODEL_AMBIENT, lma );
    funcs->p_glGetLightfv( GL_LIGHT0, GL_AMBIENT, la );
    funcs->p_glGetLightfv( GL_LIGHT0, GL_DIFFUSE, ld );
    funcs->p_glGetLightfv( GL_LIGHT0, GL_SPECULAR, ls );
    funcs->p_glGetLightfv( GL_LIGHT0, GL_POSITION, lp );
    funcs->p_glGetMaterialfv( GL_FRONT, GL_AMBIENT, ma );
    funcs->p_glGetMaterialfv( GL_FRONT, GL_DIFFUSE, md );
    funcs->p_glGetMaterialfv( GL_FRONT, GL_SPECULAR, ms );
    funcs->p_glGetMaterialfv( GL_FRONT, GL_SHININESS, &shininess );
    funcs->p_glGetIntegerv( GL_DEPTH_FUNC, &depth_func );

    observer_sent++;
    WINE_TRACE_(wso_state)
        ( OBSERVER_FORMAT "\n",
          observer_sent, OBSERVER_BUDGET - observer_sent, "glFlush",
          proj[0], proj[1], proj[2], proj[3],
          proj[4], proj[5], proj[6], proj[7],
          proj[8], proj[9], proj[10], proj[11],
          proj[12], proj[13], proj[14], proj[15],
          la[0], la[1], la[2], la[3],
          ld[0], ld[1], ld[2], ld[3],
          ls[0], ls[1], ls[2], ls[3],
          lp[0], lp[1], lp[2], lp[3],
          lma[0], lma[1], lma[2], lma[3],
          ma[0], ma[1], ma[2], ma[3],
          md[0], md[1], md[2], md[3],
          ms[0], ms[1], ms[2], ms[3],
          shininess, depth_func );
}
'''

# (function name, exact statement to anchor after, indentation of the call)
THUNK_HOOKS = [
    ("gl_glFlush", "    wrap_glFlush( params->teb );\n", "    observer_on_flush( params->teb );\n"),
    ("wow64_gl_glFlush", "    wrap_glFlush( teb );\n", "    observer_on_flush( teb );\n"),
]


def _insert_after_statement(text: str, name: str, statement: str, call: str) -> str:
    """Insert `call` immediately after the unique `statement` in thunk `name`.

    The glFlush thunks call a ``wrap_*`` helper and then ``set_context_attribute``
    before returning success. The observer must run after the flush has
    completed, so it goes after ``set_context_attribute`` and before the return.
    The tail must be exactly one setter call plus ``return STATUS_SUCCESS;``;
    anything else means the surrounding thunk is not the pinned one, so refuse
    rather than guess where the call belongs.
    """
    path = TARGET_PATH
    header = f"static NTSTATUS {name}( void *args )\n"
    count = text.count(header)
    if count != 1:
        raise PatchError(f"{path}: expected exactly one thunk {name}, found {count}")
    start = text.index(header)
    close = text.find("\n}\n", start)
    if close < 0:
        raise PatchError(f"{path}: unterminated thunk {name}")
    inner = text[start:close]
    if inner.count(statement) != 1:
        raise PatchError(f"{path}: thunk {name} does not contain the pinned call {statement!r}")
    at = start + inner.index(statement) + len(statement)

    rest = text[at:start + len(inner)]
    setter = re.match(r"    set_context_attribute\( [^\n]*;\n", rest)
    if not setter:
        raise PatchError(f"{path}: thunk {name} has no set_context_attribute after the flush")
    after_setter = at + setter.end()
    if text[after_setter:start + len(inner)] != "    return STATUS_SUCCESS;":
        raise PatchError(
            f"{path}: thunk {name} does not end with one setter call and a success return"
        )
    if text[after_setter:after_setter + len(call)] == call:
        raise PatchError(f"{path}: thunk {name} is already patched")
    return text[:after_setter] + call + text[after_setter:]


def build_patched_texts(originals: dict[str, str]) -> dict[str, str]:
    """Return {path: patched text} for the one changed file, failing closed on drift."""
    thunks = originals[TARGET_PATH]
    if "observer_on_flush" in thunks:
        raise PatchError(f"{TARGET_PATH} is already patched")
    if "&null_opengl_funcs" in thunks:
        raise PatchError(f"{TARGET_PATH} already references null_opengl_funcs in an unexpected way")

    for name, statement, call in THUNK_HOOKS:
        thunks = _insert_after_statement(thunks, name, statement, call)

    # The calls appear before the definition, so declare the helper next to the
    # debug channel, then append the definition at end of file.
    anchor = "WINE_DEFAULT_DEBUG_CHANNEL(opengl);\n"
    if thunks.count(anchor) != 1:
        raise PatchError(f"{TARGET_PATH}: expected exactly one debug channel declaration")
    thunks = thunks.replace(anchor, anchor + OBSERVER_FORWARD_DECL, 1)

    if not thunks.endswith("\n"):
        raise PatchError(f"{TARGET_PATH}: does not end with a newline")
    thunks += render_observer_c()

    return {TARGET_PATH: thunks}


def render_observer_c() -> str:
    """The unix_thunks.c append, with the budget and record format injected."""
    return (OBSERVER_C
            .replace("__OBSERVER_BUDGET__", str(BUDGET))
            .replace("__OBSERVER_FORMAT__", c_string_literal(RECORD_FORMAT)))


def c_string_literal(text: str) -> str:
    """Render `text` as adjacent C string literals, one per line, escaped."""
    lines = text.split("\n")
    return "\n    ".join('"' + _c_escape(line) + '"' for line in lines)


def _c_escape(line: str) -> str:
    return line.replace("\\", "\\\\").replace('"', '\\"')


# ---------------------------------------------------------------------------
# A standalone record line, so the exact format can be compiled and run.
# ---------------------------------------------------------------------------

def render_record_program() -> str:
    """A small C program that prints one observer record with the real format.

    It mirrors the C printf call in the observer, with fixed sample values, so a
    test can compile and run it and compare the output to ``sample_record``. This
    catches a format that drifts from the parser or overflows Wine's buffer.
    """
    values = [
        "1.0f, 0.0f, 0.0f, 0.0f, 0.0f, 1.0f, 0.0f, 0.0f",
        "0.0f, 0.0f, -1.0f, -0.0001f, 0.0f, 0.0f, -0.1f, 1.0f",
        "0.2f, 0.2f, 0.2f, 1.0f",
        "0.8f, 0.8f, 0.8f, 1.0f",
        "0.0f, 0.0f, 0.0f, 1.0f",
        "0.0f, 0.0f, 1.0f, 0.0f",
        "0.2f, 0.2f, 0.2f, 1.0f",
        "0.2f, 0.2f, 0.2f, 1.0f",
        "0.8f, 0.8f, 0.8f, 1.0f",
        "0.0f, 0.0f, 0.0f, 1.0f",
    ]
    args = ("1UL, 4095UL, \"glFlush\", " + ", ".join(values)
            + ", 0.0f, 513")
    fmt = c_string_literal(RECORD_FORMAT)
    return (
        "/* generated by tools/patch_wine_state_observer.py for tests only */\n"
        "#include <stdio.h>\n\n"
        "int main( void )\n"
        "{\n"
        f"    printf( {fmt},\n            {args} );\n"
        "    return 0;\n"
        "}\n"
    )


# ---------------------------------------------------------------------------
# Unified diff generation.
# ---------------------------------------------------------------------------

def _hunks(path: str, old: str, new: str, context: int = 3) -> list[str]:
    """Render unified hunks for all changes between old and new."""
    old_lines = old.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    rendered = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        lo = max(0, i1 - context)
        hi = min(len(old_lines), i2 + context)
        body = [" " + line for line in old_lines[lo:i1]]
        body += ["-" + line for line in old_lines[i1:i2]]
        body += ["+" + line for line in new_lines[j1:j2]]
        body += [" " + line for line in old_lines[i2:hi]]
        old_count = hi - lo
        new_count = old_count + (j2 - j1) - (i2 - i1)
        rendered.append(
            f"@@ -{lo + 1},{old_count} +{lo + 1},{new_count} @@\n" + "".join(body)
        )
    return rendered


def render_patch(originals: dict[str, str], patched: dict[str, str]) -> str:
    """Return a unified diff that turns originals into patched."""
    chunks = []
    for path in sorted(patched):
        old = originals[path]
        new = patched[path]
        if old == new:
            continue
        hunks = _hunks(path, old, new)
        if not hunks:
            raise PatchError(f"{path}: no change produced")
        chunks.append(f"--- a/{path}\n+++ b/{path}\n" + "".join(hunks))
    if not chunks:
        raise PatchError("no files changed; refusing to emit an empty patch")
    return "".join(chunks)


_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"


def _f32(value: float) -> float:
    """Round a literal to the nearest binary32, as a ``float`` C constant is."""
    return struct.unpack("f", struct.pack("f", value))[0]


def sample_record(site: str = "glFlush", seq: int = 1) -> str:
    """A record in the exact emitted shape, matching ``render_record_program``.

    Values are rounded to binary32 first, so ``%.9g`` here prints exactly what
    the C ``float`` constants print.
    """
    projection = [_f32(v) for v in
                  (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                   0.0, 0.0, -1.0, -0.0001, 0.0, 0.0, -0.1, 1.0)]
    ambient = [_f32(v) for v in (0.2, 0.2, 0.2, 1.0)]
    diffuse = [_f32(v) for v in (0.8, 0.8, 0.8, 1.0)]
    specular = [0.0, 0.0, 0.0, 1.0]
    position = [0.0, 0.0, 1.0, 0.0]
    model_ambient = [_f32(v) for v in (0.2, 0.2, 0.2, 1.0)]
    mat_ambient = [_f32(v) for v in (0.2, 0.2, 0.2, 1.0)]
    mat_diffuse = [_f32(v) for v in (0.8, 0.8, 0.8, 1.0)]
    mat_specular = [0.0, 0.0, 0.0, 1.0]
    shininess = 0.0
    depth_func = 0x0201
    left = BUDGET - seq

    def fmt(values: list[float]) -> str:
        return "[" + " ".join("%.9g" % v for v in values) + "]"

    return (
        f"WSO seq={seq} left={left} site={site} "
        f"proj={fmt(projection)} "
        f"la={fmt(ambient)} ld={fmt(diffuse)} ls={fmt(specular)} lp={fmt(position)} "
        f"lma={fmt(model_ambient)} ma={fmt(mat_ambient)} md={fmt(mat_diffuse)} "
        f"ms={fmt(mat_specular)} sh={'%.9g' % shininess} df={depth_func:d}"
    )


def worst_case_record_length() -> int:
    """An upper bound on the record line, to keep it inside Wine's buffer.

    A GLfloat is binary32, whose widest ``%.9g`` form is ``-3.40282347e+38``
    (15 characters). ``seq`` and ``left`` are bounded by the fixed budget, so
    their widest print is 4 digits; ``depth_func`` prints with ``%d``.
    """
    widest_float = -3.40282347e38
    widest_count = BUDGET
    text = RECORD_FORMAT % tuple(
        [widest_count] * RECORD_FORMAT.count("%lu") +
        ["glFlush"] +
        [widest_float] * RECORD_FORMAT.count("%.9g") +
        [0xFFFFFFFF]           # %d; a GLint is at most 10 digits
    )
    return len(text)


def parse_record(line: str) -> dict[str, object]:
    """Parse one observer record. Raises ValueError on any drift from the shape."""
    line = line.rstrip("\n")
    if not line.startswith(RECORD_PREFIX + " "):
        raise ValueError(f"not an observer record: {line[:40]!r}")
    head, sep, rest = line.partition(" site=")
    if not sep:
        raise ValueError("missing site field")
    m = re.fullmatch(r"WSO seq=(\d+) left=(\d+)", head)
    if not m:
        raise ValueError(f"bad record head: {head!r}")
    record: dict[str, object] = {"seq": int(m.group(1)), "left": int(m.group(2))}

    site, sep, rest = rest.partition(" ")
    if not sep or site not in SITES:
        raise ValueError(f"bad site {site!r}")
    record["site"] = site

    def to_float(token: str) -> float:
        try:
            return float(token)
        except ValueError as exc:
            raise ValueError(f"bad float {token!r}") from exc

    for token in ("proj", "la", "ld", "ls", "lp", "lma", "ma", "md", "ms"):
        key = RECORD_TOKENS[token]
        count = 16 if token == "proj" else 4
        prefix = token + "="
        if not rest.startswith(prefix + "["):
            raise ValueError(f"missing {key} in {rest[:60]!r}")
        body, sep, rest = rest[len(prefix) + 1:].partition("]")
        if not sep:
            raise ValueError(f"unterminated {key}")
        values = [to_float(v) for v in body.split()]
        if len(values) != count:
            raise ValueError(f"{key} has {len(values)} values, want {count}")
        record[key] = values
        rest = rest.lstrip(" ")

    m = re.fullmatch(rf"sh=({_NUMBER}) df=(-?\d+)", rest)
    if not m:
        raise ValueError(f"bad record tail: {rest[:60]!r}")
    record["material_shininess"] = float(m.group(1))
    record["depth_func"] = int(m.group(2))
    return record


# ---------------------------------------------------------------------------
# Source verification, patch application, and the command line.
# ---------------------------------------------------------------------------

def check_source(root: Path, require_git_blob: bool = False) -> dict[str, str]:
    """Verify the target file against the pin and return its text.

    The default check is the whole-file SHA-256 of the official release tarball,
    which is what the parent builds from. ``require_git_blob`` additionally
    checks the Git blob id, for a checkout of the pinned commit.
    """
    path = root / TARGET_PATH
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise PatchError(f"{TARGET_PATH}: cannot read ({exc})") from exc
    actual = hashlib.sha256(data).hexdigest()
    if actual != PINNED_SHA256:
        raise PatchError(
            f"{TARGET_PATH}: SHA-256 {actual} does not match pinned {PINNED_SHA256}\n"
            f"  this tree is not exactly {PIN_DESCRIPTION}"
        )
    if require_git_blob:
        blob = git_blob_id(data)
        if blob != PINNED_BLOB:
            raise PatchError(f"{TARGET_PATH}: blob {blob} does not match pinned {PINNED_BLOB}")
    try:
        return {TARGET_PATH: data.decode("utf-8")}
    except UnicodeDecodeError as exc:
        raise PatchError(f"{TARGET_PATH}: not UTF-8 text ({exc})") from exc


def _copy_tree(root: Path, dest: Path) -> None:
    target = dest / TARGET_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / TARGET_PATH, target)


def _apply_tool() -> str:
    if shutil.which("git"):
        return "git"
    if shutil.which("patch"):
        return "patch"
    raise PatchError("neither git nor patch is available to apply the patch")


def _scratch_apply(root: Path, patch_text: str, tool: str) -> tuple[tempfile.TemporaryDirectory, Path]:
    """Copy the target file into a temp dir and apply the patch there.

    Returns the temporary directory handle (so the caller can clean up) and the
    copied tree root.
    """
    td = tempfile.TemporaryDirectory()
    copy = Path(td.name) / "repo"
    _copy_tree(root, copy)
    patch_file = Path(td.name) / "observer.diff"
    patch_file.write_text(patch_text, encoding="utf-8")
    if tool == "git":
        subprocess.run(["git", "init", "-q", str(copy)], check=True)
        subprocess.run(
            ["git", "-C", str(copy), "apply", "--check", str(patch_file)], check=True
        )
        subprocess.run(["git", "-C", str(copy), "apply", str(patch_file)], check=True)
    else:
        subprocess.run(
            ["patch", "--dry-run", "--forward", "-p1", "-i", str(patch_file)],
            cwd=str(copy), check=True, capture_output=True,
        )
        subprocess.run(
            ["patch", "--forward", "-p1", "-i", str(patch_file)],
            cwd=str(copy), check=True,
        )
    return td, copy


def verify_patch(patch_text: str, root: Path) -> dict[str, str]:
    """Fail-closed apply: patch must be clean and reproduce predicted text."""
    originals = check_source(root)
    patched = build_patched_texts(originals)
    if set(patched) != {TARGET_PATH}:
        raise PatchError(f"patch must change exactly {TARGET_PATH}, not {sorted(patched)}")
    td, applied = _scratch_apply(root, patch_text, _apply_tool())
    try:
        actual = (applied / TARGET_PATH).read_text(encoding="utf-8")
        if actual != patched[TARGET_PATH]:
            raise PatchError(f"{TARGET_PATH}: applied result does not match predicted text")
    finally:
        td.cleanup()
    return patched


def apply_in_place(root: Path, patched: dict[str, str]) -> list[str]:
    changed = []
    for path, text in sorted(patched.items()):
        target = root / path
        if target.read_text(encoding="utf-8") != text:
            target.write_text(text, encoding="utf-8")
            changed.append(path)
    return changed


def _pin_summary() -> str:
    return "\n".join([
        PIN_DESCRIPTION,
        f"  target       {TARGET_PATH}",
        f"  sha256       {PINNED_SHA256}  (official release tarball)",
        f"  git blob     {PINNED_BLOB}  (pinned commit)",
        f"  hooks        gl_glFlush, wow64_gl_glFlush",
        f"  channel      WINEDEBUG=+{DEBUG_CHANNEL}",
        f"  budget       {BUDGET} records",
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate the opt-in Wine 11.0 glFlush state observer patch.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--pin", action="store_true", help="print the pinned file identity")
    parser.add_argument("--check-source", metavar="ROOT", help="verify a Wine tree against the pin")
    parser.add_argument("--check-git", action="store_true",
                        help="also require the Git blob id, for a checkout of the pinned commit")
    parser.add_argument("--root", metavar="ROOT", help="pinned Wine tree to emit or verify against")
    parser.add_argument("--out", metavar="PATCH", help="write the patch to this file")
    parser.add_argument("--apply", action="store_true", help="write the patched file in place")
    parser.add_argument("--dry-run", action="store_true", help="render and verify but write nothing")
    parser.add_argument("--verify-patch", metavar="PATCH", help="apply-check a patch against a tree")
    parser.add_argument(
        "--emit-record-program", metavar="PATH",
        help="write a small C program that prints one record and exit",
    )
    args = parser.parse_args(argv)

    try:
        if args.emit_record_program:
            Path(args.emit_record_program).write_text(render_record_program(), encoding="utf-8")
            print(f"wrote record program to {args.emit_record_program}")
            return 0

        if args.pin:
            print(_pin_summary())
            return 0

        if args.check_source:
            check_source(Path(args.check_source), require_git_blob=args.check_git)
            print(f"{args.check_source}: {TARGET_PATH} is exactly {PIN_DESCRIPTION}")
            return 0

        if args.verify_patch:
            if not args.root:
                raise PatchError("--verify-patch needs --root")
            patch_text = Path(args.verify_patch).read_text(encoding="utf-8")
            verify_patch(patch_text, Path(args.root))
            print(f"{args.verify_patch}: applies cleanly and matches predicted output")
            return 0

        if not args.root:
            raise PatchError("need exactly one of --root, --check-source, --verify-patch, or --pin")
        root = Path(args.root)
        originals = check_source(root)
        patched = build_patched_texts(originals)
        patch_text = render_patch(originals, patched)

        # The rendered patch must round-trip: applying it reproduces exactly the
        # predicted text, and touches nothing else.
        verify_patch(patch_text, root)

        if args.out:
            Path(args.out).write_text(patch_text, encoding="utf-8")
            print(f"wrote {args.out}")
        if args.apply:
            if args.dry_run:
                print("dry run: not writing")
            else:
                for rel in apply_in_place(root, patched):
                    print(f"patched {rel}")
        if not args.out and not args.apply:
            sys.stdout.write(patch_text)
        return 0
    except PatchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as exc:
        print(f"error: command failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
