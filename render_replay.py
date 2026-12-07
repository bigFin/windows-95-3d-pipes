# SPDX-License-Identifier: GPL-3.0-only
"""Render an independently specified pipe checkpoint, without the public shader."""

import argparse
from functools import lru_cache
import math
from pathlib import Path

from fidelity.camera import projection_matrix
from fidelity.mesh import cylinder, elbow, round_cap
from fidelity.offscreen import render
from fidelity.replay import load, pieces_at, rotate


def _mesh(shape, radius, span, sides, steps, axial):
    if shape == "straight":
        return cylinder(radius, span, sides, axial_steps=axial)
    if shape == "elbow":
        return elbow(radius, span, sides, steps)
    return round_cap(radius, span, sides, steps)


def _pose(mesh, origin, forward, up):
    """Apply the replay basis once per piece rather than validating every vertex."""
    rx, ry, rz = rotate(forward, up, (1, 0, 0))
    ux, uy, uz = map(float, up)
    fx, fy, fz = map(float, forward)
    ox, oy, oz = map(float, origin)

    def rotation(v):
        x, y, z = v
        return x*rx + y*ux + z*fx, x*ry + y*uy + z*fy, x*rz + y*uz + z*fz

    def vertex(position, normal):
        x, y, z = rotation(position)
        return ((ox+x, oy+y, oz+z), rotation(normal))

    return [tuple(vertex(p, n) for p, n in triangle) for triangle in mesh]


def build_draws(pieces, sides, steps, *, cap_steps=None):
    """Build ordered draws from already selected piece events."""
    # Regular-grid routes use a small number of shared shapes. The cache is
    # local to one draw generation and cannot retain previous scenes.
    local_mesh = lru_cache(maxsize=64)(_mesh)
    for piece in pieces:
        shape = piece["shape"]
        subdivisions = cap_steps if shape == "round_cap" and cap_steps is not None else steps
        mesh = local_mesh(shape, piece["radius"], piece["span"], sides,
                          subdivisions, piece.get("axial_steps", 1))
        yield (_pose(mesh, piece["origin"], piece["forward"], piece["up"]), tuple(piece["rgb"]))


def draws_at(events, frame, sides, steps, *, cap_steps=None):
    yield from build_draws(pieces_at(events, frame), sides, steps, cap_steps=cap_steps)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path, help="new RGB8 PPM path")
    parser.add_argument("--frame", type=int, required=True)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fov-y", type=float, required=True)
    parser.add_argument("--near", type=float, required=True)
    parser.add_argument("--far", type=float, required=True)
    parser.add_argument("--distance", type=float, required=True)
    parser.add_argument("--sides", type=int, default=16)
    parser.add_argument("--steps", type=int, default=8)
    parser.add_argument("--cap-steps", type=int, help="latitude steps for round caps; defaults to --steps")
    parser.add_argument("--depth-compare", choices=("less", "lequal"), default="lequal",
                        help="whether a fragment at equal depth can replace an earlier one")
    parser.add_argument("--diffuse-light", nargs=3, type=float, metavar=("X", "Y", "Z"),
                        help="try vertex diffuse lighting in a world-space direction")
    parser.add_argument("--material", nargs=3, type=float,
                        metavar=("AMBIENT", "SPECULAR", "SHININESS"),
                        help="try ambient and specular terms with --diffuse-light")
    args = parser.parse_args(argv)
    if args.frame < 0:
        parser.error("--frame must be nonnegative")
    if not math.isfinite(args.distance) or args.distance <= 0:
        parser.error("--distance must be finite and positive")
    if args.material is not None and args.diffuse_light is None:
        parser.error("--material requires --diffuse-light")
    try:
        projection = projection_matrix(args.width, args.height, args.fov_y,
                                       args.near, args.far)
        rgb, renderer = render(args.width, args.height, projection, args.distance,
                               list(draws_at(load(args.replay)["events"], args.frame,
                                             args.sides, args.steps, cap_steps=args.cap_steps)),
                               light_direction=args.diffuse_light, material=args.material,
                               depth_compare=args.depth_compare)
        if len(rgb) != args.width * args.height * 3:
            raise RuntimeError("renderer returned the wrong number of RGB bytes")
        with args.output.open("xb") as output:
            output.write(f"P6\n{args.width} {args.height}\n255\n".encode() + rgb)
    except (OSError, TypeError, ValueError, RuntimeError) as error:
        parser.exit(2, f"render_replay: {error}\n")
    print(f"{args.output}: frame {args.frame}, {args.width}x{args.height}, {renderer}")


if __name__ == "__main__":
    main()
