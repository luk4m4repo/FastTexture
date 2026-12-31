"""Packaging: final textures, manifest.md, contact sheet, preview GLB/PNG."""
from __future__ import annotations

import datetime as _dt
import io
import shutil
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..core.errors import ValidationError
from ..core.schemas import RunDoc
from ..core.workspace import atomic_write_text
from ..geometry.raster import render_textured


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%d %H:%M UTC")


def run_package(store, doc: RunDoc) -> dict[str, Any]:
    """Build package/ from the latest bake. Free (no provider calls)."""
    run_root = store.dir
    if doc.latest_bake is None:
        raise ValidationError("no bake yet — run the bake stage first")
    bake = next((b for b in doc.bakes if b.version == doc.latest_bake), None)
    if bake is None:
        raise ValidationError("latest bake record missing")

    pkg = run_root / "package"
    tex = pkg / "textures"
    tex.mkdir(parents=True, exist_ok=True)

    # ---- final textures ------------------------------------------------ #
    asset = _slug(doc.asset.name)
    final_maps: dict[str, str] = {}
    for map_name, rel in bake.maps.items():
        src = run_root / rel
        if not src.exists():
            continue
        dst = tex / f"{asset}_{map_name}.png"
        shutil.copy2(src, dst)
        final_maps[map_name] = f"package/textures/{dst.name}"

    # ---- manifest ------------------------------------------------------ #
    manifest = _manifest_text(doc, bake, final_maps)
    atomic_write_text(pkg / "manifest.md", manifest)

    # ---- contact sheet -------------------------------------------------- #
    contact = _contact_sheet(run_root, doc, bake)
    if contact:
        contact.save(pkg / "contact_sheet.png", format="PNG")

    # ---- preview GLB + PNG --------------------------------------------- #
    preview_glb = _preview_glb(run_root, doc, bake, pkg, filename="preview.glb")
    # Keep one preview GLB per bake version so the Iterations panel can
    # compare the latest result against any earlier processed version.
    for b in doc.bakes:
        rel_v = _preview_glb(run_root, doc, b, pkg,
                             filename=f"preview_v{b.version}.glb")
        if rel_v:
            b.preview_glb = rel_v
    preview_png = _preview_png(run_root, doc, pkg)

    return {
        "manifest": "package/manifest.md",
        "textures": final_maps,
        "contact_sheet": "package/contact_sheet.png" if contact else None,
        "preview_glb": preview_glb,
        "preview_png": preview_png,
    }


def _slug(name: str) -> str:
    out = "".join(c if c.isalnum() else "_" for c in (name or "asset").lower()).strip("_")
    return out[:60] or "asset"


# --------------------------------------------------------------------------- #
def _manifest_text(doc: RunDoc, bake: Any, final_maps: dict[str, str]) -> str:
    stats = bake.stats or {}
    color_space = {"BaseColor": "sRGB", "Normal": "linear (OpenGL +Y)",
                   "Roughness": "linear", "Metallic": "linear", "AO": "linear",
                   "Height": "linear"}
    lines = [
        f"# {doc.name or doc.asset.name} — texture manifest",
        "",
        f"- Run: `{doc.run_id}`",
        f"- Generated: {_now()} by FastTexture",
        f"- Mesh: {doc.asset.triangle_count} triangles, materials: "
        + ", ".join(doc.asset.materials),
        f"- Atlas: single tile, {stats.get('atlas_size', '?')}², "
        f"observed {float(stats.get('observed_frac', 0)) * 100:.1f}%, "
        f"extrapolated {float(stats.get('extrapolated_frac', 0)) * 100:.1f}%",
        f"- Bake version: {bake.version} (re-bake free: `fasttexture bake {doc.run_id}`)",
        f"- Providers: image={doc.settings.provider.value}, pbr={doc.settings.pbr_provider.value}",
        f"- Budget used: {doc.budget.paid_calls}/{doc.budget.max_paid_calls} paid calls, "
        f"${doc.budget.cost_usd:.3f}",
        "",
        "## Files",
        "",
        "| file | map | color space |",
        "|---|---|---|",
    ]
    for map_name, rel in final_maps.items():
        lines.append(f"| `{Path(rel).name}` | {map_name} | {color_space.get(map_name, 'linear')} |")
    lines += ["", "## Per-map provenance", ""]
    prov = stats.get("map_provenance", {})
    for map_name in final_maps:
        lines.append(f"- **{map_name}**: {prov.get(map_name, 'derived')}")
    if stats.get("views_used"):
        lines.append(f"- Source views: {', '.join(stats['views_used'])}")
    lines += ["", "## Quality", ""]
    lines.append(f"- Outlier rejection removed {float(stats.get('outlier_frac', 0)) * 100:.1f}% "
                 "of view samples before blending")
    ao_src = stats.get("ao_source", "?")
    lines.append(f"- AO source: {ao_src}")
    lines.append("- BaseColor: high-frequency detail from the best-confidence view, "
                 "low-frequency blend across views (seam-aware)")
    lines.append("- Normal: tangent space, renormalized; convention OpenGL (+Y green up)")
    warnings = []
    if float(stats.get("extrapolated_frac", 0)) > 0.02:
        warnings.append(f"{float(stats['extrapolated_frac']) * 100:.1f}% of UV texels are "
                        "extrapolated (never seen by any accepted view)")
    for v in doc.views:
        if v.pbr and v.pbr.fallback_used:
            warnings.append(f"view `{v.name}`: PBR fell back to derived channels "
                            + "; ".join(v.pbr.warnings))
        if v.status.value == "rejected":
            warnings.append(f"view `{v.name}` was rejected at registration and not used")
    if warnings:
        lines += ["", "### Warnings", ""]
        for w in warnings:
            lines.append(f"- {w}")
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
def _contact_sheet(run_root: Path, doc: RunDoc, bake: Any) -> Image.Image | None:
    thumb = 192
    rows: list[list[Image.Image]] = []

    clay_row = []
    for v in doc.views:
        p = run_root / "view_packets" / v.name / "clay.png"
        if p.exists():
            clay_row.append(Image.open(p).convert("RGB").resize((thumb, thumb)))
    if clay_row:
        rows.append(clay_row)

    gen_row = []
    for v in doc.views:
        if v.generated and (run_root / v.generated).exists():
            gen_row.append(Image.open(run_root / v.generated).convert("RGB").resize((thumb, thumb)))
    if gen_row:
        rows.append(gen_row)

    map_row = []
    for name in ("BaseColor", "Normal", "Roughness", "Metallic", "AO", "coverage"):
        if name == "coverage":
            p = run_root / "bake" / f"v{bake.version}" / "coverage.png"
        else:
            p = run_root / "bake" / f"v{bake.version}" / f"{name}.png"
        if p.exists():
            map_row.append(Image.open(p).convert("RGB").resize((thumb, thumb)))
    if map_row:
        rows.append(map_row)

    if not rows:
        return None
    cols = max(len(r) for r in rows)
    gap = 6
    sheet = Image.new("RGB", (cols * thumb + (cols + 1) * gap,
                              len(rows) * thumb + (len(rows) + 1) * gap), (18, 18, 20))
    for ri, row in enumerate(rows):
        for ci, img in enumerate(row):
            x = gap + ci * (thumb + gap)
            y = gap + ri * (thumb + gap)
            sheet.paste(img, (x, y))
    return sheet


# --------------------------------------------------------------------------- #
def _read_png(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path))


def _preview_glb(run_root: Path, doc: RunDoc, bake: Any, pkg: Path,
                  *, filename: str = "preview.glb") -> str | None:
    base = run_root / "bake" / f"v{bake.version}" / "BaseColor.png"
    mr_path = run_root / "bake" / f"v{bake.version}"
    rough_p = mr_path / "Roughness.png"
    metal_p = mr_path / "Metallic.png"
    normal_p = mr_path / "Normal.png"
    ao_p = mr_path / "AO.png"
    if not base.exists():
        return None

    packet = run_root / "geometry" / "mesh_packet.npz"
    if not packet.exists():
        return None
    out = pkg / filename

    base_png = base.read_bytes()
    if rough_p.exists() and metal_p.exists():
        from ..geometry.glb import pack_metallic_roughness

        mr = pack_metallic_roughness(_read_png(rough_p).astype(np.float32) / 255.0,
                                     _read_png(metal_p).astype(np.float32) / 255.0)
        buf = io.BytesIO()
        Image.fromarray(mr).save(buf, format="PNG")
        mr_png = buf.getvalue()
    else:
        mr_png = base_png

    # Use the built-in writer: it keeps vertex NORMAL + TEXCOORD_0, flips V
    # for glTF's top-left origin and embeds all PBR maps consistently.
    from ..geometry.glb import glb_from_mesh_packet

    glb_from_mesh_packet(
        packet, out,
        base_color_png=base_png,
        metallic_roughness_png=mr_png,
        normal_png=normal_p.read_bytes() if normal_p.exists() else None,
        occlusion_png=(ao_p.read_bytes() if ao_p.exists()
                       and _ao_looks_usable(ao_p) else None),
        name=doc.asset.name,
    )
    return f"package/{filename}"


def _ao_looks_usable(path: Path) -> bool:
    """Reject broken geometry-AO maps (e.g. almost black from bad raycasts)."""
    try:
        arr = np.asarray(Image.open(path).convert("L"), dtype=np.float32)
        return float(arr.mean()) >= 90.0
    except Exception:
        return False


def _export_with_trimesh(trimesh, packet: Path, base_png: bytes, mr_png: bytes,
                         normal_png: bytes | None, ao_png: bytes | None, out: Path) -> None:
    data = np.load(packet, allow_pickle=True)
    uv = data["uvs"].astype(np.float32).copy()
    uv[:, 1] = 1.0 - uv[:, 1]
    mesh = trimesh.Trimesh(vertices=data["verts"], faces=data["tris"], process=False)
    from trimesh.visual.material import PBRMaterial
    from trimesh.visual.texture import TextureVisuals

    def tex(blob: bytes):
        return Image.open(io.BytesIO(blob))

    material = PBRMaterial(
        baseColorTexture=tex(base_png),
        metallicRoughnessTexture=tex(mr_png),
        normalTexture=tex(normal_png) if normal_png else None,
        occlusionTexture=tex(ao_png) if ao_png else None,
    )
    mesh.visual = TextureVisuals(uv=uv, material=material)
    mesh.export(out, file_type="glb")


# --------------------------------------------------------------------------- #
def _preview_png(run_root: Path, doc: RunDoc, pkg: Path) -> str | None:
    base = run_root / "bake" / f"v{doc.latest_bake}" / "BaseColor.png"
    packet = run_root / "geometry" / "mesh_packet.npz"
    cams_path = run_root / "geometry" / "cameras.json"
    if not (base.exists() and packet.exists() and cams_path.exists()):
        return None
    from ..geometry.cameras import load_cameras
    from ..geometry.mesh import Mesh

    cams = load_cameras(cams_path)
    cam = next((c for c in cams if c["name"] == "front_left"), cams[0])
    mesh = Mesh.load_npz(packet)
    atlas = _read_png(base)
    res = min(doc.settings.clay_resolution, 512)
    img = render_textured(mesh, cam, res, atlas)
    out = pkg / "preview.png"
    Image.fromarray(img).save(out, format="PNG")
    return "package/preview.png"
