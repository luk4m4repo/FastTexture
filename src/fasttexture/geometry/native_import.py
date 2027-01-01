"""Native mesh importers (no Blender required).

- Assimp (``assimp_py`` wheels): FBX, GLB/GLTF, STL, PLY, DAE, 3DS, ...
- OpenUSD (``usd-core`` / ``pxr``): USD, USDA, USDC, USDZ
- xatlas (``xatlas``): automatic UV atlas for meshes without usable UVs (STL)

All return a finalized :class:`Mesh` with positions, UVs, normals, triangles
and per-face material indices.  Blender remains an optional fallback for
unusual formats when explicitly configured.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from ..core.errors import ValidationError
from .mesh import Mesh

ASSIMP_EXTS = {".fbx", ".glb", ".gltf", ".stl", ".ply", ".dae", ".3ds", ".x"}
USD_EXTS = {".usd", ".usda", ".usdc", ".usdz"}


def native_supported(ext: str) -> bool:
    e = ext.lower()
    return e in ASSIMP_EXTS or e in USD_EXTS


def load_native_mesh(path: str | Path, progress: Callable[[str], None] | None = None) -> Mesh:
    p = Path(path)
    ext = p.suffix.lower()
    if ext in USD_EXTS:
        mesh = _load_usd(p, progress)
    elif ext in ASSIMP_EXTS:
        mesh = _load_assimp(p, progress)
    else:
        raise ValidationError(f"no native loader for {ext or 'this file type'}")
    return mesh


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _uvs_valid(uvs: np.ndarray, tris: np.ndarray) -> bool:
    if uvs is None or len(uvs) == 0 or not np.isfinite(uvs).all():
        return False
    if np.abs(uvs).max() < 1e-6:
        return False
    used = uvs[np.unique(tris)]
    if len(used) < 3:
        return False
    span = used.max(axis=0) - used.min(axis=0)
    return bool(span[0] > 1e-5 or span[1] > 1e-5)


def _auto_unwrap(positions: np.ndarray, tris: np.ndarray, face_mats: list[int],
                 progress: Callable[[str], None] | None = None
                 ) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[int]]:
    """Generate a UV atlas with xatlas when the source mesh has no usable UVs."""
    try:
        import xatlas  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise ValidationError(
            "mesh has no UVs and xatlas is not installed; export with UVs or "
            "install the 'xatlas' package") from exc
    if progress:
        progress("Mesh has no usable UVs — generating automatic UV atlas (xatlas)…")
    atlas = xatlas.Atlas()
    atlas.add_mesh(np.ascontiguousarray(positions, dtype=np.float32),
                   np.ascontiguousarray(tris, dtype=np.uint32))
    atlas.generate()
    if atlas.mesh_count == 0:
        raise ValidationError("xatlas could not generate a UV atlas for this mesh")
    vmapping, indices, uvs = atlas.get_mesh(0)
    vmapping = np.asarray(vmapping, dtype=np.int64)
    new_pos = positions[vmapping]
    new_tris = np.asarray(indices, dtype=np.int32)
    new_uvs = np.asarray(uvs, dtype=np.float32)
    mats = face_mats if len(face_mats) == len(new_tris) else [0] * len(new_tris)
    if progress:
        progress(f"Auto UV atlas generated: {len(new_pos):,} vertices, "
                 f"{len(new_tris):,} triangles, {atlas.chart_count} charts")
    return new_pos, new_uvs, new_tris, mats


def _build_mesh(positions: np.ndarray, uvs: np.ndarray, tris: np.ndarray,
                face_mats: list[int], materials: list[str], source: str,
                progress: Callable[[str], None] | None = None) -> Mesh:
    positions = np.asarray(positions, dtype=np.float32).reshape(-1, 3)
    tris = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    if len(positions) == 0 or len(tris) == 0:
        raise ValidationError("mesh file contains no triangles")
    # drop degenerate triangles
    ok = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])
    tris = tris[ok]
    face_mats = [face_mats[i] for i in np.nonzero(ok)[0]] if len(face_mats) == len(ok) else [0] * len(tris)
    uvs = np.asarray(uvs, dtype=np.float32).reshape(-1, 2) if uvs is not None else np.zeros((0, 2), np.float32)
    auto_uv = False
    if not _uvs_valid(uvs, tris):
        positions, uvs, tris, face_mats = _auto_unwrap(positions, tris, face_mats, progress)
        auto_uv = True
    if not materials:
        materials = ["default"]
    mesh = Mesh(
        positions=[tuple(map(float, p)) for p in positions],
        texcoords=[tuple(map(float, p)) for p in uvs],
        normals=[],
        faces=[tuple(map(int, f)) for f in tris],
        face_material=list(face_mats),
        materials=list(materials),
        source=source,
    )
    mesh.finalize()
    if auto_uv:
        mesh.meta = {**getattr(mesh, "meta", {}), "auto_uv": True}
    return mesh


# --------------------------------------------------------------------------- #
# Assimp: FBX / GLB / GLTF / STL / PLY ...
# --------------------------------------------------------------------------- #
def _load_assimp(path: Path, progress: Callable[[str], None] | None = None) -> Mesh:
    try:
        import assimp_py  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise ValidationError(
            "native mesh import needs the 'assimp-py' package; install it or "
            "configure Blender as fallback") from exc

    if progress:
        progress(f"Loading {path.suffix.upper().lstrip('.')} mesh via native Assimp importer…")
    flags = assimp_py.Process_Triangulate | assimp_py.Process_PreTransformVertices
    try:
        scene = assimp_py.import_file(str(path), flags)
    except Exception as exc:
        raise ValidationError(
            f"could not read {path.name} with native Assimp importer: {exc}") from exc

    scene_mats: list[str] = []
    for i, mat in enumerate(getattr(scene, "materials", []) or []):
        name = ""
        if isinstance(mat, dict):
            name = str(mat.get("NAME") or mat.get("name") or "")
        if not name:
            name = f"material_{i}"
        scene_mats.append(name)

    positions: list[np.ndarray] = []
    uvs: list[np.ndarray] = []
    faces: list[np.ndarray] = []
    face_mats: list[int] = []
    mat_names: list[str] = []
    base = 0
    for mesh in getattr(scene, "meshes", []) or []:
        v = np.asarray(mesh.vertices, dtype=np.float32).reshape(-1, 3)
        if len(v) == 0:
            continue
        idx = np.asarray(mesh.indices, dtype=np.int64).reshape(-1)
        if idx.size == 0:
            idx = np.arange(len(v), dtype=np.int64)
        idx = idx[: (len(idx) // 3) * 3]
        if idx.size == 0:
            continue
        tri = idx.reshape(-1, 3)
        tc = np.asarray(mesh.texcoords, dtype=np.float32).reshape(-1)
        if tc.size >= 2 * len(v):
            uv = tc[: 2 * len(v)].reshape(-1, 2)
        else:
            uv = np.zeros((len(v), 2), np.float32)
        mi = int(getattr(mesh, "material_index", 0) or 0)
        mat_name = scene_mats[mi] if 0 <= mi < len(scene_mats) else f"material_{mi}"
        if mat_name not in mat_names:
            mat_names.append(mat_name)
        midx = mat_names.index(mat_name)
        positions.append(v)
        uvs.append(uv)
        faces.append(tri + base)
        face_mats.extend([midx] * len(tri))
        base += len(v)

    if not positions:
        raise ValidationError(f"no mesh objects found in {path.name}")
    mesh = _build_mesh(
        np.concatenate(positions), np.concatenate(uvs), np.concatenate(faces),
        face_mats, mat_names, source=str(path), progress=progress,
    )
    if progress:
        progress(f"Native import: {len(mesh.verts):,} vertices, {mesh.n_triangles:,} "
                 f"triangles, materials={len(mesh.materials)}")
    return mesh


# --------------------------------------------------------------------------- #
# OpenUSD: USD / USDA / USDC / USDZ
# --------------------------------------------------------------------------- #
def _usd_triangulate(counts: np.ndarray, indices: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Fan-triangulate polygons; returns (tri_indices, corner_source_positions)."""
    tris: list[tuple[int, int, int]] = []
    corners: list[int] = []
    pos = 0
    for n in counts:
        poly = indices[pos:pos + n]
        pos += n
        if n < 3:
            continue
        for k in range(1, n - 1):
            tris.append((int(poly[0]), int(poly[k]), int(poly[k + 1])))
            corners.extend((int(pos - n), int(pos - n + k), int(pos - n + k + 1)))
    return np.asarray(tris, dtype=np.int64).reshape(-1, 3), np.asarray(corners, dtype=np.int64)


def _usd_per_corner(values: np.ndarray, indices: np.ndarray | None, interp: str,
                    corners: np.ndarray, face_ids: np.ndarray, point_idx: np.ndarray) -> np.ndarray | None:
    """Expand a USD primvar array to per-triangle-corner values."""
    if values is None or len(values) == 0:
        return None
    vals = np.asarray(values)
    if interp == "faceVarying":
        if indices is not None and len(indices) >= len(corners):
            return vals[indices[corners]]
        if len(vals) >= len(corners):
            return vals[corners]
        return None
    if interp == "vertex":
        if indices is not None and len(indices) >= len(point_idx):
            return vals[indices[point_idx]]
        if len(vals) >= len(point_idx):
            return vals[point_idx]
        return None
    if interp == "constant":
        return np.repeat(vals[:1], len(corners), axis=0)
    if interp == "uniform":
        if len(vals) >= len(face_ids):
            return vals[face_ids]
        return None
    return None


def _load_usd(path: Path, progress: Callable[[str], None] | None = None) -> Mesh:
    try:
        from pxr import Usd, UsdGeom, UsdShade  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise ValidationError(
            "native USD import needs the 'usd-core' package; install it or "
            "configure Blender as fallback") from exc

    if progress:
        progress(f"Loading {path.suffix.upper().lstrip('.')} scene via native OpenUSD importer…")
    try:
        stage = Usd.Stage.Open(str(path))
    except Exception as exc:
        raise ValidationError(f"could not open USD file {path.name}: {exc}") from exc
    if stage is None:
        raise ValidationError(f"could not open USD file {path.name}")
    time = Usd.TimeCode.Default()
    try:
        meters = float(UsdGeom.GetStageMetersPerUnit(stage) or 1.0)
    except Exception:
        meters = 1.0
    xform_cache = UsdGeom.XformCache(time)

    positions: list[np.ndarray] = []
    uvs: list[np.ndarray] = []
    faces: list[np.ndarray] = []
    face_mats: list[int] = []
    mat_names: list[str] = []
    base = 0
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        m = UsdGeom.Mesh(prim)
        pts_attr = m.GetPointsAttr()
        if not pts_attr or not pts_attr.HasAuthoredValue():
            continue
        pts = np.asarray(pts_attr.Get(time), dtype=np.float64)
        if pts.size == 0:
            continue
        counts = np.asarray(m.GetFaceVertexCountsAttr().Get(time), dtype=np.int64)
        indices = np.asarray(m.GetFaceVertexIndicesAttr().Get(time), dtype=np.int64)
        if counts.size == 0 or indices.size == 0:
            continue
        tris, corners = _usd_triangulate(counts, indices)
        if len(tris) == 0:
            continue
        # face id per triangle corner
        face_ids = np.repeat(np.arange(len(counts)), counts)[corners]
        point_idx = indices[corners]

        # local-to-world transform
        try:
            mat = xform_cache.GetLocalToWorldTransform(prim)
            arr = np.array([[mat[r][c] for c in range(4)] for r in range(4)], dtype=np.float64)
            pts = pts @ arr[:3, :3].T + arr[:3, 3]
        except Exception:
            pass
        if abs(meters - 1.0) > 1e-9:
            pts = pts * meters

        # UVs
        uv_corner = None
        try:
            pv = UsdGeom.PrimvarsAPI(prim).GetPrimvar("st")
            if pv and pv.GetAttr().HasAuthoredValue():
                uv_corner = _usd_per_corner(
                    np.asarray(pv.Get(time), dtype=np.float32),
                    np.asarray(pv.GetIndices(), dtype=np.int64) if pv.GetIndices() else None,
                    str(pv.GetInterpolation() or "faceVarying"), corners, face_ids, point_idx)
        except Exception:
            uv_corner = None
        if uv_corner is None:
            uv_corner = np.zeros((len(tris) * 3, 2), np.float32)

        # Normals (optional; compute from geometry when absent)
        nrm_corner = None
        try:
            pv = UsdGeom.PrimvarsAPI(prim).GetPrimvar("normals")
            if pv and pv.GetAttr().HasAuthoredValue():
                nrm_corner = _usd_per_corner(
                    np.asarray(pv.Get(time), dtype=np.float32),
                    np.asarray(pv.GetIndices(), dtype=np.int64) if pv.GetIndices() else None,
                    str(pv.GetInterpolation() or "vertex"), corners, face_ids, point_idx)
        except Exception:
            nrm_corner = None

        # Material name
        mat_name = ""
        try:
            bound, _rel = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
            if bound:
                mat_name = str(bound.GetPrim().GetName())
        except Exception:
            mat_name = ""
        if not mat_name:
            mat_name = "usd_material"
        if mat_name not in mat_names:
            mat_names.append(mat_name)
        midx = mat_names.index(mat_name)

        # Build vertices from triangle corners with dedup on (point, uv, normal)
        corner_keys: list[tuple[Any, ...]] = []
        for k in range(len(tris) * 3):
            uvt = (round(float(uv_corner[k, 0]), 6), round(float(uv_corner[k, 1]), 6))
            key: tuple[Any, ...] = (int(point_idx[k]), uvt)
            if nrm_corner is not None:
                nt = tuple(round(float(x), 4) for x in nrm_corner[k])
                key = (int(point_idx[k]), uvt, nt)
            corner_keys.append(key)
        unique: dict[tuple[Any, ...], int] = {}
        new_pos: list[np.ndarray] = []
        new_uv: list[tuple[float, float]] = []
        new_idx = np.empty(len(tris) * 3, dtype=np.int64)
        for k, key in enumerate(corner_keys):
            vi = unique.get(key)
            if vi is None:
                vi = len(new_pos)
                unique[key] = vi
                new_pos.append(pts[int(point_idx[k])])
                new_uv.append((float(uv_corner[k, 0]), float(uv_corner[k, 1])))
            new_idx[k] = vi
        tri_local = new_idx.reshape(-1, 3) + base
        positions.append(np.asarray(new_pos, dtype=np.float32))
        uvs.append(np.asarray(new_uv, dtype=np.float32))
        faces.append(tri_local)
        face_mats.extend([midx] * len(tris))
        base += len(new_pos)

    if not positions:
        raise ValidationError(f"no mesh primitives found in USD file {path.name}")
    mesh = _build_mesh(
        np.concatenate(positions), np.concatenate(uvs), np.concatenate(faces),
        face_mats, mat_names, source=str(path), progress=progress,
    )
    if progress:
        progress(f"Native USD import: {len(mesh.verts):,} vertices, {mesh.n_triangles:,} "
                 f"triangles, materials={len(mesh.materials)}")
    return mesh
