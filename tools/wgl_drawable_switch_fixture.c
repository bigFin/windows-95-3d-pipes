/* SPDX-License-Identifier: GPL-3.0-only */
/*
 * wgl_drawable_switch_fixture.c -- a small, standalone PE32 WGL program that
 * lets a parent session observe, with an X11 root sample, what a live WGL
 * context switch alone does to the visible contents of one window.
 *
 * Purpose and split of work. This is the writer side of a drawable-switch
 * experiment. The parent owns the pinned Wine build, a private Xvfb display
 * with GLX, and the X11 reader that samples the root window. This program
 * creates one visible, borderless top-level window and exactly one device
 * context for it. It sets one pixel format and creates two WGL contexts,
 * A and B, on that shared DC.
 *
 * The two contexts are independent in the sense that they are separate WGL
 * context handles and share no object lists (the program never calls
 * wglShareLists, so the contexts stay unshared). They deliberately do NOT get
 * separate DCs and do NOT get window handles of their own. Whether the driver
 * under test gives them one framebuffer ("drawable") or two is exactly what
 * this experiment is for. Nothing here asserts either outcome and nothing
 * here encodes a Wine or GLX mapping: the program only reports what the WGL
 * API told it and the parent compares the root pixels before and after a bind.
 *
 * What the parent can tell apart. Each context starts with its whole drawable
 * cleared to a distinct exact 8-bit colour:
 *     context A: red   (1,0,0) -> 0xFF0000 in the RGB8 readback
 *     context B: blue  (0,0,1) -> 0x0000FF
 * The |mark| or |drawid| command paints a distinct 32x32 scissored
 * marker at a fixed location per context. |clear| restores the background.
 *     A marks with green (0,1,0), anchor (16,16)
 *     B marks with white (1,1,1), anchor (160,16)
 * All of these are 0.0 or 1.0 per channel, so a real RGB8 visual reproduces
 * them exactly, and GL_DITHER is off.
 *
 * The three observations the parent scores:
 *   1. Bind alone. |bind a| or |bind b| only makes that context current. The
 *      program issues no draw, clear, flush, finish or swap before it acks.
 *      If the root changes to that context's background colour right there,
 *      then the switch alone changed the presented image (one drawable being
 *      shared, or Wine presenting on a bind). If the root does not change,
 *      the switch alone did not present anything the root can see.
 *   2. An actual write. |mark| draws the current context's scissored marker
 *      patch, then flushes and finishes. A change now is a write, not a bind.
 *   3. Nothing at all. |noop| answers DONE without touching GL. A root
 *      sample after |noop| is the negative control: it must look exactly like
 *      the sample before it.
 *
 * "Acked only on success". |bind a| and |bind b| print DONE only after
 * wglMakeCurrent returned nonzero. On failure they print ERROR and leave the
 * previous binding untouched, and the next successful bind still goes through
 * the same checked path. |bindinfo| reports wglGetCurrentContext and
 * wglGetCurrentDC so the parent can confirm the binding the program believes
 * it has rather than trusting that a DONE meant the intended context.
 *
 * Buffers. The program does not own the double/back/swap experiment; the
 * tracked tools/wgl_visibility_fixture.c already covers it, and this file
 * reuses its buffer vocabulary rather than duplicating it:
 *   --mode single   (default) the pixel format has no PFD_DOUBLEBUFFER; both
 *                   contexts draw on GL_FRONT, so a write is meant to be
 *                   visible on the root without any swap.
 *   --mode double   the pixel format requests PFD_DOUBLEBUFFER; both contexts
 *                   draw on GL_BACK. After setup, only |swap| calls SwapBuffers.
 * The program reads back the actual format flags with DescribePixelFormat and
 * fails before READY if they disagree with the requested mode, exactly the way
 * the visibility fixture does. It prints the actual flags in READY.
 *
 * Geometry. The window is created with a client area of exactly --width by
 * --height pixels at (0,0) on the X root. The anchor patches are 32x32 at
 * (16,16) for A and (160,16) for B; with the default 320x240 both stay well
 * inside the window and away from its border. Sizes too small for the
 * markers are refused.
 *
 * Command protocol (one command per line on standard input, one reply line per
 * command on standard output, every line flushed):
 *
 *   READY renderer=<GL_RENDERER> double=<0|1> draw_buffer=<front|back>
 *         width=<W> height=<H> mode=<single|double>
 *         fmt_a=<n> pfd_a_double_buffer=<0|1> pfd_a_color_bits=<n>
 *         fmt_b=<n> pfd_b_double_buffer=<0|1> pfd_b_color_bits=<n>
 *         share_lists=0 current=<a|b|none>
 *       printed once, after context B has been made current and the initial
 *       images drawn, and before any command is read. Renderer spaces are
 *       replaced by underscores so every field is a single token.
 *
 *   DONE bind a|b                     wglMakeCurrent on the shared DC returned
 *                                     nonzero. No GL drawing call, no flush,
 *                                     no finish and no swap was issued.
 *   BINDING current=<a|b|none> hglrc_0x<hex|0> hdc=<hdc|0>
 *                                     the reply to |bindinfo|.
 *   DONE mark                        drew the current context's scissored
 *                                     marker patch, then fixed-pipeline commands
 *                                     are glFlush+glFinish (or |swap| in
 *                                     double mode). Never called by |bind|.
 *   DONE drawid                      same write as |mark|, kept as a separate
 *                                     verb so a parent script can use either
 *                                     name. The two are aliases by design.
 *   DONE clear                       restored the current context's background.
 *   DONE noop                        touched no GL state at all. Negative
 *                                     control.
 *   DONE swap                        only in --mode double: finished the
 *                                     selected back buffer and called
 *                                     SwapBuffers once. ERROR in single mode.
 *   DONE quit                        acknowledged before exit.
 *   ERROR <verb> <reason>            a command was rejected or failed. Reasons
 *                                     are single tokens: bad_target,
 *                                     bind_failed_<GetLastError>,
 *                                     swap_failed_<GetLastError>,
 *                                     unsupported_in_single,
 *                                     read_back_failed, unknown_command.
 *
 * Exit codes: 0 on |quit| or end of input after a healthy run; 2 on any setup
 * failure (window, DC, pixel format, contexts, mode mismatch, initial draw or
 * readback); 1 if a command was not understood or a bind/swap/readback failed.
 * There is no timeout and no message loop. The program only pumps messages
 * already queued between commands, so it never redraws on its own and never
 * races the parent's reader. The parent ends the run with |quit| or by closing
 * standard input.
 *
 * Build (i686 MinGW-w64, 32-bit PE32 console program, legacy WGL 1.1 only).
 * The Nix gcc wrapper injects a default -lmcfgthread, so its library directory
 * has to be added explicitly; nothing is installed or changed on the host:
 *   GCC=/nix/store/cp717kr501vjhxbxfm2jcflb4hqmn639-i686-w64-mingw32-gcc-wrapper-16.2.0/bin/i686-w64-mingw32-gcc
 *   MCFG=/nix/store/g1mb77yfimmxhp9ay8bahf3v605v0vn6-mcfgthread-i686-w64-mingw32-2.5.1/lib
 *   "$GCC" -O2 -Wall -Wextra -L"$MCFG" -o wgl_drawable_switch_fixture.exe \
 *       tools/wgl_drawable_switch_fixture.c -lopengl32 -lgdi32 -luser32
 * See tools/wgl-drawable-switch-fixture.md for the observation plan. Actually
 * running it under Wine, taking root samples and scoring them are the parent's
 * job, not this file's.
 */

#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WFR_GL_FUNCTIONS_ARE_STDCALL
#define WFR_IMPLEMENTATION
#include "wine_front_rgb.h"

#define FIXTURE_DEFAULT_W 320
#define FIXTURE_DEFAULT_H 240
#define FIXTURE_TITLE "wgl_drawable_switch_fixture"

/* Window-client-space coordinates. Origin is the top-left pixel of the client
 * area, matching the X reader. Both anchors stay interior at 320x240. */
#define ANCHOR_A_X 16
#define ANCHOR_A_Y 16
#define ANCHOR_B_X 160
#define ANCHOR_B_Y 16
#define PATCH_SIZE 32

/* Exact 8-bit test colours: every channel is 0.0 or 1.0. */
#define COLOR_BLACK 0.0f, 0.0f, 0.0f
#define COLOR_RED   1.0f, 0.0f, 0.0f
#define COLOR_BLUE  0.0f, 0.0f, 1.0f
#define COLOR_GREEN 0.0f, 1.0f, 0.0f
#define COLOR_WHITE 1.0f, 1.0f, 1.0f

/* Per-context description. Rendering functions take this so the two contexts
 * get identical setup with different constants. */
struct ctx_desc {
    const char *name;   /* "a" or "b" */
    int is_double;      /* resolved from the actual pixel format */
    int bg_r, bg_g, bg_b;
    int patch_r, patch_g, patch_b;
    int anchor_x, anchor_y;
    GLenum draw_buffer; /* GL_FRONT in single mode, GL_BACK in double */
    HWND hwnd;
    HDC hdc;
    HGLRC hglrc;        /* nonzero from creation time on */
    int fmt;
    PIXELFORMATDESCRIPTOR got;
};

static volatile int g_quit = 0;

static struct ctx_desc g_a;
static struct ctx_desc g_b;

static int fail_setup(const char *msg)
{
    fprintf(stderr, "FIXTURE SETUP FAIL: %s (GetLastError=%lu)\n",
            msg, (unsigned long)GetLastError());
    fflush(stderr);
    return 2;
}

static LRESULT CALLBACK fixture_wndproc(HWND hwnd, UINT msg, WPARAM wp,
                                        LPARAM lp)
{
    switch (msg) {
    case WM_CLOSE:
        /* Closing the window ends the run cleanly at the next pump. */
        g_quit = 1;
        return 0;
    case WM_DESTROY:
        g_quit = 1;
        return 0;
    default:
        return DefWindowProcA(hwnd, msg, wp, lp);
    }
}

/* Pump only what is already queued. No blocking wait and no redraw: the
 * parent owns the display and this program must not race the parent's reader. */
static void pump_queued_messages(void)
{
    MSG msg;
    while (PeekMessageA(&msg, NULL, 0, 0, PM_REMOVE)) {
        if (msg.message == WM_QUIT)
            g_quit = 1;
        TranslateMessage(&msg);
        DispatchMessageA(&msg);
    }
}

static GLenum drain_gl_error(void)
{
    GLenum first = GL_NO_ERROR;
    GLenum err;
    while ((err = glGetError()) != GL_NO_ERROR)
        if (first == GL_NO_ERROR)
            first = err;
    return first;
}

/* Finish the current context's pending work and push it to the X server.
 * GdiFlush returns the GDI batch and is harmless. SwapBuffers is never called
 * here; only |swap| does that. */
static void present_now(void)
{
    glFlush();
    glFinish();
    GdiFlush();
}

static int bind_context(const struct ctx_desc *c)
{
    return wglMakeCurrent(c->hdc, c->hglrc) ? 1 : 0;
}

static const struct ctx_desc *current_desc(void)
{
    HGLRC cur = wglGetCurrentContext();
    if (cur == NULL)
        return NULL;
    if (cur == g_a.hglrc)
        return &g_a;
    if (cur == g_b.hglrc)
        return &g_b;
    return NULL;
}

/* Client size, asked of the window rather than assumed, so --width/--height
 * reach the projection and the scissor flip exactly. */
static int g_client_w = FIXTURE_DEFAULT_W;
static int g_client_h = FIXTURE_DEFAULT_H;

/* Common fixed-function state for whichever context is current. Called after
 * each bind, before any test drawing. */
static void prepare_context(const struct ctx_desc *c)
{
    glViewport(0, 0, g_client_w, g_client_h);
    glMatrixMode(GL_PROJECTION);
    glLoadIdentity();
    /* Window/pixel coordinates, origin top-left, matching the X reader. */
    glOrtho(0.0, (double)g_client_w, (double)g_client_h, 0.0, -1.0, 1.0);
    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    glDisable(GL_DEPTH_TEST);
    glDisable(GL_LIGHTING);
    glDisable(GL_TEXTURE_2D);
    glDisable(GL_DITHER);
    glDisable(GL_SCISSOR_TEST);
    glDisable(GL_BLEND);
    glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
    glDrawBuffer(c->draw_buffer);
}

/* Fill the whole drawable with the context's background colour. */
static void draw_background(const struct ctx_desc *c)
{
    glDisable(GL_DITHER);
    glDisable(GL_SCISSOR_TEST);
    glDisable(GL_BLEND);
    glClearColor((GLfloat)c->bg_r, (GLfloat)c->bg_g, (GLfloat)c->bg_b, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
}

/* Paint a 32x32 patch at the context's anchor in the context's marker
 * colour, clamped by a scissor at the anchor so a driver that mishandles the
 * scissor box is visible as colour outside that box. */
static void draw_marker(const struct ctx_desc *c)
{
    glDisable(GL_DITHER);
    glDisable(GL_BLEND);
    glEnable(GL_SCISSOR_TEST);
    glScissor(c->anchor_x, g_client_h - (c->anchor_y + PATCH_SIZE),
              PATCH_SIZE, PATCH_SIZE);
    glColor4f((GLfloat)c->patch_r, (GLfloat)c->patch_g, (GLfloat)c->patch_b,
              1.0f);
    glBegin(GL_QUADS);
    glVertex2i(c->anchor_x, c->anchor_y);
    glVertex2i(c->anchor_x + PATCH_SIZE, c->anchor_y);
    glVertex2i(c->anchor_x + PATCH_SIZE, c->anchor_y + PATCH_SIZE);
    glVertex2i(c->anchor_x, c->anchor_y + PATCH_SIZE);
    glEnd();
    glDisable(GL_SCISSOR_TEST);
}

/* One 8-bit sample from the lower-left corner of the selected draw buffer.
 * The corner is background in every state this program produces, so the
 * readback is a cheap check that the freshly bound context has a readable
 * framebuffer at all. It is not used to decide anything about the drawable. */
static int readback_corner(unsigned char out[3])
{
    GLint draw = 0;
    glGetIntegerv(GL_DRAW_BUFFER, &draw);
    glReadBuffer((GLenum)draw);
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    out[0] = out[1] = out[2] = 0;
    glReadPixels(0, 0, 1, 1, GL_RGB, GL_UNSIGNED_BYTE, out);
    return drain_gl_error() == GL_NO_ERROR;
}

/* The test contexts have a default framebuffer only. Read one RGB pixel
 * without a flush, finish, or swap, then restore the read and pack state.
 * The parent samples the root before and after to check for side effects. */
static int read_front_corner(unsigned char out[3])
{
    GLint buffer = 0, alignment = 0;
    glGetIntegerv(GL_READ_BUFFER, &buffer);
    glGetIntegerv(GL_PACK_ALIGNMENT, &alignment);
    glReadBuffer(GL_FRONT);
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(1, 1, 1, 1, GL_RGB, GL_UNSIGNED_BYTE, out);
    glPixelStorei(GL_PACK_ALIGNMENT, alignment);
    glReadBuffer((GLenum)buffer);
    return drain_gl_error() == GL_NO_ERROR;
}

/* Exercise the same reader the observer will use. Hash rows in X11 order;
 * the parent compares with the independently sampled client rectangle. */
static int read_front_frame(uint64_t *hash)
{
    static unsigned char rgb[WFR_MAX_WIDTH * WFR_MAX_HEIGHT * WFR_BYTES_PER_PIXEL];
    const char *version = (const char *)glGetString(GL_VERSION);
    GLint profile = 0;
    unsigned major, minor;
    int status, y;
    size_t x, stride;
    const wfr_front_rgb_request request = {
        glGetIntegerv, glReadBuffer, glPixelStorei, glReadPixels,
        g_client_w, g_client_h, rgb, sizeof(rgb)
    };

    if (!version || sscanf(version, "%u.%u", &major, &minor) != 2 ||
        major < 3 || (major == 3 && minor < 2))
        return 0;
    glGetIntegerv(0x9126 /* GL_CONTEXT_PROFILE_MASK */, &profile);
    if (!(profile & 0x2 /* GL_CONTEXT_COMPATIBILITY_PROFILE_BIT */))
        return 0;
    status = wfr_read_front_rgb(&request);
    if (status != WFR_OK || drain_gl_error() != GL_NO_ERROR)
        return 0;

    *hash = UINT64_C(14695981039346656037);
    stride = (size_t)g_client_w * WFR_BYTES_PER_PIXEL;
    for (y = g_client_h; y-- > 0;)
        for (x = 0; x < stride; ++x) {
            *hash ^= rgb[(size_t)y * stride + x];
            *hash *= UINT64_C(1099511628211);
        }
    return 1;
}

/* Prepare a context on the shared DC: select its pixel format, create its
 * context, bind it, and paint the known initial image. */
static int setup_context(struct ctx_desc *c, HWND hwnd, HDC hdc,
                         int want_double)
{
    PIXELFORMATDESCRIPTOR pfd;

    c->hwnd = hwnd;
    c->hdc = hdc;
    c->is_double = want_double;

    ZeroMemory(&pfd, sizeof(pfd));
    pfd.nSize = sizeof(pfd);
    pfd.nVersion = 1;
    pfd.dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL;
    if (want_double)
        pfd.dwFlags |= PFD_DOUBLEBUFFER;
    pfd.iPixelType = PFD_TYPE_RGBA;
    pfd.cColorBits = 24;
    pfd.cDepthBits = 16;
    pfd.iLayerType = PFD_MAIN_PLANE;

    /* One window has one pixel format. The second context uses the format
     * already installed on the DC by the first. */
    c->fmt = GetPixelFormat(hdc);
    if (c->fmt == 0) {
        c->fmt = ChoosePixelFormat(hdc, &pfd);
        if (c->fmt == 0)
            return fail_setup("ChoosePixelFormat");
        if (!SetPixelFormat(hdc, c->fmt, &pfd))
            return fail_setup("SetPixelFormat");
    }

    ZeroMemory(&c->got, sizeof(c->got));
    c->got.nSize = sizeof(c->got);
    c->got.nVersion = 1;
    if (DescribePixelFormat(hdc, c->fmt, sizeof(c->got), &c->got) == 0)
        return fail_setup("DescribePixelFormat");
    c->is_double = (c->got.dwFlags & PFD_DOUBLEBUFFER) ? 1 : 0;
    if (c->is_double != want_double) {
        fprintf(stderr,
                "FIXTURE SETUP FAIL: context %s requested double=%d but "
                "actual PFD double buffer flag is %d (format %d)\n",
                c->name, want_double, c->is_double, c->fmt);
        return 2;
    }
    c->draw_buffer = c->is_double ? GL_BACK : GL_FRONT;

    c->hglrc = wglCreateContext(hdc);
    if (!c->hglrc)
        return fail_setup("wglCreateContext");
    if (!bind_context(c))
        return fail_setup("wglMakeCurrent");

    prepare_context(c);
    draw_background(c);
    if (c->is_double) {
        /* A double-buffered drawable starts on an undefined front buffer.
         * Put the background on the front once so the known initial image is
         * real; this is a present, not a test swap. Then repaint the back so
         * the first |swap| still shows the background, not a stale front. */
        present_now();
        if (!SwapBuffers(hdc))
            return fail_setup("SwapBuffers (initial present)");
        draw_background(c);
    }
    present_now();
    if (drain_gl_error() != GL_NO_ERROR) {
        fprintf(stderr, "FIXTURE SETUP FAIL: GL error during initial image "
                        "for context %s\n", c->name);
        return 2;
    }
    return 0;
}

static void teardown(void)
{
    wglMakeCurrent(NULL, NULL);
    if (g_a.hglrc != NULL) {
        wglDeleteContext(g_a.hglrc);
        g_a.hglrc = NULL;
    }
    if (g_b.hglrc != NULL) {
        wglDeleteContext(g_b.hglrc);
        g_b.hglrc = NULL;
    }
    if (g_a.hdc != NULL) {
        ReleaseDC(g_a.hwnd, g_a.hdc);
        g_a.hdc = NULL;
    }
    if (g_a.hwnd != NULL) {
        DestroyWindow(g_a.hwnd);
        g_a.hwnd = NULL;
    }
}

static int parse_dimension(const char *text, int fallback)
{
    char *end = NULL;
    long value;
    if (text == NULL || *text == '\0')
        return fallback;
    value = strtol(text, &end, 10);
    if (end == NULL || *end != '\0' || value <= 0 || value > 4096)
        return fallback;
    return (int)value;
}

/* Strip leading whitespace from the argument after the verb. */
static const char *command_argument(const char *line)
{
    const char *p = line;
    while (*p == ' ' || *p == '\t')
        ++p;
    while (*p != '\0' && *p != ' ' && *p != '\t')
        ++p;
    while (*p == ' ' || *p == '\t')
        ++p;
    return p;
}

static const char *token_name(const struct ctx_desc *c)
{
    return c == NULL ? "none" : c->name;
}

int main(int argc, char **argv)
{
    const char *mode = "single";
    int width = FIXTURE_DEFAULT_W;
    int height = FIXTURE_DEFAULT_H;
    int want_double;
    int i;
    int exit_code = 0;
    HDC hdc;
    HWND hwnd;
    WNDCLASSA wc;
    const char *renderer_text;
    char renderer_token[256];
    char line[512];

    ZeroMemory(&g_a, sizeof(g_a));
    ZeroMemory(&g_b, sizeof(g_b));
    g_a.name = "a";
    g_a.bg_r = 1; g_a.bg_g = 0; g_a.bg_b = 0;          /* red background */
    g_a.patch_r = 0; g_a.patch_g = 1; g_a.patch_b = 0; /* green marker */
    g_a.anchor_x = ANCHOR_A_X;
    g_a.anchor_y = ANCHOR_A_Y;
    g_b.name = "b";
    g_b.bg_r = 0; g_b.bg_g = 0; g_b.bg_b = 1;          /* blue background */
    g_b.patch_r = 1; g_b.patch_g = 1; g_b.patch_b = 1; /* white marker */
    g_b.anchor_x = ANCHOR_B_X;
    g_b.anchor_y = ANCHOR_B_Y;

    /* --- Arguments ---------------------------------------------------- */
    for (i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--mode") == 0 && i + 1 < argc) {
            mode = argv[++i];
        } else if (strcmp(argv[i], "--width") == 0 && i + 1 < argc) {
            width = parse_dimension(argv[++i], width);
        } else if (strcmp(argv[i], "--height") == 0 && i + 1 < argc) {
            height = parse_dimension(argv[++i], height);
        } else if (strcmp(argv[i], "--help") == 0) {
            printf("usage: %s [--mode single|double] [--width N] [--height N]\n",
                   argv[0]);
            return 0;
        } else {
            fprintf(stderr, "unknown argument: %s\n", argv[i]);
            return 1;
        }
    }
    if (strcmp(mode, "single") == 0) {
        want_double = 0;
    } else if (strcmp(mode, "double") == 0) {
        want_double = 1;
    } else {
        fprintf(stderr, "--mode must be single or double\n");
        return 1;
    }
    if (width < ANCHOR_B_X + PATCH_SIZE || height < ANCHOR_B_Y + PATCH_SIZE) {
        fprintf(stderr, "--width/--height must fit both 32x32 anchors\n");
        return 1;
    }

    /* --- Window and the one DC --------------------------------------- */
    ZeroMemory(&wc, sizeof(wc));
    wc.style = CS_OWNDC;
    wc.lpfnWndProc = fixture_wndproc;
    wc.hInstance = GetModuleHandleA(NULL);
    wc.hCursor = LoadCursor(NULL, IDC_ARROW);
    wc.lpszClassName = "wgl_drawable_switch_fixture_class";
    if (!RegisterClassA(&wc))
        return fail_setup("RegisterClassA");

    hwnd = CreateWindowExA(0, wc.lpszClassName, FIXTURE_TITLE,
                           WS_POPUP | WS_VISIBLE, 0, 0, width, height,
                           NULL, NULL, wc.hInstance, NULL);
    if (!hwnd)
        return fail_setup("CreateWindowExA");
    hdc = GetDC(hwnd);
    if (!hdc) {
        DestroyWindow(hwnd);
        return fail_setup("GetDC");
    }
    g_a.hwnd = hwnd;
    g_a.hdc = hdc;

    /* Ask the window for its real client size; a borderless popup on Wine
     * normally matches the request exactly, but the projection and scissor
     * flip should use measured pixels. */
    {
        RECT rc;
        if (!GetClientRect(hwnd, &rc)) {
            ReleaseDC(hwnd, hdc);
            DestroyWindow(hwnd);
            return fail_setup("GetClientRect");
        }
        if (rc.right - rc.left > 0 && rc.bottom - rc.top > 0) {
            g_client_w = (int)(rc.right - rc.left);
            g_client_h = (int)(rc.bottom - rc.top);
        }
    }

    /* --- Two independent contexts using one pixel format and DC ------- */
    if (setup_context(&g_a, hwnd, hdc, want_double) != 0) {
        teardown();
        return 2;
    }
    if (setup_context(&g_b, hwnd, hdc, want_double) != 0) {
        teardown();
        return 2;
    }

    /* --- READY ------------------------------------------------------- */
    renderer_text = (const char *)glGetString(GL_RENDERER);
    if (renderer_text == NULL || *renderer_text == '\0')
        renderer_text = "unknown";
    for (i = 0; i < (int)sizeof(renderer_token) - 1 && renderer_text[i] != '\0';
         ++i)
        renderer_token[i] = (renderer_text[i] == ' ') ? '_' : renderer_text[i];
    renderer_token[i] = '\0';

    printf("READY renderer=%s double=%d draw_buffer=%s width=%d height=%d "
           "mode=%s fmt_a=%d pfd_a_double_buffer=%d pfd_a_color_bits=%d "
           "fmt_b=%d pfd_b_double_buffer=%d pfd_b_color_bits=%d "
           "share_lists=0 current=%s\n",
           renderer_token, g_a.is_double,
           g_a.is_double ? "back" : "front", width, height, mode,
           g_a.fmt, (g_a.got.dwFlags & PFD_DOUBLEBUFFER) ? 1 : 0,
           (int)g_a.got.cColorBits,
           g_b.fmt, (g_b.got.dwFlags & PFD_DOUBLEBUFFER) ? 1 : 0,
           (int)g_b.got.cColorBits,
           token_name(current_desc()));
    fflush(stdout);

    /* --- Command loop -------------------------------------------------- */
    for (;;) {
        char verb[64];
        GLenum err;

        pump_queued_messages();
        if (g_quit)
            break;

        if (fgets(line, sizeof(line), stdin) == NULL)
            break; /* parent closed the pipe */
        {
            size_t n = strlen(line);
            while (n > 0 && (line[n - 1] == '\n' || line[n - 1] == '\r' ||
                             line[n - 1] == ' ' || line[n - 1] == '\t'))
                line[--n] = '\0';
        }
        if (line[0] == '\0')
            continue;

        /* First whitespace-separated token, lower-cased: the command. */
        {
            const char *p = line;
            size_t n = 0;
            while (*p == ' ' || *p == '\t')
                ++p;
            while (*p != '\0' && *p != ' ' && *p != '\t' &&
                   n < sizeof(verb) - 1)
                verb[n++] = (char)((*p >= 'A' && *p <= 'Z') ? *p + 32 : *p), ++p;
            verb[n] = '\0';
        }

        if (strcmp(verb, "quit") == 0) {
            printf("DONE quit\n");
            fflush(stdout);
            break;
        } else if (strcmp(verb, "bind") == 0) {
            /* Live switch: only wglMakeCurrent. No GL drawing, no flush, no
             * finish and no swap happens before the acknowledgement, so a
             * root change after this DONE is attributable to the bind. */
            const char *arg = command_argument(line);
            const struct ctx_desc *target = NULL;
            char target_name[8];
            size_t n = 0;
            while (arg[n] != '\0' && arg[n] != ' ' && arg[n] != '\t' &&
                   n < sizeof(target_name) - 1) {
                target_name[n] = arg[n];
                ++n;
            }
            target_name[n] = '\0';
            if (strcmp(target_name, "a") == 0)
                target = &g_a;
            else if (strcmp(target_name, "b") == 0)
                target = &g_b;
            if (target == NULL) {
                printf("ERROR bind bad_target\n");
                fflush(stdout);
                exit_code = (exit_code == 0) ? 1 : exit_code;
                continue;
            }
            if (!bind_context(target)) {
                /* Binding failed: the previous context is still current. Do
                 * not prepare or draw anything; report and move on. */
                printf("ERROR bind bind_failed_%lu\n",
                       (unsigned long)GetLastError());
                fflush(stdout);
                exit_code = (exit_code == 0) ? 1 : exit_code;
                continue;
            }
            printf("DONE bind %s\n", target->name);
            fflush(stdout);
            continue;
        } else if (strcmp(verb, "bindinfo") == 0) {
            const struct ctx_desc *cur = current_desc();
            HGLRC hglrc = wglGetCurrentContext();
            HDC cur_dc = wglGetCurrentDC();
            if (cur != NULL)
                printf("BINDING current=%s hglrc_0x%08lX hdc=%lu\n",
                       cur->name, (unsigned long)hglrc,
                       (unsigned long)cur_dc);
            else
                printf("BINDING current=none hglrc_0x00000000 hdc=%lu\n",
                       (unsigned long)cur_dc);
            fflush(stdout);
            continue;
        } else if (strcmp(verb, "noop") == 0) {
            /* Negative control: acknowledge without touching GL. */
            printf("DONE noop\n");
            fflush(stdout);
            continue;
        } else if (strcmp(verb, "frontframe") == 0) {
            const struct ctx_desc *cur = current_desc();
            uint64_t hash;
            if (cur == NULL || !read_front_frame(&hash)) {
                printf("ERROR frontframe read_back_failed\n");
                exit_code = 1;
            } else {
                printf("FRONTFRAME current=%s fnv64=%016llx\n",
                       cur->name, (unsigned long long)hash);
            }
            fflush(stdout);
            continue;
        } else if (strcmp(verb, "frontpixel") == 0) {
            const struct ctx_desc *cur = current_desc();
            unsigned char rgb[3] = {0};
            if (cur == NULL || !read_front_corner(rgb)) {
                printf("ERROR frontpixel read_back_failed\n");
                exit_code = 1;
            } else {
                printf("FRONT current=%s rgb=%u,%u,%u\n", cur->name,
                       (unsigned)rgb[0], (unsigned)rgb[1], (unsigned)rgb[2]);
            }
            fflush(stdout);
            continue;
        } else if (strcmp(verb, "mark") == 0 || strcmp(verb, "drawid") == 0 ||
                   strcmp(verb, "clear") == 0) {
            /* Actual write on whatever context is current. */
            const struct ctx_desc *cur = current_desc();
            unsigned char sample[3];
            if (cur == NULL) {
                printf("ERROR %s no_current_context\n", verb);
                fflush(stdout);
                exit_code = (exit_code == 0) ? 1 : exit_code;
                continue;
            }
            if (strcmp(verb, "clear") == 0)
                draw_background(cur);
            else
                draw_marker(cur);
            present_now();
            if (!readback_corner(sample)) {
                printf("ERROR %s read_back_failed\n", verb);
                fflush(stdout);
                exit_code = (exit_code == 0) ? 1 : exit_code;
                continue;
            }
            err = drain_gl_error();
            if (err != GL_NO_ERROR) {
                printf("ERROR %s gl_error_0x%04X\n", verb, (unsigned)err);
                fflush(stdout);
                exit_code = (exit_code == 0) ? 1 : exit_code;
                continue;
            }
            printf("DONE %s\n", verb);
            fflush(stdout);
            continue;
        } else if (strcmp(verb, "swap") == 0) {
            if (!want_double) {
                printf("ERROR swap unsupported_in_single\n");
                fflush(stdout);
                continue;
            }
            present_now();
            if (!SwapBuffers(hdc)) {
                printf("ERROR swap swap_failed_%lu\n",
                       (unsigned long)GetLastError());
                fflush(stdout);
                exit_code = (exit_code == 0) ? 1 : exit_code;
                continue;
            }
            present_now();
        } else {
            printf("ERROR %s unknown_command\n", verb);
            fflush(stdout);
            exit_code = (exit_code == 0) ? 1 : exit_code;
            continue;
        }

        /* Lands here only for |swap| in double mode. */
        err = drain_gl_error();
        if (err != GL_NO_ERROR) {
            printf("ERROR swap gl_error_0x%04X\n", (unsigned)err);
            fflush(stdout);
            exit_code = (exit_code == 0) ? 1 : exit_code;
            continue;
        }
        printf("DONE swap\n");
        fflush(stdout);
    }

    /* --- Teardown ------------------------------------------------------ */
    teardown();
    return exit_code;
}
