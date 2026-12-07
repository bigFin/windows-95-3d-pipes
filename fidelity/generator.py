# SPDX-License-Identifier: GPL-3.0-only
"""Independent deterministic 3D cardinal-lattice route generator.

This is a hypothesis about *shape*, not a reconstruction of the original. It
does not read captures, traces, or the original program, and it does not try
to reproduce Windows' random number generator, exact rules, or exact route
lengths. Instead it grows a small, fully specified toy model whose output is
ordered integer lattice nodes, so a caller can hand each route to
:func:`fidelity.route.pipe_pieces` and compare the *kind* of growth against
real evidence later.

Assumptions, stated plainly
---------------------------
* **Single by default, approximate Multiple by opt-in.** Single grows one
  pipe to a stop before starting the next. Multiple fills up to two active
  slots and rotates their tips one link at a time. Neither mode models the
  original start distribution or spawn cadence.
* **Cardinal unit steps on a cubic lattice.** Every move changes exactly one
  coordinate by one, so each route is a walk of integer nodes and every step
  is one pipe link. Node ``(x, y, z)`` means the integer lattice, the same
  coordinate space ``fidelity/route.py`` and ``src/gen_routes.py`` use.
* **Shared occupancy over the whole scene.** A node may be visited only once
  per scene, by any route. A start node and every moved-to node are claimed
  together, so two pipes can never share a node even after the scene starts a
  new route.
* **Blocked ends are ordinary.** A route stops when its policy leaves no
  legal neighbour, or when every neighbour is occupied or out of bounds. A
  start with no legal first step yields a one-node route. A scene stops when
  no free start node remains or when its ``max_pipes`` bound is reached.
* **Scene reset is explicit.** :meth:`Generator.scene` builds a fresh,
  independent scene with a new occupancy set and a scene-level random stream.
  The parent decides when a scene ends; this module never merges two scenes'
  occupancy.
* **The straight-versus-turn policy is a knob, not a measurement.** See
  :class:`TurnPolicy`. Nothing here claims the original's turn rate.

Differences from the existing prototype scheduler
-------------------------------------------------
``src/gen_routes.py`` grows several pipes at once, requires two straights
after a turn, prefers cells inside a free 2x2x2 block to force a full fill,
and assumes every node is eventually occupied. This module defaults to one
active pipe, has no fill heuristic, and allows the scene to end with free
nodes. It is a separate hypothesis, not a claim about the original.
"""

from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "AXES",
    "DIRECTIONS",
    "Generator",
    "LatticeConfig",
    "Route",
    "Scene",
    "TurnPolicy",
    "make_policy",
]

AXES = (0, 1, 2)

# The six unit directions, sign first then axis, in one stable order. The
# order only lists candidate moves; the seeded policy choice decides the route.
DIRECTIONS = (
    (1, 0, 0), (-1, 0, 0),
    (0, 1, 0), (0, -1, 0),
    (0, 0, 1), (0, 0, -1),
)


# --- validators ------------------------------------------------------------

def _number(name: str, value: Any, *, minimum: float, allow_zero: bool) -> float:
    """Return ``value`` as a finite float within ``minimum``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if allow_zero:
        if result < minimum:
            raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    elif result <= minimum:
        raise ValueError(f"{name} must be greater than {minimum}, got {value!r}")
    return result


def _integer(name: str, value: Any, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    return value


# --- configuration ---------------------------------------------------------

@dataclass(frozen=True)
class LatticeConfig:
    """Size and shape of one lattice scene in zero-based integer nodes.

    The world is an axis-aligned box from ``(0, 0, 0)`` to ``(size - 1)`` in
    each axis, so ``size`` lists the number of nodes on the X, Y and Z axes.
    The default ``size=(15, 11, 15)`` comes from an aggregate of observed
    first scenes: extents ``X/Z = -49..49`` and ``Y = -35..35`` on a 7-unit
    step give 15 × 11 × 15 codes. That is evidence about the box a route may
    use, not proof about original RNG, start distribution, or collision
    rules. ``start_margin`` keeps starts that many nodes away from every
    boundary face; ``0`` allows any node. ``max_pipes`` caps how many routes
    one scene may start. The observed scenes each introduced five routes, so
    five is the default hypothesis, not a measured rule. The cap may exceed
    the node count; the scene then ends ``"full"`` once no start node is free.
    """

    size: tuple = (15, 11, 15)
    start_margin: int = 0
    max_pipes: int = 5

    def __post_init__(self) -> None:
        if isinstance(self.size, (str, bytes)) or not isinstance(
                self.size, (list, tuple)):
            raise TypeError(
                f"size must be a sequence of 3 integers, got "
                f"{type(self.size).__name__}"
            )
        if len(self.size) != 3:
            raise ValueError(f"size needs 3 entries, got {len(self.size)}")
        faces = tuple(_integer(f"size[{index}]", value, minimum=1)
                      for index, value in enumerate(self.size))
        object.__setattr__(self, "size", faces)
        _integer("start_margin", self.start_margin, minimum=0)
        _integer("max_pipes", self.max_pipes, minimum=1)
        if 2 * self.start_margin + 1 > min(faces):
            raise ValueError(
                f"start_margin ({self.start_margin}) leaves no start node on a "
                f"size of {faces}"
            )

    @property
    def cells(self) -> int:
        return self.size[0] * self.size[1] * self.size[2]

    def start_lo(self, axis: int) -> int:
        return self.start_margin

    def start_hi(self, axis: int) -> int:
        return self.size[axis] - 1 - self.start_margin

    def contains(self, node: tuple) -> bool:
        """True when ``node`` is an integer lattice node inside the box."""
        return (isinstance(node, tuple)
                and len(node) == 3
                and all(isinstance(value, int) and not isinstance(value, bool)
                        and 0 <= value < self.size[index]
                        for index, value in enumerate(node)))


@dataclass(frozen=True)
class TurnPolicy:
    """Configurable straight-versus-turn weighting with an optional cap.

    ``straight_weight`` applies to the only possible continuing direction.
    ``turn_weight`` applies separately to each available perpendicular direction.
    The reversal leads to an occupied node and is never a candidate. A move with
    weight zero is never chosen while a positive-weight candidate exists; when
    none does (for example a straight-only policy that must turn), the choice
    is uniform over the remaining candidates, not fixed by list order.

    ``max_straight``, when not ``None``, drops moves that continue the
    current straight run once a route has already taken that many in a row,
    so a turn wins whenever one is free. It is a preference in one direction
    only: if every legal move continues the run, the route takes one, because
    a lattice boxed into a straight-only gap is still not blocked. Straight
    runs therefore stay at or below ``max_straight`` wherever a turn exists,
    and may exceed it only where none does. The run counter starts at 1 on
    the first step and after every turn, so ``max_straight=1`` means "turn
    now" and ``max_straight=0`` means "turn if possible". A reversal is not a
    legal move in any case, so "turn" here means the two perpendicular axes.
    A policy with every turn weight zero and no cap glides straight to the
    wall; that is allowed, but it is a poor default.

    In open space the defaults give one straight direction weight four
    and four turns weight one each: the combined turn chance is 1/2.
    With fewer legal moves it changes. These are provisional weights,
    not the original rule.

    A policy is a hypothesis knob, not an observed original rule.
    """

    straight_weight: float = 4.0
    turn_weight: float = 1.0
    max_straight: int | None = None

    def __post_init__(self) -> None:
        for name in ("straight_weight", "turn_weight"):
            object.__setattr__(self, name, _number(name, getattr(self, name), minimum=0.0,
                                                   allow_zero=True))
        if self.max_straight is not None:
            _integer("max_straight", self.max_straight, minimum=0)
        if not (self.straight_weight or self.turn_weight):
            raise ValueError("policy needs at least one positive weight")


def make_policy(
    *,
    straight_weight: float = 4.0,
    turn_weight: float = 1.0,
    max_straight: int | None = None,
) -> TurnPolicy:
    """Validate plain arguments and return a :class:`TurnPolicy`.

    Accepts the same values as the dataclass, but runs the checks up front so
    a single call from config or a CLI reports a clear error.
    """
    return TurnPolicy(
        straight_weight=straight_weight,
        turn_weight=turn_weight,
        max_straight=max_straight,
    )


# --- results ---------------------------------------------------------------

@dataclass(frozen=True)
class Route:
    """One finished pipe as ordered integer lattice nodes.

    ``nodes`` runs from the start node to the last moved-to node, so
    ``length`` is its node count and ``links`` is ``length - 1``. ``steps``
    holds one unit direction per link (empty for a one-node route) and
    ``turns`` the link indices that changed axis.

    ``stopped`` is the end reason:

    * ``"blocked"`` - the tip has zero free in-box cardinal neighbours: every
      neighbour is occupied or outside the lattice. This run-time check is
      evaluated from the final node, not only inferred from the last decision;
    * ``"initial"`` - there was no legal move on the route's first turn
      (a one-node route).

    All 20 observed terminal updates in the aggregate evidence had a tip with
    zero free in-bounds cardinal neighbours, so ``"blocked"`` is the expected
    normal end. A policy only chooses among legal neighbours and never adds a
    separate stop reason.
    """

    scene: int
    index: int
    nodes: tuple
    steps: tuple
    turns: tuple
    stopped: str

    @property
    def length(self) -> int:
        return len(self.nodes)

    @property
    def links(self) -> int:
        return len(self.steps)

    @property
    def start(self) -> tuple:
        return self.nodes[0]

    @property
    def end(self) -> tuple:
        return self.nodes[-1]

    def straight_count(self) -> int:
        return self.links - len(self.turns)

    def elbow_count(self) -> int:
        return len(self.turns)


@dataclass(frozen=True)
class Scene:
    """One seeded, independent scene: `routes` in order, plus its occupancy.

    ``terminated`` is ``"cap"`` when the route count reached
    ``config.max_pipes``, or ``"full"`` when no start node remained before
    reaching the cap. ``occupied`` is a sorted tuple of every claimed node.
    ``stop_reasons`` counts the routes by end reason.

    ``growth`` is ``None`` in Single mode. In Multiple mode it is a tuple
    of ``(route_index, progress)`` pairs in claim order: 0 is the start and
    each subsequent progress value is the one-based link index.
    """

    seed: int
    number: int
    config: LatticeConfig
    policy: TurnPolicy
    routes: tuple = field(default=())
    occupied: tuple = field(default=())
    terminated: str = "full"
    growth: tuple | None = None

    @property
    def stop_reasons(self) -> dict:
        counts: dict = {}
        for route in self.routes:
            counts[route.stopped] = counts.get(route.stopped, 0) + 1
        return counts

    @property
    def free_left(self) -> int:
        return self.config.cells - len(self.occupied)

    def route_points(self, index: int) -> list:
        """Return one route's nodes as ``[x, y, z]`` lists for the replay tool."""
        return [list(node) for node in self.routes[index].nodes]


# --- generator -------------------------------------------------------------

class Generator:
    """Seeded generator of Single or approximate Multiple scenes.

    ``Generator(seed)`` derives a separate deterministic seed for every
    ``(seed, scene number)`` pair. Nothing
    in a scene depends on another scene, so ``scene(0)`` is the same no matter
    when it is asked for; the same seed always rebuilds every scene, and
    different seeds give different layouts. This module promises
    reproducibility for a given Python version, not a cross-version byte
    guarantee: the ``random`` module documents that its sequence may change
    between versions, so pin it when a layout must survive an upgrade.

    :meth:`scene` advances an internal counter and is called in order.
    :meth:`reset` sets the counter back to zero. Scenes never share
    occupancy.
    """

    def __init__(self, seed: int, config: LatticeConfig | None = None,
                 policy: TurnPolicy | None = None, *, mode: str = "single") -> None:
        _integer("seed", seed, minimum=0)
        if config is not None and not isinstance(config, LatticeConfig):
            raise TypeError("config must be a LatticeConfig")
        if policy is not None and not isinstance(policy, TurnPolicy):
            raise TypeError("policy must be a TurnPolicy")
        if not isinstance(mode, str):
            raise TypeError("mode must be a string")
        if mode not in ("single", "multiple"):
            raise ValueError("mode must be 'single' or 'multiple'")
        self._seed = seed
        self._config = LatticeConfig() if config is None else config
        self._policy = make_policy() if policy is None else policy
        self._mode = mode
        self._next = 0

    @property
    def seed(self) -> int:
        return self._seed

    @property
    def config(self) -> LatticeConfig:
        return self._config

    @property
    def policy(self) -> TurnPolicy:
        return self._policy

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def next_scene_number(self) -> int:
        return self._next

    def reset(self) -> None:
        """Set the scene counter back to zero; replay then repeats scene 0."""
        self._next = 0

    def scene(self) -> Scene:
        """Build the next scene, regardless of previous scenes' outcome."""
        number = self._next
        rng = random.Random(_scene_key(self._seed, number))
        config = self._config
        policy = self._policy
        occupied: set = set()

        starts = [
            (x, y, z)
            for x in range(config.start_lo(0), config.start_hi(0) + 1)
            for y in range(config.start_lo(1), config.start_hi(1) + 1)
            for z in range(config.start_lo(2), config.start_hi(2) + 1)
        ]

        growth = None
        if self._mode == "multiple":
            routes, growth = _grow_multiple(config, policy, number, starts,
                                            occupied, rng)
        else:
            routes = []
            while len(routes) < config.max_pipes:
                free = [node for node in starts if node not in occupied]
                if not free:
                    break
                start = free[rng.randrange(len(free))]
                routes.append(_grow(config, policy, number, len(routes), start,
                                    occupied, rng))

        result = Scene(
            seed=self._seed,
            number=number,
            config=config,
            policy=policy,
            routes=tuple(routes),
            occupied=tuple(sorted(occupied)),
            terminated="cap" if len(routes) == config.max_pipes else "full",
            growth=growth,
        )
        self._next = number + 1
        return result


def _grow_multiple(config: LatticeConfig, policy: TurnPolicy, scene: int,
                   starts: list, occupied: set,
                   rng: random.Random) -> tuple[list[Route], tuple]:
    """Claim starts into open slots, then take the oldest queued tip's turn."""
    active: deque[_Tip] = deque()
    finished: dict[int, Route] = {}
    growth: list[tuple[int, int]] = []
    started = 0
    starts_exhausted = False
    while True:
        while len(active) < 2 and started < config.max_pipes and not starts_exhausted:
            free = [node for node in starts if node not in occupied]
            if not free:
                starts_exhausted = True  # Claimed nodes are never released.
                break
            start = free[rng.randrange(len(free))]
            occupied.add(start)
            active.append(_Tip(started, [start]))
            growth.append((started, 0))
            started += 1
        if not active:
            break
        tip = active.popleft()
        if tip.advance(config, policy, occupied, rng):
            growth.append((tip.index, len(tip.steps)))
            active.append(tip)
        else:
            finished[tip.index] = tip.finish(config, scene, occupied)
    return [finished[index] for index in range(started)], tuple(growth)


def _grow(config: LatticeConfig, policy: TurnPolicy, scene: int, index: int,
          start: tuple, occupied: set, rng: random.Random) -> Route:
    """Grow one route from ``start`` and claim every node it visits."""
    tip = _Tip(index, [start])
    occupied.add(start)
    while tip.advance(config, policy, occupied, rng):
        pass
    return tip.finish(config, scene, occupied)


@dataclass
class _Tip:
    index: int
    nodes: list
    steps: list = field(default_factory=list)
    turns: list = field(default_factory=list)
    straights: int = 0

    def advance(self, config: LatticeConfig, policy: TurnPolicy,
                occupied: set, rng: random.Random) -> bool:
        """Claim one legal neighbour using the current scene occupancy."""
        head = self.nodes[-1]
        previous = self.steps[-1] if self.steps else None
        legal: list = []
        for direction in DIRECTIONS:
            if previous is not None and direction == _negate(previous):
                continue  # a reversal would revisit the previous node
            candidate = (head[0] + direction[0], head[1] + direction[1],
                         head[2] + direction[2])
            if config.contains(candidate) and candidate not in occupied:
                legal.append(direction)

        if not legal:
            return False

        candidates = legal
        if policy.max_straight is not None and self.straights >= policy.max_straight:
            # The cap caps straight runs. Keep only the moves that reset the
            # run (anything collinear with ``previous`` continues it), and
            # only skip a straight when a run-resetting move exists: a route
            # boxed into a straight-only gap still takes it rather than
            # stopping, so the cap never manufactures a blocked end.
            turning = [direction for direction in legal
                       if not _continues(direction, previous)]
            if turning:
                candidates = turning
            else:
                candidates = legal

        pick = _weighted_pick(candidates, previous, policy, rng)
        candidate = (head[0] + pick[0], head[1] + pick[1], head[2] + pick[2])
        occupied.add(candidate)
        self.nodes.append(candidate)
        self.steps.append(pick)
        if _continues(pick, previous):
            self.straights += 1
        else:
            if previous is not None:
                self.turns.append(len(self.steps) - 1)
            self.straights = 1
        return True

    def finish(self, config: LatticeConfig, scene: int, occupied: set) -> Route:
        # Independently verify that this tip has no free neighbour, including
        # starts that never moved (recorded as "initial").
        stopped = _stop_reason(config, self.nodes[-1], occupied)
        return Route(
            scene=scene,
            index=self.index,
            nodes=tuple(self.nodes),
            steps=tuple(self.steps),
            turns=tuple(self.turns),
            stopped=stopped if self.steps else "initial",
        )


def _weighted_pick(candidates: list, previous: tuple | None, policy: TurnPolicy,
                   rng: random.Random) -> tuple:
    """Choose among legal directions, falling back to uniform if all are unweighted."""
    if previous is None:
        return candidates[rng.randrange(len(candidates))]
    weights = [policy.straight_weight if d == previous else policy.turn_weight
               for d in candidates]
    largest = max(weights)
    if not largest:
        return candidates[rng.randrange(len(candidates))]
    # Keep the sum finite even when all supplied weights are near float max.
    weights = [weight / largest for weight in weights]
    target = rng.random() * sum(weights)
    running = 0.0
    for direction, weight in zip(candidates, weights, strict=True):
        running += weight
        if target < running:
            return direction
    return next(d for d, w in zip(reversed(candidates), reversed(weights), strict=True) if w)


def _stop_reason(config: LatticeConfig, node: tuple, occupied: set) -> str:
    """Return ``"blocked"`` when ``node`` has no free in-box neighbour.

    The check is run on the final tip, so a route's recorded reason comes
    from the scene's occupancy rather than from whatever the growth loop broke
    on. It is also a cheap independent cross-check for tests.
    """
    for direction in DIRECTIONS:
        candidate = (node[0] + direction[0], node[1] + direction[1],
                     node[2] + direction[2])
        if config.contains(candidate) and candidate not in occupied:
            raise ValueError(
                f"node {node!r} still has a free neighbour {candidate!r}; a "
                "route may not be reported blocked"
            )
    return "blocked"


def _continues(direction: tuple, previous: tuple | None) -> bool:
    """True when ``direction`` would extend the straight run started by ``previous``.

    The first step has no previous step, so nothing continues it yet.
    """
    return previous is not None and direction == previous


def _negate(direction: tuple) -> tuple:
    return (-direction[0], -direction[1], -direction[2])


def _scene_key(seed: int, number: int) -> int:
    """Map a pair of nonnegative integers to one seed without dropping bits."""
    diagonal = seed + number
    return diagonal * (diagonal + 1) // 2 + number
