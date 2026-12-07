# SPDX-License-Identifier: GPL-3.0-only
"""End-to-end dense replay coverage through the independent camera and renderer.

These tests connect the independent replay toolchain rather than testing one
module in isolation. Hand-built replay events go through the shared input stage
(``fidelity.replay``), the replay draw stage (``render_replay.draws_at``), the
camera projection (:func:`fidelity.camera.projection_matrix`), and the
fixed-function offscreen renderer (:func:`fidelity.offscreen.render`). The only
inputs are synthetic events created in this file; nothing reads traces,
captures, or the ``out/`` directory.

The suite answers four questions the fidelity work depends on:

1. A dense replay renders the same bytes twice at the native 640x480 size.
2. Geometry placed in each image quadrant reaches that quadrant.
3. A clear event blanks the frame, and a later piece renders again.
4. Over a hundred zone-balanced visible pieces render deterministically, with
   the result not collapsing to a small patch of the frame.

The fixture uses transverse tubes and shifts the lattice away from symmetric
positions. It tests visibility and depth ordering for this layout, not how
the renderer samples a tube end viewed head-on.

Run (about 20 seconds on the llvmpipe software renderer):

    python3 -m unittest test_fidelity_dense
"""

from __future__ import annotations

import time
import unittest

from fidelity import offscreen
from fidelity.camera import projection_matrix
from fidelity.replay import _validate_events
from render_replay import draws_at


WIDTH = 640
HEIGHT = 480
FOV_Y = 90.0
NEAR = 1.0
FAR = 250.0

# Camera distance and a small framing shift for the generated scenes. The shift
# is deliberately not a round number so no tube cap or origin lands exactly on a
# camera-axis plane or a pixel centre.
DENSE_DISTANCE = 8.0
FRAMING = (0.013, 0.017, -0.021)

# Per-test wall-clock ceiling. A whole 108-piece frame renders in well under a
# second on llvmpipe and the entire module in about 20 seconds; 120 seconds
# leaves room for a loaded machine without hiding a runaway.
BUDGET_SECONDS = 120.0


def projection():
    return projection_matrix(WIDTH, HEIGHT, FOV_Y, NEAR, FAR)


def setUpModule():
    """Open the shared GL context once per module.

    The renderer caches one process-wide context. Opening it here keeps the
    first render off the cold-start path and lets a missing GL path surface as a
    test skip instead of a failure.
    """
    try:
        offscreen._Session.get()
    except offscreen.NoGLPath:
        pass


def render_or_skip(test, distance, draws, framing=(0.0, 0.0, 0.0)):
    """Render ``draws``, shifting the scene by ``framing`` when it is given."""
    if framing == (0.0, 0.0, 0.0):
        shifted = draws
    else:
        dx, dy, dz = framing
        shifted = [
            ([tuple(((p[0] + dx, p[1] + dy, p[2] + dz), normal) for p, normal in tri)
              for tri in triangles], rgb)
            for triangles, rgb in draws
        ]
    try:
        return offscreen.render(WIDTH, HEIGHT, projection(), distance, shifted)
    except offscreen.NoGLPath as error:
        test.skipTest(f"no offscreen software GL path available: {error}")


def piece(frame, origin, forward, up, rgb, *, radius=0.45, span=1.8,
          shape="straight"):
    return {
        "frame": frame,
        "kind": "piece",
        "shape": shape,
        "origin": list(origin),
        "forward": list(forward),
        "up": list(up),
        "radius": radius,
        "span": span,
        "rgb": list(rgb),
    }


def clear(frame):
    return {"frame": frame, "kind": "clear"}


PALETTE = [
    (0.85, 0.20, 0.15),
    (0.15, 0.55, 0.85),
    (0.20, 0.75, 0.30),
    (0.90, 0.75, 0.15),
    (0.65, 0.25, 0.75),
    (0.15, 0.75, 0.75),
    (0.90, 0.50, 0.20),
    (0.75, 0.75, 0.80),
]


def coverage(rgb, box=None):
    """Count non-black pixels, optionally restricted to a ``(x0, y0, x1, y1)`` box.

    The scan looks at whole pixels. Searching the flat byte string for
    ``b"\\0\\0\\0"`` would also match across pixel boundaries, for example a
    black pixel next to another pixel whose green channel is zero.
    """
    x0, y0, x1, y1 = box or (0, 0, WIDTH, HEIGHT)
    total = 0
    for row in range(y0, y1):
        line = rgb[(row * WIDTH + x0) * 3:(row * WIDTH + x1) * 3]
        total += sum(
            1
            for index in range(0, len(line), 3)
            if line[index] or line[index + 1] or line[index + 2]
        )
    return total


def bounding_box(rgb):
    """Return ``(min_x, max_x, min_y, max_y)`` of non-black pixels, or ``None``."""
    xs: list[int] = []
    ys: list[int] = []
    for row in range(HEIGHT):
        base = row * WIDTH * 3
        for column in range(WIDTH):
            offset = base + column * 3
            if any(rgb[offset:offset + 3]):
                xs.append(column)
                ys.append(row)
    if not xs:
        return None
    return min(xs), max(xs), min(ys), max(ys)


QUADRANT_BOXES = {
    "top-left": (0, 0, WIDTH // 2, HEIGHT // 2),
    "top-right": (WIDTH // 2, 0, WIDTH, HEIGHT // 2),
    "bottom-left": (0, HEIGHT // 2, WIDTH // 2, HEIGHT),
    "bottom-right": (WIDTH // 2, HEIGHT // 2, WIDTH, HEIGHT),
}


def quadrant_counts(rgb):
    """Non-black pixels in the four image quadrants, top-left first."""
    return {name: coverage(rgb, box) for name, box in QUADRANT_BOXES.items()}


def central_region(rgb):
    inset_x, inset_y = WIDTH // 4, HEIGHT // 4
    return coverage(rgb, (inset_x, inset_y, WIDTH - inset_x, HEIGHT - inset_y))


# Depth layers and a lateral lattice for the dense scene. Each layer is 6x6
# pieces; the offset per layer keeps neighbouring tubes from sharing an
# axis-aligned plane.
LAYERS = (0.0, -1.1, -2.2)
LATTICE = (-3, -2, -1, 0, 1, 2)


def zone_moves():
    """Build 108 pieces spread across three depth layers in front of the camera.

    Odd columns travel along world +X, other odd columns along world +Y, so
    both horizontal and vertical tube orientations appear. The two orientations
    are always offset from the camera axes by the lattice spacing, a per-layer
    shift, and the final ``FRAMING`` shift.
    """
    moves = []
    frame = 0
    for layer, depth in enumerate(LAYERS):
        depth_shift = 0.37 * layer
        for xi in LATTICE:
            for yi in LATTICE:
                x = xi * 1.55 + depth_shift
                y = yi * 1.25 - 0.31 * layer
                rgb = PALETTE[(xi - yi + layer) % len(PALETTE)]
                if (xi + yi + layer) % 2 == 0:
                    forward, up = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
                else:
                    forward, up = (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
                moves.append((frame, (x, y, depth), forward, up, rgb))
                frame += 1
    return moves


def ordered_events(moves):
    """Turn ``(frame, origin, forward, up, rgb)`` tuples and clear dicts in.

    Clear dicts pass straight through so a test can splice a clear into the
    middle of a piece list.
    """
    return _validate_events([
        move if isinstance(move, dict)
        else piece(move[0], move[1], move[2], move[3], move[4])
        for move in moves
    ])


def total_frame():
    return max(move[0] for move in zone_moves())


def dense_draws():
    return list(draws_at(ordered_events(zone_moves()), total_frame(), 16, 8))


class DenseCoverageTest(unittest.TestCase):
    """Dense synthetic replays render, cover the frame, and restart cleanly."""

    def test_repeatability_and_quadrant_coverage(self):
        draws = dense_draws()
        self.assertEqual(len(draws), len(LAYERS) * len(LATTICE) ** 2)

        first, renderer = render_or_skip(self, DENSE_DISTANCE, draws, FRAMING)
        second, _ = render_or_skip(self, DENSE_DISTANCE, draws, FRAMING)
        self.assertEqual(len(first), WIDTH * HEIGHT * 3)
        self.assertEqual(first, second, "dense replay rendered different bytes")
        print(f"\nrenderer: {renderer}")

        total = coverage(first)
        self.assertGreater(total, WIDTH * HEIGHT // 20, "scene is mostly blank")
        self.assertLess(total, WIDTH * HEIGHT * 3 // 4, "scene is saturated")
        for name, count in quadrant_counts(first).items():
            self.assertGreater(count, 4_000, f"{name} quadrant is nearly empty")
        self.assertGreater(central_region(first), 20_000,
                           "the centre of the frame is mostly blank")

    def test_each_image_quadrant_is_reachable(self):
        # One short tube per image quadrant, plus one just off centre. The tubes
        # travel upwards, which draws a narrow vertical band in each corner; the
        # centre tube sits a third of a unit right and down of the axis.
        up_tube = ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        events = ordered_events([
            (0, (-6.5, 4.5, -3.0), *up_tube, PALETTE[0]),
            (1, (6.5, 4.5, -3.0), *up_tube, PALETTE[1]),
            (2, (-6.5, -4.5, -3.0), *up_tube, PALETTE[2]),
            (3, (6.5, -4.5, -3.0), *up_tube, PALETTE[3]),
            (4, (0.5, 0.37, -3.0), *up_tube, PALETTE[5]),
        ])
        draws = list(draws_at(events, 4, 16, 8))
        self.assertEqual(len(draws), 5)

        for index, (name, box) in enumerate(QUADRANT_BOXES.items()):
            rgb, _ = render_or_skip(self, DENSE_DISTANCE, [draws[index]], FRAMING)
            total = coverage(rgb)
            box_pixels = coverage(rgb, box)
            self.assertGreater(total, 300, f"{name} tube is not drawn")
            self.assertGreater(box_pixels, total * 9 // 10,
                               f"{name} tube is mostly outside its quadrant")
            left, top, right, bottom = box
            x0, x1, y0, y1 = bounding_box(rgb)
            self.assertTrue(left <= x0 <= x1 < right,
                            f"{name} tube's pixels are outside the quadrant boxes")
            self.assertTrue(top <= y0 <= y1 < bottom,
                            f"{name} tube's rows are outside the quadrant boxes")

        centre, _ = render_or_skip(self, DENSE_DISTANCE, [draws[4]], FRAMING)
        self.assertGreater(coverage(centre), 150, "middle tube is not drawn")
        self.assertEqual(coverage(centre), central_region(centre),
                         "the middle tube is not in the frame centre")

        together, _ = render_or_skip(self, DENSE_DISTANCE, draws, FRAMING)
        counts = quadrant_counts(together)
        self.assertEqual(set(counts), set(QUADRANT_BOXES))
        for name, count in counts.items():
            self.assertGreater(count, 100, f"{name} quadrant is empty")
        # The four corner tubes and the centre tube must all survive together.
        self.assertGreater(coverage(together), sum(
            coverage(render_or_skip(self, DENSE_DISTANCE, [draw], FRAMING)[0])
            for draw in draws
        ) * 4 // 5, "rendering the tubes together lost most of them")

    def test_clear_blanks_frame_then_restart_renders(self):
        events = ordered_events([
            (0, (-1.5, 0.0, -2.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), PALETTE[0]),
            (1, (1.5, 0.5, -2.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), PALETTE[1]),
            clear(2),
            (3, (-0.5, 0.25, -3.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), PALETTE[2]),
            (4, (2.0, -1.0, -3.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), PALETTE[3]),
        ])

        before, _ = render_or_skip(
            self, DENSE_DISTANCE, list(draws_at(events, 1, 16, 8)), FRAMING)
        self.assertGreater(coverage(before), 1_000, "two-piece frame is blank")

        blanked, _ = render_or_skip(
            self, DENSE_DISTANCE, list(draws_at(events, 2, 16, 8)), FRAMING)
        self.assertEqual(coverage(blanked), 0, "frame after clear is not black")
        self.assertEqual(blanked, b"\0" * (WIDTH * HEIGHT * 3))

        after, _ = render_or_skip(
            self, DENSE_DISTANCE, list(draws_at(events, 3, 16, 8)), FRAMING)
        self.assertEqual(len(list(draws_at(events, 3, 16, 8))), 1)
        self.assertGreater(coverage(after), 300, "restart did not render")

        later, _ = render_or_skip(
            self, DENSE_DISTANCE, list(draws_at(events, 4, 16, 8)), FRAMING)
        self.assertGreater(coverage(later), coverage(after),
                           "second restart piece added nothing")

    def test_restart_frame_differs_from_preclear(self):
        # A restart must not resurrect the cleared geometry, so the frame after
        # the clear cannot be identical to the frame before it.
        events = ordered_events([
            (0, (-2.0, 1.0, -2.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), PALETTE[0]),
            (1, (2.0, -1.0, -2.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), PALETTE[4]),
            clear(2),
            (3, (-0.5, 0.25, -3.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), PALETTE[6]),
        ])
        pre, _ = render_or_skip(
            self, 10.0, list(draws_at(events, 1, 16, 8)), FRAMING)
        post, _ = render_or_skip(
            self, 10.0, list(draws_at(events, 3, 16, 8)), FRAMING)
        self.assertGreater(coverage(pre), 800, "pre-clear frame is blank")
        self.assertGreater(coverage(post), 200, "post-clear frame is blank")
        self.assertNotEqual(pre, post)


class DenseOrderingTest(unittest.TestCase):
    """Over a hundred visible pieces render deterministically under load."""

    def test_pieces_are_deterministic_and_visible(self):
        started = time.perf_counter()
        draws = dense_draws()
        self.assertGreaterEqual(len(draws), 100)

        # The frame may only contain pieces the scene really submitted, so the
        # draw colours must stay inside the palette.
        palette = {tuple(piece_rgb) for _, piece_rgb in draws}
        self.assertTrue(palette.issubset(set(PALETTE)))

        first, _ = render_or_skip(self, DENSE_DISTANCE, draws, FRAMING)
        second, _ = render_or_skip(self, DENSE_DISTANCE, draws, FRAMING)
        self.assertEqual(first, second, "dense scene is not deterministic")

        # Render each piece on its own to prove the frame holds them, and that
        # none of them live entirely offscreen.
        visible = 0
        for triangles, rgb in draws:
            frame, _ = render_or_skip(self, DENSE_DISTANCE, [(triangles, rgb)],
                                      FRAMING)
            if coverage(frame):
                visible += 1
        elapsed = time.perf_counter() - started
        self.assertGreaterEqual(visible, 100, "fewer than 100 pieces are visible")
        self.assertLessEqual(visible, len(draws))
        self.assertGreater(coverage(first), 20_000, "dense frame is nearly black")
        self.assertLess(elapsed, BUDGET_SECONDS,
                        f"dense scene took {elapsed:.1f}s, over budget")

    def test_reversed_draw_order_keeps_the_scene(self):
        # Depth testing decides overlap, not submission order: feeding the same
        # pieces back to front must keep most of the frame painted.
        draws = dense_draws()
        forward, _ = render_or_skip(self, DENSE_DISTANCE, draws, FRAMING)
        backward, _ = render_or_skip(self, DENSE_DISTANCE, list(reversed(draws)),
                                     FRAMING)
        forward_count = coverage(forward)
        backward_count = coverage(backward)
        self.assertGreater(forward_count, 20_000)
        self.assertGreater(backward_count, forward_count * 3 // 4,
                           "reversing the submission order lost most of the scene")

    def test_dense_frame_is_not_a_small_patch(self):
        frame, _ = render_or_skip(self, DENSE_DISTANCE, dense_draws(), FRAMING)
        box = bounding_box(frame)
        self.assertIsNotNone(box, "dense scene rendered nothing")
        x0, x1, y0, y1 = box
        self.assertGreater(x1 - x0, WIDTH // 3, "scene is too narrow")
        self.assertGreater(y1 - y0, HEIGHT // 3, "scene is too short")
        self.assertGreater(coverage(frame), 20_000)

    def test_dense_scene_is_layered(self):
        # Near pieces must be drawn over far pieces: a frame with only the
        # front layer should match the full frame wherever the front layer
        # paints, because nearer depth wins the depth test.
        layer_size = len(LATTICE) ** 2
        draws = dense_draws()
        front = draws[:layer_size]
        full, _ = render_or_skip(self, DENSE_DISTANCE, draws, FRAMING)
        front_only, _ = render_or_skip(self, DENSE_DISTANCE, front, FRAMING)

        mismatched = 0
        for offset in range(0, len(full), 3):
            painted = any(front_only[offset:offset + 3])
            if painted and full[offset:offset + 3] != front_only[offset:offset + 3]:
                mismatched += 1
        self.assertGreater(coverage(front_only), 5_000, "front layer is blank")
        self.assertLessEqual(
            mismatched, coverage(front_only) // 10,
            "near layer is not drawn over the far layers")


if __name__ == "__main__":
    unittest.main()
