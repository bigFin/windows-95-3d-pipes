# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in lit preview of an existing ordered generated replay, for A/B checks.

:mod:`render_seeded_preview` already turns a validated replay into one ordered
renderer update per frame with :func:`render_seeded_preview.frame_updates`:

    (clear_before, [(posed_triangles, rgb), ...])

and feeds them to the unlit :func:`fidelity.offscreen.render_growth`. This
module adds *only* the adapter that turns the same updates into the shape
:func:`fidelity.fixed_function.render_fixed_growth` draws, so the lit picture can
be compared with the unlit one frame for frame:

    (clear_before, [(posed_triangles, Material), ...])

Geometry is passed through untouched. Order, idle frames, and ``clear_before``
are preserved exactly. The ``rgb`` taken off each draw is supplied *to the
caller's material factory*, which decides what material colours that piece.
Nothing else about the replay is reinterpreted.

This module deliberately makes no choices that belong to measurement:

* It has no built-in look. There is no default light, camera, or material, and
  it never invents or changes material values. The caller passes
  :func:`adapt_updates` a ``material`` factory; for a quick manual A/B it may
  pass :func:`provisional_material`, which maps each piece's existing replay
  ``rgb`` straight to GL diffuse with no lighting terms beyond that one and is
  documented as an unmeasured stand-in, not a fit.
* It has no CLI and changes no preview tool. Run the result through
  :func:`fidelity.fixed_function.render_fixed_growth` yourself, with the same
  size, projection, distance, and depth test the unlit preview used, and a
  light you supply.
* It never reads captures, private evidence, or files; it only rewrites data.

Material colours are not cached and nothing is retained between calls. A piece
with the same colour is adapted again, which costs one small :class:`Material`
per draw and keeps the mapping visible and side-effect free. Material
construction is the only work that can fail here, and it fails before any frame
is rendered because the whole list is built eagerly.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from .fixed_function import Material

__all__ = [
    "GeneratedLightingError",
    "adapt_updates",
    "provisional_material",
]


class GeneratedLightingError(ValueError):
    """An update or a factory result that cannot become a lit draw."""


def _provisional_material(rgb) -> Material:
    """Map one replay colour to a plain diffuse material (no lighting terms).

    The three ``rgb`` channels become ``diffuse``; ``ambient``, ``specular``,
    and ``emission`` stay black and ``shininess`` is zero. Under GL lighting the
    visible colour is therefore ``light * diffuse`` only. This is a stand-in for
    a manual side-by-side, not a measurement or a fit, and no captured or
    measured material is claimed.
    """
    return Material((0.0, 0.0, 0.0), tuple(rgb), (0.0, 0.0, 0.0), 0.0)


def provisional_material():
    """Return the documented provisional factory, for a manual A/B preview.

    See :func:`_provisional_material` for exactly what it does and why it is
    explicitly *not* a measurement. Use a caller-supplied factory instead when
    real material values exist.
    """
    return _provisional_material


def _adapt_one_draw(draw, material, index: int, draw_index: int):
    """Turn one ``(posed_triangles, rgb)`` draw into ``(posed_triangles, Material)``."""
    try:
        triangles, rgb = draw
    except (TypeError, ValueError):
        raise GeneratedLightingError(
            f"update {index} draw {draw_index} must be a (triangles, rgb) pair"
        ) from None
    try:
        produced = material(rgb)
    except (TypeError, ValueError) as error:
        raise GeneratedLightingError(
            f"material factory rejected update {index} draw {draw_index} "
            f"colour {rgb!r}: {error}"
        ) from error
    if not isinstance(produced, Material):
        raise GeneratedLightingError(
            f"material factory must return fidelity.fixed_function.Material, "
            f"got {type(produced).__name__} for update {index} draw {draw_index}"
        )
    return (triangles, produced)


def adapt_updates(updates: Sequence, material: Callable) -> list:
    """Return lit ``(clear_before, batches)`` updates ready for the fixed stream.

    ``updates`` is exactly the list
    :func:`render_seeded_preview.frame_updates` returns: one
    ``(clear_before, new_draws)`` pair per replay frame, where ``new_draws`` is
    an ordered list of ``(posed_triangles, rgb)``. ``material`` is a callable
    that receives one replay ``rgb`` triple and returns a
    :class:`fidelity.fixed_function.Material`. It is called once per draw, in
    the same order the draws appear, so a factory may count calls but must not
    depend on being called in a different order.

    The result has the same length and order as ``updates``. Each
    ``clear_before`` is passed through and must already be a real ``bool``.
    Idle frames (``new_draws == []``) become ``(clear_before, [])`` and still
    occupy their frame. Geometry objects are the same objects, not copies, so a
    caller can verify geometry identity if it wants to.

    Everything is built before returning, so an update that is not a pair, a
    draw that is not a ``(triangles, rgb)`` pair, a factory that raises
    ``TypeError``/``ValueError``, or a factory that returns something other than
    a :class:`Material` raises :class:`GeneratedLightingError` (a ``ValueError``)
    here and no frame is rendered. A malformed update entry later in the list
    therefore invalidates the whole batch, unlike the lazy stream itself.
    """
    if material is None or not callable(material):
        raise TypeError("material must be a callable mapping an rgb triple to Material")
    if isinstance(updates, (str, bytes)) or not isinstance(updates, Sequence):
        raise TypeError(
            "updates must be the ordered list from frame_updates, "
            f"got {type(updates).__name__}"
        )
    adopted = []
    for index, update in enumerate(updates):
        try:
            clear_before, draws = update
        except (TypeError, ValueError):
            raise GeneratedLightingError(
                f"update {index} must be a (clear_before, draws) pair"
            ) from None
        if not isinstance(clear_before, bool):
            raise GeneratedLightingError(
                f"update {index} clear_before must be a bool, "
                f"got {type(clear_before).__name__}"
            )
        if (isinstance(draws, (str, bytes, Mapping))
                or not isinstance(draws, Sequence)):
            raise GeneratedLightingError(
                f"update {index} draws must be an ordered sequence of "
                f"(triangles, rgb) pairs, got {type(draws).__name__}"
            )
        batches = [
            _adapt_one_draw(draw, material, index, draw_index)
            for draw_index, draw in enumerate(draws)
        ]
        adopted.append((clear_before, batches))
    return adopted
