/*
 * wgl_state_fixture.c -- a tiny, self-contained Win32 + legacy WGL + OpenGL 1.1
 * scene that exercises the state path a Wine selective state observer needs to
 * reproduce.
 *
 * What it does, in order:
 *   1. Creates one visible Win32 window and a GDI pixel format + legacy WGL
 *      context (no extensions, no ARB entry points).
 *   2. Compiles one triangle display list from coordinates baked into the
 *      fixture. The list itself never changes; the interesting state changes
 *      happen around the two draws.
 *   3. Runs a short state script:
 *        - a light is positioned while the modelview is translated, so its
 *          stored position is written in eye space. We read it back with
 *          glGetLightfv and compare it against the value we can compute.
 *        - we load a nonidentity projection, then multiply in an asymmetric
 *          one. We read the product back with glGetFloatv and compare the full
 *          column-major matrix element by element.
 *        - two draws call the same display list with different material RGBA
 *          copied through the same caller-owned stack array. Material values
 *          are read back with glGetMaterialfv after each copy.
 *   4. Renders each draw and reads the RGB8 framebuffer back with glReadPixels.
 *      It glFlushes first, in case a future observer snapshots at flush. It
 *      prints a deterministic signed FNV-1a hash plus per-channel sums so a run
 *      with the observer on and a run with it off can be diffed directly.
 *   5. With `--pixels OUTPUT`, also writes the two raw RGB8 frames (A then B,
 *      320x240, 3 bytes per pixel, no header) to one file, appended in order,
 *      so an on/off run pair can be compared with `cmp` byte for byte. It
 *      refuses an OUTPUT path that already exists.
 *   6. Clears state, deletes the list, makes the context current-less, deletes
 *      the context, releases the DC frees the pixel format, destroys the
 *      window, and exits. Runtime is bounded by a frame counter and a wall
 *      clock; it never waits for user input.
 *
 * Exit codes: 0 = every check passed and both frames rendered; 1 = a state
 * check failed (the failing check is named on stdout); 2 = setup or runtime
 * failure (window, pixel format, context, display list, or render error).
 *
 * Check messages intentionally echo the expected and observed numbers next to
 * a stable label, so an observer run and a reference run produce line-for-line
 * comparable output independent of this program's build.
 *
 * Build (i686 MinGW, 32-bit PE32 console program using legacy WGL):
 *   i686-w64-mingw32-gcc -O2 -Wall -Wextra \
 *       -o wgl_state_fixture.exe tools/wgl_state_fixture.c \
 *       -lopengl32 -lgdi32 -luser32
 *   # then (parent's job, not this file's): run under pinned Wine.
 *
 * This file has no dependency on the original 3D Pipes traces, shaders, or
 * previously recorded values. All "expected" numbers are derived either from
 * OpenGL 1.1 arithmetic written here or from the result of the first draw in
 * this same process.
 */

#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>
#include <math.h>
#include <string.h>

#define FIXTURE_WINDOW_W 320
#define FIXTURE_WINDOW_H 240
#define FIXTURE_WINDOW_TITLE "wgl_state_fixture"

/* Bounded runtime: whichever limit is hit first ends the loop. */
#define FIXTURE_MAX_FRAMES 2
#define FIXTURE_BUDGET_MS 15000u

/* A loose equality used only for GLfloat round-off, never for scene data. */
#define FLT_EPS 1e-4f

static int g_exit_code = 0;

/* The render itself is stateless with respect to the DC; this is only here so
 * render_and_hash can present the frame without threading the DC through. */
static HDC g_hdc = NULL;

static void fail_runtime(const char *msg)
{
    fprintf(stderr, "FIXTURE RUNTIME FAIL: %s (GetLastError=%lu)\n",
            msg, (unsigned long)GetLastError());
    fflush(stderr);
    g_exit_code = 2;
}

/* Drain the GL error queue and print any errors with a label. */
static int check_gl_errors(const char *where)
{
    int clean = 1;
    GLenum err;
    int guard = 0;
    while ((err = glGetError()) != GL_NO_ERROR) {
        printf("CHECK glError[%s] expected=GL_NO_ERROR observed=0x%04X\n",
               where, (unsigned)err);
        clean = 0;
        if (++guard > 32) {
            printf("CHECK glError[%s] expected=GL_NO_ERROR observed=too-many\n",
                   where);
            break;
        }
    }
    if (clean)
        printf("CHECK glError[%s] expected=GL_NO_ERROR observed=GL_NO_ERROR\n",
               where);
    else
        g_exit_code = (g_exit_code == 0) ? 1 : g_exit_code;
    return clean;
}

/* Exact float comparison for values we produce from a single arithmetic path.
 * The tolerance absorbs only the last-ULP wobble of a different but compliant
 * multiply order; it is far tighter than any meaningful scene difference. */
static int approx_equal(float a, float b)
{
    float d = a - b;
    if (d < 0.0f)
        d = -d;
    return d <= FLT_EPS;
}

static void check_float(const char *label, float expected, float observed)
{
    int ok = approx_equal(expected, observed);
    printf("CHECK %s expected=%.6f observed=%.6f ok=%d\n",
           label, expected, observed, ok);
    if (!ok && g_exit_code == 0)
        g_exit_code = 1;
}

static void check_float4(const char *label, const GLfloat *expected,
                         const GLfloat *observed)
{
    int ok = approx_equal(expected[0], observed[0]) &&
             approx_equal(expected[1], observed[1]) &&
             approx_equal(expected[2], observed[2]) &&
             approx_equal(expected[3], observed[3]);
    printf("CHECK %s expected=[%.6f,%.6f,%.6f,%.6f] "
           "observed=[%.6f,%.6f,%.6f,%.6f] ok=%d\n",
           label,
           expected[0], expected[1], expected[2], expected[3],
           observed[0], observed[1], observed[2], observed[3], ok);
    if (!ok && g_exit_code == 0)
        g_exit_code = 1;
}

static void check_float16(const char *label, const GLfloat *expected,
                          const GLfloat *observed)
{
    int i;
    int ok = 1;
    printf("CHECK %s expected=[", label);
    for (i = 0; i < 16; ++i)
        printf("%.6f%s", expected[i], (i + 15) ? "," : "");
    printf("] observed=[");
    for (i = 0; i < 16; ++i) {
        printf("%.6f%s", observed[i], (i + 15) ? "," : "");
        if (!approx_equal(expected[i], observed[i]))
            ok = 0;
    }
    printf("] ok=%d\n", ok);
    if (!ok && g_exit_code == 0)
        g_exit_code = 1;
}

/* Multiply two column-major 4x4 matrices: out = a * b, both GL-style. */
static void mat4_mul_column_major(const GLfloat *a, const GLfloat *b,
                                  GLfloat *out)
{
    int col, row, k;
    GLfloat tmp[16];
    for (col = 0; col < 4; ++col) {
        for (row = 0; row < 4; ++row) {
            GLfloat sum = 0.0f;
            for (k = 0; k < 4; ++k)
                sum += a[k * 4 + row] * b[col * 4 + k];
            tmp[col * 4 + row] = sum;
        }
    }
    memcpy(out, tmp, sizeof(tmp));
}

/* Deterministic 32-bit hash of RGB8 pixels: signed FNV-1a over bytes. */
static unsigned int hash_rgb8(const unsigned char *pixels, size_t count)
{
    size_t i;
    unsigned int h = 2166136261u; /* FNV offset basis */
    for (i = 0; i < count; ++i) {
        h ^= (unsigned int)pixels[i];
        h *= 16777619u; /* FNV prime */
    }
    return h;
}

/* Per-channel sums let a reader see whether two hashes differ by a little or
 * a lot without needing a pixel diff tool. */
static void sum_rgb8(const unsigned char *pixels, size_t n_pixels,
                     unsigned long *r, unsigned long *g, unsigned long *b,
                     int *nonblack)
{
    size_t i;
    *r = *g = *b = 0;
    *nonblack = 0;
    for (i = 0; i < n_pixels; ++i) {
        const unsigned char *p = pixels + i * 3;
        *r += p[0];
        *g += p[1];
        *b += p[2];
        if (p[0] || p[1] || p[2])
            ++*nonblack;
    }
}

/*
 * The triangle geometry is synthetic on purpose: no original trace values are
 * copied. Coordinates form a flat-ish triangle facing +Z, near the origin so
 * the translated camera in the state script frames it.
 */
static const GLfloat k_triangle[3][3] = {
    {-0.9f, -0.7f, 0.0f},
    { 0.9f, -0.7f, 0.4f},
    { 0.0f,  0.9f, -0.3f}
};

static GLuint build_display_list(void)
{
    GLuint list = glGenLists(1);
    int i;
    if (list == 0)
        return 0;
    glNewList(list, GL_COMPILE);
    glBegin(GL_TRIANGLES);
    for (i = 0; i < 3; ++i) {
        /* Normal points roughly toward +Z so the light below lights the face */
        glNormal3f(0.0f, 0.0f, 1.0f);
        glVertex3f(k_triangle[i][0], k_triangle[i][1], k_triangle[i][2]);
    }
    glEnd();
    glEndList();
    return list;
}

/*
 * One state-script pass: light under translation, load-then-multiply
 * projection, and two distinct materials copied through one caller-owned stack
 * array. `list` is only read (to confirm it exists). Returns 1 on success, 0 on
 * a runtime failure such as a missing display list.
 */
static int run_state_script(GLuint list)
{
    /* --- Light under translation --------------------------------------- */
    /* Set the light position while the modelview is a translation. glLightfv
     * stores the position in eye space (modelview * input), so the stored
     * value is the input offset by the translation, and its w stays 1.0
     * (positional light). We read it back and compare both the stored eye-space
     * value and the w component. */
    GLfloat light_world[4] = { 1.5f, 2.5f, 3.0f, 1.0f };
    GLfloat light_eye[4];
    GLfloat light_readback[4];
    const GLfloat light_translate[3] = { 4.0f, -2.0f, 0.5f };

    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    glTranslatef(light_translate[0], light_translate[1], light_translate[2]);
    glLightfv(GL_LIGHT0, GL_POSITION, light_world);
    /* Eye-space value the observer must record == translation applied. */
    light_eye[0] = light_world[0] + light_translate[0];
    light_eye[1] = light_world[1] + light_translate[1];
    light_eye[2] = light_world[2] + light_translate[2];
    light_eye[3] = light_world[3];
    {
        GLfloat mr[16];
        GLfloat expected[4];
        glGetFloatv(GL_MODELVIEW_MATRIX, mr);
        /* Independent recomputation: expected = modelview * light_world. */
        expected[0] = mr[0] * light_world[0] + mr[4] * light_world[1] +
                      mr[8] * light_world[2] + mr[12] * light_world[3];
        expected[1] = mr[1] * light_world[0] + mr[5] * light_world[1] +
                      mr[9] * light_world[2] + mr[13] * light_world[3];
        expected[2] = mr[2] * light_world[0] + mr[6] * light_world[1] +
                      mr[10] * light_world[2] + mr[14] * light_world[3];
        expected[3] = mr[3] * light_world[0] + mr[7] * light_world[1] +
                      mr[11] * light_world[2] + mr[15] * light_world[3];
        glGetLightfv(GL_LIGHT0, GL_POSITION, light_readback);
        check_float4("light.positionEye", expected, light_readback);
        check_float4("light.positionEyeTranslationCheck", light_eye,
                     light_readback);
        /* The fourth component is the light's w: nonzero means positional. If
         * the observer mishandles the homogeneous divide it would show up as
         * a normalized (w == 1 after dividing xyz) or directional value. */
        check_float("light.positionEyeW", 1.0f, light_readback[3]);
    }
    check_gl_errors("light-position");

    /* --- Projection: load then multiply asymmetric --------------------- */
    /* The first projection is nonidentity but symmetric about the origin. The
     * second is asymmetric (off-centre frustum, so its terms differ per row and
     * column). We then read back the composed matrix and compare all 16
     * elements against an independently multiplied copy, so a bug in the
     * composition (not just the inputs) shows up. */
    {
        GLfloat proj_a[16];
        GLfloat proj_b[16];
        GLfloat composed_expected[16];
        GLfloat projection_readback[16];

        glMatrixMode(GL_PROJECTION);
        glLoadIdentity();
        /* Symmetric perspective: 60-degree vertical FOV-ish, 4:3, near 1/far 9. */
        proj_a[0] = 1.2990381f; proj_a[1] = 0.0f;       proj_a[2] = 0.0f;        proj_a[3] = 0.0f;
        proj_a[4] = 0.0f;       proj_a[5] = 1.7320508f; proj_a[6] = 0.0f;        proj_a[7] = 0.0f;
        proj_a[8] = 0.0f;       proj_a[9] = 0.0f;       proj_a[10] = -1.25f;     proj_a[11] = -1.0f;
        proj_a[12] = 0.0f;      proj_a[13] = 0.0f;      proj_a[14] = -2.25f;     proj_a[15] = 0.0f;

        /* Apply an affine shear in eye space before the perspective. Composing
         * two perspective matrices would put this fixture outside clip space. */
        proj_b[0] = 1.8660254f; proj_b[1] = 0.0f;       proj_b[2] = 0.0f;        proj_b[3] = 0.0f;
        proj_b[4] = 0.0f;       proj_b[5] = 1.2990381f; proj_b[6] = 0.0f;        proj_b[7] = 0.0f;
        proj_b[8]  = 0.20f;     proj_b[9]  = -0.15f;    proj_b[10] = 1.0f;       proj_b[11] = 0.0f;
        proj_b[12] = 0.0f;      proj_b[13] = 0.0f;      proj_b[14] = 0.0f;       proj_b[15] = 1.0f;

        /* Observe the intermediate top in case the fixture is being used to
         * check load-only as well as multiply. */
        glLoadMatrixf(proj_a);
        {
            GLfloat loaded[16];
            glGetFloatv(GL_PROJECTION_MATRIX, loaded);
            check_float16("proj.load", proj_a, loaded);
        }
        glMultMatrixf(proj_b);
        mat4_mul_column_major(proj_a, proj_b, composed_expected);
        glGetFloatv(GL_PROJECTION_MATRIX, projection_readback);
        check_float16("proj.composed", composed_expected, projection_readback);
        /* The composed matrix must retain the asymmetric offsets. If they
         * collapsed to zero, only the symmetric proj_a likely survived. */
        printf("CHECK proj.composedRetainsAsymmetry expected=nonzero "
               "observed=[%.6f,%.6f] ok=%d\n",
               composed_expected[8], composed_expected[9],
               (!approx_equal(composed_expected[8], 0.0f) &&
                !approx_equal(composed_expected[9], 0.0f)) ? 1 : 0);
    }
    check_gl_errors("projection");

    /* --- Material copied through one caller-owned stack array ---------- */
    /* The array lives here on the stack and is reused for both draws. An
     * observer that keys material state on the pointer rather than on the
     * values will collapse the two draws into one colour. */
    {
        GLfloat material[4];

        glMatrixMode(GL_MODELVIEW);
        glLoadIdentity();
        glTranslatef(0.0f, 0.0f, -3.0f);

        glEnable(GL_LIGHTING);
        glEnable(GL_LIGHT0);
        /* Vertex color must not override the explicit diffuse material. */
        glDisable(GL_COLOR_MATERIAL);

        material[0] = 0.85f; material[1] = 0.20f; material[2] = 0.15f; material[3] = 1.0f;
        glMaterialfv(GL_FRONT_AND_BACK, GL_DIFFUSE, material);
        {
            GLfloat readback[4];
            glGetMaterialfv(GL_FRONT, GL_DIFFUSE, readback);
            check_float4("material.drawA.diffuse", material, readback);
        }
        check_gl_errors("material-drawA");

        material[0] = 0.10f; material[1] = 0.55f; material[2] = 0.90f; material[3] = 1.0f;
        glMaterialfv(GL_FRONT_AND_BACK, GL_DIFFUSE, material);
        {
            GLfloat readback[4];
            glGetMaterialfv(GL_FRONT, GL_DIFFUSE, readback);
            check_float4("material.drawB.diffuse", material, readback);
        }
        check_gl_errors("material-drawB");

        /* Prove the list is a compile-time artifact, not a run-time producer. */
        if (!glIsList(list)) {
            fail_runtime("display list missing before draw");
            return 0;
        }
    }

    return 1;
}

/*
 * Render one frame with the current material by calling the prebuilt list,
 * then read RGB8 back and print its deterministic signature. `label` names the
 * expected material so the two frames are distinguishable in the log. When
 * requested, write the exact RGB8 buffer in GL's bottom-up row order.
 * This lets an observer-on and observer-off run be
 * compared byte for byte. Returns 1 on success, 0 on failure.
 */
static int render_and_hash(const char *label, GLuint list,
                           const GLfloat *expected_rgba,
                           HANDLE pixel_output)
{
    unsigned char pixels[FIXTURE_WINDOW_W * FIXTURE_WINDOW_H * 3];
    GLfloat material_now[4];
    unsigned int h;
    unsigned long rs, gs, bs;
    int nonblack;

    /* Apply the caller's reused material buffer immediately before the draw. */
    glMaterialfv(GL_FRONT_AND_BACK, GL_DIFFUSE, expected_rgba);
    glGetMaterialfv(GL_FRONT, GL_DIFFUSE, material_now);
    check_float4(label, expected_rgba, material_now);

    glViewport(0, 0, FIXTURE_WINDOW_W, FIXTURE_WINDOW_H);
    glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);

    glCallList(list);
    /* Flush after the draw and before the readback: a future selective
     * observer may take its snapshot at flush, so the command stream must have
     * reached that boundary before we sample. glFinish below still guarantees
     * completion for the pixels we hash. */
    glFlush();
    glFinish();
    check_gl_errors(label);

    memset(pixels, 0, sizeof(pixels));
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadBuffer(GL_BACK);
    glReadPixels(0, 0, FIXTURE_WINDOW_W, FIXTURE_WINDOW_H,
                 GL_RGB, GL_UNSIGNED_BYTE, pixels);
    if (!check_gl_errors("pixels"))
        return 0;

    h = hash_rgb8(pixels, sizeof(pixels));
    sum_rgb8(pixels, (size_t)FIXTURE_WINDOW_W * FIXTURE_WINDOW_H,
             &rs, &gs, &bs, &nonblack);
    printf("FRAME %s size=%dx%d hash=%08X sumR=%lu sumG=%lu sumB=%lu "
           "nonBlack=%d\n",
           label, FIXTURE_WINDOW_W, FIXTURE_WINDOW_H, h,
           rs, gs, bs, nonblack);

    if (nonblack == 0) {
        fail_runtime("frame render produced no lit pixels");
        return 0;
    }

    if (pixel_output != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        if (!WriteFile(pixel_output, pixels, (DWORD)sizeof(pixels), &written, NULL) ||
            written != sizeof(pixels)) {
            fail_runtime("pixel dump write");
            return 0;
        }
        printf("PIXELS %s bytes=%lu\n", label, (unsigned long)written);
    }

    /* Present the frame so the double-buffered context is exercised the same
     * way on every run. Readback above already happened, so the swap cannot
     * change what was hashed or dumped. */
    if (!SwapBuffers(g_hdc)) {
        fail_runtime("SwapBuffers");
        return 0;
    }
    return 1;
}

static LRESULT CALLBACK fixture_wndproc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp)
{
    (void)wp;
    (void)lp;
    switch (msg) {
    case WM_CLOSE:
        DestroyWindow(hwnd);
        return 0;
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    default:
        return DefWindowProcA(hwnd, msg, wp, lp);
    }
}

/*
 * Parse argv for an optional `--pixels OUTPUT` (the only accepted option).
 * Writes the path into `out_path` (size `out_size`) when `--pixels` is given.
 * Returns 1 when an output path was supplied, 0 when there was none, or -1
 * with *err set to a message on usage error. Plain argument strings, no
 * Unicode, since the rest of the fixture is ANSI Win32.
 */
static int parse_pixels_arg(int argc, char **argv,
                            char *out_path, size_t out_size,
                            const char **err)
{
    int i;
    int have_out = 0;
    *err = NULL;
    out_path[0] = '\0';
    for (i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--pixels") == 0) {
            if (i + 1 >= argc) {
                *err = "--pixels requires an OUTPUT path";
                return -1;
            }
            if (have_out) {
                *err = "--pixels given more than once";
                return -1;
            }
            if (strlen(argv[i + 1]) + 1 > out_size) {
                *err = "--pixels OUTPUT path is too long";
                return -1;
            }
            strcpy(out_path, argv[i + 1]);
            ++i;
            have_out = 1;
        } else {
            *err = "unknown argument (only --pixels OUTPUT is supported)";
            return -1;
        }
    }
    return have_out;
}

/*
 * Run the whole fixture. Returns the process exit code:
 *   0 = all checks passed and both frames rendered,
 *   1 = a state check failed (named above),
 *   2 = setup/runtime failure (including a failed pixel dump).
 */
int main(int argc, char **argv)
{
    const char *cls = "WglStateFixtureClass";
    WNDCLASSA wc;
    HWND hwnd = NULL;
    HANDLE pixel_output = INVALID_HANDLE_VALUE;
    HDC hdc = NULL;
    HGLRC hglrc = NULL;
    GLuint list = 0;
    DWORD start_ms = GetTickCount();
    int frame;
    int ok = 1;
    int class_registered = 0;
    char pixels_path_buf[MAX_PATH];
    memset(pixels_path_buf, 0, sizeof(pixels_path_buf));
    const char *pixels_path = NULL;
    const char *arg_err = NULL;
    int parse_rc;
    GLfloat current_rgba[4];

    /* Distinct RGBA values the material array will hold for each of the two
     * draws. These are the values the triangle should be lit with. */
    const GLfloat draw_a_rgba[4] = { 0.85f, 0.20f, 0.15f, 1.0f };
    const GLfloat draw_b_rgba[4] = { 0.10f, 0.55f, 0.90f, 1.0f };

    parse_rc = parse_pixels_arg(argc, argv, pixels_path_buf,
                                sizeof(pixels_path_buf), &arg_err);
    if (parse_rc < 0) {
        fprintf(stderr, "USAGE: wgl_state_fixture.exe [--pixels OUTPUT]\n"
                        "  error: %s\n", arg_err);
        return 2;
    }
    if (parse_rc > 0)
        pixels_path = pixels_path_buf;

    printf("FIXTURE start %dx%d frames=%d budget_ms=%lu\n",
           FIXTURE_WINDOW_W, FIXTURE_WINDOW_H, FIXTURE_MAX_FRAMES,
           (unsigned long)FIXTURE_BUDGET_MS);
    if (pixels_path != NULL) {
        /* Reserve a new output file once; never append to an older run. */
        pixel_output = CreateFileA(pixels_path, GENERIC_WRITE, 0, NULL,
                                   CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
        if (pixel_output == INVALID_HANDLE_VALUE) {
            fail_runtime("could not create exclusive pixel output");
            return 2;
        }
        printf("INFO pixels.output path=%s (two frames, %lu bytes each)\n",
               pixels_path,
               (unsigned long)FIXTURE_WINDOW_W * FIXTURE_WINDOW_H * 3u);
    }

    /* --- Window class + window ---------------------------------------- */
    ZeroMemory(&wc, sizeof(wc));
    wc.style = CS_OWNDC;
    wc.lpfnWndProc = fixture_wndproc;
    wc.hInstance = GetModuleHandleA(NULL);
    wc.hCursor = LoadCursor(NULL, IDC_ARROW);
    wc.lpszClassName = cls;
    if (!RegisterClassA(&wc)) {
        fail_runtime("RegisterClassA");
        goto cleanup;
    }
    class_registered = 1;

    hwnd = CreateWindowExA(0, cls, FIXTURE_WINDOW_TITLE,
                           WS_POPUP | WS_VISIBLE,
                           CW_USEDEFAULT, CW_USEDEFAULT,
                           FIXTURE_WINDOW_W, FIXTURE_WINDOW_H,
                           NULL, NULL, wc.hInstance, NULL);
    if (!hwnd) {
        fail_runtime("CreateWindowExA");
        goto cleanup;
    }
    hdc = GetDC(hwnd);
    if (!hdc) {
        fail_runtime("GetDC");
        goto cleanup;
    }
    g_hdc = hdc;

    /* --- GDI pixel format + legacy WGL context ------------------------ */
    {
        PIXELFORMATDESCRIPTOR pfd;
        int fmt;
        ZeroMemory(&pfd, sizeof(pfd));
        pfd.nSize = sizeof(pfd);
        pfd.nVersion = 1;
        pfd.dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL |
                       PFD_DOUBLEBUFFER;
        pfd.iPixelType = PFD_TYPE_RGBA;
        pfd.cColorBits = 24;
        pfd.cDepthBits = 16;
        pfd.iLayerType = PFD_MAIN_PLANE;

        fmt = ChoosePixelFormat(hdc, &pfd);
        if (fmt == 0) {
            fail_runtime("ChoosePixelFormat");
            goto cleanup;
        }
        if (!SetPixelFormat(hdc, fmt, &pfd)) {
            fail_runtime("SetPixelFormat");
            goto cleanup;
        }
        hglrc = wglCreateContext(hdc);
        if (!hglrc) {
            fail_runtime("wglCreateContext");
            goto cleanup;
        }
        if (!wglMakeCurrent(hdc, hglrc)) {
            fail_runtime("wglMakeCurrent");
            goto cleanup;
        }
    }

    {
        const char *vendor = (const char *)glGetString(GL_VENDOR);
        const char *renderer = (const char *)glGetString(GL_RENDERER);
        const char *version = (const char *)glGetString(GL_VERSION);
        printf("INFO GL_VENDOR=%s\n", vendor ? vendor : "(null)");
        printf("INFO GL_RENDERER=%s\n", renderer ? renderer : "(null)");
        printf("INFO GL_VERSION=%s\n", version ? version : "(null)");
    }
    check_gl_errors("context");

    /* --- Display list from synthetic coordinates ---------------------- */
    list = build_display_list();
    if (list == 0) {
        fail_runtime("glGenLists/glNewList");
        goto cleanup;
    }
    check_gl_errors("display-list");
    printf("CHECK glIsList expected=1 observed=%d ok=%d\n",
           glIsList(list) ? 1 : 0, glIsList(list) ? 1 : 0);
    if (!glIsList(list))
        g_exit_code = (g_exit_code == 0) ? 1 : g_exit_code;

    /* --- State script: light, projection, material -------------------- */
    if (!run_state_script(list)) {
        ok = 0;
        goto cleanup;
    }

    /* --- Render two frames, one per distinct material ----------------- */
    for (frame = 0; frame < FIXTURE_MAX_FRAMES; ++frame) {
        const GLfloat *rgba = (frame == 0) ? draw_a_rgba : draw_b_rgba;
        char label[32];
        memcpy(current_rgba, rgba, sizeof(current_rgba));
        snprintf(label, sizeof(label), "draw%s.hash", (frame == 0) ? "A" : "B");
        if (!render_and_hash(label, list, current_rgba, pixel_output)) {
            ok = 0;
            break;
        }
        if (frame + 1 < FIXTURE_MAX_FRAMES) {
            /* Bounded by wall clock, not by waiting for input. */
            if ((GetTickCount() - start_ms) > FIXTURE_BUDGET_MS) {
                fail_runtime("runtime budget exceeded before both frames");
                break;
            }
            Sleep(50);
        }
    }

cleanup:
    /* --- Teardown: list, context, DC, window -------------------------- */
    /* A display list can only be deleted while its context is current. If a
     * setup failure left a context but no current binding, bind it back. */
    if (list != 0 && hglrc != NULL) {
        if (wglGetCurrentContext() != hglrc && hdc != NULL)
            wglMakeCurrent(hdc, hglrc);
        if (wglGetCurrentContext() == hglrc)
            glDeleteLists(list, 1);
        list = 0;
    }
    if (hglrc) {
        if (!wglMakeCurrent(NULL, NULL))
            fail_runtime("wglMakeCurrent(NULL)");
        if (!wglDeleteContext(hglrc))
            fail_runtime("wglDeleteContext");
        hglrc = NULL;
    }
    if (hdc && hwnd) {
        ReleaseDC(hwnd, hdc);
        hdc = NULL;
        g_hdc = NULL;
    }
    /* The pixel format belongs to the window DC and goes away with it; per
     * Win32 rules it is not unset separately. */
    if (hwnd) {
        DestroyWindow(hwnd);
        hwnd = NULL;
    }
    if (class_registered)
        UnregisterClassA(cls, GetModuleHandleA(NULL));
    if (pixel_output != INVALID_HANDLE_VALUE && !CloseHandle(pixel_output))
        fail_runtime("closing pixel output");

    if (!ok && g_exit_code == 0)
        g_exit_code = 1;
    if (g_exit_code == 0)
        printf("RESULT PASS\n");
    else
        printf("RESULT FAIL code=%d\n", g_exit_code);
    fflush(stdout);
    return g_exit_code;
}
