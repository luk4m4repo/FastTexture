"""Free geometry preparation: mesh packet, cameras, clay views, guides,
visibility caches, initial coverage.

Everything here is deterministic and costs nothing — it is the foundation
every later stage reads from.
"""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..core.schemas import RunDoc, ViewPacket
from ..core.workspace import atomic_write_json, safe_join
from . import cameras as cameras_mod
from .ao import vertex_ao
from .curvature import curvature_guide, load_curvature, save_curvature, vertex_curvature
from .fbx import maybe_convert
from .mesh import Mesh
from .obj_parser import parse_obj
from .raster import material_color, rasterize_view, save_png

MATERIAL_PRIORS = {"roughness": 0.65, "metallic": 0.0}


def material_priors(name: str) -> dict[str, float]:
    low = name.lower()
    if any(k in low for k in ("metal", "steel", "chrome", "iron", "gold", "silver")):
        return {"roughness": 0.3, "metallic": 1.0}
    if "glass" in low:
        return {"roughness": 0.1, "metallic": 0.0}
    if any(k in low for k in ("glow", "emissive", "light", "lamp")):
        return {"roughness": 0.4, "metallic": 0.0}
    if any(k in low for k in ("rubber", "tire", "cloth", "fabric")):
        return {"roughness": 0.85, "metallic": 0.0}
    if any(k in low for k in ("paint", "lacquer")):
        return {"roughness": 0.35, "metallic": 0.0}
    return dict(MATERIAL_PRIORS)


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_mesh_for_run(run_root: Path, mesh_rel: str,
                      progress=None) -> Mesh:
    """Load a mesh natively (OBJ/GLB/GLTF/FBX/STL/USD) or via optional Blender."""
    from ..core.errors import ValidationError
    from .fbx import blender_available
    from .native_import import load_native_mesh, native_supported

    src = safe_join(run_root, mesh_rel)
    suffix = src.suffix.lower()
    if suffix == ".npz":
        return Mesh.load_npz(src)
    if suffix == ".obj":
        if progress:
            progress(f"Reading mesh data: {src.name}…")
        return parse_obj(src)
    if native_supported(suffix):
        try:
            return load_native_mesh(src, progress=progress)
        except Exception as exc:
            if blender_available():
                if progress:
                    progress(f"Native import failed ({exc}); falling back to Blender conversion…")
                converted = maybe_convert(src, run_root / "inputs", progress=progress)
                return parse_obj(converted)
            raise ValidationError(
                f"could not load {src.name} with the native {suffix.lstrip('.').upper()} "
                f"importer: {exc}") from exc
    if blender_available():
        if progress:
            progress(f"Preparing {suffix.lstrip('.').upper()} mesh via Blender conversion…")
        converted = maybe_convert(src, run_root / "inputs", progress=progress)
        return parse_obj(converted)
    raise ValidationError(
        f"unsupported mesh format {suffix or '(none)'} for {src.name}; supported natively: "
        "OBJ, FBX, GLB, GLTF, STL, PLY, USD/USDA/USDC/USDZ (configure Blender for other formats)")


def _write_guides(run_root: Path, mesh: Mesh, cam: dict[str, Any], res: int,
                  mesh_hash: str, r: dict[str, Any],
                  curvature: tuple[np.ndarray, np.ndarray] | None = None) -> ViewPacket:
    name = cam["name"]
    vp_dir = run_root / "view_packets" / name
    vp_dir.mkdir(parents=True, exist_ok=True)
    save_png(vp_dir / "clay.png", r["clay"])
    save_png(vp_dir / "normal.png", ((r["view_normal"] * 0.5 + 0.5) * 255).astype(np.uint8))
    save_png(vp_dir / "material_id.png", r["material_rgb"])
    save_png(vp_dir / "depth_norm.png", r["depth_norm"])
    save_png(vp_dir / "mask.png", (r["mask"].astype(np.uint8)) * 255)
    guides = {
        "clay": f"view_packets/{name}/clay.png",
        "normal": f"view_packets/{name}/normal.png",
        "material_id": f"view_packets/{name}/material_id.png",
        "depth": f"view_packets/{name}/depth.npy",
        "depth_norm": f"view_packets/{name}/depth_norm.png",
        "mask": f"view_packets/{name}/mask.png",
    }
    if curvature is not None:
        conv, cav = curvature
        save_png(vp_dir / "curvature.png",
                 curvature_guide(mesh, conv, cav, r, res))
        guides["curvature"] = f"view_packets/{name}/curvature.png"
    np.save(vp_dir / "depth.npy", np.where(np.isfinite(r["depth"]), r["depth"], 1e9).astype(np.float32))
    packet = ViewPacket(
        name=name,
        camera=cam,
        resolution=res,
        aspect=1.0,
        guides=guides,
        mesh_hash=mesh_hash,
        visible_frac=round(float(r["mask"].mean()), 4),
        created_at=_now(),
    )
    atomic_write_json(vp_dir / "view_packet.json", packet.model_dump(mode="json"))
    return packet


def render_camera_guides(run_root: Path, mesh: Mesh, cam: dict[str, Any], res: int,
                         mesh_hash: str = "",
                         curvature: tuple[np.ndarray, np.ndarray] | None = None) -> ViewPacket:
    """Rasterize one camera's guides and visibility cache (free)."""
    if curvature is None:
        curvature = load_curvature(run_root, mesh)
    r = rasterize_view(mesh, cam, res, want_guides=True)
    packet = _write_guides(run_root, mesh, cam, res, mesh_hash, r, curvature=curvature)
    vis_dir = run_root / "geometry" / "visibility"
    vis_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        vis_dir / f"{cam['name']}.npz",
        mask=r["mask"],
        depth=np.where(np.isfinite(r["depth"]), r["depth"], 1e9).astype(np.float32),
        face_id=r["face_id"],
    )
    return packet


def prepare_geometry(store, doc: RunDoc) -> dict[str, Any]:
    """Run the full free prep stage; returns a summary dict."""
    run_root = store.dir

    def note(message: str, level: str = "info") -> None:
        store.log(doc, message, level=level)

    mesh = load_mesh_for_run(run_root, doc.asset.mesh_path, progress=note)
    note(f"Mesh loaded: {len(mesh.verts):,} vertices, {mesh.n_triangles:,} triangles, "
         f"UVs={'yes' if mesh.has_uvs else 'no'}, materials={len(mesh.materials)}")

    doc.asset.triangle_count = mesh.n_triangles
    doc.asset.vertex_count = len(mesh.verts)
    doc.asset.uv_present = mesh.has_uvs
    doc.asset.materials = list(mesh.materials)
    b = mesh.bounds()
    doc.asset.bounds = [round(float(x), 6) for x in b]

    note("Geometry: writing mesh packet, cameras, material priors and tangents…")
    geo = run_root / "geometry"
    geo.mkdir(exist_ok=True)
    mesh.save_npz(geo / "mesh_packet.npz")
    from ..core.hashing import file_hash

    mesh_hash = file_hash(geo / "mesh_packet.npz")

    # Early clay GLB so the workbench 3D tab shows the mesh before baking.
    try:
        note("Geometry: writing clay mesh preview (GLB)…")
        _write_clay_preview(run_root, doc.asset.name)
    except Exception as exc:  # preview is best-effort
        store.log(doc, f"geometry mesh preview skipped: {exc}", level="warning")

    from ..geometry.cameras import resolve_views

    view_list = resolve_views(doc.settings.view_names or None, doc.settings.views)
    cams = cameras_mod.camera_set(mesh, doc.settings.views, names=view_list)
    cameras_mod.save_cameras(geo / "cameras.json", cams, doc.settings.clay_resolution)

    materials = []
    for i, name in enumerate(mesh.materials):
        materials.append({
            "index": i,
            "name": name,
            "color": list(material_color(i)),
            "priors": material_priors(name),
        })
    atomic_write_json(geo / "materials.json", {"materials": materials})

    tan, bitan = mesh.tangents()
    np.savez_compressed(geo / "tangents.npz", tangent=tan, bitangent=bitan)
    note("Geometry: computing curvature / cavity wear guides…")
    try:
        curvature = vertex_curvature(mesh)
        save_curvature(run_root, *curvature)
    except Exception as exc:  # curvature guides are best-effort
        curvature = None
        store.log(doc, f"geometry curvature skipped: {exc}", level="warning")
    note("Geometry: computing vertex ambient occlusion…")
    try:
        ao = vertex_ao(mesh, seed=doc.settings.seed)
        np.save(geo / "vertex_ao.npy", ao)
        note("Geometry: vertex AO complete")
    except Exception as exc:  # AO is best-effort
        store.log(doc, f"geometry AO skipped: {exc}", level="warning")

    res = doc.settings.clay_resolution
    vis_dir = geo / "visibility"
    vis_dir.mkdir(exist_ok=True)
    face_seen = np.zeros(mesh.n_triangles, dtype=np.int32)
    per_view_frac: dict[str, float] = {}
    total_cams = len(cams)
    for cam_idx, cam in enumerate(cams, start=1):
        note(f"Rendering clay guide {cam_idx}/{total_cams}: {cam['name']}…")
        packet = render_camera_guides(run_root, mesh, cam, res, mesh_hash, curvature=curvature)
        per_view_frac[cam["name"]] = packet.visible_frac
        # record guide paths on the run's view record (graph UI needs them)
        rec = doc.view(cam["name"])
        if rec is not None:
            rec.clay = f"view_packets/{cam['name']}/clay.png"
            rec.packet = f"view_packets/{cam['name']}/view_packet.json"
            rec.updated_at = _now()
        npz = np.load(vis_dir / f"{cam['name']}.npz")
        ids = npz["face_id"]
        visible = npz["mask"]
        if visible.any():
            face_seen[np.unique(ids[visible])] += 1

    unseen_faces = int((face_seen == 0).sum())
    atomic_write_json(geo / "initial_coverage.json", {
        "per_view_visible_frac": per_view_frac,
        "faces_total": int(mesh.n_triangles),
        "faces_unseen": unseen_faces,
        "faces_unseen_frac": round(unseen_faces / max(1, mesh.n_triangles), 4),
        "proposed_cameras": [c["name"] for c in cams],
    })

    _write_turnaround(run_root, cams, res)
    note(f"Geometry prep complete: {total_cams} views ready "
         f"({unseen_faces:,} unseen faces)")

    return {
        "triangles": mesh.n_triangles,
        "cameras": [c["name"] for c in cams],
        "faces_unseen": unseen_faces,
        "materials": list(mesh.materials),
    }


def _write_clay_preview(run_root: Path, name: str) -> str:
    """Write ``preview/mesh.glb`` — an untextured clay-coloured mesh preview."""
    import io

    from .glb import glb_from_mesh_packet

    base = io.BytesIO()
    Image.new("RGB", (2, 2), (196, 203, 214)).save(base, format="PNG")
    mr = io.BytesIO()
    # glTF metallic-roughness: G = roughness (0.92), B = metallic (0.0)
    Image.new("RGB", (2, 2), (255, 236, 0)).save(mr, format="PNG")
    out = run_root / "preview" / "mesh.glb"
    out.parent.mkdir(parents=True, exist_ok=True)
    glb_from_mesh_packet(
        run_root / "geometry" / "mesh_packet.npz",
        out,
        base_color_png=base.getvalue(),
        metallic_roughness_png=mr.getvalue(),
        name=name or "mesh",
    )
    return "preview/mesh.glb"


def _write_turnaround(run_root: Path, cams: list[dict[str, Any]], res: int) -> None:
    panels = []
    for cam in cams:
        p = run_root / "view_packets" / cam["name"] / "clay.png"
        if p.exists():
            panels.append(Image.open(p))
    if not panels:
        return
    cols = 3 if len(panels) <= 6 else 5
    rows = (len(panels) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * res, rows * res), (24, 26, 30))
    for i, img in enumerate(panels):
        sheet.paste(img, ((i % cols) * res, (i // cols) * res))
    sheet.save(run_root / "view_packets" / "clay_turnaround.png", format="PNG")


def read_materials(run_root: Path) -> list[dict[str, Any]]:
    path = run_root / "geometry" / "materials.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))["materials"]
