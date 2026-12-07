#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Score post-render checkpoints against references, grouped by role.

This is a small CLI run after a render. It reads a JSON manifest shaped like::

    {"checkpoints": [
        {"label": "t01-max", "group": "tuning",
         "reference": "ref/t01-max.ppm", "candidate": "out/t01-max.ppm"},
        {"label": "h01-max", "group": "held-out",
         "reference": "ref/h01-max.ppm", "candidate": "out/h01-max.ppm"}
    ]}

Each ``reference`` and ``candidate`` is an aligned RGB8 P6 PPM file. Paths
without a leading ``/`` are resolved relative to the manifest's directory;
absolute paths are used as given. Nothing is scaled, cropped or aligned.

For every checkpoint the tool reports, via :mod:`compare_silhouette` and
:mod:`compare_frame`:

* silhouette IoU, missing pixels and extra pixels,
* differing RGB byte count, and
* whether the two frames are an exact RGB match.

Totals are reported per group and are never averaged or combined across
'``tuning``' and '``held-out``' so a tuning result cannot hide a held-out
mismatch, or the reverse. The groups always print separately, in that order.

Exit status:

* 0: every checkpoint is an exact RGB match,
* 1: the manifest is valid but at least one checkpoint differs,
* 2: nothing usable was compared (bad arguments, unreadable or invalid JSON,
  no checkpoints, duplicate labels, dimension mismatch, malformed or missing
  image, unknown group).

Read-only: this tool reads the manifest and the PPM files named in it and
writes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from compare_frame import read_ppm
from compare_silhouette import SilhouetteMismatch, compare_silhouette

GROUPS = ("tuning", "held-out")


class CheckpointError(ValueError):
    """The manifest or an image is unusable for scoring."""


@dataclass(frozen=True)
class Score:
    """Metrics for one checkpoint; the group only labels where it belongs."""

    label: str
    group: str
    iou: float
    missing: int
    extra: int
    differing_bytes: int

    @property
    def exact(self):
        return self.differing_bytes == 0


@dataclass(frozen=True)
class GroupSummary:
    group: str
    scores: tuple[Score, ...]
    coincident: bool

    @property
    def exact(self):
        return all(score.exact for score in self.scores)


def load_manifest(path):
    """Return resolved checkpoint entries, or raise CheckpointError."""
    try:
        document = json.loads(path.read_bytes())
    except OSError as error:
        raise CheckpointError(f"{path}: {error}") from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CheckpointError(f"{path}: invalid JSON: {error}") from error

    if not isinstance(document, dict):
        raise CheckpointError(f"{path}: expected a JSON object")
    entries = document.get("checkpoints")
    if not isinstance(entries, list):
        raise CheckpointError(f"{path}: missing 'checkpoints' list")
    if not entries:
        raise CheckpointError(f"{path}: no checkpoints to score")

    base = path.resolve().parent
    seen = set()
    checkpoints = []
    for index, entry in enumerate(entries):
        where = f"{path}: checkpoints[{index}]"
        if not isinstance(entry, dict):
            raise CheckpointError(f"{where}: expected an object")
        label = entry.get("label")
        if not isinstance(label, str) or not label:
            raise CheckpointError(f"{where}: 'label' must be a nonempty string")
        if label in seen:
            raise CheckpointError(f"{where}: duplicate label {label!r}")
        seen.add(label)
        group = entry.get("group")
        if group not in GROUPS:
            raise CheckpointError(
                f"{where}: 'group' must be one of {', '.join(GROUPS)}"
            )
        paths = []
        for key in ("reference", "candidate"):
            value = entry.get(key)
            if not isinstance(value, str) or not value:
                raise CheckpointError(
                    f"{where}: {key!r} must be a nonempty path string"
                )
            image = Path(value)
            paths.append(image if image.is_absolute() else base / image)
        reference, candidate = paths
        checkpoints.append(
            {"label": label, "group": group,
             "reference": reference, "candidate": candidate}
        )
    return checkpoints


def _count_differing_bytes(reference, candidate):
    if len(reference) != len(candidate):
        raise CheckpointError("rasters differ in length")
    # Zip equal-length byte strings; count channel values that differ.
    return sum(left != right for left, right in zip(reference, candidate))


def score_checkpoint(checkpoint):
    """Score one resolved entry by reading both PPMs; raise CheckpointError."""
    label = checkpoint["label"]
    frames = []
    for key in ("reference", "candidate"):
        path = checkpoint[key]
        try:
            frames.append(read_ppm(path))
        except OSError as error:
            raise CheckpointError(f"{label}: {key} {path}: {error}") from error
        except ValueError as error:
            raise CheckpointError(
                f"{label}: {key} {path}: {error}"
            ) from error

    try:
        silhouette = compare_silhouette(*frames)
    except SilhouetteMismatch as error:
        raise CheckpointError(f"{label}: {error}") from error
    except ValueError as error:
        raise CheckpointError(f"{label}: {error}") from error

    reference = frames[0][2]
    candidate = frames[1][2]
    coincident = reference == candidate
    differing = _count_differing_bytes(reference, candidate)
    if coincident != (differing == 0):
        raise CheckpointError(f"{label}: inconsistent RGB comparison")
    return Score(
        label=label,
        group=checkpoint["group"],
        iou=silhouette.iou,
        missing=silhouette.missing,
        extra=silhouette.extra,
        differing_bytes=differing,
    )


def group_verb(score):
    return "MATCH  " if score.exact else "MISMATCH"


def format_report(summaries):
    """Render the per-checkpoint lines and one summary per group."""
    lines = []
    for summary in summaries:
        header = f"[{summary.group}] {len(summary.scores)} checkpoint(s)"
        if summary.coincident:
            header += " (identical reference and candidate)"
        lines.append(header)
        for score in summary.scores:
            lines.append(
                f"  {group_verb(score)} {score.label}: "
                f"IoU {score.iou:.6f}, "
                f"missing {score.missing}, extra {score.extra}, "
                f"differing RGB bytes {score.differing_bytes}"
            )
        total = len(summary.scores)
        exact = sum(score.exact for score in summary.scores)
        lines.append(f"  {summary.group} total: {exact}/{total} exact")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Score post-render checkpoints from a JSON manifest."
    )
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args(argv)

    try:
        checkpoints = load_manifest(args.manifest)
        scores = [score_checkpoint(checkpoint) for checkpoint in checkpoints]
    except CheckpointError as error:
        print(f"score_checkpoints: {error}", file=sys.stderr)
        return 2

    by_group = {}
    for checkpoint, score in zip(checkpoints, scores):
        by_group.setdefault(score.group, []).append(score)

    try:
        summaries = []
        for group in GROUPS:
            group_scores = by_group.get(group)
            if not group_scores:
                continue
            coincident = all(
                checkpoint["reference"] == checkpoint["candidate"]
                for checkpoint in checkpoints
                if checkpoint["group"] == group
            )
            summaries.append(
                GroupSummary(group, tuple(group_scores), coincident)
            )
    except OSError as error:
        print(f"score_checkpoints: {error}", file=sys.stderr)
        return 2

    print("\n".join(format_report(summaries)))
    return 0 if all(score.exact for score in scores) else 1


if __name__ == "__main__":
    sys.exit(main())
