"""Camera framing: small (metre-scale) meshes must fill the clay frame."""
from __future__ import annotations

from fasttexture.geometry.cameras import camera_set, project
from fasttexture.geometry.mesh import Mesh


def _small_mesh() -> Mesh:
    # 0.10 m cube — typical game-asset scale; old code floored ortho_half at 1.0
    # and rendered it ~25x too small.
    verts = [(x, y, z) for x in (0.0, 0.10) for y in (0.0, 0.10) for z in (0.0, 0.10)]
    faces = [(0, 1, 2), (4, 5, 6), (0, 3, 6), (1, 4, 7)]
    uv = [(0.0, 0.0)] * len(verts)
    mesh = Mesh(
        positions=verts,
        texcoords=uv,
        normals=[],
        faces=faces,
        face_material=[0] * len(faces),
        materials=["mat"],
    )
    mesh.finalize()
    return mesh


def test_ortho_half_tracks_mesh_size_not_floor():
    mesh = _small_mesh()
    cams = camera_set(mesh, 6)
    half = cams[0]["ortho_half"]
    assert 0.05 < half < 0.08, half  # ~0.0707 * 1.06, definitely not 1.0


def test_small_mesh_fills_clay_frame():
    mesh = _small_mesh()
    cams = camera_set(mesh, 6)
    px, py, _ = project(mesh.verts, cams[0], 512)
    span = max(float(px.max() - px.min()), float(py.max() - py.min()))
    assert span > 512 * 0.75, f"mesh rendered too small: {span:.1f}px"


def test_shared_scale_across_cameras():
    mesh = _small_mesh()
    cams = camera_set(mesh, 10)
    assert len({c["ortho_half"] for c in cams}) == 1
