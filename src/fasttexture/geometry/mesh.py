"""Mesh container: welded vertices, faces, UVs, normals, materials.

Provides derived data (face normals, bounds, per-vertex tangents) and
serialization to/from the mesh packet NPZ consumed by the rasterizer and
baker.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..core.errors import ValidationError


@dataclass
class Mesh:
    positions: list[tuple[float, float, float]]
    texcoords: list[tuple[float, float]]
    normals: list[tuple[float, float, float]]
    faces: list[tuple[int, int, int]]
    face_material: list[int]
    materials: list[str]
    source: str = ""
    meta: dict = field(default_factory=dict)

    # derived -----------------------------------------------------------------
    verts: np.ndarray = field(default_factory=lambda: np.zeros((0, 3), np.float32))
    uvs: np.ndarray = field(default_factory=lambda: np.zeros((0, 2), np.float32))
    norms: np.ndarray = field(default_factory=lambda: np.zeros((0, 3), np.float32))
    tris: np.ndarray = field(default_factory=lambda: np.zeros((0, 3), np.int32))
    fmat: np.ndarray = field(default_factory=lambda: np.zeros((0,), np.int32))

    # ------------------------------------------------------------------ #
    def finalize(self) -> None:
        self.verts = np.asarray(self.positions, dtype=np.float32)
        self.uvs = np.asarray(self.texcoords, dtype=np.float32)
        self.tris = np.asarray(self.faces, dtype=np.int32)
        self.fmat = np.asarray(self.face_material, dtype=np.int32)
        if len(self.normals) != len(self.verts) or not np.any(np.asarray(self.normals)):
            self.norms = compute_vertex_normals(self.verts, self.tris)
        else:
            self.norms = np.asarray(self.normals, dtype=np.float32)
            lengths = np.linalg.norm(self.norms, axis=1, keepdims=True)
            lengths[lengths < 1e-9] = 1.0
            self.norms = self.norms / lengths
        if len(self.uvs) != len(self.verts):
            raise ValidationError("UV/vertex count mismatch")
        if len(self.fmat) != len(self.tris):
            raise ValidationError("material/face count mismatch")

    # ------------------------------------------------------------------ #
    @property
    def has_uvs(self) -> bool:
        return len(self.uvs) == len(self.verts) and len(self.uvs) > 0

    @property
    def n_triangles(self) -> int:
        return len(self.tris)

    def bounds(self) -> np.ndarray:
        if len(self.verts) == 0:
            return np.zeros(6, np.float32)
        lo = self.verts.min(axis=0)
        hi = self.verts.max(axis=0)
        return np.concatenate([lo, hi]).astype(np.float32)

    def face_centers(self) -> np.ndarray:
        return self.verts[self.tris].mean(axis=1)

    def face_normals(self) -> np.ndarray:
        tri = self.verts[self.tris]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        lengths = np.linalg.norm(n, axis=1, keepdims=True)
        lengths[lengths < 1e-12] = 1.0
        return (n / lengths).astype(np.float32)

    def face_uv_area(self) -> np.ndarray:
        """Absolute UV area per face (in UV units, not texels)."""
        uv = self.uvs[self.tris]
        e1 = uv[:, 1] - uv[:, 0]
        e2 = uv[:, 2] - uv[:, 0]
        return (0.5 * np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])).astype(np.float32)

    def face_world_area(self) -> np.ndarray:
        tri = self.verts[self.tris]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        return (0.5 * np.linalg.norm(n, axis=1)).astype(np.float32)

    def tangents(self) -> tuple[np.ndarray, np.ndarray]:
        """Per-vertex tangent / bitangent from UV derivatives (Lengyel)."""
        n_verts = len(self.verts)
        tan = np.zeros((n_verts, 3), np.float64)
        bitan = np.zeros((n_verts, 3), np.float64)
        tri = self.verts[self.tris]
        uv = self.uvs[self.tris]
        e1 = tri[:, 1] - tri[:, 0]
        e2 = tri[:, 2] - tri[:, 0]
        du1 = uv[:, 1, 0] - uv[:, 0, 0]
        dv1 = uv[:, 1, 1] - uv[:, 0, 1]
        du2 = uv[:, 2, 0] - uv[:, 0, 0]
        dv2 = uv[:, 2, 1] - uv[:, 0, 1]
        det = du1 * dv2 - du2 * dv1
        det = np.where(np.abs(det) < 1e-12, 1e-12, det)
        r = 1.0 / det
        t = (e1 * dv2[:, None] - e2 * dv1[:, None]) * r[:, None]
        b = (e2 * du1[:, None] - e1 * du2[:, None]) * r[:, None]
        for k in range(3):
            np.add.at(tan, self.tris[:, k], t)
            np.add.at(bitan, self.tris[:, k], b)
        # orthonormalize against the vertex normal
        n = self.norms.astype(np.float64)
        t_ = tan - n * np.sum(tan * n, axis=1, keepdims=True)
        t_len = np.linalg.norm(t_, axis=1, keepdims=True)
        t_len[t_len < 1e-9] = 1.0
        t_ = t_ / t_len
        b_ = np.cross(n, t_)
        return t_.astype(np.float32), b_.astype(np.float32)

    # ------------------------------------------------------------------ #
    def save_npz(self, path: str | Path) -> None:
        np.savez_compressed(
            path,
            verts=self.verts,
            uvs=self.uvs,
            norms=self.norms,
            tris=self.tris,
            fmat=self.fmat,
            materials=np.asarray(self.materials, dtype=object),
            source=np.asarray(self.source),
        )

    @classmethod
    def load_npz(cls, path: str | Path) -> Mesh:
        data = np.load(path, allow_pickle=True)
        materials = [str(m) for m in data["materials"]]
        mesh = cls(
            positions=[tuple(map(float, p)) for p in data["verts"]],
            texcoords=[tuple(map(float, p)) for p in data["uvs"]],
            normals=[tuple(map(float, p)) for p in data["norms"]],
            faces=[tuple(map(int, f)) for f in data["tris"]],
            face_material=[int(m) for m in data["fmat"]],
            materials=materials,
            source=str(data["source"]) if "source" in data else "",
        )
        mesh.finalize()
        return mesh


def compute_vertex_normals(verts: np.ndarray, tris: np.ndarray) -> np.ndarray:
    """Area-weighted vertex normals."""
    out = np.zeros_like(verts, dtype=np.float64)
    tri = verts[tris]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])  # 2*area weighted
    for k in range(3):
        np.add.at(out, tris[:, k], n)
    lengths = np.linalg.norm(out, axis=1, keepdims=True)
    lengths[lengths < 1e-12] = 1.0
    return (out / lengths).astype(np.float32)


def weld_positions(mesh: Mesh) -> Sequence:  # pragma: no cover - convenience
    return mesh.positions
