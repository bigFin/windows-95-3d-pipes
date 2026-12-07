/*
 * x11_sample_capture.c -- bounded, sampled root-window capture from a local
 * X11 display, written as raw top-down RGB8 frames plus a CSV timing table.
 *
 * What it does, in order:
 *   1. Parses its own arguments. The display must be named explicitly and must
 *      be a local unix-socket display (":N" or "unix:N"); $DISPLAY is never
 *      used, and host, TCP, and IPv6 forms are rejected. The caller also
 *      states the expected root width and height, and the run refuses to start
 *      unless the root window is exactly that size.
 *   2. Opens the display with Xlib, reads one full-size probe, and checks
 *      that its visual is TrueColor at depth 24 or 32 with gap-free red, green
 *      and blue masks. A PseudoColor, DirectColor, or 16-bit visual is
 *      rejected, because the documented RGB8 conversion below is only defined
 *      for TrueColor.
 *   3. Computes the mapping once from the visual's masks and byte order. For
 *      each channel it locates the mask's low bit, counts its contiguous
 *      width, and requires that width to divide 8, so a left shift of 8/width
 *      is exact (5 bits x8, 6 bits x4, 8 bits x1). Each pixel is then read as
 *      a word of ceil(bits_per_pixel/8) bytes in XImage::byte_order, which is
 *      exactly how XGetPixel() reads the same bytes, so the mask arithmetic
 *      works unchanged for 24- and 32-bit storage; the server reports masks
 *      in that same packed order (for example 0x00ff0000,
 *      0x0000ff00, 0x000000ff on a 24-bit depth, 32-bpp LSB-first server).
 *   4. Samples on a fixed cadence of whole nanoseconds. Each tick brackets one
 *      synchronous XGetImage of the root between two clock_gettime calls on
 *      CLOCK_MONOTONIC, maps the image to top-down RGB8, and appends one CSV
 *      row "frame_index,start_ns,end_ns". Rows are in increasing index order
 *      and each start/end pair is produced by the same process, so a start is
 *      never earlier than the previous end.
 *   5. Never catches up. If time spent sampling has already passed the next
 *      deadline, the overdue tick is dropped and the schedule jumps to the
 *      first deadline that is still in the future. Every frame on disk came
 *      from a real XGetImage; no frame is repeated to fill a gap.
 *   6. Stops at the first of a frame limit or a duration limit. The duration
 *      is measured from just before the first sample.
 *
 * Outputs are opened with O_CREAT|O_EXCL, so an existing path is an error and
 * neither file is reused or appended to:
 *   RAW   exactly frames * width * height * 3 bytes. Pixels are row-major with
 *         the top-left pixel first; each pixel is R, G, B in that order.
 *   CSV   header "frame_index,start_ns,end_ns", then one row per frame. Times
 *         are CLOCK_MONOTONIC nanoseconds, not wall-clock time.
 *
 * A source row stride larger than width * ceil(bits_per_pixel/8) is handled by
 * reading with the image's own bytes_per_line; the row map uses that stride.
 *
 * Exit codes: 0 = every requested frame captured within the duration;
 * 1 = argument, display, or visual validation failed, or an output path
 * already exists; 2 = an Xlib or output I/O failure; 3 = the duration limit
 * ended the run before the requested frame count.
 *
 * Build on Linux with standard Xlib:
 *   cc -O2 -Wall -Wextra -o x11_sample_capture tools/x11_sample_capture.c -lX11
 * (On a pkg-config system, use `pkg-config --cflags --libs x11` instead of
 * -lX11 if the headers live outside the default include path.)
 *
 * This program only reads the root window. It does not draw, does not create
 * or destroy windows, and does not start or stop an X server.
 */

#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include <X11/Xlib.h>
#include <X11/Xutil.h>

#define EXIT_OK 0
#define EXIT_USAGE 1
#define EXIT_RUNTIME 2
#define EXIT_INCOMPLETE 3

#define NS_PER_SEC ((uint64_t)1000000000ull)
#define MAX_FRAMES 1000000ull
#define MAX_SOURCE_DIM 100000ull
#define MAX_DURATION_NS (12ull * 60ull * NS_PER_SEC)
#define DEFAULT_INTERVAL_NS 33333333ull    /* 33 333 333 ns, about 30 Hz */
#define DEFAULT_FRAMES 30ull
#define DEFAULT_DURATION_NS NS_PER_SEC

struct channel {
    uint32_t mask;
    int shift;    /* low bit index of the mask within the pixel word */
    int width;    /* count of contiguous significant bits */
    int left;     /* left shift that expands width bits to a full byte */
};

struct plan {
    int depth;
    int bytes_per_pixel;    /* ceil(bits_per_pixel / 8): 3 or 4 */
    int bytes_per_line;     /* probe row stride, checked on every image */
    int bits_per_pixel;     /* XImage::bits_per_pixel, a multiple of 8 */
    int lsb_first;          /* XImage byte_order == LSBFirst */
    unsigned long width;    /* image width the plan was derived from */
    unsigned long height;   /* image height the plan was derived from */
    struct channel red, green, blue;
};

/*
 * Parse a positive decimal integer that must be consumed whole. A leading zero
 * is accepted; a sign, space, suffix, or empty string is rejected.
 */
static int parse_ull(const char *text, unsigned long long max,
                     unsigned long long *out)
{
    char *end = NULL;
    unsigned long long value;

    if (text == NULL || *text < '0' || *text > '9')
        return -1;
    errno = 0;
    value = strtoull(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0' || value == 0 || value > max)
        return -1;
    *out = value;
    return 0;
}

/*
 * Parse a positive decimal number of seconds with at most nine fractional
 * digits into exact nanoseconds. No floating point is involved, so the
 * schedule is reproducible.
 */
static int parse_seconds_ns(const char *text, uint64_t max_ns, uint64_t *out)
{
    const char *dot;
    unsigned long long whole = 0, frac = 0;
    int frac_digits = 0;
    size_t digits;

    if (text == NULL || *text < '0' || *text > '9')
        return -1;
    dot = strchr(text, '.');
    digits = (dot == NULL) ? strlen(text) : (size_t)(dot - text);
    if (digits == 0 || digits > 15)
        return -1;
    for (size_t i = 0; i < digits; ++i) {
        if (text[i] < '0' || text[i] > '9')
            return -1;
        whole = whole * 10u + (unsigned long long)(text[i] - '0');
        if (whole > max_ns / NS_PER_SEC)
            return -1;
    }
    if (dot != NULL) {
        for (const char *p = dot + 1; *p != '\0'; ++p) {
            if (*p < '0' || *p > '9' || frac_digits >= 9)
                return -1;
            frac = frac * 10u + (unsigned long long)(*p - '0');
            ++frac_digits;
        }
        if (frac_digits == 0)
            return -1;
        /* A fraction digit means 10^-1 second = 10^8 ns, so nine digits
         * fill the nanosecond field; pad the rest with zeros. */
        while (frac_digits < 9) {
            frac *= 10u;
            ++frac_digits;
        }
    }
    if (whole * NS_PER_SEC + frac == 0 ||
        whole * NS_PER_SEC + frac > max_ns)
        return -1;
    *out = whole * NS_PER_SEC + frac;
    return 0;
}

/* Milliseconds with at most three fractional digits, converted exactly. */
static int parse_millis_ns(const char *text, uint64_t *out)
{
    const char *dot;
    unsigned long long whole = 0, frac = 0;
    int frac_digits = 0;
    size_t digits;

    if (text == NULL || *text < '0' || *text > '9')
        return -1;
    dot = strchr(text, '.');
    digits = (dot == NULL) ? strlen(text) : (size_t)(dot - text);
    if (digits == 0 || digits > 9)
        return -1;
    for (size_t i = 0; i < digits; ++i) {
        if (text[i] < '0' || text[i] > '9')
            return -1;
        whole = whole * 10u + (unsigned long long)(text[i] - '0');
        if (whole > 1000)
            return -1;
    }
    if (dot != NULL) {
        for (const char *p = dot + 1; *p != '\0'; ++p) {
            if (*p < '0' || *p > '9' || frac_digits >= 3)
                return -1;
            frac = frac * 10u + (unsigned long long)(*p - '0');
            ++frac_digits;
        }
        if (frac_digits == 0)
            return -1;
        while (frac_digits < 3) {
            frac *= 10u;
            ++frac_digits;
        }
    }
    *out = whole * 1000000ull + frac * 1000ull;
    return (*out == 0) ? -1 : 0;
}

/*
 * Accept only ":N" and "unix:N" with a decimal N. Everything else, including
 * "localhost:0", "host:0", "[::1]:0", a bare ":0.0" screen suffix, and an
 * empty $DISPLAY substitute, is rejected: this tool samples the server it was
 * told to sample and nothing else.
 */
static int local_display_name(const char *name)
{
    unsigned long long number;

    if (name == NULL)
        return -1;
    if (name[0] == ':')
        return parse_ull(name + 1, INT_MAX, &number);
    if (strncmp(name, "unix:", 5) == 0)
        return parse_ull(name + 5, INT_MAX, &number);
    return -1;
}

static int channel_from_mask(uint32_t mask, struct channel *channel)
{
    int shift = 0, width = 0;

    if (mask == 0)
        return -1;
    while (((mask >> shift) & 1u) == 0) {
        if (shift >= 32)
            return -1;
        ++shift;
    }
    while (width < 32 && ((mask >> (shift + width)) & 1u) != 0)
        ++width;
    if (width == 0 || width > 8 || 8 % width != 0)
        return -1;
    /* The entire mask must be that one run; a second run is not contiguous. */
    if ((mask >> shift) != ((1u << width) - 1u))
        return -1;
    channel->mask = mask;
    channel->shift = shift;
    channel->width = width;
    channel->left = 8 - width;
    return 0;
}

static int plan_from_probe(const XImage *image, struct plan *plan)
{
    memset(plan, 0, sizeof(*plan));
    if (image->depth != 24 && image->depth != 32)
        return -1;
    /* Packed 24 or 32 bits per pixel only; 8 bpp stays as it is. */
    if (image->bits_per_pixel != 24 && image->bits_per_pixel != 32)
        return -1;
    /* Xlib picks the client-side format from the requested width and height,
     * and that choice can change bits per pixel (a depth-24 server sends
     * 32-bit pixels for wide requests and 24-bit for narrow ones). A plan only
     * describes the image it was made from, so record the size and require
     * every sampled image to match it, not just its depth and masks. */
    plan->width = image->width;
    plan->height = image->height;
    plan->depth = image->depth;
    plan->bits_per_pixel = image->bits_per_pixel;
    plan->lsb_first = (image->byte_order == LSBFirst) ? 1 : 0;
    plan->bytes_per_pixel = (image->bits_per_pixel + 7) / 8;
    plan->bytes_per_line = image->bytes_per_line;
    if (channel_from_mask((uint32_t)image->red_mask, &plan->red) != 0 ||
        channel_from_mask((uint32_t)image->green_mask, &plan->green) != 0 ||
        channel_from_mask((uint32_t)image->blue_mask, &plan->blue) != 0)
        return -1;
    if ((plan->red.mask & plan->green.mask) != 0 ||
        (plan->red.mask & plan->blue.mask) != 0 ||
        (plan->green.mask & plan->blue.mask) != 0)
        return -1;
    return 0;
}

static uint8_t channel_to_byte(uint32_t value, const struct channel *channel)
{
    uint32_t extracted = (value & channel->mask) >> channel->shift;
    return (uint8_t)(extracted << channel->left);
}

/*
 * Map one full image to top-down RGB8. The source row stride is
 * XImage::bytes_per_line (bytes); pixels within a row sit at consecutive
 * multiples of bytes_per_pixel. Each pixel is read as a word with the most
 * significant byte of the packed value landing in the mask's top position, so
 * the mask test works whether the server is LSB-first or MSB-first.
 */
static int map_image(const struct plan *plan, const XImage *image,
                     unsigned long width, unsigned long height,
                     unsigned char *rgb)
{
    int nbytes = plan->bytes_per_pixel;

    if (width == 0 || height == 0)
        return -1;
    /* Never read outside the image the caller checked: the plan and this
     * image have the same width, height, stride, and pixel bytes. */
    if (plan->width != width || plan->height != height ||
        image->width < 0 || image->height < 0 ||
        (unsigned long)image->width != width ||
        (unsigned long)image->height != height ||
        image->bytes_per_line < (int)(width * (unsigned long)nbytes))
        return -1;
    for (unsigned long y = 0; y < height; ++y) {
        const unsigned char *row = (const unsigned char *)image->data +
                                   (size_t)y * (size_t)image->bytes_per_line;
        for (unsigned long x = 0; x < width; ++x) {
            const unsigned char *src = row + (size_t)x * (size_t)nbytes;
            uint32_t pixel = 0;

            for (int b = 0; b < nbytes; ++b) {
                /* LSBFirst: byte 0 holds the value's low byte. MSBFirst:
                 * byte 0 holds the value's high byte. */
                int significant = plan->lsb_first ? 8 * b
                                                  : 8 * nbytes - 8 * (b + 1);
                pixel |= (uint32_t)((unsigned char)src[b]) << significant;
            }
            *rgb++ = channel_to_byte(pixel, &plan->red);
            *rgb++ = channel_to_byte(pixel, &plan->green);
            *rgb++ = channel_to_byte(pixel, &plan->blue);
        }
    }
    return 0;
}

static int write_all(int fd, const void *buffer, size_t length)
{
    const unsigned char *data = buffer;
    size_t done = 0;

    while (done < length) {
        ssize_t written = write(fd, data + done, length - done);
        if (written < 0) {
            if (errno == EINTR)
                continue;
            return -1;
        }
        done += (size_t)written;
    }
    return 0;
}

static uint64_t now_ns(void)
{
    struct timespec ts;

    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        fprintf(stderr, "ERROR clock_gettime(CLOCK_MONOTONIC): %s\n",
                strerror(errno));
        exit(EXIT_RUNTIME);
    }
    return (uint64_t)ts.tv_sec * NS_PER_SEC + (uint64_t)ts.tv_nsec;
}

/* Sleep until `target` on CLOCK_MONOTONIC. A late wake is returned late. */
static void sleep_until(uint64_t target)
{
    struct timespec ts;

    ts.tv_sec = (time_t)(target / NS_PER_SEC);
    ts.tv_nsec = (long)(target % NS_PER_SEC);
    while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR)
        ;
}

/*
 * Request the whole root at its natural size. Xlib picks the client-side
 * image format for this request; the probe plan records it and the sampling
 * loop uses this same call, so the format cannot vary between frames.
 */
static XImage *fetch_root(Display *display, Window root, unsigned int width,
                          unsigned int height)
{
    return XGetImage(display, root, 0, 0, width, height, AllPlanes, ZPixmap);
}

static void usage(FILE *out)
{
    fprintf(out,
        "usage: x11_sample_capture --display :N --width W --height H\n"
        "                          --raw PATH --csv PATH\n"
        "                          [--frames N] [--seconds S]\n"
        "                          [--interval-ms M]\n"
        "\n"
        "  --display D     explicit local display, \":N\" or \"unix:N\"\n"
        "  --width W       expected root width in pixels; must match\n"
        "  --height H      expected root height in pixels; must match\n"
        "  --raw PATH      new file for raw top-down RGB8 frames\n"
        "  --csv PATH      new file for frame_index,start_ns,end_ns rows\n"
        "  --frames N      stop after N frames (default 30, max 1000000)\n"
        "  --seconds S     stop after S sampling seconds (default 1.0)\n"
        "  --interval-ms M sampling period in ms (default 33.333)\n"
        "  --help          show this message\n"
        "\n"
        "The run ends at whichever of the frame or duration limit is reached\n"
        "first, so giving both bounds an inconsistent pair. Exit codes: 0 all\n"
        "frames captured; 1 invalid arguments or display; 2 Xlib or I/O\n"
        "failure; 3 duration limit ended the run early.\n");
}

int main(int argc, char **argv)
{
    const char *display_name = NULL, *raw_path = NULL, *csv_path = NULL;
    unsigned long long width = 0, height = 0, frames_wanted = DEFAULT_FRAMES;
    uint64_t duration_ns = DEFAULT_DURATION_NS, interval_ns = DEFAULT_INTERVAL_NS;
    int frames_given = 0, seconds_given = 0;
    int exit_code = EXIT_RUNTIME;
    Display *display = NULL;
    XImage *probe = NULL;
    int screen, raw_fd = -1, csv_fd = -1;
    Window root, geom_root = 0;
    int gx = 0, gy = 0;
    unsigned int root_w = 0, root_h = 0, border = 0, depth = 0;
    struct plan plan;
    unsigned char *mapped = NULL;
    size_t frame_bytes;
    uint64_t origin = 0, next = 0, taken = 0, skipped = 0;

    for (int i = 1; i < argc; ++i) {
        char option[64];
        const char *original = argv[i];
        const char *value;
        const char *equal;

        if (strcmp(original, "--help") == 0 || strcmp(original, "-h") == 0) {
            usage(stdout);
            return EXIT_OK;
        }
        equal = strchr(original, '=');
        if (equal != NULL) {
            size_t length = (size_t)(equal - original);
            if (length == 0 || length >= sizeof(option)) {
                fprintf(stderr, "ERROR unknown argument: %s\n", original);
                return EXIT_USAGE;
            }
            memcpy(option, original, length);
            option[length] = '\0';
            value = equal + 1;
        } else {
            size_t length = strlen(original);
            if (length >= sizeof(option)) {
                fprintf(stderr, "ERROR unknown argument: %s\n", original);
                return EXIT_USAGE;
            }
            memcpy(option, original, length + 1u);
            if (i + 1 >= argc) {
                fprintf(stderr, "ERROR %s needs a value\n", option);
                return EXIT_USAGE;
            }
            value = argv[++i];
        }
        if (value[0] == '\0') {
            fprintf(stderr, "ERROR %s needs a non-empty value\n", option);
            return EXIT_USAGE;
        }

        if (strcmp(option, "--display") == 0) {
            display_name = value;
        } else if (strcmp(option, "--width") == 0) {
            if (parse_ull(value, MAX_SOURCE_DIM, &width) != 0) {
                fprintf(stderr, "ERROR --width must be 1..%llu\n",
                        (unsigned long long)MAX_SOURCE_DIM);
                return EXIT_USAGE;
            }
        } else if (strcmp(option, "--height") == 0) {
            if (parse_ull(value, MAX_SOURCE_DIM, &height) != 0) {
                fprintf(stderr, "ERROR --height must be 1..%llu\n",
                        (unsigned long long)MAX_SOURCE_DIM);
                return EXIT_USAGE;
            }
        } else if (strcmp(option, "--raw") == 0) {
            raw_path = value;
        } else if (strcmp(option, "--csv") == 0) {
            csv_path = value;
        } else if (strcmp(option, "--frames") == 0) {
            if (parse_ull(value, MAX_FRAMES, &frames_wanted) != 0) {
                fprintf(stderr, "ERROR --frames must be 1..%llu\n",
                        (unsigned long long)MAX_FRAMES);
                return EXIT_USAGE;
            }
            frames_given = 1;
        } else if (strcmp(option, "--seconds") == 0) {
            if (parse_seconds_ns(value, MAX_DURATION_NS, &duration_ns) != 0) {
                fprintf(stderr,
                        "ERROR --seconds must be positive, up to %llu, with "
                        "at most nine decimal places\n",
                        (unsigned long long)(MAX_DURATION_NS / NS_PER_SEC));
                return EXIT_USAGE;
            }
            seconds_given = 1;
        } else if (strcmp(option, "--interval-ms") == 0) {
            if (parse_millis_ns(value, &interval_ns) != 0) {
                fprintf(stderr,
                        "ERROR --interval-ms must be positive, below 1000, "
                        "with at most three decimal places\n");
                return EXIT_USAGE;
            }
        } else {
            fprintf(stderr, "ERROR unknown argument: %s\n", original);
            usage(stderr);
            return EXIT_USAGE;
        }
    }

    if (display_name == NULL || raw_path == NULL || csv_path == NULL ||
        width == 0 || height == 0) {
        fprintf(stderr, "ERROR --display, --width, --height, --raw, and --csv "
                        "are required\n");
        usage(stderr);
        return EXIT_USAGE;
    }
    if (local_display_name(display_name) != 0) {
        fprintf(stderr,
                "ERROR --display must be an explicit local display (\":N\" or "
                "\"unix:N\"); refusing %s\n",
                display_name);
        return EXIT_USAGE;
    }
    if (strcmp(raw_path, csv_path) == 0) {
        fprintf(stderr, "ERROR --raw and --csv must be different paths\n");
        return EXIT_USAGE;
    }
    if (!frames_given && !seconds_given) {
        /* No limit given: the documented defaults apply. */
        frames_wanted = DEFAULT_FRAMES;
        duration_ns = DEFAULT_DURATION_NS;
    }
    if (frames_given && !seconds_given)
        duration_ns = 0;   /* only the frame limit applies */
    if (!frames_given && seconds_given) {
        /* Only the duration limit applies. The densest schedule that can
         * finish inside it has ceil(duration / interval) ticks, so cap the
         * frame count there instead of letting the duration overrun. */
        frames_wanted = (duration_ns + interval_ns - 1u) / interval_ns;
        if (frames_wanted > MAX_FRAMES)
            frames_wanted = MAX_FRAMES;
    }

    display = XOpenDisplay(display_name);
    if (display == NULL) {
        fprintf(stderr, "ERROR cannot open X display %s\n", display_name);
        return EXIT_USAGE;
    }
    screen = DefaultScreen(display);
    root = RootWindow(display, screen);
    if (!XGetGeometry(display, root, &geom_root, &gx, &gy, &root_w, &root_h,
                      &border, &depth)) {
        fprintf(stderr, "ERROR cannot query root window geometry\n");
        goto done;
    }
    if ((unsigned long long)root_w != width ||
        (unsigned long long)root_h != height) {
        fprintf(stderr, "ERROR root is %ux%u but %llux%llu was requested\n",
                root_w, root_h, width, height);
        exit_code = EXIT_USAGE;
        goto done;
    }
    /* Probe at the exact size the sampling loop requests, so the plan it
     * yields describes every later image (and never trusts a format that
     * scale-dependent requests would invalidate). */
    probe = fetch_root(display, root, width, height);
    if (probe == NULL) {
        fprintf(stderr, "ERROR cannot probe the root window image\n");
        goto done;
    }
    if (DefaultVisual(display, screen)->class != TrueColor ||
        plan_from_probe(probe, &plan) != 0) {
        fprintf(stderr,
                "ERROR unsupported visual: depth %d, class %d (need TrueColor, "
                "depth 24 or 32, with contiguous non-overlapping channel "
                "masks)\n",
                probe->depth,
                DefaultVisual(display, screen)->class);
        exit_code = EXIT_USAGE;
        goto done;
    }
    if (height > SIZE_MAX / 3u / (size_t)width) {
        fprintf(stderr, "ERROR frame size overflows size_t\n");
        goto done;
    }
    frame_bytes = (size_t)width * (size_t)height * 3u;
    mapped = malloc(frame_bytes);
    if (mapped == NULL) {
        fprintf(stderr, "ERROR cannot allocate %zu bytes for one frame\n",
                frame_bytes);
        goto done;
    }

    raw_fd = open(raw_path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (raw_fd < 0) {
        fprintf(stderr, "ERROR cannot create %s: %s\n", raw_path,
                strerror(errno));
        exit_code = (errno == EEXIST) ? EXIT_USAGE : EXIT_RUNTIME;
        goto done;
    }
    csv_fd = open(csv_path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (csv_fd < 0) {
        fprintf(stderr, "ERROR cannot create %s: %s\n", csv_path,
                strerror(errno));
        exit_code = (errno == EEXIST) ? EXIT_USAGE : EXIT_RUNTIME;
        goto done;
    }
    {
        static const char header[] = "frame_index,start_ns,end_ns\n";
        if (write_all(csv_fd, header, sizeof(header) - 1u) != 0) {
            fprintf(stderr, "ERROR writing %s: %s\n", csv_path,
                    strerror(errno));
            goto done;
        }
    }

    /* The probe only established the format. Frame 0 is itself a timed,
     * bracketed capture, so every CSV row describes a real XGetImage. */
    XDestroyImage(probe);
    probe = NULL;

    origin = now_ns();
    next = origin;
    for (;;) {
        uint64_t start, end;
        XImage *image;

        if (taken >= frames_wanted)
            break;
        if (duration_ns != 0 && next - origin >= duration_ns)
            break;

        sleep_until(next);
        start = now_ns();
        if (duration_ns != 0 && start - origin >= duration_ns)
            break;
        image = fetch_root(display, root, width, height);
        end = now_ns();
        if (image == NULL) {
            fprintf(stderr, "ERROR XGetImage failed at frame %llu\n",
                    (unsigned long long)taken);
            goto done;
        }
        if (image->depth != plan.depth ||
            image->bits_per_pixel != plan.bits_per_pixel ||
            (image->byte_order == LSBFirst) != plan.lsb_first ||
            image->bytes_per_line < (int)(root_w * plan.bytes_per_pixel)) {
            fprintf(stderr,
                    "ERROR image shape changed mid-run: probe depth %d bpp %d "
                    "%s stride %d, now depth %d bpp %d %s stride %d\n",
                    plan.depth, plan.bits_per_pixel,
                    plan.lsb_first ? "LSBFirst" : "MSBFirst",
                    plan.bytes_per_line,
                    image->depth, image->bits_per_pixel,
                    (image->byte_order == LSBFirst) ? "LSBFirst" : "MSBFirst",
                    image->bytes_per_line);
            XDestroyImage(image);
            goto done;
        }
        if (map_image(&plan, image, root_w, root_h, mapped) != 0) {
            fprintf(stderr, "ERROR image mapping failed\n");
            XDestroyImage(image);
            goto done;
        }
        XDestroyImage(image);

        if (write_all(raw_fd, mapped, frame_bytes) != 0) {
            fprintf(stderr, "ERROR writing %s: %s\n", raw_path,
                    strerror(errno));
            goto done;
        }
        {
            char row[96];
            int length = snprintf(row, sizeof(row), "%llu,%llu,%llu\n",
                                  (unsigned long long)taken,
                                  (unsigned long long)start,
                                  (unsigned long long)end);
            if (length <= 0 || (size_t)length >= sizeof(row) ||
                write_all(csv_fd, row, (size_t)length) != 0) {
                fprintf(stderr, "ERROR writing %s: %s\n", csv_path,
                        strerror(errno));
                goto done;
            }
        }
        ++taken;

        if (taken >= frames_wanted)
            break;
        if (duration_ns != 0 && next - origin >= duration_ns)
            break;

        /* The next tick is one period after this one started. If that tick
         * already lies in the past either way, drop overdue ticks instead of
         * firing them back-to-back; each tick that does run samples once. */
        {
            uint64_t deadline = next + interval_ns;
            uint64_t soonest = now_ns() + interval_ns / 4u + 1u;
            if (deadline <= soonest) {
                uint64_t missed = (soonest - deadline) / interval_ns + 1u;
                deadline += missed * interval_ns;
                skipped += missed;
            }
            next = deadline;
        }
    }

    if (close(raw_fd) != 0) {
        raw_fd = -1;
        fprintf(stderr, "ERROR closing %s: %s\n", raw_path, strerror(errno));
        goto done;
    }
    raw_fd = -1;
    if (close(csv_fd) != 0) {
        csv_fd = -1;
        fprintf(stderr, "ERROR closing %s: %s\n", csv_path, strerror(errno));
        goto done;
    }
    csv_fd = -1;

    printf("CAPTURE display=%s width=%llu height=%llu depth=%d frames=%llu "
           "requested=%llu skipped=%llu interval_ns=%llu elapsed_ns=%llu\n",
           display_name, width, height, plan.depth,
           (unsigned long long)taken, (unsigned long long)frames_wanted,
           (unsigned long long)skipped, (unsigned long long)interval_ns,
           (unsigned long long)(now_ns() - origin));
    fflush(stdout);
    if (taken == frames_wanted) {
        exit_code = EXIT_OK;
    } else {
        fprintf(stderr,
                "ERROR stopped after %llu of %llu requested frames once the "
                "duration limit of %llu ns was reached\n",
                (unsigned long long)taken,
                (unsigned long long)frames_wanted,
                (unsigned long long)duration_ns);
        exit_code = EXIT_INCOMPLETE;
    }

done:
    if (probe != NULL)
        XDestroyImage(probe);
    if (display != NULL)
        XCloseDisplay(display);
    free(mapped);
    if (raw_fd >= 0)
        close(raw_fd);
    if (csv_fd >= 0)
        close(csv_fd);
    return exit_code;
}
