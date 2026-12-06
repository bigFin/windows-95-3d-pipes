"""Render frozen frames of the prototype with the packaged preview helper.

Why this exists (cheap reference-comparison hook)
-------------------------------------------------
The prototype shader is a pure function of (iTime, pixel, iResolution).  For a
future pixel-exact comparison against a named Windows build, the only thing that
must be reproduced is the shader's output for a fixed iTime at a fixed size.
This script fixes iTime, renders with the shipped llvmpipe path, and writes

    out/frames/<name>.rgba   raw RGBA8, 384x216, exactly as the helper emits
    out/frames/<name>.ppm    the same pixels as a lossless PPM for eyeballing

Because there is no feedback and llvmpipe is deterministic, rerunning the same
command must reproduce byte-identical .rgba files; the script checks that by
regenerating once in memory.

Usage
    # The PaperToy preview helper is a packaged tool, not part of this repo.
    # Point at it explicitly, either way:
    export PAPERTOY_GLSL_HELPER=/path/to/papertoy/libexec/validate-glsl
    python3 render_frame.py --helper /path/to/papertoy/libexec/validate-glsl \
        --glsl proto/pipes-shared.glsl --time 1.60 --name scene0-50
    python3 render_frame.py --glsl proto/pipes-shared.glsl --freeze 0 62
    python3 render_frame.py --glsl proto/pipes-shared.glsl --sheet

--sheet renders 0/25/50/75/100 percent of every scene and prints the times.

The helper must accept `--preview-glsl`, read GLSL on stdin, and write the
header below followed by raw RGBA8 pixels at the header's size. The packaged
PaperToy `validate-glsl` wrapper does this (preview mode means llvmpipe).
"""

import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys

ENV_HELPER = "PAPERTOY_GLSL_HELPER"
HEADER = b"papertoy-preview/1 384 216 rgba8\n"
W, H = 384, 216


def find_helper(explicit):
    """Locate the packaged preview helper: --helper, env var, then PATH."""
    if explicit:
        path = pathlib.Path(explicit).expanduser()
        if not path.is_file():
            raise SystemExit(f"helper not found: {path}")
        return path
    from_env = os.environ.get(ENV_HELPER)
    if from_env:
        path = pathlib.Path(from_env).expanduser()
        if not path.is_file():
            raise SystemExit(f"helper from {ENV_HELPER} not found: {path}")
        return path
    on_path = shutil.which("validate-glsl")
    if on_path:
        return pathlib.Path(on_path)
    raise SystemExit(
        f"no preview helper: pass --helper PATH or set {ENV_HELPER} to the "
        "packaged PaperToy 'validate-glsl' wrapper")


def load_config(path="out/shader_config.json"):
    """The generated shader facts (timing, scene sizes), never hand-copied."""
    import json
    return json.loads(pathlib.Path(path).read_text())


def freeze_time(config, scene, link):
    """iTime at which LINK links of SCENE are shown (see make_shader.py).

    A link is fully drawn at (index+1)*STEP_SECONDS, so asking for a full
    growth uses (links)*STEP_SECONDS, which is the start of the hold.
    """
    from decimal import Decimal
    step = Decimal(str(config["step_seconds"]))
    cycle = Decimal(str(config["scene_seconds"]))
    return float(Decimal(scene) * cycle + Decimal(link) * step)


def render(helper, source, time_value):
    timed = re.sub(r"\biTime\b", "(" + repr(time_value) + ")", source)
    result = subprocess.run([str(helper), "--preview-glsl"],
                            input=timed.encode(), capture_output=True,
                            timeout=30, check=True)
    assert result.stdout.startswith(HEADER), result.stderr[-400:]
    rgba = result.stdout[len(HEADER):]
    assert len(rgba) == W * H * 4, len(rgba)
    return rgba


def save(rgba, directory, name):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name}.rgba").write_bytes(rgba)
    rgb = bytes(x for i, x in enumerate(rgba) if i % 4 != 3)
    (directory / f"{name}.ppm").write_bytes(
        f"P6\n{W} {H}\n255\n".encode() + rgb)
    lit = sum(1 for i in range(0, len(rgb), 3) if any(rgb[i:i + 3]))
    return lit


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--glsl", default="proto/pipes-shared.glsl")
    ap.add_argument("--out", default="out/frames")
    ap.add_argument("--time", type=float)
    ap.add_argument("--freeze", nargs=2, type=int, metavar=("SCENE", "LINK"))
    ap.add_argument("--name")
    ap.add_argument("--sheet", action="store_true")
    ap.add_argument("--helper", metavar="PATH",
                    help="packaged preview helper (default: "
                         f"${ENV_HELPER}, then 'validate-glsl' on PATH)")
    args = ap.parse_args()
    helper = find_helper(args.helper)
    source = pathlib.Path(args.glsl).read_text()
    out = pathlib.Path(args.out)

    if args.sheet:
        # Times come from a single exact source: the generated config.
        cfg = load_config()
        for si, m in enumerate(cfg["scenes"]):
            for pct in (0, 25, 50, 75, 100):
                link = m["links"] * pct // 100
                t = freeze_time(cfg, si, link)
                rgba = render(helper, source, t)
                name = f"s{si}-{pct:03d}"
                lit = save(rgba, out, name)
                print(f"{name} t={t:.4f} seed {m['seed']} lit px {lit}")
        return

    if args.freeze is not None:
        scene, link = args.freeze
        cfg = load_config()
        if not 0 <= scene < len(cfg["scenes"]):
            ap.error(f"scene must be 0..{len(cfg['scenes']) - 1}")
        if not 0 <= link <= cfg["scenes"][scene]["links"]:
            ap.error(f"link must be 0..{cfg['scenes'][scene]['links']}")
        t = freeze_time(cfg, scene, link)
        name = args.name or f"scene{scene}-link{link}"
    elif args.time is not None:
        t = args.time
        name = args.name or f"t{t:.3f}"
    else:
        ap.error("give --time, --freeze or --sheet")
    rgba = render(helper, source, t)
    if render(helper, source, t) != rgba:
        print("WARNING: helper output is not repeatable in this run")
    lit = save(rgba, out, name)
    print(f"{name}: iTime={t:.5f}, lit px {lit}, wrote {out}/{name}.rgba")


if __name__ == "__main__":
    main()
