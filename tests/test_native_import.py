"""Native mesh importers: GLB, STL (auto UV), USD — no Blender required."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh
from trimesh.visual.texture import TextureVisuals

from fasttexture.geometry.native_import import load_native_mesh


def _quad_glb(path: Path) -> None:
    verts = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], np.float32)
    faces = np.array([[0, 1, 2], [0, 2, 3]], np.int32)
    uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float32)
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    mesh.visual = TextureVisuals(uv=uv)
    mesh.export(path, file_type="glb")


def test_glb_native_import(tmp_path: Path):
    p = tmp_path / "quad.glb"
    _quad_glb(p)
    mesh = load_native_mesh(p)
    assert mesh.n_triangles == 2
    assert mesh.has_uvs
    assert len(mesh.materials) >= 1
    # geometry survived with sane bounds
    b = mesh.bounds()
    assert abs(float(b[0])) < 1e-4 and abs(float(b[3]) - 1.0) < 1e-4


def test_load_mesh_for_run_uses_native_import_without_blender(tmp_path: Path, monkeypatch):
    from fasttexture.geometry.views import load_mesh_for_run

    monkeypatch.delenv("FASTTEXTURE_BLENDER", raising=False)
    root = tmp_path / "run"
    (root / "inputs").mkdir(parents=True)
    _quad_glb(root / "inputs" / "mesh.glb")
    mesh = load_mesh_for_run(root, "inputs/mesh.glb")
    assert mesh.n_triangles == 2 and mesh.has_uvs


def test_stl_native_import_auto_unwraps(tmp_path: Path):
    p = tmp_path / "quad.stl"
    mesh = trimesh.creation.box(extents=(1.0, 0.5, 0.25))
    mesh.export(p, file_type="stl")
    out = load_native_mesh(p)
    assert out.n_triangles == 12
    assert out.has_uvs
    uv = out.uvs
    assert uv.min() >= -0.05 and uv.max() <= 1.05
    assert float(uv.max() - uv.min()) > 0.1


def test_usd_native_import_with_uvs_and_material(tmp_path: Path):
    from pxr import Sdf, Usd, UsdGeom, UsdShade

    p = tmp_path / "quad.usda"
    stage = Usd.Stage.CreateNew(str(p))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    mat = UsdShade.Material.Define(stage, "/Mat")
    g = UsdGeom.Mesh.Define(stage, "/Quad")
    g.CreatePointsAttr([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)])
    g.CreateFaceVertexCountsAttr([4])
    g.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    pv = UsdGeom.PrimvarsAPI(g).CreatePrimvar(
        "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying)
    pv.Set([(0, 0), (1, 0), (1, 1), (0, 1)])
    UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(mat)
    stage.GetRootLayer().Save()

    mesh = load_native_mesh(p)
    assert mesh.n_triangles == 2
    assert mesh.has_uvs
    assert "Mat" in mesh.materials
    b = mesh.bounds()
    # default USD metersPerUnit is centimeters -> points scaled to metres
    assert abs(float(b[3]) - 0.01) < 1e-5
