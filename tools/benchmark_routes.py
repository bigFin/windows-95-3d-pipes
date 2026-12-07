#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Summarise generator scenes for several straight weights over one seed range.

This is a small experiment front end.  It asks the existing
:class:`fidelity.generator.Generator` to build the *same* list of seeds once per
straight weight, measures every scene with
:func:`fidelity.scene_metrics.measure_scene`, and prints one JSON summary.  It
exists so a caller can see how the straight-versus-turn weight changes the
*kind* of scene this toy model grows: link count, occupancy, first-route share,
boundary nodes, blocked tips, and the pooled conditional turn rate.

It is not a fidelity measurement.  It reads no capture, ships no Wine reference
numbers, and applies no pass/fail threshold, so a result here says nothing
about whether the model matches Windows.  The parent tool compares these
aggregate figures against evidence it holds elsewhere.

What is fixed and what is chosen
--------------------------------
* Every weight in ``straight_weights`` is run against the same seeds and the
  same lattice, so a difference between two entries comes only from the weight.
  The weight defaults to the generator's own default of 4 when no
  ``--straight-weight`` is given; the tool never writes the value into a
  policy itself unless asked.
* The lattice defaults to :class:`fidelity.generator.LatticeConfig`'s defaults
  (no size is invented here).  ``--size`` and ``--max-pipes`` override them and
  are applied identically to every weight.
* The turn weight stays at the generator's default; only the straight weight
  is varied.
* The seed list is explicit: ``--seed-start`` (default 0) and ``--seeds``
  (default 32) give the contiguous range ``start .. start + seeds - 1``.

The summary
-----------
For each weight the report lists, across its scenes:

* ``links``, ``occupied_fraction``, ``first_route_share`` and
  ``boundary_fraction`` as ``{"min", "median", "max"}`` over the scenes where
  the value is defined; ``first_route_share`` is skipped where a scene has no
  links, and ``boundary_fraction`` where nothing is occupied.  An all-undefined
  field is ``null`` and its sample size is the ``*_scenes`` count beside it.
  The median is the usual even-count average of the two middle values.
* ``conditional_turn`` as the pooled ratio over the whole weight: the sum of
  every scene's numerator over the sum of every scene's denominator, so a
  short scene does not weigh as much as a long one.  ``null`` when the pooled
  denominator is zero, with ``numerator`` and ``denominator`` still shown.
* ``blocked_tips_total``, the sum of blocked-tip counts, and a per-scene
  ``blocked_tips`` min/median/max.

All floats are rounded to six decimal places so the JSON is stable and short.
``--scene`` folds scene ``index`` from each seed into one scene per seed, which
keeps runs comparable when more than one scene per seed is wanted.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
import math
import statistics

from fidelity.generator import Generator, LatticeConfig, TurnPolicy
from fidelity.scene_metrics import measure_scene

__all__ = [
    "DEFAULT_SEED_START",
    "DEFAULT_SEEDS",
    "benchmark",
    "main",
]

DEFAULT_SEED_START = 0
DEFAULT_SEEDS = 32

_DIGITS = 6


# --- validation ------------------------------------------------------------

def _integer(name: str, value, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    return value


def _weight(name: str, value) -> float:
    """A finite non-negative number the policy layer can also accept."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if result < 0.0:
        raise ValueError(f"{name} must be non-negative, got {value!r}")
    return result


def _seeds(seed_start, seeds) -> list:
    start = _integer("seed_start", seed_start, minimum=0)
    count = _integer("seeds", seeds, minimum=1)
    return list(range(start, start + count))


def _weights(straight_weights) -> list:
    """Return the requested weights, or the generator default when omitted."""
    if straight_weights is None:
        return [TurnPolicy().straight_weight]
    if isinstance(straight_weights, (str, bytes)):
        raise TypeError("straight_weights must be a sequence of numbers, not text")
    chosen = [_weight("straight_weight", value) for value in straight_weights]
    if not chosen:
        raise ValueError("at least one straight weight is required")
    return chosen


def _policy(straight_weight: float) -> TurnPolicy:
    # Build through the policy's own checks so the "every weight zero" rule is
    # reported here with the tool's context rather than as a bare ValueError.
    try:
        return TurnPolicy(straight_weight=straight_weight)
    except ValueError as error:
        raise ValueError(
            f"straight_weight {straight_weight!r} leaves the policy with no "
            f"positive weight ({error})"
        ) from error


# --- summaries -------------------------------------------------------------

def _rounded(value):
    return None if value is None else round(value, _DIGITS)


def _order(values: Sequence[float]) -> dict:
    """Return min, even-count median and max over ``values``; ``None`` if empty."""
    if not values:
        return {"min": None, "median": None, "max": None}
    return {
        "min": _rounded(min(values)),
        "median": _rounded(statistics.median(values)),
        "max": _rounded(max(values)),
    }


def _weight_report(straight_weight: float, seeds: list, config: LatticeConfig,
                   scene: int) -> dict:
    policy = _policy(straight_weight)
    links: list = []
    occupied: list = []
    first_share: list = []
    boundary: list = []
    blocked: list = []
    numerator = denominator = 0

    for seed in seeds:
        generator = Generator(seed, config=config, policy=policy)
        for _ in range(scene + 1):
            built = generator.scene()
        metrics = measure_scene(
            built.config.size, [route.nodes for route in built.routes])
        links.append(metrics.link_count)
        occupied.append(metrics.occupied_fraction)
        blocked.append(metrics.blocked_tips)
        if metrics.first_route_share is not None:
            first_share.append(metrics.first_route_share)
        if metrics.boundary_fraction is not None:
            boundary.append(metrics.boundary_fraction)
        numerator += metrics.conditional_turn_numerator
        denominator += metrics.conditional_turn_denominator

    pooled = (numerator / denominator) if denominator else None
    return {
        "straight_weight": straight_weight,
        "scenes": len(seeds),
        "links": _order(links),
        "occupied_fraction": _order(occupied),
        "first_route_share": _order(first_share),
        "first_route_share_scenes": len(first_share),
        "boundary_fraction": _order(boundary),
        "boundary_fraction_scenes": len(boundary),
        "blocked_tips_total": sum(blocked),
        "blocked_tips": _order(blocked),
        "conditional_turn": {
            "numerator": numerator,
            "denominator": denominator,
            "value": _rounded(pooled),
        },
    }


def benchmark(seed_start=DEFAULT_SEED_START, seeds=DEFAULT_SEEDS, *,
              straight_weights=None, size=None, max_pipes=None,
              scene=0) -> dict:
    """Measure one explicit seed range per straight weight and return the report.

    ``seed_start`` and ``seeds`` give a contiguous non-negative seed range.
    ``straight_weights`` is a sequence of non-negative numbers; ``None`` means
    the generator's default straight weight, and an empty sequence is refused.
    ``size`` and ``max_pipes`` override :class:`LatticeConfig` and are left
    unset to keep its defaults.  ``scene`` picks which scene number each seed
    yields (``0`` is the first).

    Returns a JSON-ready dict with the seed range, sample size, lattice, and one
    entry per weight.  Raises ``TypeError`` or ``ValueError`` before building
    anything when an argument is invalid.
    """
    chosen_seeds = _seeds(seed_start, seeds)
    weights = _weights(straight_weights)
    index = _integer("scene", scene, minimum=0)

    overrides: dict = {}
    if size is not None:
        overrides["size"] = size
    if max_pipes is not None:
        overrides["max_pipes"] = _integer("max_pipes", max_pipes, minimum=1)
    try:
        config = LatticeConfig(**overrides)
    except (TypeError, ValueError) as error:
        raise ValueError(f"invalid lattice: {error}") from error

    return {
        "seed_start": chosen_seeds[0],
        "seeds": len(chosen_seeds),
        "seed_end": chosen_seeds[-1],
        "scene": index,
        "lattice": {
            "size": list(config.size),
            "max_pipes": config.max_pipes,
            "start_margin": config.start_margin,
        },
        "straight_weights": weights,
        "results": [
            _weight_report(weight, chosen_seeds, config, index)
            for weight in weights
        ],
    }


# --- command line ----------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="benchmark_routes",
        description="Summarise generated scenes over one seed range for each "
                    "straight weight. Prints JSON; writes no files.")
    parser.add_argument("--seed-start", type=int, default=DEFAULT_SEED_START,
                        help=f"first seed (default {DEFAULT_SEED_START})")
    parser.add_argument("--seeds", type=int, default=DEFAULT_SEEDS,
                        help=f"how many consecutive seeds (default {DEFAULT_SEEDS})")
    parser.add_argument("--straight-weight", type=float, action="append",
                        metavar="W",
                        help="straight-versus-turn weight; repeat for each run. "
                             "Omit to use the generator default of 4")
    parser.add_argument("--size", type=int, nargs=3, metavar=("NX", "NY", "NZ"),
                        help="lattice size override (default from LatticeConfig)")
    parser.add_argument("--max-pipes", type=int,
                        help="routes per scene override (default from LatticeConfig)")
    parser.add_argument("--scene", type=int, default=0,
                        help="scene number per seed, 0 is the first (default 0)")
    parser.add_argument("--indent", type=int, default=None,
                        help="JSON indent; default is one compact line")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        report = benchmark(
            args.seed_start, args.seeds,
            straight_weights=args.straight_weight,
            size=args.size,
            max_pipes=args.max_pipes,
            scene=args.scene,
        )
    except (TypeError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(json.dumps(report, indent=args.indent, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    raise SystemExit(main())
