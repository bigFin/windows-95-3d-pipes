# SPDX-License-Identifier: GPL-3.0-only
"""Fit a per-channel diffuse base colour from synthetic pixel samples.

This module answers one narrow arithmetic question for fidelity work. For each
sampled pixel a rendered surface is assumed to follow a fixed two-term model in
linear, normalized channels (0 means no light, 1 means full intensity)::

    target[c] ~= diffuse * base[c] + neutral_highlight

``diffuse`` and ``neutral_highlight`` are supplied per sample and are the same
for all three channels of that sample. ``target`` is the observed linear RGB of
that pixel. ``base`` is the one per-channel diffuse reflectance the caller wants
to fit. The neutral highlight is a shared additive term; a shader with a broad
neutral specular lobe also multiplies ``base``, so fitting such pixels here
recovers a highlight-weighted base, not the true reflectance. This module does
not pretend otherwise and makes no claim about actual lighting.

The fit is a per-channel median
-------------------------------
For each channel and each reliable sample, the model inverts to an implied
value ``(target[c] - neutral_highlight) / diffuse``. The fitted ``base[c]`` is
the median of those implied values over that channel's reliable samples. A
median is used because it ignores a minority of outliers without needing an
outlier threshold. The final bases are then clamped to ``[0, 1]`` so the result
is a plausible colour; the median itself is computed before clamping and the
unclamped value is not returned.

Which samples are skipped
-------------------------
Two filters remove samples that would corrupt the implied value:

* **Too little diffuse light.** A sample with ``diffuse < min_diffuse`` is
  skipped in every channel. Dividing by a near-zero diffuse term would amplify
  any error in ``target`` or ``neutral_highlight``. An exact ``diffuse == 0``
  is skipped for that reason even when ``min_diffuse`` is ``0``.
* **Clipped reference channel.** A sample is skipped *for channel c* when its
  reference ``target[c]`` sits at the upper saturation of that channel,
  ``target[c] >= 1``. At saturation the reference has lost information: the
  value cannot be distinguished from anything brighter. Other channels of the
  same pixel may still be usable.

A sample also contributes nothing to a channel when its implied value is not a
finite number; that never happens for validated inputs (all values are finite
and ``diffuse > 0``), so it is not a documented skip rule.

Channels with no usable samples
-------------------------------
A channel can be left with no reliable samples when every sample below the
light threshold or every pixel clipped that channel. There is deliberately no
stand-in: :func:`fit_base` raises :class:`MaterialFitError` (a ``ValueError``)
naming the empty channels rather than inventing a base or returning
``None``, because a caller who receives a number must be able to trust it.
Pass fewer channels' worth of noise in and fix the sample set instead.

Held-out evaluation
-------------------
Fitting on samples and scoring on the same samples is circular.
:func:`evaluate` takes an independently supplied ``basis`` (three floats, the
assumed ``base`` for pixels that were *not* used in the fit) and reports how
far the model, using the fitted base, lands from the observed ``target`` of
those held-out samples. Use that residual, not the fit's own residual, when
judging whether the fitted base describes the renderer. This module still does
not decide which pixels, masks, or frames to sample; the caller owns that.

Numbers are IEEE-754 doubles. Medians of an even count average the two middle
values. All inputs must be finite numbers, and ``bool`` is rejected.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "CHANNELS",
    "Evaluation",
    "MaterialFit",
    "MaterialFitError",
    "Result",
    "evaluate",
    "fit_base",
]

#: Channel order used by every tuple in this module: red, green, blue.
CHANNELS = ("r", "g", "b")

#: Upper end of the normalized linear range. A reference channel at or above
#: this value is treated as clipped and skipped for that channel.
_SATURATION = 1.0


class MaterialFitError(ValueError):
    """The samples cannot produce a per-channel diffuse base under the model."""


@dataclass(frozen=True)
class Result:
    """One fitted diffuse base with the evidence behind each channel.

    ``base`` is the clamped ``(r, g, b)`` base. ``raw_base`` is the unclamped
    per-channel median, so a caller can see when clamping was active.
    ``usable`` is the number of samples that contributed to each channel;
    ``skipped_low_diffuse`` is how many samples the light threshold removed
    overall, and ``skipped_clipped`` counts per channel were removed as
    clipped. ``residual_mae`` is the mean absolute difference between the model
    ``diffuse * base + neutral_highlight`` (with the clamped base) and
    ``target`` over every contributing (sample, channel) pair; it is a fit
    diagnostic, not a held-out score.
    """

    base: tuple[float, float, float]
    raw_base: tuple[float, float, float]
    usable: tuple[int, int, int]
    skipped_low_diffuse: int
    skipped_clipped: tuple[int, int, int]
    total_samples: int
    residual_mae: float


@dataclass(frozen=True)
class Evaluation:
    """Held-out error of the fitted base and of an independently assumed basis.

    ``model_mae`` uses :attr:`Result.base`; ``basis_mae`` uses the ``basis``
    supplied to :func:`evaluate`. Both are mean absolute errors over the same
    contributing (sample, channel) pairs, so the difference is the fit's
    contribution and not a different set of pixels.
    """

    model_mae: float
    basis_mae: float


# Alias kept so callers can write ``material_fit.MaterialFit`` without
# importing the generic name ``Result``.
MaterialFit = Result


# --- validation -------------------------------------------------------------


def _number(name: str, value) -> float:
    """Return one finite float, rejecting ``bool`` and non-numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MaterialFitError(f"{name} must be a number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise MaterialFitError(f"{name} must be finite, got {value!r}")
    return number


def _sequence(name: str, values, *, expected: int | None = None) -> list:
    """Return ``values`` as a list after checking it is a non-string sequence."""
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise MaterialFitError(f"{name} must be a sequence of numbers")
    result = list(values)
    if expected is not None and len(result) != expected:
        raise MaterialFitError(
            f"{name} must have {expected} numbers, got {len(result)}"
        )
    return result


def _rgb(name: str, values) -> tuple[float, float, float]:
    """Return one ``(r, g, b)`` triple of finite floats."""
    items = _sequence(name, values, expected=3)
    return tuple(_number(f"{name}[{index}]", item) for index, item in enumerate(items))


def _min_diffuse(value) -> float:
    """Return a finite, non-negative ``min_diffuse`` threshold."""
    number = _number("min_diffuse", value)
    if number < 0.0:
        raise MaterialFitError(f"min_diffuse must be non-negative, got {value!r}")
    return number


def _samples(samples) -> list[tuple[float, float, tuple[float, float, float]]]:
    """Validate the synthetic sample triples, keeping their order."""
    items = _sequence("samples", samples)
    if not items:
        raise MaterialFitError("samples must not be empty")
    result = []
    for index, sample in enumerate(items):
        parts = _sequence(f"samples[{index}]", sample, expected=3)
        diffuse = _number(f"samples[{index}][0]", parts[0])
        highlight = _number(f"samples[{index}][1]", parts[1])
        target = _rgb(f"samples[{index}][2]", parts[2])
        result.append((diffuse, highlight, target))
    return result


# --- arithmetic helpers -----------------------------------------------------


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _clamp(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _is_clipped(target: tuple[float, float, float], channel: int) -> bool:
    return target[channel] >= _SATURATION


def _residual_mae(
    samples: list[tuple[float, float, tuple[float, float, float]]],
    usable_mask: list[tuple[bool, bool, bool]],
    base: tuple[float, float, float],
) -> float:
    """Mean absolute error of the model at ``base`` over the contributing pairs."""
    total = 0.0
    count = 0
    for (diffuse, highlight, target), mask in zip(samples, usable_mask):
        for channel in range(3):
            if not mask[channel]:
                continue
            model = diffuse * base[channel] + highlight
            total += abs(model - target[channel])
            count += 1
    return total / count if count else 0.0


# --- public entry points ----------------------------------------------------


def fit_base(samples, *, min_diffuse) -> Result:
    """Fit a per-channel diffuse base from synthetic pixel samples.

    ``samples`` is a non-empty sequence of ``(diffuse, neutral_highlight,
    target_rgb)`` triples: ``diffuse`` and ``neutral_highlight`` are finite
    scalars, ``target_rgb`` is a ``(r, g, b)`` triple of finite floats in
    ``[0, 1]`` and ``diffuse`` is in ``[0, 1]``. They are *assumed* normalized
    linear values; this function does not convert from sRGB. ``target_rgb``
    values outside ``[0, 1]`` are rejected because they are not normalized
    linear references.

    ``min_diffuse`` is required and keyword-only. Samples with ``diffuse <
    min_diffuse`` are skipped in every channel, and an exact ``diffuse == 0``
    is skipped as well. A sample is skipped for a channel whose ``target``
    channel is clipped at ``1``. The per-channel median of the remaining
    implied values is clamped to ``[0, 1]`` for ``base``. A channel with no
    contributing samples raises :class:`MaterialFitError`; there is no
    stand-in.
    """
    threshold = _min_diffuse(min_diffuse)
    parsed = _samples(samples)
    for index, (diffuse, highlight, target) in enumerate(parsed):
        for channel, value in zip(CHANNELS, target):
            if not 0.0 <= value <= _SATURATION:
                raise MaterialFitError(
                    f"samples[{index}].target.{channel} must be in [0, 1], "
                    f"got {value!r}"
                )
        if not 0.0 <= diffuse <= _SATURATION:
            raise MaterialFitError(
                f"samples[{index}].diffuse must be in [0, 1], got {diffuse!r}"
            )

    implied: list[list[float]] = [[], [], []]
    skipped: list[int] = [0, 0, 0]
    mask: list[tuple[bool, bool, bool]] = []
    low_diffuse = 0
    for diffuse, highlight, target in parsed:
        # A zero diffuse term cannot be divided by even when the threshold is
        # zero, so it is reported with the samples below the threshold.
        if diffuse < threshold or diffuse <= 0.0:
            low_diffuse += 1
            mask.append((False, False, False))
            continue
        row = []
        for channel in range(3):
            if _is_clipped(target, channel):
                skipped[channel] += 1
                row.append(False)
                continue
            implied[channel].append((target[channel] - highlight) / diffuse)
            row.append(True)
        mask.append(tuple(row))

    empty = [CHANNELS[channel].upper() for channel in range(3) if not implied[channel]]
    if empty:
        raise MaterialFitError(
            "no usable samples for channel(s) "
            + ", ".join(empty)
            + f" (min_diffuse={threshold!r}, {low_diffuse} sample(s) below it, "
            f"clipped={tuple(skipped)})"
        )

    raw = tuple(_median(values) for values in implied)
    base = tuple(_clamp(value) for value in raw)
    residual = _residual_mae(parsed, mask, base)

    return Result(
        base=base,
        raw_base=raw,
        usable=tuple(len(values) for values in implied),
        skipped_low_diffuse=low_diffuse,
        skipped_clipped=tuple(skipped),
        total_samples=len(parsed),
        residual_mae=residual,
    )


def evaluate(result: Result, held_out, *, basis) -> Evaluation:
    """Return held-out error at an independent ``basis`` for a fitted base.

    ``result`` must be a :class:`Result` from :func:`fit_base`. ``basis`` is
    the *assumed* per-channel base for held-out pixels, stated by the caller
    independently of the fit, so comparing against it is not circular.
    ``held_out`` is a non-empty sequence of ``(diffuse, neutral_highlight,
    target_rgb)`` triples, shaped like the samples passed to :func:`fit_base`,
    that were **not** used in the fit.

    Both ``model_mae`` (at :attr:`Result.base`) and ``basis_mae`` (at
    ``basis``) are mean absolute errors over the same held-out pairs, clamped
    to ``[0, 1]`` before scoring. A sample is skipped for a channel whose
    ``target`` is clipped at ``1``; the ``min_diffuse`` filter belongs to the
    fit and is not re-applied here, so the caller should pass held-out pixels
    that are all above their light threshold. A channel with no usable pair
    raises :class:`MaterialFitError`.
    """
    if not isinstance(result, Result):
        raise MaterialFitError("result must be a fit_base Result")
    assumed = tuple(_clamp(value) for value in _rgb("basis", basis))
    fitted = result.base
    parsed = _samples(held_out)

    fitted_total = 0.0
    basis_total = 0.0
    count = 0
    usable = [0, 0, 0]
    for diffuse, highlight, target in parsed:
        for channel in range(3):
            if _is_clipped(target, channel):
                continue
            fitted_total += abs(diffuse * fitted[channel] + highlight - target[channel])
            basis_total += abs(diffuse * assumed[channel] + highlight - target[channel])
            usable[channel] += 1
            count += 1

    empty = [CHANNELS[channel].upper() for channel in range(3) if not usable[channel]]
    if empty:
        raise MaterialFitError(
            "no usable held-out samples for channel(s) " + ", ".join(empty)
        )
    return Evaluation(model_mae=fitted_total / count, basis_mae=basis_total / count)
