#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Tests for tools/wine_front_rgb.h.

Every test compiles the header-only helper together with a native mock-GL C
fixture in this file, then runs the fixture with the host compiler. Nothing
here builds Wine, opens a display, reads a capture, or touches the network or
filesystem beyond the compiler's temporary directory.

The fixture never includes a real GL header. It implements get_integerv,
read_buffer, pixel_storei, and read_pixels as small functions over a plain
struct and records every call in order, which lets the Python assertions check
callback order, that no read happens on refusals, and that GL read buffer and
pack alignment are restored.

Run with:

    python3 tools/test_wine_front_rgb.py -v
    make check TESTS=tools.test_wine_front_rgb

Interpretation. The helper's success means the four callback calls ran under
the preconditions pinned in the header (draw==read drawable and GL >= 3 are
the caller's to guarantee). These tests prove the helper issues the right
calls in the right order and refuses or rolls back correctly. They do NOT
prove that a real driver wrote pixels or that a root window became visible;
that is the parent's observation to make.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HEADER = HERE / "wine_front_rgb.h"

# Return codes the fixture prints in brackets, mirrored from the header. Kept
# as names here so a test that drifts from the header fails loudly.
WFR_OK = 0
WFR_ERR_BAD_ARGUMENT = 1
WFR_ERR_BAD_DIMENSIONS = 2
WFR_ERR_CAPACITY = 3
WFR_ERR_UNSAFE_PACK_STATE = 4
WFR_ERR_UNSAFE_READ_FBO = 5
WFR_ERR_READ_BUFFER_SELECT = 6
WFR_ERR_UNEXPECTED = 7

# Caps mirrored from the header, so the tests pin the exact limits.
WFR_MAX_WIDTH = 640
WFR_MAX_HEIGHT = 480
WFR_BYTES_PER_PIXEL = 3

_FIXTURE = r'''
/* Mock-GL fixture for tools/wine_front_rgb.h. Compiled by the Python test in a
 * temporary directory. It implements just enough GL state and entry points to
 * drive the helper's single read and record what happened, without any GL
 * header, GLX, or display. */
#include <stdio.h>
#include <string.h>

#define WFR_IMPLEMENTATION
#include "wine_front_rgb.h"

/* A tiny state model. GL read buffer and pack state live here; callbacks below
 * read and write it exactly as the real GL would for the parameters the helper
 * touches. */
typedef struct mock_state {
    int read_buffer;
    int pack_alignment;
    int pack_row_length;
    int pack_skip_rows;
    int pack_skip_pixels;
    int pixel_pack_buffer;
    int read_framebuffer;

    /* When this is set, a glReadBuffer(GL_FRONT) request is rejected: the
     * state is left as it was, modelling a driver that refuses the selection
     * (for example when GL_FRONT does not exist). */
    int refuse_front_selection;

    /* Fill byte returned by glReadPixels, scaled by byte slot so tests can
     * check stride. -1 means leave the caller buffer alone (an error model). */
    int read_fill;

    /* Ordered callback trace. Each entry is a short tag: G<pname>,
     * R<mode>, S<pname>=<param>, P<w>x<h>. */
    char trace[256][32];
    int trace_count;

    /* Byte length the helper passed to the read callback, and the format/type
     * it asked for, so a test can pin the exact request. */
    int read_len;
    int read_format;
    int read_type;
    int read_pixels_called;
} mock_state;

/* The mock state is shared by the free-function callbacks because the helper's
 * callback typedefs take no context argument. Each scenario sets this before
 * calling wfr_read_front_rgb. */
static mock_state *mock_get_integerv_state;

static void trace_push(mock_state *s, const char *entry)
{
    if (s->trace_count < (int)(sizeof(s->trace) / sizeof(s->trace[0]))) {
        strncpy(s->trace[s->trace_count], entry, sizeof(s->trace[0]) - 1);
        s->trace[s->trace_count][sizeof(s->trace[0]) - 1] = '\0';
        s->trace_count += 1;
    }
}

static void mock_get_integerv(wfr_glenum pname, int *params)
{
    mock_state *s = mock_get_integerv_state;
    char buf[32];
    snprintf(buf, sizeof(buf), "G%#x", (unsigned)pname);
    trace_push(s, buf);
    if (params == NULL) {
        return;
    }
    switch (pname) {
    case WFR_GL_READ_BUFFER: *params = s->read_buffer; break;
    case WFR_GL_PACK_ALIGNMENT: *params = s->pack_alignment; break;
    case WFR_GL_PACK_ROW_LENGTH: *params = s->pack_row_length; break;
    case WFR_GL_PACK_SKIP_ROWS: *params = s->pack_skip_rows; break;
    case WFR_GL_PACK_SKIP_PIXELS: *params = s->pack_skip_pixels; break;
    case WFR_GL_PIXEL_PACK_BUFFER_BINDING: *params = s->pixel_pack_buffer; break;
    case WFR_GL_READ_FRAMEBUFFER_BINDING: *params = s->read_framebuffer; break;
    default: *params = 0; break;
    }
}

static void mock_read_buffer(wfr_glenum mode)
{
    mock_state *s = mock_get_integerv_state;
    char buf[32];
    snprintf(buf, sizeof(buf), "R%#x", (unsigned)mode);
    trace_push(s, buf);
    if (mode == WFR_GL_FRONT && s->refuse_front_selection) {
        return; /* leave the read buffer unchanged, as a rejecting driver would */
    }
    s->read_buffer = mode;
}

static void mock_pixel_storei(wfr_glenum pname, int param)
{
    mock_state *s = mock_get_integerv_state;
    char buf[32];
    snprintf(buf, sizeof(buf), "S%#x=%d", (unsigned)pname, param);
    trace_push(s, buf);
    switch (pname) {
    case WFR_GL_PACK_ALIGNMENT: s->pack_alignment = param; break;
    case WFR_GL_PACK_ROW_LENGTH: s->pack_row_length = param; break;
    case WFR_GL_PACK_SKIP_ROWS: s->pack_skip_rows = param; break;
    case WFR_GL_PACK_SKIP_PIXELS: s->pack_skip_pixels = param; break;
    default: break;
    }
}

static void mock_refuse_alignment(wfr_glenum pname, int param)
{
    if (pname != WFR_GL_PACK_ALIGNMENT || param != 1)
        mock_pixel_storei(pname, param);
}

static void mock_ignore_pbo_query(wfr_glenum pname, int *params)
{
    if (pname != WFR_GL_PIXEL_PACK_BUFFER_BINDING)
        mock_get_integerv(pname, params);
}

static void mock_read_pixels(int x, int y, int w, int h, wfr_glenum format, wfr_glenum type,
                             void *pixels)
{
    mock_state *s = mock_get_integerv_state;
    char buf[32];
    unsigned char *bytes = (unsigned char *)pixels;
    int n;
    int i;
    snprintf(buf, sizeof(buf), "P%d.%d.%dx%d", x, y, w, h);
    trace_push(s, buf);
    s->read_pixels_called = 1;
    s->read_format = format;
    s->read_type = type;
    s->read_len = (w > 0 && h > 0) ? w * h * WFR_BYTES_PER_PIXEL : -1;
    if (s->read_fill < 0 || bytes == NULL || s->read_len < 0) {
        return;
    }
    /* Fill with a byte pattern that changes per row stride so a test can tell
     * tightly packed rows from padded ones: byte i = (i + row) & 0xFF patterns
     * are not needed because the helper always reads tightly packed; instead
     * we write the plain sequence i & 0xFF so stride assumptions show up. */
    n = s->read_len;
    for (i = 0; i < n; ++i) {
        bytes[i] = (unsigned char)((i + s->read_fill) & 0xFF);
    }
}

/* The mock leaks its state through one file-scope pointer because the helper's
 * callback types are free functions with no context argument. Each scenario
 * sets this before calling wfr_read_front_rgb. */
static mock_state *mock_get_integerv_state;

/* Print the trace, one callback call per line, so the Python side can assert
 * exact order. Prefixed with "T " so labels are easy to read. */
static void print_trace(const mock_state *s)
{
    int i;
    for (i = 0; i < s->trace_count; ++i) {
        printf("%s\n", s->trace[i]);
    }
}

static void reset_state(mock_state *s, int read_buffer, int pack_alignment)
{
    memset(s, 0, sizeof(*s));
    s->read_buffer = read_buffer;
    s->pack_alignment = pack_alignment;
    s->read_fill = 1;
    mock_get_integerv_state = s;
}

static void make_request(wfr_front_rgb_request *req, mock_state *s,
                         unsigned char *buf, size_t cap, int w, int h)
{
    memset(req, 0, sizeof(*req));
    req->get_integerv = mock_get_integerv;
    req->read_buffer = mock_read_buffer;
    req->pixel_storei = mock_pixel_storei;
    req->read_pixels = mock_read_pixels;
    req->width = w;
    req->height = h;
    req->pixels = buf;
    req->pixels_capacity_bytes = cap;
    (void)s;
}

static int scenario_success_alignment_4(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 4 * 2];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    make_request(&req, &s, buf, sizeof(buf), 4, 2);
    rc = wfr_read_front_rgb(&req);
    printf("RC %d\n", rc);
    print_trace(&s);
    /* After restore, state must match the entry state. */
    printf("ALIGN_NOW %d\n", s.pack_alignment);
    printf("READBUF_NOW %#x\n", (unsigned)s.read_buffer);
    printf("READ_LEN %d\n", s.read_len);
    printf("FMT %#x\n", (unsigned)s.read_format);
    printf("TYPE %#x\n", (unsigned)s.read_type);
    printf("BUF0 %d BUF_LAST %d\n", buf[0], buf[sizeof(buf) - 1]);
    return 0;
}

static int scenario_was_back_alignment_1(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 2 * 2];
    int rc;

    /* Entry read buffer is GL_BACK (a plausible double-buffered default). */
    reset_state(&s, 0x0405 /* GL_BACK */, 1);
    make_request(&req, &s, buf, sizeof(buf), 2, 2);
    rc = wfr_read_front_rgb(&req);
    printf("RC %d\n", rc);
    print_trace(&s);
    printf("ALIGN_NOW %d\n", s.pack_alignment);
    printf("READBUF_NOW %#x\n", (unsigned)s.read_buffer);
    return 0;
}

static void expect_refusal(const char *label, int rc, mock_state *s,
                           const wfr_front_rgb_request *req)
{
    printf("RC %d\n", rc);
    print_trace(s);
    printf("READPIX_CALLED %d\n", s->read_pixels_called);
    printf("ALIGN_NOW %d\n", s->pack_alignment);
    printf("READBUF_NOW %#x\n", (unsigned)s->read_buffer);
    if (req != NULL) {
        printf("W %d H %d\n", req->width, req->height);
    }
    printf("SCENARIO %s\n", label);
}

static int scenario_pack_pbo_refused(int ignore_query)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 4 * 4];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    s.pixel_pack_buffer = 9;
    make_request(&req, &s, buf, sizeof(buf), 4, 4);
    if (ignore_query)
        req.get_integerv = mock_ignore_pbo_query;
    rc = wfr_read_front_rgb(&req);
    expect_refusal("pack_pbo", rc, &s, &req);
    return 0;
}

static int scenario_row_length_refused(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 4 * 4];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    s.pack_row_length = 7;
    make_request(&req, &s, buf, sizeof(buf), 4, 4);
    rc = wfr_read_front_rgb(&req);
    expect_refusal("row_length", rc, &s, &req);
    return 0;
}

static int scenario_skip_refused(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 4 * 4];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    s.pack_skip_rows = 1;
    make_request(&req, &s, buf, sizeof(buf), 4, 4);
    rc = wfr_read_front_rgb(&req);
    expect_refusal("skip_rows", rc, &s, &req);
    return 0;
}

static int scenario_read_fbo_refused(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 4 * 4];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    s.read_framebuffer = 3;
    make_request(&req, &s, buf, sizeof(buf), 4, 4);
    rc = wfr_read_front_rgb(&req);
    expect_refusal("read_fbo", rc, &s, &req);
    return 0;
}

static int scenario_bad_alignment_refused(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 4 * 4];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 3); /* not a legal GL alignment */
    make_request(&req, &s, buf, sizeof(buf), 4, 4);
    rc = wfr_read_front_rgb(&req);
    expect_refusal("bad_alignment", rc, &s, &req);
    return 0;
}

static int scenario_capacity_refused(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 4 * 4 - 1];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    make_request(&req, &s, buf, sizeof(buf), 4, 4); /* one byte short */
    rc = wfr_read_front_rgb(&req);
    expect_refusal("capacity", rc, &s, &req);
    return 0;
}

static int scenario_zero_dims_refused(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[16];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    make_request(&req, &s, buf, sizeof(buf), 0, 4);
    rc = wfr_read_front_rgb(&req);
    expect_refusal("zero_width", rc, &s, &req);
    return 0;
}

static int scenario_negative_dims_refused(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[16];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    make_request(&req, &s, buf, sizeof(buf), -1, 4);
    rc = wfr_read_front_rgb(&req);
    expect_refusal("negative_width", rc, &s, &req);
    return 0;
}

static int scenario_over_cap_refused(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    /* 641 wide is over the 640 cap; the buffer is tiny on purpose so the cap
     * check must fire before any capacity arithmetic could be trusted. */
    make_request(&req, &s, buf, sizeof(buf), WFR_MAX_WIDTH + 1, 1);
    rc = wfr_read_front_rgb(&req);
    expect_refusal("over_cap", rc, &s, &req);
    return 0;
}

static int scenario_cap_edge_ok(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    static unsigned char buf[WFR_BYTES_PER_PIXEL * WFR_MAX_WIDTH * WFR_MAX_HEIGHT];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 1);
    make_request(&req, &s, buf, sizeof(buf), WFR_MAX_WIDTH, WFR_MAX_HEIGHT);
    rc = wfr_read_front_rgb(&req);
    printf("RC %d\n", rc);
    printf("READ_LEN %d\n", s.read_len);
    printf("EXPECT_LEN %d\n", WFR_MAX_WIDTH * WFR_MAX_HEIGHT * WFR_BYTES_PER_PIXEL);
    return 0;
}

static int scenario_null_request(void)
{
    int rc = wfr_read_front_rgb(NULL);
    printf("RC %d\n", rc);
    return 0;
}

static int scenario_missing_callback(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[16];
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    make_request(&req, &s, buf, sizeof(buf), 2, 2);
    req.read_pixels = NULL;
    rc = wfr_read_front_rgb(&req);
    expect_refusal("missing_callback", rc, &s, &req);
    return 0;
}

static int scenario_read_buffer_select_fails(int reject_alignment)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 4 * 2];
    int rc;

    /* Start on GL_BACK with alignment 4. GL_FRONT is rejected, so the helper
     * must put GL_BACK and alignment 4 back and report the failure without
     * reading. */
    reset_state(&s, 0x0405 /* GL_BACK */, 4);
    s.refuse_front_selection = !reject_alignment;
    make_request(&req, &s, buf, sizeof(buf), 4, 2);
    if (reject_alignment)
        req.pixel_storei = mock_refuse_alignment;
    rc = wfr_read_front_rgb(&req);
    printf("RC %d\n", rc);
    print_trace(&s);
    printf("READPIX_CALLED %d\n", s.read_pixels_called);
    printf("ALIGN_NOW %d\n", s.pack_alignment);
    printf("READBUF_NOW %#x\n", (unsigned)s.read_buffer);
    return 0;
}

static int scenario_odd_width_stride(void)
{
    mock_state s;
    wfr_front_rgb_request req;
    unsigned char buf[WFR_BYTES_PER_PIXEL * 3 * 2]; /* width 3 -> stride 9 */
    int rc;

    reset_state(&s, WFR_GL_FRONT, 4);
    make_request(&req, &s, buf, sizeof(buf), 3, 2);
    rc = wfr_read_front_rgb(&req);
    printf("RC %d\n", rc);
    printf("READ_LEN %d\n", s.read_len);
    printf("STRIDE %d\n", 3 * WFR_BYTES_PER_PIXEL);
    /* Show the row boundaries so Python can confirm no padding crept in. */
    printf("ROW1_START %d\n", buf[0]);
    printf("ROW1_END %d\n", buf[8]);
    printf("ROW2_START %d\n", buf[9]);
    printf("ALIGN_NOW %d\n", s.pack_alignment);
    return 0;
}

int main(int argc, char **argv)
{
    const char *which = (argc > 1) ? argv[1] : "";
    if (strcmp(which, "success_alignment_4") == 0) return scenario_success_alignment_4();
    if (strcmp(which, "was_back_alignment_1") == 0) return scenario_was_back_alignment_1();
    if (strcmp(which, "pack_pbo") == 0) return scenario_pack_pbo_refused(0);
    if (strcmp(which, "missing_pbo_query") == 0) return scenario_pack_pbo_refused(1);
    if (strcmp(which, "row_length") == 0) return scenario_row_length_refused();
    if (strcmp(which, "skip") == 0) return scenario_skip_refused();
    if (strcmp(which, "read_fbo") == 0) return scenario_read_fbo_refused();
    if (strcmp(which, "bad_alignment") == 0) return scenario_bad_alignment_refused();
    if (strcmp(which, "capacity") == 0) return scenario_capacity_refused();
    if (strcmp(which, "zero_width") == 0) return scenario_zero_dims_refused();
    if (strcmp(which, "negative_width") == 0) return scenario_negative_dims_refused();
    if (strcmp(which, "over_cap") == 0) return scenario_over_cap_refused();
    if (strcmp(which, "cap_edge") == 0) return scenario_cap_edge_ok();
    if (strcmp(which, "null_request") == 0) return scenario_null_request();
    if (strcmp(which, "missing_callback") == 0) return scenario_missing_callback();
    if (strcmp(which, "select_fails") == 0) return scenario_read_buffer_select_fails(0);
    if (strcmp(which, "alignment_set_fails") == 0) return scenario_read_buffer_select_fails(1);
    if (strcmp(which, "odd_width_stride") == 0) return scenario_odd_width_stride();
    fprintf(stderr, "unknown scenario: %s\n", which);
    return 2;
}
'''


def _cc() -> str:
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        raise unittest.SkipTest("no C compiler available")
    return cc


class FixtureBuild:
    """Compiles the fixture once and runs named scenarios."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.exe = self.root / "fixture"
        src = self.root / "fixture.c"
        src.write_text(_FIXTURE, encoding="utf-8")
        subprocess.run(
            [
                _cc(),
                "-std=c99",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(HERE),
                "-o",
                str(self.exe),
                str(src),
            ],
            check=True,
        )

    def run(self, scenario: str) -> dict[str, str]:
        out = subprocess.run(
            [str(self.exe), scenario],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        lines: dict[str, str] = {}
        trace: list[str] = []
        for line in out.splitlines():
            if not line:
                continue
            if " " in line:
                key, _, val = line.partition(" ")
                lines[key] = val
            else:
                trace.append(line)
        lines["TRACE"] = "\n".join(trace)
        return lines

    def close(self) -> None:
        self._tmp.cleanup()


class WineFrontRgbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fx = FixtureBuild()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.fx.close()

    def _trace(self, scenario: str) -> list[str]:
        res = self.fx.run(scenario)
        return res["TRACE"].splitlines()

    # --- success path: order, args, restore ---------------------------------

    def test_success_queries_before_mutating(self) -> None:
        res = self.fx.run("success_alignment_4")
        self.assertEqual(res["RC"], str(WFR_OK))
        trace = res["TRACE"].splitlines()
        # Every inspection (G...) that the helper relies on comes before the
        # first mutation (R... read-buffer or S... pixel-store). The only G
        # before the first R is the READ_BUFFER inspection; a second
        # READ_BUFFER query is expected after selection. See order below.
        first_mutation = min(
            (i for i, t in enumerate(trace) if t[0] in ("R", "S")),
            default=len(trace),
        )
        inspects = [t for t in trace[:first_mutation] if t[0] == "G"]
        self.assertEqual(len(inspects), 7)
        self.assertIn("G0xc02", inspects)   # GL_READ_BUFFER
        self.assertIn("G0xd05", inspects)   # GL_PACK_ALIGNMENT
        self.assertIn("G0xd02", inspects)   # GL_PACK_ROW_LENGTH
        self.assertIn("G0xd03", inspects)   # GL_PACK_SKIP_ROWS
        self.assertIn("G0xd04", inspects)   # GL_PACK_SKIP_PIXELS
        self.assertIn("G0x88ed", inspects)  # GL_PIXEL_PACK_BUFFER_BINDING
        self.assertIn("G0x8caa", inspects)  # GL_READ_FRAMEBUFFER_BINDING

    def test_success_calls_exactly_in_order(self) -> None:
        trace = self._trace("success_alignment_4")
        # Expected sequence: 7 queries, select FRONT, verify FRONT, set
        # and verify alignment 1, one read, then restore both settings.
        self.assertEqual(trace[0], "G0xc02")
        self.assertEqual(trace[1], "G0xd05")
        self.assertEqual(trace[2], "G0xd02")
        self.assertEqual(trace[3], "G0xd03")
        self.assertEqual(trace[4], "G0xd04")
        self.assertEqual(trace[5], "G0x88ed")
        self.assertEqual(trace[6], "G0x8caa")
        self.assertEqual(trace[7], "R0x404")        # glReadBuffer(GL_FRONT)
        self.assertEqual(trace[8], "G0xc02")        # verify selection
        self.assertEqual(trace[9], "S0xd05=1")      # alignment -> 1
        self.assertEqual(trace[10], "G0xd05")       # verify tight packing
        self.assertEqual(trace[11], "P0.0.4x2")     # the one read
        self.assertEqual(trace[12], "S0xd05=4")     # restore alignment 4
        self.assertEqual(trace[13], "R0x404")       # restore read buffer (was FRONT)
        self.assertEqual(len(trace), 14)

    def test_unconfirmed_alignment_does_not_read_and_restores_both(self) -> None:
        res = self.fx.run("alignment_set_fails")
        self.assertEqual(res["RC"], str(WFR_ERR_UNEXPECTED))
        self.assertEqual(res["READPIX_CALLED"], "0")
        self.assertEqual(res["ALIGN_NOW"], "4")
        self.assertEqual(res["READBUF_NOW"], "0x405")

    def test_success_reads_rgb_unsigned_byte_tightly(self) -> None:
        res = self.fx.run("success_alignment_4")
        self.assertEqual(res["READ_LEN"], str(WFR_BYTES_PER_PIXEL * 4 * 2))
        self.assertEqual(res["FMT"], "0x1907")   # GL_RGB
        self.assertEqual(res["TYPE"], "0x1401")  # GL_UNSIGNED_BYTE

    def test_success_restores_alignment_and_read_buffer(self) -> None:
        res = self.fx.run("success_alignment_4")
        self.assertEqual(res["RC"], str(WFR_OK))
        self.assertEqual(res["ALIGN_NOW"], "4")
        self.assertEqual(res["READBUF_NOW"], "0x404")

    def test_entry_back_with_alignment_1_restores_back(self) -> None:
        res = self.fx.run("was_back_alignment_1")
        self.assertEqual(res["RC"], str(WFR_OK))
        trace = res["TRACE"].splitlines()
        # Alignment already 1, so no pixel-store calls at all; only the
        # verify query around FRONT selection, then the read, then restore.
        self.assertNotIn("S0xd05=1", trace)
        self.assertEqual(trace[-1], "R0x405")  # put GL_BACK back
        self.assertEqual(res["ALIGN_NOW"], "1")
        self.assertEqual(res["READBUF_NOW"], "0x405")

    # --- refusals: no mutation, no read -------------------------------------

    def _assert_refused_before_mutation(self, scenario: str) -> dict[str, str]:
        res = self.fx.run(scenario)
        self.assertEqual(res["READPIX_CALLED"], "0")
        self.assertEqual(res["ALIGN_NOW"], "4")
        self.assertEqual(res["READBUF_NOW"], "0x404")
        trace = res["TRACE"].splitlines()
        mutations = [t for t in trace if t[0] in ("R", "S")]
        self.assertEqual(mutations, [], f"{scenario} mutated GL state: {mutations}")
        return res

    def test_pack_pbo_refused(self) -> None:
        res = self._assert_refused_before_mutation("pack_pbo")
        self.assertEqual(res["RC"], str(WFR_ERR_UNSAFE_PACK_STATE))

    def test_missing_pbo_query_is_not_zero(self) -> None:
        res = self._assert_refused_before_mutation("missing_pbo_query")
        self.assertEqual(res["RC"], str(WFR_ERR_UNSAFE_PACK_STATE))

    def test_row_length_refused(self) -> None:
        res = self._assert_refused_before_mutation("row_length")
        self.assertEqual(res["RC"], str(WFR_ERR_UNSAFE_PACK_STATE))

    def test_skip_rows_refused(self) -> None:
        res = self._assert_refused_before_mutation("skip")
        self.assertEqual(res["RC"], str(WFR_ERR_UNSAFE_PACK_STATE))

    def test_read_fbo_refused(self) -> None:
        res = self._assert_refused_before_mutation("read_fbo")
        self.assertEqual(res["RC"], str(WFR_ERR_UNSAFE_READ_FBO))

    def test_bad_alignment_refused(self) -> None:
        res = self.fx.run("bad_alignment")
        self.assertEqual(res["RC"], str(WFR_ERR_UNEXPECTED))
        self.assertEqual(res["READPIX_CALLED"], "0")
        # The illegal alignment 3 must be left untouched, not "fixed".
        self.assertEqual(res["ALIGN_NOW"], "3")

    # --- invalid arguments and capacity -------------------------------------

    def test_capacity_too_small_refused(self) -> None:
        res = self.fx.run("capacity")
        self.assertEqual(res["RC"], str(WFR_ERR_CAPACITY))
        self.assertEqual(res["READPIX_CALLED"], "0")

    def test_zero_width_refused(self) -> None:
        res = self.fx.run("zero_width")
        self.assertEqual(res["RC"], str(WFR_ERR_BAD_DIMENSIONS))
        self.assertEqual(res["READPIX_CALLED"], "0")

    def test_negative_width_refused(self) -> None:
        res = self.fx.run("negative_width")
        self.assertEqual(res["RC"], str(WFR_ERR_BAD_DIMENSIONS))
        self.assertEqual(res["READPIX_CALLED"], "0")

    def test_over_cap_refused(self) -> None:
        res = self.fx.run("over_cap")
        self.assertEqual(res["RC"], str(WFR_ERR_BAD_DIMENSIONS))
        self.assertEqual(res["READPIX_CALLED"], "0")

    def test_cap_edge_640x480_allowed(self) -> None:
        res = self.fx.run("cap_edge")
        self.assertEqual(res["RC"], str(WFR_OK))
        self.assertEqual(res["READ_LEN"], res["EXPECT_LEN"])
        self.assertEqual(res["EXPECT_LEN"], str(640 * 480 * 3))

    def test_null_request_refused(self) -> None:
        res = self.fx.run("null_request")
        self.assertEqual(res["RC"], str(WFR_ERR_BAD_ARGUMENT))

    def test_missing_callback_refused(self) -> None:
        res = self.fx.run("missing_callback")
        self.assertEqual(res["RC"], str(WFR_ERR_BAD_ARGUMENT))
        self.assertEqual(res["READPIX_CALLED"], "0")

    # --- failure restores original state ------------------------------------

    def test_failed_front_selection_restores_both(self) -> None:
        res = self.fx.run("select_fails")
        self.assertEqual(res["RC"], str(WFR_ERR_READ_BUFFER_SELECT))
        self.assertEqual(res["READPIX_CALLED"], "0")
        # GL_BACK and alignment 4 are what the caller had, and must be back.
        self.assertEqual(res["READBUF_NOW"], "0x405")
        self.assertEqual(res["ALIGN_NOW"], "4")
        trace = res["TRACE"].splitlines()
        # The helper must not have written pixels: no P entry.
        self.assertFalse(any(t.startswith("P") for t in trace))
        # FRONT was selected, rejected, then the original was put back.
        self.assertEqual(trace[7], "R0x404")
        self.assertEqual(trace[9], "R0x405")

    # --- odd width: byte stride ---------------------------------------------

    def test_odd_width_has_tight_stride(self) -> None:
        res = self.fx.run("odd_width_stride")
        self.assertEqual(res["RC"], str(WFR_OK))
        # width 3, height 2, 3 bytes/pixel => 18 bytes, stride 9.
        self.assertEqual(res["READ_LEN"], "18")
        self.assertEqual(res["STRIDE"], "9")
        # The mock fills buf[i] = (i + 1) & 0xFF, so row 1 starts at byte 1 and
        # row 2 starts at byte 10; if alignment padding had been applied to the
        # read request, these boundaries would differ.
        self.assertEqual(res["ROW1_START"], "1")
        self.assertEqual(res["ROW1_END"], "9")
        self.assertEqual(res["ROW2_START"], "10")
        self.assertEqual(res["ALIGN_NOW"], "4")


class HeaderStaticChecks(unittest.TestCase):
    """Cheap text assertions on the header that do not need a compiler."""

    def setUp(self) -> None:
        self.text = HEADER.read_text(encoding="utf-8")

    def test_caps_pinned(self) -> None:
        self.assertIn("#define WFR_MAX_WIDTH 640", self.text)
        self.assertIn("#define WFR_MAX_HEIGHT 480", self.text)
        self.assertIn("#define WFR_BYTES_PER_PIXEL 3", self.text)

    def test_no_forbidden_calls_in_implementation(self) -> None:
        # The implementation region must not reference the APIs the task
        # forbids; this catches accidental additions in the .c bodies.
        impl = self.text.split("#ifdef WFR_IMPLEMENTATION", 1)[1]
        for forbidden in (
            "glGetError",
            "glFinish",
            "glFlush",
            "SwapBuffers",
            "glBindFramebuffer",
            "glBindBuffer",
            "wglMakeCurrent",
            "glXMakeCurrent",
            "fopen",
            "printf",
        ):
            self.assertNotIn(forbidden, impl)

    def test_only_stdint_stddef_includes(self) -> None:
        includes = [
            line.strip()
            for line in self.text.splitlines()
            if line.strip().startswith("#include")
        ]
        self.assertEqual(sorted(includes), ["#include <stddef.h>", "#include <stdint.h>"])


if __name__ == "__main__":
    unittest.main()
