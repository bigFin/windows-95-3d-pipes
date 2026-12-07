# SPDX-License-Identifier: GPL-3.0-only
"""Independent, validated replay input contract for the Pipes fidelity wave.

This module reads a replay file and answers one question: which pipe pieces are
on screen at a given frame, and where does a piece's local geometry sit in
world space. It is deliberately small and written from scratch; it does not
read or generate traces, and it makes no claim about what the original
screensaver actually does. It only defines a stable intermediate format so the
renderer, the comparison tools, and synthetic tests can agree on inputs.

File format
-----------
A replay file is a JSON object with a single required key, ``events``, whose
value is a list. Each event is an object with:

* ``frame``: a non-negative integer, the frame on which the event takes
  effect.
* ``kind``: either ``"clear"`` or ``"piece"``.

A ``"clear"`` event has no other fields. It drops every piece that started
earlier, so the screen is empty from that frame onward until new pieces appear.

A ``"piece"`` event adds one pipe segment that stays visible until the next
clear. Its fields are:

 * ``shape``: ``"straight"``, ``"elbow"``, or ``"round_cap"``.
 * ``origin``: ``[x, y, z]`` centre of the starting plane, or of the round cap.
* ``forward``: ``[x, y, z]`` unit signed-cardinal direction of travel.
* ``up``: ``[x, y, z]`` unit signed-cardinal perpendicular to ``forward``.
* ``radius``: positive tube radius.
* ``span``: for a straight pipe, its length along ``forward``; for an elbow,
   its bend radius; for a round cap, its radius along ``forward``.
* ``rgb``: ``[r, g, b]`` with each channel in ``[0, 1]``.

Signed cardinal means every component of ``forward`` and ``up`` is ``-1``,
``0`` or ``1`` and exactly one component is non-zero. Forward and up must be
perpendicular, so they never share the non-zero axis.

Events may share a frame. The list itself must be ordered so that ``frame``
never decreases; events on the same frame keep their file order when replayed.

Conventions
-----------
``right = up cross forward`` and local geometry uses x = right, y = up,
z = forward, which is a right-handed basis. :func:`rotate` maps a local vector
into that basis and :func:`to_world` adds the origin. A straight pipe runs from
its origin to ``origin + forward * span``; an elbow already has its
``forward``/``up`` frame fixed here, so callers that build geometry only need
the origin, frame, radius and span. Straight pieces may also set
``axial_steps``. Without it, the replay renderer uses a single strip.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

Vec = tuple

SHAPES = ("straight", "elbow", "round_cap")
CARDINALS = (-1, 0, 1)


# --- small validators ------------------------------------------------------

def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _number(name: str, value: Any) -> float:
    """Return ``value`` as a float, rejecting ``bool`` and non-numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {type(value).__name__}")
    result = float(value)
    _require(math.isfinite(result), f"{name} must be finite, got {value!r}")
    return result


def _vector(tag: str, value: Any, length: int = 3) -> Vec:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{tag} must be a list of {length} numbers")
    _require(len(value) == length, f"{tag} must have {length} components, got {len(value)}")
    return tuple(_number(f"{tag}[{i}]", item) for i, item in enumerate(value))


def _cardinal(tag: str, value: Any) -> Vec:
    vec = _vector(tag, value)
    _require(
        all(component in CARDINALS for component in vec),
        f"{tag} must be a signed cardinal vector, got {list(vec)!r}",
    )
    non_zero = sum(1 for component in vec if component != 0)
    _require(non_zero == 1, f"{tag} must name exactly one axis, got {list(vec)!r}")
    return vec


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec, b: Vec) -> Vec:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


# --- event validation ------------------------------------------------------

def _validate_event(index: int, raw: Any) -> dict:
    """Return a normalised copy of one event or raise ``ValueError``."""
    if not isinstance(raw, Mapping):
        raise ValueError(f"events[{index}] must be an object")
    if "frame" not in raw:
        raise ValueError(f"events[{index}] is missing 'frame'")
    frame = raw["frame"]
    if isinstance(frame, bool) or not isinstance(frame, int):
        raise ValueError(f"events[{index}].frame must be an int, got {type(frame).__name__}")
    _require(frame >= 0, f"events[{index}].frame must be non-negative, got {frame}")

    kind = raw.get("kind")
    if kind == "clear":
        extra = set(raw) - {"frame", "kind"}
        _require(not extra, f"events[{index}] clear has unexpected fields: {sorted(extra)}")
        return {"frame": frame, "kind": "clear"}
    if kind != "piece":
        raise ValueError(f"events[{index}].kind must be 'clear' or 'piece', got {kind!r}")

    required = {"frame", "kind", "shape", "origin", "forward", "up", "radius", "span", "rgb"}
    missing = required - set(raw)
    _require(not missing, f"events[{index}] piece is missing fields: {sorted(missing)}")
    extra = set(raw) - required - {"axial_steps"}
    _require(not extra, f"events[{index}] piece has unexpected fields: {sorted(extra)}")

    shape = raw["shape"]
    _require(shape in SHAPES, f"events[{index}].shape must be one of {SHAPES}, got {shape!r}")

    origin = _vector(f"events[{index}].origin", raw["origin"])
    forward = _cardinal(f"events[{index}].forward", raw["forward"])
    up = _cardinal(f"events[{index}].up", raw["up"])
    _require(
        _dot(forward, up) == 0,
        f"events[{index}].forward and up must be perpendicular, got {list(forward)!r} and {list(up)!r}",
    )

    radius = _number(f"events[{index}].radius", raw["radius"])
    _require(radius > 0, f"events[{index}].radius must be positive, got {radius}")
    span = _number(f"events[{index}].span", raw["span"])
    _require(span > 0, f"events[{index}].span must be positive, got {span}")

    rgb = _vector(f"events[{index}].rgb", raw["rgb"])
    _require(
        all(0.0 <= channel <= 1.0 for channel in rgb),
        f"events[{index}].rgb channels must be in [0, 1], got {list(rgb)!r}",
    )

    piece = {
        "frame": frame,
        "kind": "piece",
        "shape": shape,
        "origin": origin,
        "forward": forward,
        "up": up,
        "radius": radius,
        "span": span,
        "rgb": rgb,
    }
    if "axial_steps" in raw:
        steps = raw["axial_steps"]
        _require(shape == "straight", f"events[{index}] axial_steps is for straight pieces only")
        _require(type(steps) is int and steps >= 1,
                 f"events[{index}].axial_steps must be a positive integer")
        piece["axial_steps"] = steps
    return piece


def _validate_events(raw: Any) -> list:
    if not isinstance(raw, (list, tuple)):
        raise ValueError("'events' must be a list")
    events = [_validate_event(i, item) for i, item in enumerate(raw)]
    last = 0
    for index, event in enumerate(events):
        frame = event["frame"]
        _require(
            frame >= last,
            f"events[{index}].frame {frame} is earlier than the previous frame {last}",
        )
        last = frame
    return events


def load(path: str | Path) -> dict:
    """Load and validate a replay file, returning ``{"events": [...]}``.

    ``ValueError`` is raised for a bad structure or value and ``OSError`` for
    an unreadable file. Unknown top-level keys are rejected so typos surface
    early.
    """
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ValueError(f"{path}: top level must be a JSON object")
    extra = set(data) - {"events"}
    if extra:
        raise ValueError(f"{path}: unexpected top-level fields: {sorted(extra)}")
    if "events" not in data:
        raise ValueError(f"{path}: missing 'events'")
    return {"events": _validate_events(data["events"])}


# --- replay ---------------------------------------------------------------

def pieces_at(events: Iterable[Mapping], frame: int) -> tuple:
    """Return the active piece events at ``frame`` as a tuple of dicts.

    Events are applied in order. A ``"clear"`` event drops the pieces collected
    so far; a ``"piece"`` event appends one. Events with a frame greater than
    ``frame`` are ignored, so replay is a pure function of the input prefix.
    The events must already be validated (see :func:`load`).
    """
    if isinstance(frame, bool) or not isinstance(frame, int):
        raise ValueError(f"frame must be an int, got {type(frame).__name__}")
    if frame < 0:
        raise ValueError(f"frame must be non-negative, got {frame}")

    active: list = []
    last = 0
    for index, event in enumerate(events):
        event_frame = event["frame"]
        _require(
            event_frame >= last,
            f"events[{index}].frame {event_frame} is earlier than the previous frame {last}",
        )
        last = event_frame
        if event_frame > frame:
            break
        if event["kind"] == "clear":
            active.clear()
        else:
            active.append(dict(event))
    return tuple(active)


# --- coordinate helpers ----------------------------------------------------

def rotate(forward: Sequence[float], up: Sequence[float], vector: Sequence[float]) -> Vec:
    """Rotate local ``vector`` into the frame with x=right, y=up, z=forward.

    ``right`` is ``up cross forward``, so ``(right, up, forward)`` is a
    right-handed basis for orthogonal unit inputs.
    """
    f = _vector("forward", forward)
    u = _vector("up", up)
    v = _vector("vector", vector)
    r = _cross(u, f)
    return (
        v[0] * r[0] + v[1] * u[0] + v[2] * f[0],
        v[0] * r[1] + v[1] * u[1] + v[2] * f[1],
        v[0] * r[2] + v[1] * u[2] + v[2] * f[2],
    )


def to_world(origin: Sequence[float], forward: Sequence[float], up: Sequence[float], point: Sequence[float]) -> Vec:
    """Map local ``point`` into world space: ``origin + rotate(forward, up, point)``."""
    o = _vector("origin", origin)
    rotated = rotate(forward, up, point)
    return (o[0] + rotated[0], o[1] + rotated[1], o[2] + rotated[2])
