/*
 * wgl_visibility_fixture.c -- a small, standalone PE32 WGL program that tells a
 * separate X11 client whether GL drawing calls become visible on the chosen
 * drawable after glFinish.
 *
 * Purpose and split of work. The parent session owns the pinned Wine build, a
 * private Xvfb display with GLX/llvmpipe, and the X11 reader it uses to sample
 * the screen. This program is only the writer side. It creates one visible,
 * borderless window, opens a legacy (OpenGL 1.1) compatibility WGL context on
 * it, and then draws exactly what it is told, one command per line. After every
 * command it calls glFlush followed by glFinish and reports "DONE <verb>". It
 * then blocks until the next command, so the parent can take an X11 capture in
 * between and decide whether the result is stale (the expected pixels are not
 * on screen) or visible (they are).
 *
 * The test image is deliberately unambiguous:
 *   - The window starts as known solid black (whole-window clear).
 *   - Each step paints a 32x32 pixel "interior patch" whose top-left corner is
 *     at (16,16) in window coordinates. The patch's centre is at (32,32), so it
 *     never touches the window border or a compositor's window frame.
 *   - |add|   paints the patch red on the currently selected draw buffer. In
 *     single-buffer mode that is the only framebuffer, so red must be visible.
 *   - |clear| makes the patch black on the selected draw buffer, i.e. it undoes
 *     |add| on a front-buffered drawable.
 *   - |back|  paints the patch blue on the back buffer only and never swaps.
 *     In single-buffer mode a "back buffer" may alias the front buffer, so the
 *     program refuses this command there instead of reporting a meaningless
 *     result. In double-buffer mode with GL_BACK selected, a later capture of
 *     the front buffer must stay black until an explicit |swap|.
 *     |back| draws blue; |back-red| draws red.
 *   - |back-red| paints the patch red on the back buffer only, for the case
 *     where the parent wants the back-only colour to equal the front-added
 *     colour and therefore needs to tell "not swapped" from "swapped" by
 *     position or by an explicit before/after rather than by hue.
 *   - |swap| calls SwapBuffers once. Nothing else ever swaps.
 *   - |list| calls a precompiled red patch list; |colorclear| clears the
 *     selected buffer to black. These exercise the timing observer's hooks.
 *
 * Colors are forced to exact 8-bit values. GL_DITHER is disabled before any
 * drawing and the clear color is a hard-coded (0,0,0,1), so the clear is black
 * on any 8-bit RGB visual. The additive colors are 0.0 or 1.0 per channel, so
 * they are exact either way. The program checks glGetError after every command
 * and reports it inline.
 *
 * Modes and buffers:
 *   --mode single   the pixel format must not have PFD_DOUBLEBUFFER; the draw
 *                   buffer is GL_FRONT; |swap|, |back| and |back-red| fail.
 *   --mode double   the pixel format must have PFD_DOUBLEBUFFER; GL_FRONT and
 *                   GL_BACK are both selectable; |swap| is allowed.
 * The program always reads the format it actually got back with
 * DescribePixelFormat and fails before printing READY if the actual double
 * buffer flag does not match the requested mode. It prints that actual flag in
 * READY so the parent does not have to trust the request.
 *
 * Geometry. The window is created with a client area of exactly --width by
 * --height pixels at (0,0) on the X root. On Wine, a borderless WS_POPUP window
 * with its (0,0) window position maps to an X window whose client area starts
 * at the root origin. The parent still measures reality with X: the first
 * capture should show the whole window black and the 32x32 red patch at
 * (16,16), and the parent can abort if that does not hold. The program does not
 * round its size or position: it passes the requested values straight to
 * CreateWindowExA and prints what it asked for.
 *
 * Command protocol (one command per line on standard input, one reply line per
 * command on standard output, every line flushed):
 *
 *   READY renderer=<GL_RENDERER> double=<0|1> draw_buffer=<front|back>
 *         width=<W> height=<H> patch=<x>,<y>,<s>,<s>
 *         pfd_double_buffer=<0|1> pfd_color_bits=<n> pfd_depth_bits=<n>
 *         pfd_stereo=<0|1> mode=<single|double>
 *       printed once, after the first black present and before any command is
 *       read. Every field is a single token; renderer has spaces replaced by
 *       underscores so the line stays whitespace-simple.
 *
 *   DONE <verb>                       the command finished; the image is
 *                                     flushed and finished. <verb> is the
 *                                     command name as written, lower case.
 *   ERROR <verb> <reason>             the command was rejected or failed; the
 *                                     reason is a single token (for example
 *                                     gl_error_0x0500 or unsupported_in_single).
 *   QUIT                              acknowledged with "DONE quit" before exit.
 *
 * The program exits with code 0 on |quit| or end of input, 2 on any setup
 * failure (window, pixel format, context, mode mismatch, first present), and 1
 * if a command line is not understood. There is no timeout and no message loop:
 * the program only pumps the window's own messages between commands, so it
 * never reads from the X server behind the parent's back and never redraws on
 * its own. The parent must close the input pipe when it is done, or send
 * |quit|; either ends the run.
 *
 * Build (i686 MinGW-w64 in this repository's Nix environment, 32-bit PE32
 * console program using legacy WGL). The Nix gcc wrapper injects a default
 * -lmcfgthread, so its library directory has to be added explicitly; nothing
 * is installed or changed on the host:
 *   GCC=/nix/store/cp717kr501vjhxbxfm2jcflb4hqmn639-i686-w64-mingw32-gcc-wrapper-16.2.0/bin/i686-w64-mingw32-gcc
 *   MCFG=/nix/store/g1mb77yfimmxhp9ay8bahf3v605v0vn6-mcfgthread-i686-w64-mingw32-2.5.1/lib
 *   "$GCC" -O2 -Wall -Wextra -L"$MCFG" -o wgl_visibility_fixture.exe \
 *       tools/wgl_visibility_fixture.c -lopengl32 -lgdi32 -luser32
 * The objdump result must say "pei-i386" and the optional header magic must be
 * 0x010b (PE32), for compatibility with the pinned 32-bit Wine.
 *
 * Run (parent's job, not this file's): start a private Xvfb with a 32-bit
 * visual, set DISPLAY to it, then run under the pinned Wine with a private
 * WINEPREFIX and default X11 driver, for example `wine wgl_visibility_fixture.exe
 * --mode double >/dev/null` style redirection only to separate stdout (the
 * protocol) from stderr (Wine chatter).
 */

#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FIXTURE_DEFAULT_W 320
#define FIXTURE_DEFAULT_H 240
#define FIXTURE_TITLE "wgl_visibility_fixture"

/* The interior probe patch: a square whose top-left is offset from the window
 * corner by more than any border, and whose centre stays interior. */
#define PATCH_X 16
#define PATCH_Y 16
#define PATCH_SIZE 32

static volatile int g_quit = 0;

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

/* Pump only what is already queued. No blocking, no wait, no redraw: the
 * parent owns the display and the program must not race the parent's reader. */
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

/* After glFinish, push the result to the X server without waiting for a
 * compositor or a frame. GdiFlush returns the GDI batch; it is harmless.
 * SwapBuffers is never called here; only the |swap| command does that. */
static int module_only_finish;

static void present_now(void)
{
    glFlush();
    if (!module_only_finish) {
        glFinish();
        GdiFlush();
    }
}

static void draw_solid(float r, float g, float b, int x, int y, int w, int h)
{
    glDisable(GL_DITHER);
    glDisable(GL_SCISSOR_TEST);
    glDisable(GL_BLEND);
    glColor4f(r, g, b, 1.0f);
    glBegin(GL_QUADS);
    glVertex2i(x, y);
    glVertex2i(x + w, y);
    glVertex2i(x + w, y + h);
    glVertex2i(x, y + h);
    glEnd();
}

static void clear_solid(float r, float g, float b)
{
    glDisable(GL_DITHER);
    glDisable(GL_SCISSOR_TEST);
    glDisable(GL_BLEND);
    glClearColor(r, g, b, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
}

/* Exact 8-bit test colors. The values are 0.0 or 1.0 on every channel, so
 * the framebuffer quantizes them to 0x00 or 0xFF with no rounding doubt, and
 * the clear color is a hard-coded literal, not a computed one. */
#define COLOR_BLACK 0.0f, 0.0f, 0.0f
#define COLOR_RED   1.0f, 0.0f, 0.0f
#define COLOR_BLUE  0.0f, 0.0f, 1.0f

static GLenum drain_gl_error(void)
{
    GLenum first = GL_NO_ERROR;
    GLenum err;
    while ((err = glGetError()) != GL_NO_ERROR)
        if (first == GL_NO_ERROR)
            first = err;
    return first;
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

int main(int argc, char **argv)
{
    const char *mode = "double";
    int width = FIXTURE_DEFAULT_W;
    int height = FIXTURE_DEFAULT_H;
    int want_double;
    int is_double;
    int fmt = 0;
    int i;
    int exit_code = 0;
    HDC hdc;
    HWND hwnd;
    HGLRC hglrc;
    WNDCLASSA wc;
    PIXELFORMATDESCRIPTOR pfd;
    PIXELFORMATDESCRIPTOR got;
    GLuint red_list;
    const char *renderer_text;
    char renderer_token[256];
    char line[512];

    /* --- Arguments ---------------------------------------------------- */
    for (i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--mode") == 0 && i + 1 < argc) {
            mode = argv[++i];
        } else if (strcmp(argv[i], "--width") == 0 && i + 1 < argc) {
            width = parse_dimension(argv[++i], width);
        } else if (strcmp(argv[i], "--height") == 0 && i + 1 < argc) {
            height = parse_dimension(argv[++i], height);
        } else if (strcmp(argv[i], "--module-only-finish") == 0) {
            module_only_finish = 1;
        } else if (strcmp(argv[i], "--help") == 0) {
            printf("usage: %s [--mode single|double] [--width N] [--height N]"
                   " [--module-only-finish]\n",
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
    if (module_only_finish && want_double) {
        fprintf(stderr, "--module-only-finish requires single mode\n");
        return 1;
    }

    /* --- Window ------------------------------------------------------ */
    ZeroMemory(&wc, sizeof(wc));
    wc.style = CS_OWNDC;
    wc.lpfnWndProc = fixture_wndproc;
    wc.hInstance = GetModuleHandleA(NULL);
    wc.hCursor = LoadCursor(NULL, IDC_ARROW);
    wc.lpszClassName = "wgl_visibility_fixture_class";
    if (!RegisterClassA(&wc))
        return fail_setup("RegisterClassA");

    hwnd = CreateWindowExA(0, wc.lpszClassName, FIXTURE_TITLE,
                           WS_POPUP | WS_VISIBLE, 0, 0, width, height,
                           NULL, NULL, wc.hInstance, NULL);
    if (!hwnd)
        return fail_setup("CreateWindowExA");
    hdc = GetDC(hwnd);
    if (!hdc)
        return fail_setup("GetDC");

    /* --- Pixel format, matching the requested single/double mode ------ */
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

    fmt = ChoosePixelFormat(hdc, &pfd);
    if (fmt == 0) {
        ReleaseDC(hwnd, hdc);
        return fail_setup("ChoosePixelFormat");
    }
    if (!SetPixelFormat(hdc, fmt, &pfd)) {
        ReleaseDC(hwnd, hdc);
        return fail_setup("SetPixelFormat");
    }

    /* Read back the format the driver actually gave us, so the double buffer
     * decision is based on the real flag and not on our request. */
    ZeroMemory(&got, sizeof(got));
    got.nSize = sizeof(got);
    got.nVersion = 1;
    if (DescribePixelFormat(hdc, fmt, sizeof(got), &got) == 0) {
        ReleaseDC(hwnd, hdc);
        return fail_setup("DescribePixelFormat");
    }
    is_double = (got.dwFlags & PFD_DOUBLEBUFFER) ? 1 : 0;

    hglrc = wglCreateContext(hdc);
    if (!hglrc) {
        ReleaseDC(hwnd, hdc);
        return fail_setup("wglCreateContext");
    }
    if (!wglMakeCurrent(hdc, hglrc)) {
        wglDeleteContext(hglrc);
        ReleaseDC(hwnd, hdc);
        return fail_setup("wglMakeCurrent");
    }

    if (is_double != want_double) {
        fprintf(stderr,
                "FIXTURE SETUP FAIL: requested double=%d but actual PFD "
                "double buffer flag is %d (format %d)\n",
                want_double, is_double, fmt);
        wglMakeCurrent(NULL, NULL);
        wglDeleteContext(hglrc);
        ReleaseDC(hwnd, hdc);
        return 2;
    }

    /* The requested mode and the actual format now agree. Choose draw buffer
     * from that: a double-buffered drawable starts on GL_BACK (the untouched
     * initial image), a single-buffered one only has GL_FRONT. */
    glDrawBuffer(is_double ? GL_BACK : GL_FRONT);

    /* --- Known initial image: solid black on the whole drawable --------- */
    glViewport(0, 0, width, height);
    glMatrixMode(GL_PROJECTION);
    glLoadIdentity();
    /* Window/pixel coordinates, origin top-left, matching the X reader. */
    glOrtho(0.0, (double)width, (double)height, 0.0, -1.0, 1.0);
    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    glDisable(GL_DEPTH_TEST);
    glDisable(GL_LIGHTING);
    glDisable(GL_TEXTURE_2D);
    glDisable(GL_DITHER);
    glDisable(GL_SCISSOR_TEST);
    glDisable(GL_BLEND);
    glPixelStorei(GL_UNPACK_ALIGNMENT, 1);

    /* The timing observer watches glCallList and glClear. Keep this
     * compile-only list separate from the commands that modify the image. */
    red_list = glGenLists(1);
    if (!red_list)
        return fail_setup("glGenLists");
    glNewList(red_list, GL_COMPILE);
    draw_solid(COLOR_RED, PATCH_X, PATCH_Y, PATCH_SIZE, PATCH_SIZE);
    glEndList();

    clear_solid(COLOR_BLACK);
    if (is_double) {
        /* Put the same black on the front buffer once, so a capture before the
         * first command shows the known initial image and not whatever the
         * window had when it appeared. This is a present, not a test swap. */
        present_now();
        if (!SwapBuffers(hdc)) {
            wglMakeCurrent(NULL, NULL);
            wglDeleteContext(hglrc);
            ReleaseDC(hwnd, hdc);
            return fail_setup("SwapBuffers (initial present)");
        }
        clear_solid(COLOR_BLACK);
    }
    present_now();
    if (drain_gl_error() != GL_NO_ERROR) {
        fprintf(stderr, "FIXTURE SETUP FAIL: GL error during initial present\n");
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
           "patch=%d,%d,%d,%d pfd_double_buffer=%d pfd_color_bits=%d "
           "pfd_depth_bits=%d pfd_stereo=%d mode=%s\n",
           renderer_token, is_double, is_double ? "back" : "front",
           width, height, PATCH_X, PATCH_Y, PATCH_SIZE, PATCH_SIZE,
           (got.dwFlags & PFD_DOUBLEBUFFER) ? 1 : 0,
           (int)got.cColorBits, (int)got.cDepthBits,
           (got.dwFlags & PFD_STEREO) ? 1 : 0, mode);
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

        /* First whitespace-separated token is the command. */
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
        } else if (strcmp(verb, "list") == 0) {
            glCallList(red_list);
            present_now();
        } else if (strcmp(verb, "colorclear") == 0) {
            clear_solid(COLOR_BLACK);
            present_now();
        } else if (strcmp(verb, "add") == 0) {
            /* Red on the selected draw buffer: visible in single mode, and
             * hidden on the front in double mode until a swap. */
            draw_solid(COLOR_RED, PATCH_X, PATCH_Y, PATCH_SIZE, PATCH_SIZE);
            present_now();
        } else if (strcmp(verb, "clear") == 0) {
            /* Black on the selected draw buffer: undoes |add| there. */
            draw_solid(COLOR_BLACK, PATCH_X, PATCH_Y, PATCH_SIZE, PATCH_SIZE);
            present_now();
        } else if (strcmp(verb, "back") == 0 || strcmp(verb, "back-red") == 0) {
            if (!is_double) {
                printf("ERROR %s unsupported_in_single\n", verb);
                fflush(stdout);
                continue;
            }
            /* Paint the patch on the back buffer only. Restore GL_BACK as the
             * draw buffer when done, and never swap. */
            glDrawBuffer(GL_BACK);
            if (strcmp(verb, "back") == 0)
                draw_solid(COLOR_BLUE, PATCH_X, PATCH_Y, PATCH_SIZE,
                           PATCH_SIZE);
            else
                draw_solid(COLOR_RED, PATCH_X, PATCH_Y, PATCH_SIZE,
                           PATCH_SIZE);
            present_now();
        } else if (strcmp(verb, "swap") == 0) {
            if (!is_double) {
                printf("ERROR %s unsupported_in_single\n", verb);
                fflush(stdout);
                continue;
            }
            present_now();
            if (!SwapBuffers(hdc)) {
                printf("ERROR swap swapbuffers_failed_%lu\n",
                       (unsigned long)GetLastError());
                fflush(stdout);
                continue;
            }
            present_now();
        } else if (strcmp(verb, "buffer") == 0) {
            /* Optional: "buffer front|back" selects the draw buffer for a
             * following |add|/|clear|, so the parent can test back-buffer
             * clears without swapping. */
            const char *arg = strchr(line, ' ');
            while (arg != NULL && (*arg == ' ' || *arg == '\t'))
                ++arg;
            if (arg != NULL && strncmp(arg, "front", 5) == 0) {
                glDrawBuffer(GL_FRONT);
            } else if (arg != NULL && strncmp(arg, "back", 4) == 0) {
                if (!is_double) {
                    printf("ERROR buffer unsupported_in_single\n");
                    fflush(stdout);
                    continue;
                }
                glDrawBuffer(GL_BACK);
            } else {
                printf("ERROR buffer missing_front_or_back\n");
                fflush(stdout);
                continue;
            }
            present_now();
        } else {
            printf("ERROR %s unknown_command\n", verb);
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
    }

    /* --- Teardown ------------------------------------------------------ */
    wglMakeCurrent(NULL, NULL);
    wglDeleteContext(hglrc);
    ReleaseDC(hwnd, hdc);
    DestroyWindow(hwnd);
    return exit_code;
}
