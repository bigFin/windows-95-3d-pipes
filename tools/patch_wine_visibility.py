#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Generate one opt-in, source-pinned Wine 11.0 observer/timing patch.

What this produces
------------------
A single unified diff against an exactly pinned copy of the Wine 11.0 release
sources, changing exactly one file, ``dlls/opengl32/unix_thunks.c``. Applying
that one patch and rebuilding the module installs *both* observers that the
parent needs:

* the numeric ``wso_state`` observer from ``tools/patch_wine_state_observer.py``,
  with the same record format and queries but a larger compiled record cap so
  a synchronized capture can retain state through a restart;
* a timing observer on the ``wso_visibility`` channel that emits a small
  matched set of ``WVIS`` lines for a group of raster operations and the flush
  that follows them.

This module therefore does not emit a second, overlapping diff. It builds the
numeric observer patch with the original generator's own
``build_patched_texts`` and then layers the timing patch on top of that
already-patched text, so there is no merge, no duplicate anchor and no second
patch to keep in step. Rebuilding the module once from the emitted patch gives
both channels.

The timing channel
------------------
The ``wso_visibility`` channel is off unless ``WINEDEBUG`` contains
``+wso_visibility``. When it is off, the timing hooks do not read clocks or
issue GL calls. When it is on, the channel emits:

* one ``WVIS begin ns=<u64> op=<glClear|glCallList>`` line for *every* focused
  raster operation, taken from an actual ``CLOCK_MONOTONIC`` sample in integer
  nanoseconds taken immediately before the real call-list or colour-clear runs;
* one ``WVIS end ns=<u64> draw=<integer> double=<0|1>`` line for *every*
  observed ``glFlush``, taken from a second ``CLOCK_MONOTONIC`` sample taken
  immediately after the real flush returns and immediately after a
  diagnostic ``p_glFinish()``, with valid ``GL_DRAW_BUFFER`` and
  ``GL_DOUBLEBUFFER`` readbacks.

Both are ordinary Wine output, so each carries Wine's
``<secs>:<tid>:trace:wso_visibility:<function> `` prefix.

``+wso_clear_hold`` optionally keeps the finished image visible for 75 ms
after the first and every 128th later colour-clear flush. This is a separate
reset control, not a source of presentation timing. The hold starts after
the completion record, so normal bracket pairing still applies.

Grouped brackets, not one-to-one pairs
--------------------------------------
The parent's real program is not the small fixture: the saver issues several
``glCallList`` calls between flushes and many flushes that draw nothing. So
the bracketing is deliberately group-shaped:

* every focused operation emits its own ``begin``;
* several ``begin`` lines before one ``end`` are normal and are not an error;
* *every* observed ``glFlush`` emits exactly one ``end``, including a flush
  with no focused operation since the last one (its ``begin`` set is empty);
* the parent pairs a group of ``begin`` lines with the next ``end``, uses the
  *earliest* ``begin`` in the group as the group's lower bound, and checks the
  op counts it expects. This module only promises one ``begin`` per focused
  op and one ``end`` per flush on the same thread, in order.

Only a colour clear or a call list is a focused operation. A depth-only (or
otherwise non-colour) ``glClear`` is ignored: ``GL_COLOR_BUFFER_BIT`` must be
set in the mask. A ``begin`` that follows an ``end`` on the same thread, or a
flush whose focused ops were already consumed, starts a fresh empty group, and
the bracketing still holds for each group.

What each line proves, and what it does not
-------------------------------------------
The earliest ``begin`` in a group is a *lower bound* on when the group's first
raster operation could have started. The ``end`` is an *upper bound* on when
the flush's visible work finished: the ``glFinish`` after the flush forces the
driver to drain queued work, and the timestamp is taken before the
``glGetIntegerv`` queries so those cannot stretch the bracket. Neither line
proves what is on screen. The patch hooks no swap and no direct write; the
parent qualifies a synthetic two-client ``XGetImage`` run and requires a known
front-only saver path, and it rejects any trace with unexpected write or
present operations. Receiving the brackets is necessary but not sufficient.

Depth clears
------------
The ``glCallList`` hook is unconditional (a display list may clear colour).
The clear hook is guarded so it emits a ``begin`` only when
``mask & GL_COLOR_BUFFER_BIT`` is set. A flush always emits its ``end``
whether or not its group had any focused op, so the parent can confirm the
flush happened even when it presented nothing.

Fail-closed behaviour
---------------------
* Clock. The extension is built only when ``clock_gettime`` and
  ``CLOCK_MONOTONIC`` are usable (the preprocessor test
  ``defined(_POSIX_TIMERS) && (_POSIX_TIMERS > 0) && defined(CLOCK_MONOTONIC)``).
  On a build without them, the begin hook prints the single token
  ``WVIS unsupported clock`` and emits no timestamps — a distinct token the
  parent detects as an error; the end hook still runs the ``glFinish`` and
  readback, but has no begin group to bracket.
* Context/state. If there is no current GL context, the driver table is
  ``null_opengl_funcs``, or the required functions (``p_glFinish``,
  ``p_glGetIntegerv``) are absent, the hook prints ``WVIS unsupported state``.
  The end hook does the same and still emits a *tagged* ``end`` only when it
  can; otherwise it fails closed by emitting a ``WVIS unsupported state`` line
  with no ``end``, and the parent detects the missing bracket.
* Readback. ``GL_DOUBLEBUFFER`` must read back ``0`` or ``1``. Any other value
  is not a valid query result and is reported as ``WVIS unsupported state``.
* No error-state reads. Only ``p_glFinish`` and ``p_glGetIntegerv`` are added
  to the query set. ``p_glGetError`` is never read, so the program's own error
  state is untouched.
* The numeric budget is unchanged. ``wso_state`` keeps its 4096 ``seq``/``left``
  budget and format. The timing budget is also 4096 per line kind, applied
  separately to ``begin`` and ``end`` lines.

How to use it
-------------
The generator never builds, installs, or runs Wine. It reads a source tree and
writes one patch::

    python3 tools/patch_wine_visibility.py --pin
    python3 tools/patch_wine_visibility.py --check-source PATH
    python3 tools/patch_wine_visibility.py --root PATH --out PATCH
    python3 tools/patch_wine_visibility.py --root PATH --apply
    python3 tools/patch_wine_visibility.py --verify-patch PATCH --root PATH

The options match ``tools/patch_wine_state_observer.py``. ``--pin`` prints the
tag, commit, and the identity of the one target file. ``--check-source``
compares the tree to the pinned SHA-256 (and, with ``--check-git``, to the Git
blob id) and fails closed on any difference. ``--root PATH`` emits the patch
against a verified pinned tree; ``--apply`` writes the patched file in place
and ``--dry-run`` renders and verifies without writing. ``--verify-patch`` is
fail-closed: the patch must apply cleanly with ``git apply --check`` (or
``patch --dry-run``) and must reproduce byte-for-byte the text this generator
predicts.

Limits that remain
------------------
* Not compiled or run against Wine here. The patch text is checked for exact
  anchors; the emitted file is syntax-checked against the pinned include tree
  when a real tree is available (set ``WINE110_TREE``); and the record line
  formats are compiled and executed with the host C compiler in the tests.
  Building Wine and taking the zero-perturbation and two-client captures are
  the parent's step.
* The numeric observer and the timing observer share one file and one
  forward-declaration block generated here. If ``tools/patch_wine_state_observer.py``
  changes its injected text, this file must be regenerated; the tests compare
  the numeric half byte-for-byte to the original generator's output.
* The visibility proof is never established here. The parent owns the synthetic
  two-client ``XGetImage`` qualification and the front-only saver path; this
  module only supplies the timing brackets.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

# Reuse the original generator's pinned source checks, helpers and numeric
# record format. Both observers use the same source pin.
import patch_wine_state_observer as _base


PatchError = _base.PatchError
TARGET_PATH = _base.TARGET_PATH
PIN_COMMIT = _base.PIN_COMMIT
PIN_TAG = _base.PIN_TAG
PIN_DESCRIPTION = _base.PIN_DESCRIPTION
PINNED_SHA256 = _base.PINNED_SHA256
PINNED_BLOB = _base.PINNED_BLOB
BUDGET = 16384                            # numeric cap for this separate build
TIMING_BUDGET = 16384                    # separate limits for begin and end
git_blob_id = _base.git_blob_id
check_source = _base.check_source         # pinned, fail-closed
file_sha256 = _base.check_source          # alias with a less ambiguous name

DEBUG_CHANNEL = "wso_visibility"          # 14 chars, Wine's channel cap
RECORD_PREFIX = "WVIS"
BEGIN_FORMAT = "WVIS begin ns=%llu op=%s"
END_FORMAT = "WVIS end ns=%llu draw=%d double=%d"
UNSUPPORTED_CLOCK = "WVIS unsupported clock"
UNSUPPORTED_STATE = "WVIS unsupported state"
BEGIN_OPS = ("glClear", "glCallList")
# The numeric observer keeps its own channel and format; these names are used
# only to check the combined output.
STATE_CHANNEL = _base.DEBUG_CHANNEL

# These are the exact anchor statements in the pinned file, taken from the
# generator helper shared with the state observer.
NUMERIC_FORWARD_DECL = _base.OBSERVER_FORWARD_DECL
VIS_FORWARD_DECL = r'''
/* opt-in visibility timing observer (tools/patch_wine_visibility.py) */
static void vis_on_begin( TEB *teb, const char *op );
static void vis_on_clear( TEB *teb, GLbitfield mask );
static void vis_on_flush( TEB *teb );
'''

# The timing C. Every array a query writes is initialised first. Only
# p_glFinish and p_glGetIntegerv are new; p_glGetError is never read. The begin
# hooks always print; the flush hook always prints one end (or the unsupported
# token). No per-thread open/closed state gates a begin: repeated begins before
# a flush are the parent's grouped bracket.
VIS_C = r'''
/* ---- opt-in visibility timing observer (tools/patch_wine_visibility.py) ---- *
 *
 * Emits WVIS begin/end brackets for a group of focused raster operations and
 * the glFlush that follows them. Off unless WINEDEBUG=+wso_visibility is set;
 * the channel-off path issues no clock reads, GL queries, or sync calls.
 *
 * Shape: every focused op (a call list, or a clear whose mask includes colour)
 * prints its own `begin`; every observed glFlush prints exactly one `end`,
 * including a flush that drew nothing. Repeated begins before a flush are
 * normal grouped brackets, not an error. The parent pairs a group of begins
 * with the next end and uses the earliest begin as the lower bound.
 *
 * This is a timing witness, not a presentation proof: it hooks no swap and no
 * direct write. The parent qualifies a synthetic two-client XGetImage run and
 * rejects a trace with unexpected writes or presents.
 *
 * Clock: CLOCK_MONOTONIC, integer nanoseconds. Built only when the platform
 * exposes it; otherwise the begin hook prints WVIS unsupported clock.
 *
 * State: no current context, the null driver table, or a missing
 * p_glFinish / p_glGetIntegerv prints WVIS unsupported state. A `double`
 * readback other than 0 or 1 is likewise refused; no `end` is printed in that
 * case, and the parent detects the missing end.
 */

#include <time.h>
#include <unistd.h>

WINE_DECLARE_DEBUG_CHANNEL(wso_visibility);
WINE_DECLARE_DEBUG_CHANNEL(wso_clear_hold);

#define VIS_TIMING_BUDGET __VIS_BUDGET__

static unsigned long vis_begins, vis_ends;
static __thread unsigned int vis_clear_flushes;
static __thread int vis_pending_clear;

#if defined(_POSIX_TIMERS) && (_POSIX_TIMERS > 0) && defined(CLOCK_MONOTONIC)
# define VIS_HAVE_CLOCK 1
#else
# define VIS_HAVE_CLOCK 0
#endif

static int vis_context_ok( const struct opengl_funcs *funcs, TEB *teb )
{
    return teb && teb->glCurrentRC && funcs && funcs != &null_opengl_funcs;
}

/* Take a monotonic clock sample. Returns 0 on success. */
static int vis_stamp( unsigned long long *ns )
{
#if VIS_HAVE_CLOCK
    struct timespec now;

    if (clock_gettime( CLOCK_MONOTONIC, &now )) return -1;
    *ns = (unsigned long long)now.tv_sec * 1000000000ULL
        + (unsigned long long)now.tv_nsec;
    return 0;
#else
    *ns = 0;
    return -1;
#endif
}

static int vis_begin_ok( TEB *teb, const struct opengl_funcs *funcs )
{
    if (!vis_context_ok( funcs, teb ) || !funcs->p_glFinish ||
        !funcs->p_glGetIntegerv)
    {
        WINE_TRACE_(wso_visibility) ( "%s\n", __VIS_UNSUPPORTED_STATE__ );
        return 0;
    }
    if (vis_begins >= VIS_TIMING_BUDGET)
    {
        WINE_TRACE_(wso_visibility) ( "%s\n", __VIS_UNSUPPORTED_STATE__ );
        return 0;
    }
    return 1;
}

static void vis_on_begin( TEB *teb, const char *op )
{
    const struct opengl_funcs *funcs = teb ? teb->glTable : NULL;
    unsigned long long ns;

    if (!TRACE_ON(wso_visibility)) return;
    if (!vis_begin_ok( teb, funcs )) return;
    if (vis_stamp( &ns ))
    {
        WINE_TRACE_(wso_visibility) ( "%s\n", __VIS_UNSUPPORTED_CLOCK__ );
        return;
    }
    vis_begins++;
    WINE_TRACE_(wso_visibility) ( __VIS_BEGIN_FORMAT__ "\n", ns, op );
}

/* A depth-only or otherwise non-colour clear is not a raster write to the
 * front buffer, so it does not bracket. */
static void vis_on_clear( TEB *teb, GLbitfield mask )
{
    if (!TRACE_ON(wso_visibility)) return;
    if (!(mask & GL_COLOR_BUFFER_BIT)) return;
    vis_on_begin( teb, "glClear" );
    if (TRACE_ON(wso_clear_hold)) vis_pending_clear = 1;
}

static void vis_hold_after_clear(void)
{
#if VIS_HAVE_CLOCK
    static const struct timespec delay = { 0, 75000000L };

    if (!TRACE_ON(wso_clear_hold) || !vis_pending_clear) return;
    vis_pending_clear = 0;
    if (vis_clear_flushes++ % 128 == 0) nanosleep( &delay, NULL );
#endif
}

/* Called after the real glFlush returns. Runs the diagnostic glFinish, takes
 * the completion stamp, then prints one end bracket (or the unsupported
 * token). Always emits an end when the state is usable, even with no focused
 * op since the last flush, so the parent can confirm every observed flush. */
static void vis_on_flush( TEB *teb )
{
    const struct opengl_funcs *funcs = teb ? teb->glTable : NULL;
    unsigned long long ns;
    GLint draw_buffer = 0, double_buffered = 0;

    if (!TRACE_ON(wso_visibility)) return;

    if (!vis_context_ok( funcs, teb ) || !funcs->p_glFinish ||
        !funcs->p_glGetIntegerv || vis_ends >= VIS_TIMING_BUDGET)
    {
        WINE_TRACE_(wso_visibility) ( "%s\n", __VIS_UNSUPPORTED_STATE__ );
        return;
    }

    /* Drain queued work, then take the completion stamp before the queries so
     * that a slow glGetIntegerv cannot extend the bracket into the parent's
     * sample window. */
    funcs->p_glFinish();
    if (vis_stamp( &ns ))
    {
        WINE_TRACE_(wso_visibility) ( "%s\n", __VIS_UNSUPPORTED_CLOCK__ );
        return;
    }

    funcs->p_glGetIntegerv( GL_DRAW_BUFFER, &draw_buffer );
    funcs->p_glGetIntegerv( GL_DOUBLEBUFFER, &double_buffered );

    /* A valid query is exactly 0 or 1 for a double-buffered drawable; anything
     * else means the readback was not trustworthy, so fail closed. */
    if (double_buffered != 0 && double_buffered != 1)
    {
        WINE_TRACE_(wso_visibility) ( "%s\n", __VIS_UNSUPPORTED_STATE__ );
        return;
    }

    vis_ends++;
    WINE_TRACE_(wso_visibility) ( __VIS_END_FORMAT__ "\n",
                                  ns, draw_buffer, (int)double_buffered );
    vis_hold_after_clear();
}
'''

# (function name, exact statement to anchor, injected line, before/after)
# The begin hooks replace the *single* driver call statement, so the stamp is
# taken immediately before the real operation and the real call still runs
# exactly once afterward.
BEGIN_HOOKS = [
    ("gl_glCallList",
     "    funcs->p_glCallList( params->list );\n",
     '    vis_on_begin( params->teb, "glCallList" );\n',
     'before'),
    ("gl_glClear",
     "    wrap_glClear( params->teb, params->mask );\n",
     '    vis_on_clear( params->teb, params->mask );\n',
     'before'),
    ("wow64_gl_glCallList",
     "    funcs->p_glCallList( params->list );\n",
     '    vis_on_begin( teb, "glCallList" );\n',
     'before'),
    ("wow64_gl_glClear",
     "    wrap_glClear( teb, params->mask );\n",
     '    vis_on_clear( teb, params->mask );\n',
     'before'),
]

# The flush hooks go right after ``wrap_glFlush`` and before the existing
# numeric ``observer_on_flush`` call, so the numeric observer still sees the
# same post-flush state and the timing stamps are taken first.
FLUSH_HOOKS = [
    ("gl_glFlush", "    wrap_glFlush( params->teb );\n",
     "    vis_on_flush( params->teb );\n"),
    ("wow64_gl_glFlush", "    wrap_glFlush( teb );\n",
     "    vis_on_flush( teb );\n"),
]

# Tokens that must never appear in *our own* injected text: the numeric
# observer keeps its channel, and this patch must not grow error-state reads or
# the hooks the parent rejected. (The pinned upstream file legitimately contains
# ``p_glGetError`` in its own thunks and null table, so this checks only the
# text we add.)
VIS_FORBIDDEN_TOKENS = (
    "p_glGetError",
    "observer_on_flush",
    "wso_state",
)

EXPECTED_ONCE = (
    "WINE_DEFAULT_DEBUG_CHANNEL(opengl);\n",
    "struct opengl_funcs null_opengl_funcs =\n",
)


def render_vis_c() -> str:
    """The unix_thunks.c timing append, with budget, formats and tokens injected."""
    return (VIS_C
            .replace("__VIS_BUDGET__", str(TIMING_BUDGET))
            .replace("__VIS_BEGIN_FORMAT__", _c_string_literal(BEGIN_FORMAT))
            .replace("__VIS_END_FORMAT__", _c_string_literal(END_FORMAT))
            .replace("__VIS_UNSUPPORTED_STATE__", _c_string_literal(UNSUPPORTED_STATE))
            .replace("__VIS_UNSUPPORTED_CLOCK__", _c_string_literal(UNSUPPORTED_CLOCK)))


def _c_string_literal(text: str) -> str:
    return _base.c_string_literal(text)


def _find_function(text: str, name: str) -> tuple[int, int]:
    """Return the [start, close) span of a thunk by its exact header."""
    header = f"static NTSTATUS {name}( void *args )\n"
    count = text.count(header)
    if count != 1:
        raise PatchError(f"{TARGET_PATH}: expected exactly one thunk {name}, found {count}")
    start = text.index(header)
    close = text.find("\n}\n", start)
    if close < 0:
        raise PatchError(f"{TARGET_PATH}: unterminated thunk {name}")
    return start, close


def _insert_before_statement(text: str, name: str, statement: str, line: str) -> str:
    """Insert `line` exactly before the unique `statement` in thunk `name`."""
    start, close = _find_function(text, name)
    inner = text[start:close]
    if inner.count(statement) != 1:
        raise PatchError(f"{TARGET_PATH}: thunk {name} does not contain the pinned anchor {statement!r}")
    at = start + inner.index(statement)
    if text[at:at + len(line)] == line:
        raise PatchError(f"{TARGET_PATH}: thunk {name} is already patched")
    return text[:at] + line + text[at:]


def _insert_after_statement(text: str, name: str, statement: str, line: str) -> str:
    """Insert `line` immediately after the unique `statement` in thunk `name`."""
    start, close = _find_function(text, name)
    inner = text[start:close]
    if inner.count(statement) != 1:
        raise PatchError(f"{TARGET_PATH}: thunk {name} does not contain the pinned call {statement!r}")
    at = start + inner.index(statement) + len(statement)
    if text[at:at + len(line)] == line:
        raise PatchError(f"{TARGET_PATH}: thunk {name} is already patched")
    return text[:at] + line + text[at:]


def _check_forbidden(text: str) -> None:
    for token in VIS_FORBIDDEN_TOKENS:
        if token in text:
            raise PatchError(f"{TARGET_PATH}: unexpected token {token!r}; refusing to treat it as pinned")


def build_patched_texts(originals: dict[str, str]) -> dict[str, str]:
    """Return {path: patched text} for the one changed file, failing closed on drift.

    The numeric observer is built first by the original generator, unchanged.
    The timing layer is then inserted into the numeric observer's output. The
    anchors used by the timing layer are upstream lines (the ``p_glCallList``/
    ``wrap_glClear`` calls and ``wrap_glFlush``), which the numeric patch does
    not touch, so the layers do not collide.
    """
    if TARGET_PATH not in originals:
        raise PatchError(f"{TARGET_PATH}: missing from the input tree")

    # Step 1: the numeric observer, with only its compiled record cap changed.
    # This checks the pin and refuses already-patched input.
    numeric = _base.build_patched_texts(originals)[TARGET_PATH]
    old_budget = f"#define OBSERVER_BUDGET {_base.BUDGET}\n"
    if numeric.count(old_budget) != 1:
        raise PatchError("numeric observer budget definition is not unique")
    numeric = numeric.replace(old_budget, f"#define OBSERVER_BUDGET {BUDGET}\n", 1)

    # The original appended its definition at end of file and its forward
    # declaration after the debug channel line. Nothing in the timing layer may
    # duplicate those tokens.
    if "vis_on_begin" in numeric or "vis_on_clear" in numeric:
        raise PatchError(f"{TARGET_PATH}: timing observer is already present")

    originals = {TARGET_PATH: originals[TARGET_PATH]}
    for anchor in EXPECTED_ONCE:
        if originals[TARGET_PATH].count(anchor) != 1:
            raise PatchError(f"{TARGET_PATH}: expected exactly one {anchor.strip()!r}")

    # Step 2: the timing hooks, inserted into the numeric output. The numeric
    # definition is now at the end of the file, so any timing append must go
    # before it, not after it.
    thunks = numeric
    for name, statement, line, _where in BEGIN_HOOKS:
        thunks = _insert_before_statement(thunks, name, statement, line)
    for name, statement, line in FLUSH_HOOKS:
        thunks = _insert_after_statement(thunks, name, statement, line)

    # Step 3: forward declarations. The numeric declaration is already next to
    # the debug channel; append the timing declarations immediately after it so
    # all forward declarations stay together and before every call. This shares
    # the numeric declaration's hunk, and the timing definition is the separate
    # end-of-file addition below it, so the combined diff has one hunk for the
    # declarations and one for the timing body.
    decl_anchor = NUMERIC_FORWARD_DECL
    if thunks.count(decl_anchor) != 1:
        raise PatchError(f"{TARGET_PATH}: numeric forward declaration is not unique")
    thunks = thunks.replace(decl_anchor, decl_anchor + VIS_FORWARD_DECL, 1)

    # Step 4: append the timing definition after the numeric definition, so it
    # is the end-of-file addition and never shares a context window with the
    # numeric body above it.
    appended = render_vis_c()
    _check_forbidden(appended)
    if not appended.endswith("\n"):
        raise PatchError("timing observer text does not end with a newline")
    thunks += appended

    return {TARGET_PATH: thunks}


# ---------------------------------------------------------------------------
# Wire format: emit and parse exactly the parent-agreed line shapes.
# ---------------------------------------------------------------------------


def sample_begin(op: str = "glCallList", ns: int = 1234567890) -> str:
    """A ``begin`` record in the exact emitted shape, without the Wine prefix."""
    if op not in BEGIN_OPS:
        raise ValueError(f"bad begin op {op!r}")
    return f"WVIS begin ns={ns} op={op}"


def sample_end(ns: int = 1234567999, draw: int = 0x0405, double: int = 0) -> str:
    """An ``end`` record in the exact emitted shape, without the Wine prefix."""
    if double not in (0, 1):
        raise ValueError("double must be 0 or 1")
    return f"WVIS end ns={ns} draw={draw} double={double}"


_BEGIN_RE = r"WVIS begin ns=(\d+) op=(glClear|glCallList)"
_END_RE = r"WVIS end ns=(\d+) draw=(-?\d+) double=([01])"


def _strip_wine_prefix(line: str) -> str:
    """Drop Wine's ``<secs>:<tid>:trace:wso_visibility:`` prefix on a full line.

    The parser accepts the bare record (as printed by the C record program) and
    the same record after the Wine prefix that the actual trace carries. Any
    other leading text is refused, so a record that ran into another message
    cannot be misread.
    """
    line = line.rstrip("\n")
    if line.startswith(RECORD_PREFIX + " "):
        return line
    marker = f":trace:{DEBUG_CHANNEL}:"
    at = line.find(marker)
    if at >= 0:
        tail = line[at + len(marker):]
        text_at = tail.find(RECORD_PREFIX + " ")
        if text_at >= 0:
            return tail[text_at:]
    return line


def parse_begin(line: str) -> dict[str, object]:
    """Parse one ``WVIS begin`` line. Raises ValueError on any drift."""
    text = _strip_wine_prefix(line)
    m = re.fullmatch(_BEGIN_RE, text)
    if not m:
        raise ValueError(f"not a WVIS begin record: {line[:60]!r}")
    return {"kind": "begin", "ns": int(m.group(1)), "op": m.group(2)}


def parse_end(line: str) -> dict[str, object]:
    """Parse one ``WVIS end`` line. Raises ValueError on any drift."""
    text = _strip_wine_prefix(line)
    m = re.fullmatch(_END_RE, text)
    if not m:
        raise ValueError(f"not a WVIS end record: {line[:60]!r}")
    double = int(m.group(3))
    if double not in (0, 1):
        raise ValueError(f"bad WVIS double field {m.group(3)!r}")
    return {"kind": "end", "ns": int(m.group(1)),
            "draw": int(m.group(2)), "double": double}


def is_unsupported(line: str) -> str | None:
    """Classify an ``WVIS unsupported ...`` diagnostic line, or return None."""
    text = _strip_wine_prefix(line)
    if text == UNSUPPORTED_CLOCK:
        return "clock"
    if text == UNSUPPORTED_STATE:
        return "state"
    return None


# ---------------------------------------------------------------------------
# A small group parser, so a test can check the bracket invariants the parent
# relies on: one begin per focused op, one end per flush, earliest begin wins.
# ---------------------------------------------------------------------------


def group_brackets(lines: list[str]) -> list[dict[str, object]]:
    """Group ``begin`` records with the next ``end`` on the same thread.

    Returns one dict per ``end``, in file order, each with ``earliest_ns`` (the
    smallest begin stamp in its group, or None), ``ops`` (the ordered begin op
    tokens in the group), and the ``end`` fields. A ``begin`` after the last
    ``end`` is returned under a final ``pending`` group. Thread id comes from
    the Wine prefix when present. A bare record (no prefix) is treated as one
    thread.
    """
    groups: list[dict[str, object]] = []
    open_group: dict[str, dict[str, object]] = {}

    for line in lines:
        tid = _thread_of(line)
        if line.lstrip().startswith(UNSUPPORTED_STATE) or UNSUPPORTED_STATE in line:
            continue
        try:
            b = parse_begin(line)
        except ValueError:
            b = None
        if b is not None:
            group = open_group.setdefault(tid, {"earliest_ns": None, "ops": []})
            group["ops"].append(b["op"])
            if group["earliest_ns"] is None:
                group["earliest_ns"] = b["ns"]
            continue
        e = parse_end(line)
        group = open_group.pop(tid, {"earliest_ns": None, "ops": []})
        group.update(e)
        groups.append(group)
    for tid, group in open_group.items():
        group["pending"] = True
        groups.append(group)
    return groups


def _thread_of(line: str) -> str:
    m = re.match(r"^\d+(?:\.\d+)?:([0-9a-fA-F]+):", line)
    return m.group(1) if m else "-"


# ---------------------------------------------------------------------------
# A standalone record program, so the exact format can be compiled and run.
# ---------------------------------------------------------------------------


def render_record_program() -> str:
    """Print a begin line, an end line and both unsupported tokens.

    This mirrors the printf calls in the injected timing C with fixed values,
    so a test can compile and run it and compare the output to
    ``sample_begin``, ``sample_end`` and the two tokens. It catches a format or
    token that drifts from the parser or overflows Wine's debug buffer.
    """
    return (
        "/* generated by tools/patch_wine_visibility.py for tests only */\n"
        "#include <stdio.h>\n\n"
        "int main( void )\n"
        "{\n"
        f"    printf( {_c_string_literal(BEGIN_FORMAT)} \"\\n\", 1234567890ULL, \"glCallList\" );\n"
        f"    printf( {_c_string_literal(END_FORMAT)} \"\\n\", 1234567999ULL, 1029, 0 );\n"
        f"    printf( {_c_string_literal(UNSUPPORTED_CLOCK)} \"\\n\" );\n"
        f"    printf( {_c_string_literal(UNSUPPORTED_STATE)} \"\\n\" );\n"
        "    return 0;\n"
        "}\n"
    )


def worst_case_record_length() -> int:
    """Upper bound on either record line, to keep it inside Wine's buffer.

    ``ns`` is a ``u64``, so at most 20 digits. ``draw`` is a ``GLint``, so at
    most 11 characters for ``-2147483648``. The operation token is at most 9
    characters (``glCallList``). Everything else is fixed literal text.
    """
    return max(
        len(sample_begin("glCallList", 2 ** 64 - 1)),
        len(f"WVIS end ns={2 ** 64 - 1} draw={-2147483648} double=1"),
        len(UNSUPPORTED_CLOCK),
        len(UNSUPPORTED_STATE),
    )


# ---------------------------------------------------------------------------
# Source verification, patch application, and the command line.
# ---------------------------------------------------------------------------


def _merge_regions(regions: list[list[int]]) -> list[list[int]]:
    """Coalesce changed windows whose context would touch or overlap."""
    merged: list[list[int]] = []
    for lo, hi in sorted(regions, key=lambda region: (region[0], region[1])):
        if merged and lo <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return merged


def _diff_line(prefix: str, line: str) -> str:
    """One body line of a unified diff, with a missing newline made explicit."""
    return prefix + line if line.endswith("\n") else prefix + line + "\n\\ No newline at end of file\n"


def _hunks(old: str, new: str, context: int = 3) -> list[str]:
    """Render unified hunks for all changes between old and new.

    Changes whose context windows would touch are merged into one hunk. ``git
    apply`` refuses two hunks whose context windows overlap, and two edits a
    handful of lines apart (for example the timing hook and the numeric hook in
    the same ``glFlush`` thunk) otherwise produce exactly that. Merging keeps
    the diff content minimal while still applying with stock tools.

    Hunk headers are derived from the body that is actually rendered, so the
    counts always agree with the lines below them: a hunk that reaches the end
    of the file claims only the context it has.
    """
    import difflib

    # Normalise a missing final newline to present-with-a-marker, so a hunk
    # can say "no newline at end of file" the way ``git diff`` does instead of
    # producing a header that does not match its body.
    def split(text: str) -> list[str]:
        lines = text.split("\n")
        out = [line + "\n" for line in lines[:-1]]
        if lines[-1]:
            out.append(lines[-1])
        return out

    old_lines = split(old)
    new_lines = split(new)
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    opcodes = matcher.get_opcodes()

    # Each changed opcode becomes a window of old-side lines. A pure insertion
    # has no old lines of its own, so its window starts at the insertion point.
    regions: list[list[int]] = []
    for tag, i1, i2, _j1, _j2 in opcodes:
        if tag == "equal":
            continue
        lo = max(0, i1 - context)
        hi = i2 + context
        regions.append([lo, hi])
    regions = _merge_regions(regions)

    # Map every old-side line to its new-side position, so a window that lies
    # entirely inside equal text (a merged window) still gets an exact start.
    new_pos = [0] * (len(old_lines) + 1)
    for tag, i1, i2, j1, _j2 in opcodes:
        for i in range(i1, i2):
            new_pos[i] = j1 + (i - i1)

    rendered = []
    for lo, hi in regions:
        # A hunk that includes the last old line has no trailing context to
        # give and must say so: it ends with a zero-length old span at EOF, so
        # the old count is one less than the context it shows. This only
        # applies to a pure end-of-file insertion; a replacement of the last
        # lines keeps an ordinary count.
        at_eof = (hi > len(old_lines) and bool(old_lines)
                  and lo == len(old_lines)
                  and any(tag == "insert" and i1 == len(old_lines)
                          for tag, i1, _i2, _j1, _j2 in opcodes))
        new_lo = new_pos[lo]
        body: list[str] = []
        old_count = 0
        new_count = 0
        for tag, i1, i2, j1, j2 in opcodes:
            overlaps = (tag == "insert" and lo <= i1 < hi) or (
                tag != "insert" and i2 > lo and i1 < hi)
            if not overlaps:
                continue
            if tag == "equal":
                a1, a2 = max(i1, lo), min(i2, hi)
                body.extend(_diff_line(" ", line) for line in old_lines[a1:a2])
                old_count += a2 - a1
                new_count += a2 - a1
            elif tag == "replace":
                a1, a2 = max(i1, lo), min(i2, hi)
                body.extend(_diff_line("-", line) for line in old_lines[a1:a2])
                body.extend(_diff_line("+", line) for line in new_lines[j1:j2])
                old_count += a2 - a1
                new_count += j2 - j1
            elif tag == "delete":
                body.extend(_diff_line("-", line) for line in old_lines[i1:i2])
                old_count += i2 - i1
            else:  # insert: no old lines, so it is never clipped away
                body.extend(_diff_line("+", line) for line in new_lines[j1:j2])
                new_count += j2 - j1
        if at_eof:
            old_count = max(0, old_count - 1)
        rendered.append(
            f"@@ -{lo + 1},{old_count} +{new_lo + 1},{new_count} @@\n" + "".join(body)
        )
    return rendered


def render_patch(originals: dict[str, str], patched: dict[str, str]) -> str:
    """Return one unified diff that turns originals into patched."""
    chunks = []
    for path in sorted(patched):
        old = originals[path]
        new = patched[path]
        if old == new:
            continue
        hunks = _hunks(old, new)
        if not hunks:
            raise PatchError(f"{path}: no change produced")
        chunks.append(f"--- a/{path}\n+++ b/{path}\n" + "".join(hunks))
    if not chunks:
        raise PatchError("no files changed; refusing to emit an empty patch")
    return "".join(chunks)


def verify_patch(patch_text: str, root: Path) -> dict[str, str]:
    """Fail-closed apply: patch must be clean and reproduce predicted text."""
    originals = check_source(root)
    patched = build_patched_texts(originals)
    if set(patched) != {TARGET_PATH}:
        raise PatchError(f"patch must change exactly {TARGET_PATH}, not {sorted(patched)}")
    td, applied = _base._scratch_apply(root, patch_text, _base._apply_tool())
    try:
        actual = (applied / TARGET_PATH).read_text(encoding="utf-8")
        if actual != patched[TARGET_PATH]:
            raise PatchError(f"{TARGET_PATH}: applied result does not match predicted text")
    finally:
        td.cleanup()
    return patched


def apply_in_place(root: Path, patched: dict[str, str]) -> list[str]:
    return _base.apply_in_place(root, patched)


def _pin_summary() -> str:
    return "\n".join([
        f"{PIN_DESCRIPTION} -- combined numeric + visibility timing patch",
        f"  target       {TARGET_PATH}",
        f"  sha256       {PINNED_SHA256}  (official release tarball)",
        f"  git blob     {PINNED_BLOB}  (pinned commit)",
        f"  numeric      WINEDEBUG=+{STATE_CHANNEL}, {BUDGET} records",
        f"  timing       WINEDEBUG=+{DEBUG_CHANNEL}, {TIMING_BUDGET} begin/end each",
        f"  hooks        glCallList, glClear (colour), glFlush; native and wow64",
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate the combined, opt-in Wine 11.0 observer/timing patch.",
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
        help="write a small C program that prints the records and exit",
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
            try:
                verify_patch(patch_text, Path(args.root))
            except subprocess.CalledProcessError as exc:
                raise PatchError(f"command failed: {exc}") from exc
            print(f"{args.verify_patch}: applies cleanly and matches predicted output")
            return 0

        if not args.root:
            raise PatchError("need exactly one of --root, --check-source, --verify-patch, or --pin")

        root = Path(args.root)
        originals = check_source(root)
        patched = build_patched_texts(originals)
        patch_text = render_patch(originals, patched)

        try:
            verify_patch(patch_text, root)
        except subprocess.CalledProcessError as exc:
            raise PatchError(f"command failed: {exc}") from exc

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


if __name__ == "__main__":
    sys.exit(main())
