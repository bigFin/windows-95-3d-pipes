/* SPDX-License-Identifier: GPL-3.0-only */
/*
 * wine_front_rgb.h -- a tiny, header-only C helper that reads an RGB8 front
 * buffer exactly once, from a GL_FRONT read selection, after refusing any
 * pixel-pack or framebuffer state that would make a plain client-memory
 * GL_RGB/GL_UNSIGNED_BYTE read mean something other than what this helper
 * promises.
 *
 * Intended use: a synthetic / isolated Wine presentation diagnostic. The
 * parent session owns the pinned Wine build, the X11 display, the live GLX
 * context, and any pixel comparison. This helper is only the reader side. The
 * parent opens a compatibility profile GL >= 3 context whose GLX draw and read
 * drawables are the same, supplies a caller-owned RGB buffer, and calls the
 * one exported function. This helper never touches Wine, GLX, X11, files, or
 * the screen.
 *
 * What a success (return code WFR_OK) means, and what it does not:
 *
 *   - SUCCESS MEANS the following calls executed while every precondition
 *     noted below held: a pinned baseline of pack/FBO state was verified,
 *     the physical GL_FRONT read buffer was selected, pack alignment was set
 *     to 1, exactly one glReadPixels(GL_RGB, GL_UNSIGNED_BYTE) was issued
 *     into the caller's buffer, and the original read buffer and pack
 *     alignment were restored.
 *   - SUCCESS DOES NOT PROVE that GL actually wrote any byte into the caller
 *     buffer (a driver could return GL_NO_ERROR and still leave the buffer
 *     untouched for reasons this helper cannot see). It DOES NOT PROVE the
 *     root window or any compositor became visible, or that what was read is
 *     the presented image. Reading the front buffer of a window that is not
 *     visible, is occluded, or is mid-swap is undefined by GL; this helper
 *     does not, and cannot, tell those cases apart.
 *   - The helper does not call glGetError, glFinish, glFlush, any swap, any
 *     glBindFramebuffer/glBindBuffer or other FBO/PBO mutation, any
 *     wglMakeCurrent/glXMakeCurrent, and it does not touch the filesystem.
 *     It does not infer presentation. Any of those belong to the caller.
 *
 * Why this particular baseline is required for a 2D RGB8 read:
 *
 *   - GL_PIXEL_PACK_BUFFER_BINDING must be 0. If a pack PBO is bound, the
 *     `data` argument to glReadPixels is a byte offset into that buffer, not
 *     a client address, and the caller's buffer would not receive the pixels.
 *   - GL_READ_FRAMEBUFFER_BINDING must be 0. If a user FBO is bound as the
 *     read framebuffer, glReadPixels reads that FBO's color attachment, and
 *     GL_FRONT names nothing there; the read would target the wrong storage.
 *   - GL_PACK_ROW_LENGTH, GL_PACK_SKIP_ROWS, and GL_PACK_SKIP_PIXELS must
 *     all be 0. A nonzero row length pads/widens each row, and nonzero skips
 *     displace where the first returned byte lands, so the packed layout
 *     would no longer be tightly packed 3*width bytes per row.
 *   - The caller has already confirmed a compatibility context of GL >= 3 and
 *     that the GLX draw and read drawables are the same. This helper cannot
 *     inspect the GL version or the GLX drawables (that would require GLX or
 *     driver calls outside its remit); the caller must guarantee it.
 *
 * Other pack state that does not change the layout of a 2D RGB8 read and so
 * is deliberately not required to be zero:
 *
 *   - GL_PACK_ALIGNMENT (any of 1, 2, 4, 8 is safe because it is what this
 *     helper temporarily forces to 1 and restores),
 *   - GL_PACK_SWAP_BYTES and GL_PACK_LSB_FIRST (they reorder bytes *within*
 *     a component; a GL_UNSIGNED_BYTE component is one byte, so they cannot),
 *   - GL_PACK_IMAGE_HEIGHT and GL_PACK_SKIP_IMAGES (they only matter for
 *     multi-image / 3D reads; glReadPixels is a 2D read).
 *
 * The helper saves and restores GL_READ_BUFFER and GL_PACK_ALIGNMENT on every
 * path where it changed either, including a failed GL_FRONT selection.
 *
 * ABI. Plain C, no libc, no GL headers, no pointers to GL internals. The
 * caller passes function pointers with ordinary GL-like integer signatures:
 * glGetIntegerv, glReadBuffer, glPixelStorei, and glReadPixels. GLint and
 * GLsizei are `int`; GLenum is `unsigned int`, matching the Khronos headers.
 * Define WFR_GL_FUNCTIONS_ARE_STDCALL
 * (for example from a MinGW or MSVC 32-bit build of a real GL program) so the
 * function-pointer typedefs carry the calling convention windows.h puts on
 * WGL entry points. The helper uses stdint.h and stddef.h only.
 *
 * Numeric GL constants are baked in below from the Khronos registry
 * (glcorearb.h) so the helper compiles with no GL headers. They are the same
 * values every GL 1.0/1.5/3.0 implementation agrees on.
 */

#ifndef WINE_FRONT_RGB_H
#define WINE_FRONT_RGB_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Return codes. 0 is success; every other value is a distinct refusal. The
 * helper cannot see a GL error because it does not (and must not) call
 * glGetError, so these report only what the helper itself decided. */
#define WFR_OK 0
#define WFR_ERR_BAD_ARGUMENT 1       /* null request/callback/output pointer */
#define WFR_ERR_BAD_DIMENSIONS 2     /* non-positive, or above WFR_MAX_WIDTH/HEIGHT */
#define WFR_ERR_CAPACITY 3           /* caller buffer smaller than 3*width*height */
#define WFR_ERR_UNSAFE_PACK_STATE 4  /* pack PBO / row length / skips not at baseline */
#define WFR_ERR_UNSAFE_READ_FBO 5    /* a nonzero object is bound to the read framebuffer */
#define WFR_ERR_READ_BUFFER_SELECT 6 /* GL_FRONT did not take effect and was rolled back */
#define WFR_ERR_UNEXPECTED 7         /* a query returned a value this helper cannot trust */

/* Size caps. A 640x480 RGB8 image is 921,600 bytes; larger reads are outside
 * the remit of a small presentation diagnostic and are refused. */
#define WFR_MAX_WIDTH 640
#define WFR_MAX_HEIGHT 480
#define WFR_BYTES_PER_PIXEL 3

/* GL constants, restated so the helper needs no GL headers. */
#define WFR_GL_READ_BUFFER 0x0C02
#define WFR_GL_PACK_ALIGNMENT 0x0D05
#define WFR_GL_PACK_ROW_LENGTH 0x0D02
#define WFR_GL_PACK_SKIP_ROWS 0x0D03
#define WFR_GL_PACK_SKIP_PIXELS 0x0D04
#define WFR_GL_PIXEL_PACK_BUFFER_BINDING 0x88ED
#define WFR_GL_READ_FRAMEBUFFER_BINDING 0x8CAA
#define WFR_GL_FRONT 0x0404
#define WFR_GL_RGB 0x1907
#define WFR_GL_UNSIGNED_BYTE 0x1401

/* GL types, as integers, so the callback signatures are transparent. */
typedef unsigned int wfr_glenum;
typedef int wfr_glint;
typedef int wfr_glsizei;
typedef unsigned int wfr_gluint;

#if defined(WFR_GL_FUNCTIONS_ARE_STDCALL)
#define WFR_CALL __stdcall
#else
#define WFR_CALL
#endif

/* Callback signatures. The caller passes its real GL entry points, or mocks
 * with the same shape. */
typedef void (WFR_CALL *wfr_get_integerv_fn)(wfr_glenum pname, wfr_glint *params);
typedef void (WFR_CALL *wfr_read_buffer_fn)(wfr_glenum mode);
typedef void (WFR_CALL *wfr_pixel_storei_fn)(wfr_glenum pname, wfr_glint param);
typedef void (WFR_CALL *wfr_read_pixels_fn)(wfr_glint x, wfr_glint y,
                                            wfr_glsizei width, wfr_glsizei height,
                                            wfr_glenum format, wfr_glenum type,
                                            void *pixels);

/* Everything the helper needs for its one read. Field order is part of the
 * public interface. Every field is caller-owned; the helper never stores,
 * frees, or reallocates any of it. */
typedef struct wfr_front_rgb_request {
    wfr_get_integerv_fn get_integerv;   /* required */
    wfr_read_buffer_fn read_buffer;     /* required */
    wfr_pixel_storei_fn pixel_storei;   /* required */
    wfr_read_pixels_fn read_pixels;     /* required */

    /* Physical size of the region to read, in GL pixels. Positive integers,
     * width in 1..WFR_MAX_WIDTH, height in 1..WFR_MAX_HEIGHT. */
    wfr_glint width;
    wfr_glint height;

    /* Caller-owned destination. Must be at least WFR_BYTES_PER_PIXEL*width*
     * height bytes. Pixels are 3 bytes, R then G then B, rows bottom to top,
     * left to right in each row, tightly packed (stride is exactly 3*width
     * bytes). */
    unsigned char *pixels;
    size_t pixels_capacity_bytes;
} wfr_front_rgb_request;

/* Read the physical front buffer exactly once, into request->pixels.
 *
 * On argument, capacity, or unsafe-state errors, no glReadPixels is issued and
 * no GL state is changed. GL read buffer and pack alignment are restored
 * before returning on every path where the helper changed them, including a
 * failed GL_FRONT selection. */
int wfr_read_front_rgb(const wfr_front_rgb_request *request);

#ifdef __cplusplus
}
#endif

#endif /* WINE_FRONT_RGB_H */

/* --------------------------------------------------------------------------
 * Implementation. Define WFR_IMPLEMENTATION in exactly one translation unit
 * before including this header to compile the function bodies. This keeps
 * the file header-only while letting a build link it with a mock fixture.
 * ------------------------------------------------------------------------ */
#ifdef WFR_IMPLEMENTATION
#ifndef WFR_IMPLEMENTATION_DEFINED
#define WFR_IMPLEMENTATION_DEFINED 1

static int wfr_validate_request(const wfr_front_rgb_request *request)
{
    size_t stride;
    size_t need;

    if (request == NULL) {
        return WFR_ERR_BAD_ARGUMENT;
    }
    if (request->get_integerv == NULL || request->read_buffer == NULL ||
        request->pixel_storei == NULL || request->read_pixels == NULL) {
        return WFR_ERR_BAD_ARGUMENT;
    }
    /* Reject non-positive sizes before comparing against the cap, so a
     * negative width cannot slip through as "not above the cap". */
    if (request->width <= 0 || request->height <= 0) {
        return WFR_ERR_BAD_DIMENSIONS;
    }
    if (request->width > WFR_MAX_WIDTH || request->height > WFR_MAX_HEIGHT) {
        return WFR_ERR_BAD_DIMENSIONS;
    }
    if (request->pixels == NULL) {
        return WFR_ERR_BAD_ARGUMENT;
    }
    stride = (size_t)request->width * (size_t)WFR_BYTES_PER_PIXEL;
    need = stride * (size_t)request->height;
    if (request->pixels_capacity_bytes < need) {
        return WFR_ERR_CAPACITY;
    }
    return WFR_OK;
}

int wfr_read_front_rgb(const wfr_front_rgb_request *request)
{
    /* An ignored query must not look like an unbound buffer or zero skip. */
    wfr_glint read_buffer = -1;
    wfr_glint pack_alignment = -1;
    wfr_glint row_length = -1;
    wfr_glint skip_rows = -1;
    wfr_glint skip_pixels = -1;
    wfr_glint pack_pbo = -1;
    wfr_glint read_fbo = -1;
    wfr_glint selected = -1;
    int status;

    status = wfr_validate_request(request);
    if (status != WFR_OK) {
        return status;
    }

    /* Phase 1: inspect state without changing any of it. */
    request->get_integerv(WFR_GL_READ_BUFFER, &read_buffer);
    request->get_integerv(WFR_GL_PACK_ALIGNMENT, &pack_alignment);
    request->get_integerv(WFR_GL_PACK_ROW_LENGTH, &row_length);
    request->get_integerv(WFR_GL_PACK_SKIP_ROWS, &skip_rows);
    request->get_integerv(WFR_GL_PACK_SKIP_PIXELS, &skip_pixels);
    request->get_integerv(WFR_GL_PIXEL_PACK_BUFFER_BINDING, &pack_pbo);
    request->get_integerv(WFR_GL_READ_FRAMEBUFFER_BINDING, &read_fbo);

    /* Refuse before mutating anything if the result would not be tightly
     * packed client memory for a 2D RGB8 read. The pack PBO is checked first
     * because it is the most dangerous: if one is bound, the data argument
     * would be treated as an offset. */
    if (pack_pbo != 0) {
        return WFR_ERR_UNSAFE_PACK_STATE;
    }
    if (row_length != 0 || skip_rows != 0 || skip_pixels != 0) {
        return WFR_ERR_UNSAFE_PACK_STATE;
    }
    if (read_fbo != 0) {
        return WFR_ERR_UNSAFE_READ_FBO;
    }
    /* GL only permits alignment 1, 2, 4, or 8. Anything else means the query
     * returned a value the helper cannot trust it can restore. */
    if (read_buffer < 0 || (pack_alignment != 1 && pack_alignment != 2 &&
        pack_alignment != 4 && pack_alignment != 8)) {
        return WFR_ERR_UNEXPECTED;
    }

    /* Phase 2: select GL_FRONT and verify it took. If it did not, put back the
     * original read buffer (always, since the call may have partially
     * changed it) and the alignment only if it had already been changed
     * (it has not here) before reporting. */
    request->read_buffer(WFR_GL_FRONT);
    request->get_integerv(WFR_GL_READ_BUFFER, &selected);
    if (selected != WFR_GL_FRONT) {
        request->read_buffer((wfr_glenum)read_buffer);
        return WFR_ERR_READ_BUFFER_SELECT;
    }

    /* Phase 3: set the alignment the read needs. */
    if (pack_alignment != 1) {
        wfr_glint confirmed_alignment = -1;
        request->pixel_storei(WFR_GL_PACK_ALIGNMENT, 1);
        request->get_integerv(WFR_GL_PACK_ALIGNMENT, &confirmed_alignment);
        if (confirmed_alignment != 1) {
            request->pixel_storei(WFR_GL_PACK_ALIGNMENT, pack_alignment);
            request->read_buffer((wfr_glenum)read_buffer);
            return WFR_ERR_UNEXPECTED;
        }
    }

    /* Phase 4: exactly one read into the caller's buffer. */
    request->read_pixels(0, 0, request->width, request->height,
                         WFR_GL_RGB, WFR_GL_UNSIGNED_BYTE, request->pixels);

    /* Phase 5: restore both pieces, alignment first. */
    if (pack_alignment != 1) {
        request->pixel_storei(WFR_GL_PACK_ALIGNMENT, pack_alignment);
    }
    request->read_buffer((wfr_glenum)read_buffer);

    /* Calls executed under the stated preconditions. This does not mean GL
     * wrote bytes or that the root became visible. */
    return WFR_OK;
}

#endif /* WFR_IMPLEMENTATION_DEFINED */
#endif /* WFR_IMPLEMENTATION */
