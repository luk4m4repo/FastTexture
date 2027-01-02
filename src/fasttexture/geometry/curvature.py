"""Procedural curvature / cavity guides for consistent wear & grime placement.

Derived purely from the 3D mesh (no AI, no authored masks): per-vertex signed
convexity / concavity is rasterised into a per-view guide image.

Guide encoding (RGB):
- mid grey  (128,128,128) = flat surface
- bright warm (towards 255,244,214) = convex ridges / exposed edges
  (where paint chips, scuffs and edge wear belong)
- dark blue (towards 18,34,58) = concave creases / cavities
  (where grime, dirt and oil streaks collect)
- background = the usual dark render background
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .mesh import Mesh

BASE = np.array([128.0, 128.0, 128.0], np.float32)
RIDGE = np.array([255.0, 244.0, 214.0], np.float32)
CREASE = np.array([18.0, 34.0, 58.0], np.float32)


def vertex_curvature(mesh: Mesh) -> tuple[np.ndarray, np.ndarray]:
    """Per-vertex convexity and concavity in [0, 1] (robustly normalised).

    Uses the mean edge vector laplacian: for a vertex ``i`` with unit normal
    ``n_i``, ``s_i = -dot(n_i, mean_j(v_j - v_i)) / mean_j |v_j - v_i|``.
    Convex corners/ridges give ``s > 0``; concave creases give ``s < 0``.
    """
    n = len(mesh.verts)
    convex = np.zeros(n, np.float32)
    concave = np.zeros(n, np.float32)
    if n == 0 or len(mesh.tris) == 0:
        return convex, concave

    V = mesh.verts.astype(np.float64)
    T = mesh.tris
    lap = np.zeros((n, 3), np.float64)
    length_sum = np.zeros(n, np.float64)
    degree = np.zeros(n, np.float64)
    for k in range(3):
        a = T[:, k]
        b = T[:, (k + 1) % 3]
        c = T[:, (k + 2) % 3]
        for src, dst in ((a, b), (a, c)):
            d = V[dst] - V[src]
            dl = np.linalg.norm(d, axis=1)
            np.add.at(lap, src, d)
            np.add.at(length_sum, src, dl)
            np.add.at(degree, src, 1.0)
    valid = degree > 0
    mean_vec = np.zeros_like(lap)
    mean_vec[valid] = lap[valid] / degree[valid, None]
    mean_len = np.zeros(n, np.float64)
    mean_len[valid] = length_sum[valid] / degree[valid]
    mean_len[mean_len < 1e-9] = 1.0
    normals = mesh.norms.astype(np.float64)
    nl = np.linalg.norm(normals, axis=1, keepdims=True)
    nl = np.where(nl < 1e-9, 1.0, nl)
    normals = normals / nl
    s = -np.sum(normals * mean_vec, axis=1) / mean_len

    # Centre on the typical surface curvature so uniformly curved shapes
    # (e.g. a sphere) read as flat grey and only real ridges/creases pop.
    s_valid = s[valid] if valid.any() else s
    med = float(np.median(s_valid)) if len(s_valid) else 0.0
    up = np.maximum(s - med, 0.0)
    down = np.maximum(med - s, 0.0)
    pos = up[up > 1e-6]
    neg = down[down > 1e-6]
    p_pos = float(np.percentile(pos, 90)) if len(pos) else 1.0
    p_neg = float(np.percentile(neg, 90)) if len(neg) else 1.0
    p_pos = max(p_pos, 1e-4)
    p_neg = max(p_neg, 1e-4)
    convex = np.clip(up / p_pos, 0.0, 1.0) ** 0.7
    concave = np.clip(down / p_neg, 0.0, 1.0) ** 0.7
    return convex.astype(np.float32), concave.astype(np.float32)


def curvature_path(run_root: Path) -> Path:
    return run_root / "geometry" / "curvature.npz"


def save_curvature(run_root: Path, convex: np.ndarray, concave: np.ndarray) -> Path:
    path = curvature_path(run_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, convex=convex.astype(np.float32),
                        concave=concave.astype(np.float32))
    return path


def load_curvature(run_root: Path, mesh: Mesh) -> tuple[np.ndarray, np.ndarray]:
    path = curvature_path(run_root)
    if path.exists():
        try:
            data = np.load(path)
            convex, concave = data["convex"], data["concave"]
            if len(convex) == len(mesh.verts) and len(concave) == len(mesh.verts):
                return convex.astype(np.float32), concave.astype(np.float32)
        except (OSError, KeyError, ValueError):
            pass
    convex, concave = vertex_curvature(mesh)
    try:
        save_curvature(run_root, convex, concave)
    except OSError:
        pass
    return convex, concave


def curvature_guide(mesh: Mesh, convex: np.ndarray, concave: np.ndarray,
                    raster: dict[str, Any], resolution: int) -> np.ndarray:
    """Render the curvature guide for one camera from a rasterize_view result."""
    mask = raster["mask"]
    face_id = raster["face_id"]
    bary = raster["bary"]
    out = np.zeros((resolution, resolution, 3), np.float32)
    out[:] = np.array([24.0, 26.0, 30.0], np.float32)
    if not bool(mask.any()):
        return out.astype(np.uint8)
    fi = face_id[mask]
    bc = bary[mask]
    tri = mesh.tris[fi]
    conv = (bc * convex[tri]).sum(axis=1)
    cav = (bc * concave[tri]).sum(axis=1)
    rgb = BASE[None, :] * (1.0 - conv[:, None]) + RIDGE[None, :] * conv[:, None]
    rgb = rgb * (1.0 - cav[:, None]) + CREASE[None, :] * cav[:, None]
    out[mask] = rgb
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)
