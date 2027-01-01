"""Built-in offline sample: a UV-mapped sphere mesh + synthetic references.

Everything is generated deterministically from code — no bundled binaries,
no third-party assets, fully rights-clear for the open-source repo.
"""
from __future__ import annotations

import gzip
import math
import shutil
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

SPACESHIP_DIR = Path(__file__).resolve().parent / "spaceship"
SAMPLE_KINDS = ("spaceship", "synthetic")

SAMPLE_SEGMENTS = 28      # longitude
SAMPLE_RINGS = 16         # latitude
SCALE = (1.0, 0.74, 1.16)  # non-uniform so views differ


def build_sample_obj() -> str:
    """ASCII OBJ with UVs and three materials (body / belt / caps)."""
    seg, rings = SAMPLE_SEGMENTS, SAMPLE_RINGS
    sx, sy, sz = SCALE
    lines = ["# FastTexture demo sample — UV sphere with belt + caps",
             "o demo_sample", "usemtl body", "s 1"]

    verts: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    for j in range(rings + 1):
        phi = math.pi * j / rings
        z = math.cos(phi) * sz
        rr = math.sin(phi)
        for i in range(seg + 1):
            theta = 2.0 * math.pi * i / seg
            verts.append((rr * math.cos(theta) * sx, rr * math.sin(theta) * sy, z))
            uvs.append((i / seg, 1.0 - j / rings))

    for v in verts:
        lines.append(f"v {v[0]:.6f} {v[1]:.6f} {v[2]:.6f}")
    for uv in uvs:
        lines.append(f"vt {uv[0]:.6f} {uv[1]:.6f}")

    def idx(i: int, j: int) -> int:
        return j * (seg + 1) + i + 1          # 1-based

    def material_for(j0: int, j1: int) -> str:
        zn0 = math.cos(math.pi * j0 / rings)
        zn1 = math.cos(math.pi * j1 / rings)
        zc = 0.5 * (zn0 + zn1)
        if abs(zc) < 0.26:
            return "belt"
        if abs(zc) > 0.80:
            return "caps"
        return "body"

    current = None
    for j in range(rings):
        for i in range(seg):
            mat = material_for(j, j + 1)
            if mat != current:
                lines.append(f"usemtl {mat}")
                current = mat
            a, b = idx(i, j), idx(i + 1, j)
            c, d = idx(i + 1, j + 1), idx(i, j + 1)
            if j == 0:
                lines.append(f"f {a}/{a} {d}/{d} {c}/{c}")        # pole fan (skip degenerate)
            elif j == rings - 1:
                lines.append(f"f {a}/{a} {c}/{c} {b}/{b}")        # bottom fan
            else:
                lines.append(f"f {a}/{a} {d}/{d} {c}/{c}")
                lines.append(f"f {a}/{a} {c}/{c} {b}/{b}")
    return "\n".join(lines) + "\n"


def _ref_a(path: Path) -> None:
    """Synthetic palette/reference card (non-AI, generated here)."""
    w = h = 512
    img = Image.new("RGB", (w, h), (238, 236, 230))
    draw = ImageDraw.Draw(img)
    # vertical palette bands
    bands = [(232, 92, 64), (245, 196, 66), (86, 158, 214), (72, 176, 120), (52, 56, 64)]
    bw = w // len(bands)
    for i, col in enumerate(bands):
        draw.rectangle([i * bw, 40, (i + 1) * bw, 220], fill=col)
    # circle motif
    draw.ellipse([w // 2 - 110, 260, w // 2 + 110, 480], fill=(52, 56, 64))
    draw.ellipse([w // 2 - 70, 300, w // 2 + 70, 440], fill=(245, 196, 66))
    draw.text((14, h - 26), "FASTTEXTURE REF A (synthetic, non-AI)", fill=(30, 30, 30))
    img.save(path, format="PNG")


def _ref_b(path: Path) -> None:
    w = h = 512
    yy, xx = np.mgrid[0:h, 0:w]
    checker = (((xx // 32) + (yy // 32)) % 2).astype(np.uint8)
    base = np.zeros((h, w, 3), np.uint8)
    base[checker == 1] = (40, 44, 52)
    base[checker == 0] = (214, 210, 200)
    # orange diagonal stripe
    stripe = np.abs((xx + yy) - w) < 26
    base[stripe] = (232, 122, 60)
    img = Image.fromarray(base)
    draw = ImageDraw.Draw(img)
    draw.text((14, h - 26), "FASTTEXTURE REF B (synthetic, non-AI)", fill=(255, 255, 255))
    img.save(path, format="PNG")


def spaceship_assets_available() -> bool:
    return (SPACESHIP_DIR / "mesh.obj.gz").is_file() and (SPACESHIP_DIR / "style.jpg").is_file()


def sample_art_direction(sample: str) -> str:
    if sample == "spaceship":
        p = SPACESHIP_DIR / "art_direction.md"
        if p.is_file():
            return p.read_text(encoding="utf-8")
    return ""


def build_sample_assets(workspace: str | Path, name: str = "demo_sample",
                        sample: str = "synthetic") -> tuple[str, list[str]]:
    """Write mesh (+ synthetic references) under <workspace>/samples/."""
    ws = Path(workspace)
    out = ws / "samples"
    out.mkdir(parents=True, exist_ok=True)
    rel = lambda p: p.relative_to(ws).as_posix()  # noqa: E731
    if sample == "spaceship":
        gz = SPACESHIP_DIR / "mesh.obj.gz"
        if not gz.is_file():
            raise FileNotFoundError(f"bundled spaceship demo mesh missing: {gz}")
        mesh = out / "spaceship_demo.obj"
        tmp = out / "spaceship_demo.obj.tmp"
        with gzip.open(gz, "rb") as fi, open(tmp, "wb") as fo:
            shutil.copyfileobj(fi, fo)
        tmp.replace(mesh)
        return rel(mesh), []
    if sample != "synthetic":
        raise ValueError(f"unknown demo sample: {sample!r}")
    mesh = out / "demo_mesh.obj"
    mesh.write_text(build_sample_obj(), encoding="utf-8")
    ref_a = out / "ref_a.png"
    ref_b = out / "ref_b.png"
    _ref_a(ref_a)
    _ref_b(ref_b)
    return rel(mesh), [rel(ref_a), rel(ref_b)]


def mesh_summary() -> dict[str, Any]:
    seg, rings = SAMPLE_SEGMENTS, SAMPLE_RINGS
    return {"triangles": (seg * rings - 2) * 2, "materials": ["body", "belt", "caps"]}
