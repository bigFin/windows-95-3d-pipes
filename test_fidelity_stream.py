# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the append-only frame stream in :mod:`fidelity.offscreen`.

The contract this file pins down:

* every frame :func:`fidelity.offscreen.render_growth` yields is byte for byte
  what :func:`fidelity.offscreen.render` would return for the accumulated
  draws, because a cleared colour buffer plus a cleared 24-bit depth buffer and
  a few more depth-tested draws is exactly a full redraw;
* the stream is append-only: a frame may add draws, repeat with no draws, or
  reset with ``clear_before``, but it never removes a piece just by omission;
* one context is reused across frames, and it is released on normal
  completion, on ``close()``, when the consumer breaks out, when the generator
  is dropped, and when the input is malformed;
* nothing else may render while the stream owns the context, and nothing
  inherits the stream's target afterwards.

The byte-for-byte checks live at 640x480, the fidelity target size, for the
lighting/overlap cases plus a shorter 8-frame growth run. That costs tens of
full renders (about 0.11 s each for a readback on this host), roughly a handful
of seconds plus the stream's own snapshots, which is tolerable for a test
module. Smaller sizes cover restart, duplicates, empty updates, malformed
input, and ownership, so those checks stay fast.

When no offscreen software GL path is available the rendering classes are
skipped with the paths that were tried, exactly like ``test_fidelity_offscreen``.
"""

import gc
import unittest

from fidelity import offscreen
from fidelity.fixtures import (
    IDENTITY_CAMERA_DISTANCE,
    NEAR_PROJECTION,
    pixel,
    quad,
    quad_with_normal,
)

WIDE = (640, 480)
SMALL = (16, 16)

RED = (1.0, 0.0, 0.0)
GREEN = (0.0, 1.0, 0.0)
BLUE = (0.0, 0.0, 1.0)
GREY = (0.8, 0.4, 0.2)
BLACK_FRAME = b"\0" * (SMALL[0] * SMALL[1] * 3)


# --- fixtures ---------------------------------------------------------------

def _piece_colours():
    """Four quads that tile the visible box and overlap at the centre.

    Each quad sits at a different depth so the centre pixel exercises the
    depth test in fixed order: grey (farthest) is covered by red, red by
    green, green by blue. Different depths make the ordering independent of
    draw order, which a stream must preserve exactly.
    """
    return [
        (quad(-1.5, -1.5, 1.5, 1.5, -1.4), GREY),
        (quad(-1.0, -1.0, 1.0, 1.0, -1.0), RED),
        (quad(-0.75, -0.75, 0.75, 0.75, -0.7), GREEN),
        (quad(-0.5, -0.5, 0.5, 0.5, -0.4), BLUE),
    ]


# Different normals and depths so both the diffuse and specular terms vary
# across vertices and frames. The material is deliberately non-trivial
# (ambient, specular, shininess) because drawing old geometry twice under a
# non-zero specular term is exactly the kind of bug a stream can introduce.
LIGHT = (0.3, 0.5, 0.8)
MATERIAL = (0.15, 0.9, 8.0)
LIGHTING = {"light_direction": LIGHT, "material": MATERIAL}


def _lit_piece(z, colour, normal):
    return (quad_with_normal(-1.2, -1.2, 1.2, 1.2, z, *normal), colour)


def _lit_pieces():
    return [
        _lit_piece(-1.3, GREY, (1.0, 0.0, 0.0)),
        _lit_piece(-0.9, RED, (0.0, 1.0, 0.0)),
        _lit_piece(-0.5, (0.2, 0.7, 0.3), (0.0, 0.0, 1.0)),
    ]


def _checkupdates(updates):
    """Split ordered ``(clear_before, new_draws)`` pairs into expected frames.

    This is the independent reference the stream is compared against: it keeps
    a plain list of accumulated draws, resets it on a clear, appends every new
    draw in order, and calls the ordinary full-redraw ``render``.
    """
    accumulated = []
    for clear_before, new_draws in updates:
        if clear_before:
            accumulated = []
        accumulated.extend(new_draws)
        yield list(accumulated)


class _StreamBase(unittest.TestCase):
    def setUp(self):
        if offscreen._Session._busy:
            self.fail("a previous test left the offscreen context claimed")

    def assertStreamMatchesRedraw(self, updates, size, **options):
        expected = list(_checkupdates(updates))
        frames = list(offscreen.render_growth(
            size[0], size[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            updates, **options,
        ))
        self.assertEqual(len(frames), len(expected))
        for index, ((rgb, renderer), draws) in enumerate(zip(frames, expected)):
            full, full_renderer = offscreen.render(
                size[0], size[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
                draws, **options,
            )
            self.assertEqual(
                rgb, full,
                f"frame {index} differs from a full redraw of {len(draws)} draws",
            )
            self.assertEqual(renderer, full_renderer)
        return frames


# --- input validation --------------------------------------------------------

class StreamValidationTest(unittest.TestCase):
    """Shape errors are raised before any GL work or context claim."""

    def _frames(self, updates):
        return list(offscreen.render_growth(4, 4, NEAR_PROJECTION, 0.0, updates))

    def test_update_must_be_a_pair(self):
        with self.assertRaisesRegex(ValueError, "pair"):
            self._frames([(False,)])
        with self.assertRaisesRegex(ValueError, "pair"):
            self._frames([False])

    def test_clear_before_must_be_bool(self):
        # 0/1 are ints; accepting them would let a typo silently decide
        # whether a frame resets the scene.
        for bad in (0, 1, None, "yes"):
            with self.assertRaisesRegex(TypeError, "clear_before"):
                self._frames([(bad, [])])

    def test_new_draws_must_be_iterable(self):
        with self.assertRaisesRegex(ValueError, "new_draws"):
            self._frames([(False, 5)])

    def test_bad_draw_shape_rejected(self):
        with self.assertRaisesRegex(ValueError, "3 values"):
            self._frames([(False, [([], (1.0, 0.0))])])

    def test_updates_must_be_iterable(self):
        with self.assertRaisesRegex(ValueError, "updates"):
            list(offscreen.render_growth(4, 4, NEAR_PROJECTION, 0.0, 5))

    def test_camera_options_validated_on_first_frame(self):
        # A generator body does not run until the first next(), so the
        # validation must happen there. The call itself is harmless.
        stream = offscreen.render_growth(0, 4, NEAR_PROJECTION, 0.0, [])
        with self.assertRaises(ValueError):
            next(stream)
        stream = offscreen.render_growth(4, 4, [0.0] * 15, 0.0, [])
        with self.assertRaisesRegex(ValueError, "16 values"):
            next(stream)
        stream = offscreen.render_growth(4, 4, NEAR_PROJECTION, 0.0, [],
                                         material=(0.1, 0.2, 3.0))
        with self.assertRaisesRegex(ValueError, "light_direction"):
            next(stream)
        self.assertFalse(offscreen._Session._busy)

    def test_malformed_later_update_claims_then_releases_context(self):
        # Validity is not known until the bad frame is reached, so the stream
        # has already claimed the context by then; reaching the error must
        # release it so later renders work.
        stream = offscreen.render_growth(
            4, 4, NEAR_PROJECTION, 0.0, [(False, []), (False, 5)],
        )
        with self.assertRaises(ValueError):
            list(stream)
        self.assertFalse(offscreen._Session._busy)


# --- rendering ---------------------------------------------------------------

class StreamMatchesRedrawTest(_StreamBase):
    """Every yielded frame equals a full redraw of the accumulated draws."""

    def _render_or_skip(self, *args, **kwargs):
        try:
            return offscreen.render(*args, **kwargs)
        except offscreen.NoGLPath as error:
            self.skipTest(f"no offscreen software GL path available: {error}")

    def test_unlit_growth_at_full_size(self):
        try:
            offscreen._Session.get()
        except offscreen.NoGLPath as error:
            self.skipTest(f"no offscreen software GL path available: {error}")
        pieces = _piece_colours()
        updates = [
            (False, pieces[:1]),   # grey only
            (False, pieces[1:2]),  # add red over grey
            (False, pieces[2:3]),  # add green
            (False, pieces[3:]),   # add blue
            (False, []),           # repeat
        ]
        frames = self.assertStreamMatchesRedraw(updates, WIDE)
        centre = pixel(frames[-1][0], WIDE[0], WIDE[0] // 2, WIDE[1] // 2)
        self.assertEqual(centre, (0, 0, 255), "near blue quad must win")

    def test_lit_material_growth_at_full_size(self):
        try:
            offscreen._Session.get()
        except offscreen.NoGLPath as error:
            self.skipTest(f"no offscreen software GL path available: {error}")
        pieces = _lit_pieces()
        updates = [
            (False, pieces[:1]),
            (False, pieces[1:2]),
            (False, pieces[2:]),
            (False, []),
        ]
        frames = self.assertStreamMatchesRedraw(updates, WIDE, **LIGHTING)
        # A lit frame must not be blank; a stream that skipped drawing would be.
        self.assertNotEqual(frames[0][0], b"\0" * (WIDE[0] * WIDE[1] * 3))

    def test_equal_depth_comparison_preserves_selected_draw_order(self):
        mesh = _piece_colours()[1][0]
        updates = [(False, [(mesh, RED)]), (False, [(mesh, BLUE)])]
        self._render_or_skip(*SMALL, NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, [])
        for rule, expected in (("lequal", (0, 0, 255)), ("less", (255, 0, 0))):
            with self.subTest(rule=rule):
                rgb, _ = self.assertStreamMatchesRedraw(updates, SMALL, depth_compare=rule)[-1]
                self.assertEqual(pixel(rgb, SMALL[0], SMALL[0]//2, SMALL[1]//2), expected)
        rgb, _ = self.assertStreamMatchesRedraw(updates, SMALL)[-1]
        self.assertEqual(pixel(rgb, SMALL[0], SMALL[0]//2, SMALL[1]//2), (0, 0, 255))

    def test_depth_overlap_after_clear_at_full_size(self):
        # Clear drops the whole scene, so the new frame must be identical to a
        # fresh render even though the old geometry would have covered it. The
        # new far quad is drawn after the old near one was cleared away.
        near, far = _piece_colours()[3], _piece_colours()[0]
        updates = [
            (False, [near]),
            (True, [far]),
        ]
        self.assertStreamMatchesRedraw(updates, WIDE)

    def test_diffuse_only_growth_at_small_size(self):
        pieces = _lit_pieces()
        updates = [(False, pieces[:1]), (False, pieces[1:]), (False, [])]
        self.assertStreamMatchesRedraw(updates, SMALL, light_direction=LIGHT)

    def test_clear_and_restart(self):
        pieces = _piece_colours()
        updates = [
            (True, pieces[:2]),
            (False, pieces[2:]),
            (True, []),             # explicit clear to an empty frame
            (False, pieces[3:]),    # restart with one piece
            (True, pieces[:1]),     # clear then draw in the same frame
            (False, pieces[1:]),
        ]
        frames = self.assertStreamMatchesRedraw(updates, SMALL)
        self.assertEqual(frames[2][0], BLACK_FRAME)
        self.assertEqual(
            pixel(frames[2 + 1][0], SMALL[0], 8, 8), (0, 0, 255)
        )

    def test_duplicate_draws_draw_twice_but_match_redraw(self):
        # The stream has no de-duplication: a draw listed twice is drawn twice.
        # Depth and colour are idempotent for the same triangles, so the output
        # must still equal a redraw that also lists them twice.
        piece = _lit_pieces()[2]
        updates = [
            (False, [piece]),
            (False, [piece, piece]),
            (False, [piece]),
        ]
        self.assertStreamMatchesRedraw(updates, SMALL, **LIGHTING)

    def test_empty_updates_yields_nothing(self):
        try:
            offscreen._Session.get()
        except offscreen.NoGLPath as error:
            self.skipTest(f"no offscreen software GL path available: {error}")
        self.assertEqual(list(offscreen.render_growth(
            4, 4, NEAR_PROJECTION, 0.0, [],
        )), [])
        self.assertFalse(offscreen._Session._busy)

    def test_repeat_frames_are_black_before_first_draw(self):
        frames = self.assertStreamMatchesRedraw(
            [(False, []), (False, []), (False, _piece_colours()[:1])], SMALL,
        )
        self.assertEqual(frames[0][0], BLACK_FRAME)
        self.assertEqual(frames[1][0], BLACK_FRAME)

    def test_first_frame_clear_is_harmless(self):
        pieces = _piece_colours()
        updates = [(True, pieces[:1]), (False, pieces[1:])]
        self.assertStreamMatchesRedraw(updates, SMALL)

    def test_partial_consumption_then_close_matches_redraw(self):
        try:
            offscreen._Session.get()
        except offscreen.NoGLPath as error:
            self.skipTest(f"no offscreen software GL path available: {error}")
        pieces = _piece_colours()
        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, pieces[:2]), (False, pieces[2:])],
        )
        first, _renderer = next(stream)
        with self.assertRaises(offscreen.RenderBusy):
            offscreen.render(SMALL[0], SMALL[1], NEAR_PROJECTION, 0.0, [])
        stream.close()
        self.assertFalse(offscreen._Session._busy)
        recovered, _renderer = self._render_or_skip(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            pieces[:2],
        )
        self.assertEqual(recovered, first)


# --- ownership and recovery --------------------------------------------------

class StreamOwnershipTest(_StreamBase):
    """The stream is the only user of the context until it releases it."""

    def setUp(self):
        super().setUp()
        try:
            offscreen._Session.get()
        except offscreen.NoGLPath as error:
            self.skipTest(f"no offscreen software GL path available: {error}")

    def _reference(self):
        return offscreen.render(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            _piece_colours()[:1],
        )[0]

    def _assert_recovered(self):
        self.assertFalse(offscreen._Session._busy)
        # A full render right after the stream proves the next call gets a
        # fresh target rather than the stream's leftovers.
        self.assertEqual(self._reference(), self._reference())
        self.assertEqual(
            offscreen.render(SMALL[0], SMALL[1], NEAR_PROJECTION, 0.0, [])[0],
            BLACK_FRAME,
        )

    def test_render_rejected_while_suspended(self):
        # Use depths where the older piece always wins, so the comparison
        # against a fresh redraw does not depend on the rasteriser: two
        # coplanar quads whose fill order differs can legitimately resolve
        # differently, and that is a property of coplanar geometry, not of the
        # stream.
        far = (quad(-0.7, -0.7, 0.7, 0.7, -1.9), RED)
        nearer = (quad(-0.5, -0.5, 0.5, 0.5, -0.5), BLUE)
        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, [far]), (False, [nearer])],
        )
        next(stream)
        with self.assertRaisesRegex(offscreen.RenderBusy, "render_growth"):
            offscreen.render(SMALL[0], SMALL[1], NEAR_PROJECTION, 0.0, [])
        # The rejected call must validate nothing but must not disturb the
        # stream; the second frame is still correct. It is compared with a full
        # redraw after the stream ends, because a render during the stream is
        # exactly what the guard forbids.
        second, _renderer = next(stream)
        with self.assertRaises(StopIteration):
            next(stream)
        self.assertEqual(second, offscreen.render(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [far, nearer],
        )[0])
        self._assert_recovered()

    def test_second_stream_rejected(self):
        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, [])],
        )
        next(stream)
        with self.assertRaises(offscreen.RenderBusy):
            next(offscreen.render_growth(
                SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
                [(False, [])],
            ))
        stream.close()
        self._assert_recovered()

    def test_malformed_first_frame_releases_before_ending(self):
        # The claim happens on the first next(); a malformed update raises
        # before any yield, so nothing can observe the busy state from outside
        # the generator. What matters is that the release happened: the next
        # render works.
        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, 5)],
        )
        with self.assertRaisesRegex(ValueError, "new_draws"):
            next(stream)
        self._assert_recovered()
        self.assertEqual(list(offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE, [],
        )), [])
        self.assertFalse(offscreen._Session._busy)

    def test_bad_input_rejected_while_busy_even_though_it_validates_first(self):
        # `render` validates its arguments before claiming the context, which
        # is how malformed calls never block. While busy, a well-formed call
        # must still be refused; the exact order of validation is not part of
        # the contract, only that the refusal happens.
        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, [])],
        )
        next(stream)
        with self.assertRaises(offscreen.RenderBusy):
            offscreen.render(SMALL[0], SMALL[1], NEAR_PROJECTION, 0.0, [])
        with self.assertRaises(ValueError):
            offscreen.render(SMALL[0], SMALL[1], [0.0] * 15, 0.0, [])
        stream.close()
        self._assert_recovered()

    def test_error_inside_draw_releases(self):
        # A draw that is valid to iterate but raises mid-iteration, as a
        # caller-generated geometry stream might, must release cleanly.
        class Exploding:
            def __init__(self):
                self.calls = 0

            def __iter__(self):
                return self

            def __next__(self):
                if self.calls == 0:
                    self.calls += 1
                    return (quad(-0.5, -0.5, 0.5, 0.5, -1.0), RED)
                raise RuntimeError("geometry stream failed")

        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, Exploding())],
        )
        with self.assertRaisesRegex(RuntimeError, "geometry stream failed"):
            next(stream)
        self._assert_recovered()

    def test_break_out_of_for_loop_releases_at_collection(self):
        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, []) for _ in range(5)],
        )
        for _frame in stream:
            break
        # CPython finalises the exhausted-by-break generator as soon as the
        # loop variable is rebound on a later iteration; force the point by
        # dropping the only reference.
        del stream
        gc.collect()
        self._assert_recovered()

    def test_close_before_first_frame_releases_nothing(self):
        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, [])],
        )
        stream.close()  # Never started: nothing was claimed.
        self.assertFalse(offscreen._Session._busy)
        self._assert_recovered()

    def test_exception_through_generator_throw_releases(self):
        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, []) for _ in range(3)],
        )
        next(stream)
        with self.assertRaisesRegex(KeyError, "cancel"):
            stream.throw(KeyError("cancel"))
        self._assert_recovered()

    def test_generator_close_is_idempotent(self):
        stream = offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, [])],
        )
        next(stream)
        stream.close()
        stream.close()
        self._assert_recovered()

    def test_stream_does_not_inherit_previous_render_target(self):
        # A full render that leaves pixels must not leak into the next stream's
        # first frame beyond the stream's own initial clear.
        offscreen.render(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            _piece_colours(),
        )
        frames = list(offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, [])],
        ))
        self.assertEqual(frames[0][0], BLACK_FRAME)

    def test_render_does_not_inherit_stream_target_after_completion(self):
        pieces = _piece_colours()
        list(offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, pieces)],
        ))
        self.assertEqual(
            offscreen.render(SMALL[0], SMALL[1], NEAR_PROJECTION, 0.0, [])[0],
            BLACK_FRAME,
        )
        self.assertEqual(
            offscreen.render(
                SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
                pieces[:1],
            )[0],
            self._reference(),
        )

    def test_busy_flag_is_false_after_successful_full_consumption(self):
        list(offscreen.render_growth(
            SMALL[0], SMALL[1], NEAR_PROJECTION, IDENTITY_CAMERA_DISTANCE,
            [(False, []), (False, _piece_colours()[:1])],
        ))
        self.assertFalse(offscreen._Session._busy)


if __name__ == "__main__":
    unittest.main()
