"""Deterministic geometry AO (vertex raycast) — no AI, no GPU.

Cosine-weighted hemisphere rays per vertex against the mesh with a
vectorized Möller–Trumbore test.  Falls back to nearest-subset interpolation
for large meshes so prep stays fast.
"""
from __future__ import annotations

import numpy as np

from .mesh import Mesh

MAX_TESTS = 16_000_000     # ray × triangle intersection budget (keeps prep interactive)
SUBSET = 2500              # vertices to sample on large meshes


def _moller_trumbore(origins: np.ndarray, dirs: np.ndarray, tris: np.ndarray,
                     eps: float) -> np.ndarray:
    """Boolean hit mask (R,) — True when any triangle is hit beyond eps."""
    v0 = tris[:, 0]
    e1 = tris[:, 1] - v0
    e2 = tris[:, 2] - v0
    # (R, M)
    pv = np.cross(dirs[:, None, :], e2[None, :, :])
    det = np.einsum("rmj,mj->rm", pv, e1)
    valid = np.abs(det) > 1e-12
    inv = np.where(valid, 1.0 / np.where(valid, det, 1.0), 0.0)
    tv = origins[:, None, :] - v0[None, :, :]
    u = np.einsum("rmj,rmj->rm", tv, pv) * inv
    qv = np.cross(tv, e1[None, :, :])
    v = np.einsum("rj,rmj->rm", dirs, qv) * inv
    t = np.einsum("rmj,mj->rm", qv, e2) * inv
    hit = valid & (u >= -1e-7) & (v >= -1e-7) & (u + v <= 1 + 1e-7) & (t > eps)
    return hit.any(axis=1)


def _hemisphere_dirs(normals: np.ndarray, rays: int, rng: np.random.Generator) -> np.ndarray:
    """Cosine-weighted directions (N, rays, 3) around each normal."""
    n = len(normals)
    # build tangent frame
    up = np.zeros_like(normals)
    alt = np.where(np.abs(normals[:, 2:3]) < 0.99, np.array([0.0, 0.0, 1.0]),
                   np.array([0.0, 1.0, 0.0]))
    up[:] = alt
    tang = np.cross(normals, up)
    tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-9)
    bitan = np.cross(normals, tang)

    r1 = rng.random((n, rays))
    r2 = rng.random((n, rays))
    radius = np.sqrt(r1)
    theta = 2 * np.pi * r2
    x = radius * np.cos(theta)
    y = radius * np.sin(theta)
    z = np.sqrt(np.maximum(0.0, 1.0 - r1))
    dirs = (tang[:, None, :] * x[..., None]
            + bitan[:, None, :] * y[..., None]
            + normals[:, None, :] * z[..., None])
    dirs /= np.maximum(np.linalg.norm(dirs, axis=2, keepdims=True), 1e-9)
    return dirs


def vertex_ao(mesh: Mesh, rays: int = 12, seed: int = 0) -> np.ndarray:
    """Per-vertex ambient occlusion in [0, 1] (1 = open sky)."""
    n_verts = len(mesh.verts)
    if n_verts == 0:
        return np.zeros((0,), np.float32)
    tris = mesh.verts[mesh.tris]
    scale = float(np.linalg.norm(mesh.bounds()[3:] - mesh.bounds()[:3])) + 1e-9
    eps = 1e-4 * scale

    faces = mesh.tris
    # faces touching a vertex must not occlude it
    adjacency: dict[int, set[int]] = {}
    for fi in range(len(faces)):
        for v in faces[fi]:
            adjacency.setdefault(int(v), set()).add(fi)

    budget_rays = max(4, min(rays, MAX_TESTS // max(1, n_verts * len(faces))))
    if n_verts * len(faces) * budget_rays > MAX_TESTS:
        # Large mesh: bound both sampled vertices and rays so AO stays interactive.
        max_subset = max(24, MAX_TESTS // max(1, len(faces) * budget_rays))
        subset_n = min(SUBSET, n_verts, max_subset)
        idx = np.linspace(0, n_verts - 1, subset_n).astype(np.int32)
        sub = _ao_for(mesh, idx, budget_rays, tris, eps, seed, adjacency)
        ao = np.empty(n_verts, np.float32)
        # nearest subset vertex by position (cheap: use sorted x as proxy + refine)
        pos = mesh.verts
        sp = pos[idx]
        # chunked nearest neighbour
        for start in range(0, n_verts, 4096):
            chunk = pos[start:start + 4096]
            d = np.linalg.norm(chunk[:, None, :] - sp[None, :, :], axis=2)
            ao[start:start + 4096] = sub[d.argmin(axis=1)]
        return ao
    return _ao_for(mesh, np.arange(n_verts), budget_rays, tris, eps, seed, adjacency)


def _ao_for(mesh: Mesh, idx: np.ndarray, rays: int, tris: np.ndarray, eps: float,
            seed: int, adjacency: dict[int, set[int]]) -> np.ndarray:
    normals = mesh.norms[idx]
    rng = np.random.default_rng(seed)
    dirs = _hemisphere_dirs(normals, rays, rng)          # (K, rays, 3)
    origins = mesh.verts[idx][:, None, :] + normals[:, None, :] * eps
    K = len(idx)
    out = np.zeros(K, np.float32)
    chunk = max(1, int(4_000_000 // max(1, len(tris))))
    for k in range(K):
        o = np.repeat(origins[k], rays, axis=0)
        d = dirs[k].reshape(-1, 3)
        blocked = np.zeros(rays, dtype=bool)
        skip = adjacency.get(int(idx[k]), set())
        keep = np.array([i for i in range(len(tris)) if i not in skip], dtype=np.int32)
        if len(keep) == 0:
            out[k] = 1.0
            continue
        sub_tris = tris[keep]
        for s in range(0, rays, chunk):
            e = min(s + chunk, rays)
            blocked[s:e] = _moller_trumbore(o[s:e], d[s:e], sub_tris, eps)
        out[k] = 1.0 - blocked.mean()
    return out
