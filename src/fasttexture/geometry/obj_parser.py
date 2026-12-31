"""Built-in OBJ parser (no external deps).

Supports ``v``/``vt``/``vn``/``f``/``g``/``o``/``usemtl``, polygon faces
(fan-triangulated), negative indices and ``v/vt/vn`` corner formats.
Vertices are welded on the full (v, vt, vn) triple so the output mesh has
per-vertex positions, UVs and normals ready for rasterization.
"""
from __future__ import annotations

from pathlib import Path

from ..core.errors import ValidationError
from .mesh import Mesh


def _resolve(idx: int, count: int) -> int:
    """OBJ index → 0-based; negative indices count from the end."""
    if idx > 0:
        return idx - 1
    if idx < 0:
        return count + idx
    raise ValidationError("OBJ index 0 is invalid")


def parse_obj(path: str | Path) -> Mesh:
    path = Path(path)
    if not path.exists():
        raise ValidationError(f"mesh not found: {path.name}")
    if path.suffix.lower() != ".obj":
        raise ValidationError(f"only .obj is supported natively, got {path.suffix!r} "
                              "(configure Blender FBX conversion to use other formats)")

    positions: list[tuple[float, float, float]] = []
    texcoords: list[tuple[float, float]] = []
    normals: list[tuple[float, float, float]] = []

    # welded vertex table keyed by (vi, ti, ni)
    table: dict[tuple[int, int, int], int] = {}
    out_pos: list[tuple[float, float, float]] = []
    out_uv: list[tuple[float, float]] = []
    out_nrm: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    face_material: list[int] = []
    materials: list[str] = []
    material_index: dict[str, int] = {}

    current_material = -1

    def weld(key: tuple[int, int, int]) -> int:
        idx = table.get(key)
        if idx is not None:
            return idx
        vi, ti, ni = key
        try:
            out_pos.append(positions[vi])
        except IndexError as exc:
            raise ValidationError("OBJ face references a missing vertex") from exc
        out_uv.append(texcoords[ti] if ti >= 0 else (0.0, 0.0))
        if ni >= 0:
            out_nrm.append(normals[ni])
        else:
            out_nrm.append((0.0, 0.0, 0.0))
        idx = len(out_pos) - 1
        table[key] = idx
        return idx

    text = path.read_text(encoding="utf-8", errors="replace")
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        tag = parts[0]
        try:
            if tag == "v" and len(parts) >= 4:
                positions.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif tag == "vt" and len(parts) >= 3:
                texcoords.append((float(parts[1]), float(parts[2])))
            elif tag == "vn" and len(parts) >= 4:
                normals.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif tag == "usemtl":
                name = parts[1] if len(parts) > 1 else "default"
                if name not in material_index:
                    material_index[name] = len(materials)
                    materials.append(name)
                current_material = material_index[name]
            elif tag == "f":
                corners: list[int] = []
                for token in parts[1:]:
                    bits = token.split("/")
                    vi = _resolve(int(bits[0]), len(positions))
                    ti = _resolve(int(bits[1]), len(texcoords)) if len(bits) > 1 and bits[1] else -1
                    ni = _resolve(int(bits[2]), len(normals)) if len(bits) > 2 and bits[2] else -1
                    corners.append(weld((vi, ti, ni)))
                if len(corners) < 3:
                    continue
                for k in range(1, len(corners) - 1):  # fan triangulation
                    faces.append((corners[0], corners[k], corners[k + 1]))
                    face_material.append(current_material if current_material >= 0 else 0)
        except (ValueError, IndexError) as exc:
            raise ValidationError(f"OBJ parse error at line {lineno}: {exc}") from exc

    if not faces:
        raise ValidationError("OBJ contains no faces")
    if not materials:
        materials = ["default"]
        material_index = {"default": 0}
        face_material = [0] * len(faces)

    mesh = Mesh(
        positions=out_pos,
        texcoords=out_uv,
        normals=out_nrm,
        faces=faces,
        face_material=face_material,
        materials=materials,
        source=path.name,
    )
    mesh.finalize()
    if not mesh.has_uvs:
        raise ValidationError("mesh has no UV coordinates (vt); UVs are required for baking")
    return mesh
