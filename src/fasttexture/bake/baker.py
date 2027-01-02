"""Confidence-aware UV atlas baker.

Projects accepted generated views (and their PBR maps) into the UV atlas
using per-texel confidence: z-buffer visibility, frontality, footprint,
silhouette-edge, registration confidence and PBR uncertainty.  Includes
outlier rejection, BaseColor low/high-frequency handling, tangent-space
normal baking with renormalization, geometry-AO preference, unseen/extrapolated
masks with nearest fill, ``bake_recipe.json`` and a coverage image.

Runs entirely from saved artifacts: re-baking is free (zero provider calls).
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter

from ..core.errors import ValidationError
from ..core.hashing import content_hash, file_hash
from ..core.schemas import BakeRecipe, BakeSettings, BakeVersion, RunDoc, ViewRecord
from ..core.workspace import atomic_write_json
from ..geometry.cameras import camera_frame, project
from ..geometry.mesh import Mesh
from ..geometry.raster import rasterize_uv, sample_bilinear, sample_nearest, save_png

NEUTRAL = {
    "basecolor": (30.0, 30.0, 34.0),
    "roughness": 0.85,
    "metallic": 0.0,
    "normal": (0.5, 0.5, 1.0),
    "ao": 1.0,
    "height": 0.0,
}


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_rgb(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"))


def _load_channel(path: Path) -> np.ndarray:
    """Load a data map: L PNG → float [0,1]; RGB → per-pixel mean."""
    img = Image.open(path)
    if img.mode in ("L", "I;16", "I"):
        return np.asarray(img.convert("L"), np.float32) / 255.0
    arr = np.asarray(img.convert("RGB"), np.float32) / 255.0
    return arr.mean(axis=2)


class _ViewSources:
    """Everything loaded from one accepted view (no provider calls)."""

    def __init__(self, record: ViewRecord, run_root: Path, clay_res: int) -> None:
        self.record = record
        gen = run_root / record.generated
        if not gen.exists():
            raise ValidationError(f"generated image missing for view {record.name}")
        raw = _load_rgb(gen)
        self.image = raw.astype(np.float32)
        # Generated-object silhouette: texels that map onto the AI background
        # are not valid samples (no forced fill — other views cover them).
        from ..pipeline.registration import extract_silhouette

        self.valid = extract_silhouette(raw, 30.0).astype(np.float32)
        self.gen_scale = self.image.shape[1] / max(clay_res, 1)   # clay px → gen px
        self.reg = record.registration
        self.reg_scale = float(self.reg.scale) if self.reg else 1.0
        # Per-axis fit when available (AI renders can be slightly wider/taller).
        self.reg_scale_x = float(getattr(self.reg, "scale_x", None) or self.reg_scale)
        self.reg_scale_y = float(getattr(self.reg, "scale_y", None) or self.reg_scale)
        self.reg_off = list(self.reg.offset) if self.reg else [0.0, 0.0]
        self.reg_conf = max(float(self.reg.confidence) if self.reg else 1.0, 0.05)
        self.pbr = record.pbr
        self.channels: dict[str, np.ndarray] = {}
        if record.pbr:
            for name, ch in record.pbr.channels.items():
                if name == "basecolor":
                    continue
                p = run_root / ch.path
                if not p.exists():
                    continue
                if name == "normal":
                    # keep RGB so tangent normals can be reconstructed
                    self.channels[name] = np.asarray(
                        Image.open(p).convert("RGB"), np.float32) / 255.0
                else:
                    self.channels[name] = _load_channel(p)

    def gen_coords(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Clay-space pixel coords → generated-image pixel coords.

        Registration already reports ``scale``/``offset`` in generated-image
        pixels per clay-space pixel (res_ratio is baked into ``scale``), so do
        not multiply by ``gen_scale`` again.  Silhouette-locked images live in
        clay pixel space (scale 1, offset 0) and map identically.
        """
        return (self.reg_off[0] + self.reg_scale_x * x,
                self.reg_off[1] + self.reg_scale_y * y)

    def channel_coords(self, channel: str, x: np.ndarray, y: np.ndarray
                       ) -> tuple[np.ndarray, np.ndarray]:
        """Clay coords → coordinates inside a PBR channel image.

        Derived channels live at the generated-image resolution, but AI PBR
        map sheets are split into smaller quadrants (e.g. 512 for a 1024
        view), so each channel must be sampled in its own pixel space.
        """
        xg, yg = self.gen_coords(x, y)
        arr = self.channels.get(channel)
        if isinstance(arr, np.ndarray) and arr.ndim >= 2:
            w = self.image.shape[1] if self.image.ndim >= 2 else 1
            factor = arr.shape[1] / max(w, 1)
            if abs(factor - 1.0) > 1e-6:
                return xg * factor, yg * factor
        return xg, yg


def run_bake(store, doc: RunDoc, *, albedo_only: bool = False) -> BakeVersion:
    """Bake the current accepted views into final maps (free).

    With ``albedo_only=True`` only the BaseColor atlas is produced under
    ``preview/albedo/`` (version 0, not appended to the bake history) so the
    operator can review the colour/texturing on the 3D mesh before any PBR
    map generation or final bake.
    """
    run_root = store.dir
    settings = doc.settings.bake
    rm = settings.remap
    atlas_size = int(settings.atlas_size)

    accepted = [v for v in doc.views if v.status.value == "accepted" and v.generated]
    if not accepted:
        raise ValidationError("no accepted views to bake — generate and accept views first")

    mesh_path = run_root / "geometry" / "mesh_packet.npz"
    cam_path = run_root / "geometry" / "cameras.json"
    if not mesh_path.exists() or not cam_path.exists():
        raise ValidationError("geometry prep missing — run the prepare stage first")
    mesh = Mesh.load_npz(mesh_path)
    import json as _json

    cams = {c["name"]: c for c in _json.loads(cam_path.read_text(encoding="utf-8"))["cameras"]}
    clay_res = doc.settings.clay_resolution

    uv_r = rasterize_uv(mesh, atlas_size)
    face_atlas, bary_atlas, island = uv_r["face_id"], uv_r["bary"], uv_r["inside"]
    H = W = atlas_size

    # ------------------------------------------------------------------ #
    # per-texel attributes (positions, normals, tangents)
    # ------------------------------------------------------------------ #
    ys, xs = np.nonzero(island)
    face = face_atlas[ys, xs]
    bc = bary_atlas[ys, xs]
    tri = mesh.tris[face]
    P = (bc[:, :, None] * mesh.verts[tri]).sum(axis=1)
    N = (bc[:, :, None] * mesh.norms[tri]).sum(axis=1)
    nlen = np.linalg.norm(N, axis=1, keepdims=True)
    nlen[nlen < 1e-9] = 1.0
    N = N / nlen
    tan_all, bitan_all = _load_tangents(run_root, mesh)
    Tn = (bc[:, :, None] * tan_all[tri]).sum(axis=1)
    Bn = (bc[:, :, None] * bitan_all[tri]).sum(axis=1)

    T = len(face)
    n_views = len(accepted)
    weights = np.zeros((n_views, T), np.float32)
    colors = np.zeros((n_views, T, 3), np.float32)
    vis_count = np.zeros(T, np.int16)
    per_view_texels: dict[str, int] = {}
    views_src: list[_ViewSources] = [_ViewSources(r, run_root, clay_res) for r in accepted]
    texels_per_face = np.bincount(face, minlength=mesh.n_triangles).astype(np.float32)

    # ------------------------------------------------------------------ #
    # per-view visibility + confidence + color sampling
    # ------------------------------------------------------------------ #
    for vi, rec in enumerate(accepted):
        src = views_src[vi]
        cam = _camera_for(rec, cams)
        x, y, depth = project(P, cam, clay_res)
        xg, yg = src.gen_coords(x, y)

        vis, edge_w, front_w, fp_w = _view_confidence(
            run_root, rec, cam, mesh, P, N, face, x, y, depth,
            clay_res, texels_per_face, settings,
        )
        # Ignore texels whose sample falls on the generated image's background.
        gen_on_obj = sample_nearest(src.valid, xg, yg) > 0.5
        vis = vis & gen_on_obj
        unc_w = np.ones(T, np.float32)
        if "uncertainty" in src.channels:
            ux, uy = src.channel_coords("uncertainty", x, y)
            u = sample_bilinear(src.channels["uncertainty"], ux, uy)
            unc_w = np.clip(1.0 - 0.5 * np.clip(u, 0, 1), 0.25, 1.0)

        w = vis.astype(np.float32) * (front_w ** settings.facing_power) * edge_w * fp_w * src.reg_conf * unc_w
        w[~vis] = 0.0
        weights[vi] = w
        vis_count += vis.astype(np.int16)
        per_view_texels[rec.name] = int(vis.sum())
        colors[vi] = sample_bilinear(src.image, xg, yg)

    # ------------------------------------------------------------------ #
    # outlier rejection (color residuals, robust MAD)
    # ------------------------------------------------------------------ #
    valid = weights > 0
    sum_w = weights.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        mu = (weights[..., None] * colors).sum(axis=0) / np.maximum(sum_w, 1e-9)[..., None]
    resid = np.abs(colors - mu[None, ...]).mean(axis=2)
    resid_v = np.where(valid, resid, np.nan)
    import warnings as _warnings

    with _warnings.catch_warnings():
        _warnings.simplefilter("ignore", RuntimeWarning)   # all-NaN columns are fine
        with np.errstate(all="ignore"):
            med = np.nanmedian(resid_v, axis=0)
            mad = np.nanmedian(np.abs(resid_v - med[None, :]), axis=0)
    sigma = np.maximum(1.4826 * np.nan_to_num(mad), 6.0)   # absolute floor (0-255 units)
    inlier = valid & (resid <= settings.outlier_sigma * sigma[None, :])
    outlier_frac = float((valid & ~inlier).sum()) / max(1, int(valid.sum()))
    weights2 = weights * inlier
    sum_w2 = weights2.sum(axis=0)
    observed = sum_w2 > 0
    if not observed.any():          # over-rejected → fall back to raw weights
        weights2, sum_w2 = weights, weights.sum(axis=0)
        observed = sum_w2 > 0
        outlier_frac = 1.0

    # ------------------------------------------------------------------ #
    # BaseColor: low-frequency blend + best-view high-frequency detail
    # ------------------------------------------------------------------ #
    base_low = np.zeros((T, 3), np.float32)
    for vi, src in enumerate(views_src):
        w = weights2[vi]
        if not (w > 0).any():
            continue
        blurred = gaussian_filter(src.image,
                                  sigma=(settings.seam_blend_px, settings.seam_blend_px, 0.0))
        cam = _camera_for(accepted[vi], cams)
        x, y, _d = project(P, cam, clay_res)
        xg, yg = src.gen_coords(x, y)
        base_low += w[:, None] * sample_bilinear(blurred, xg, yg)
    base_low /= np.maximum(sum_w2, 1e-9)[..., None]

    # High-frequency detail must come from each texel's own best view, not a
    # single global view (sampling one view everywhere grabbed backgrounds /
    # grazing-angle blur on surfaces seen mainly by other views).
    best_idx = np.where(observed, weights2.argmax(axis=0), 0) if observed.any() else np.zeros(T, np.int32)
    base_hf = np.zeros((T, 3), np.float32)
    for vi, src in enumerate(views_src):
        sel = observed & (best_idx == vi)
        if not sel.any():
            continue
        cam = _camera_for(accepted[vi], cams)
        x, y, _d = project(P[sel], cam, clay_res)
        xg, yg = src.gen_coords(x, y)
        blurred = gaussian_filter(src.image,
                                  sigma=(settings.seam_blend_px, settings.seam_blend_px, 0.0))
        base_hf[sel] = sample_bilinear(src.image, xg, yg) - sample_bilinear(blurred, xg, yg)
    basecolor_tex = np.clip(base_low + base_hf, 0, 255)

    # User remap of basecolor (brightness/contrast around mid-gray)
    if rm.basecolor_brightness != 1.0 or rm.basecolor_contrast != 1.0:
        c = basecolor_tex / 255.0
        c = (c - 0.5) * float(rm.basecolor_contrast) + 0.5
        c = c * float(rm.basecolor_brightness)
        basecolor_tex = np.clip(c * 255.0, 0, 255)

    if settings.albedo_mode.value == "delight_full":
        best_view = int(np.bincount(best_idx[observed], minlength=n_views).argmax())
        clay_lum = _clay_luminance(run_root, accepted[best_view])
        if clay_lum is not None:
            cam_b = _camera_for(accepted[best_view], cams)
            bx, by, _bd = project(P, cam_b, clay_res)
            cl = sample_bilinear(clay_lum, bx, by)
            mean = float(cl[observed].mean()) if observed.any() else 1.0
            shade = np.clip(cl / max(mean, 1e-6), 0.6, 1.6)
            basecolor_tex = np.clip(basecolor_tex / shade[:, None], 0, 255)

    # ------------------------------------------------------------------ #
    # data channels: robust weighted means
    # ------------------------------------------------------------------ #
    data: dict[str, np.ndarray] = {}
    normal_tex: np.ndarray | None = None
    if not albedo_only:
        for channel in ("roughness", "metallic", "height", "ao"):
            if channel == "height" and not settings.include_height:
                continue
            stack, wstack = [], []
            for vi, src in enumerate(views_src):
                arr = src.channels.get(channel)
                if arr is None:
                    continue
                cam = _camera_for(accepted[vi], cams)
                x, y, _d = project(P, cam, clay_res)
                cx, cy = src.channel_coords(channel, x, y)
                wstack.append(weights2[vi])
                stack.append(sample_bilinear(arr, cx, cy))
            if channel == "ao":
                ao_geo = _geometry_ao(run_root, mesh, face, bc)
                # Geometry AO from sparse raycasts is unreliable on dense meshes
                # (can be near-black); only use it when it looks sane, otherwise
                # fall back to the per-view AO channels / neutral fill.
                if ao_geo is not None and float(ao_geo.mean()) >= 0.5:
                    data["ao"] = ao_geo
                    continue
            if not stack:
                if channel == "ao":
                    data["ao"] = np.full(T, NEUTRAL["ao"], np.float32)
                continue
            w = np.stack(wstack)
            s = np.stack(stack)
            sw = w.sum(axis=0)
            data[channel] = np.where(sw > 0, (w * s).sum(axis=0) / np.maximum(sw, 1e-9),
                                     float(NEUTRAL[channel]))

        # User value remaps (applied to the final maps)
        if "roughness" in data:
            data["roughness"] = np.clip(
                rm.roughness_min + (rm.roughness_max - rm.roughness_min) * np.clip(data["roughness"], 0, 1),
                0, 1).astype(np.float32)
        if "metallic" in data:
            data["metallic"] = np.clip(
                rm.metallic_min + (rm.metallic_max - rm.metallic_min) * np.clip(data["metallic"], 0, 1),
                0, 1).astype(np.float32)
        if "ao" in data and rm.ao_strength != 1.0:
            data["ao"] = np.clip(1.0 - rm.ao_strength * (1.0 - np.clip(data["ao"], 0, 1)),
                                 0, 1).astype(np.float32)

        # ------------------------------------------------------------------ #
        # normal → tangent space, renormalized
        # ------------------------------------------------------------------ #
        nworld = np.zeros((T, 3), np.float32)
        nsum = np.zeros(T, np.float32)
        for vi, rec in enumerate(accepted):
            src = views_src[vi]
            w = weights2[vi]
            sel = w > 0
            if not sel.any():
                continue
            cam = _camera_for(rec, cams)
            right, up, forward, _c, _h = camera_frame(cam)
            x, y, _d = project(P, cam, clay_res)
            nv_pbr = src.channels.get("normal")
            if isinstance(nv_pbr, np.ndarray) and nv_pbr.ndim == 3:
                # PBR normal map (derived guide resized, or AI-generated sheet):
                # lives in the generated-image frame, scaled to its own resolution.
                xg, yg = src.gen_coords(x[sel], y[sel])
                factor = nv_pbr.shape[1] / max(src.image.shape[1], 1)
                nv = sample_bilinear(nv_pbr, xg * factor, yg * factor) * 2.0 - 1.0
            else:
                norm_path = run_root / "view_packets" / rec.name / "normal.png"
                if not norm_path.exists():
                    continue
                nv_img = _load_rgb(norm_path).astype(np.float32) / 255.0 * 2.0 - 1.0
                # The guide normal.png lives in clay res (e.g. 512), so sample it
                # with clay coordinates — not generated-image coordinates.
                nv = sample_bilinear(nv_img, x[sel], y[sel])
            nw = (nv[:, 0:1] * right[None, :] + nv[:, 1:2] * up[None, :]
                  + nv[:, 2:3] * (-forward)[None, :])
            nworld[sel] += w[sel][:, None] * nw
            nsum[sel] += w[sel]
        nlen = np.linalg.norm(nworld, axis=1, keepdims=True)
        nlen[nlen < 1e-9] = 1.0
        nworld = nworld / nlen
        nworld[nsum == 0] = N[nsum == 0]

        t_ = Tn - N * np.sum(Tn * N, axis=1, keepdims=True)
        t_len = np.linalg.norm(t_, axis=1, keepdims=True)
        t_len[t_len < 1e-9] = 1.0
        t_ = t_ / t_len
        b_ = np.cross(N, t_)
        b_ *= np.where(np.sum(b_ * Bn, axis=1) < 0, -1.0, 1.0)[:, None]
        nt = np.stack([np.sum(nworld * t_, axis=1), np.sum(nworld * b_, axis=1),
                       np.sum(nworld * N, axis=1)], axis=1)
        if rm.normal_strength != 1.0:
            nt[:, 0] *= float(rm.normal_strength)
            nt[:, 1] *= float(rm.normal_strength)
        nlen2 = np.linalg.norm(nt, axis=1, keepdims=True)
        nlen2[nlen2 < 1e-9] = 1.0
        normal_tex = np.clip((nt / nlen2) * 0.5 + 0.5, 0, 1)

    # ------------------------------------------------------------------ #
    # compose full atlas: observed → nearest-fill → pad ring → neutral
    # ------------------------------------------------------------------ #
    if albedo_only:
        version = 0
        out_dir = run_root / "preview" / "albedo"
    else:
        version = (doc.bakes[-1].version + 1) if doc.bakes else 1
        out_dir = run_root / "bake" / f"v{version}"
    out_dir.mkdir(parents=True, exist_ok=True)

    obs_full = np.zeros((H, W), bool)
    obs_full[ys, xs] = observed
    unobs_island = (~obs_full) & island
    island_dist = distance_transform_edt(~island)                 # px to island
    pad_mask = (~island) & (island_dist <= settings.pad_px)
    fill_idx = distance_transform_edt(~obs_full, return_indices=True)[1]   # nearest observed (H,W)
    pad_idx = distance_transform_edt(~island, return_indices=True)[1]      # nearest island (H,W)
    # map full-atlas pixels → texel index (−1 outside the island)
    texel_at = np.full((H, W), -1, np.int32)
    texel_at[ys, xs] = np.arange(T, dtype=np.int32)

    def full_from_tex(tex: np.ndarray, neutral: Any) -> np.ndarray:
        """Compose a full atlas: nearest-observed fill inside the island,
        exact values on observed texels, pad-ring dilation, neutral outside."""
        if tex.ndim == 1:
            out = np.full((H, W), float(neutral), np.float32)
        else:
            out = np.full((H, W, tex.shape[1]), np.asarray(neutral, np.float32), np.float32)
        if observed.any():
            src = texel_at[fill_idx[0], fill_idx[1]]               # nearest observed texel
            vals = tex[np.clip(src, 0, max(T - 1, 0))]
            out[island] = vals[island]
            out[obs_full] = tex[texel_at[obs_full]]
        if pad_mask.any():
            out[pad_mask] = out[pad_idx[0][pad_mask], pad_idx[1][pad_mask]]
        return out

    base_full = full_from_tex(basecolor_tex, NEUTRAL["basecolor"])
    maps: dict[str, np.ndarray] = {
        "BaseColor": np.clip(base_full + 0.5, 0, 255).astype(np.uint8)
    }
    provenance: dict[str, str] = {
        "BaseColor": "art (preserve_art)" if settings.albedo_mode.value == "preserve_art"
        else "art (delight_full)"
    }
    ao_source = "n/a"
    if not albedo_only:
        ao_source = "geometry" if "ao" in data and _geometry_ao(run_root, mesh, face, bc) is not None else (
            _channel_source(views_src, "ao") if "ao" in data else "fill")

        for channel, key in (("roughness", "Roughness"), ("metallic", "Metallic"),
                             ("height", "Height"), ("ao", "AO")):
            if channel not in data:
                continue
            full = full_from_tex(data[channel], NEUTRAL[channel])
            maps[key] = np.clip(full * 255.0 + 0.5, 0, 255).astype(np.uint8)
            provenance[key] = ao_source if channel == "ao" else _channel_source(views_src, channel)

        assert normal_tex is not None
        full_n = full_from_tex(normal_tex, NEUTRAL["normal"])
        maps["Normal"] = np.clip(full_n * 255.0 + 0.5, 0, 255).astype(np.uint8)
        provenance["Normal"] = "geometry (view normals → tangent space)"

        # masks + coverage debug image
        extrap_full = np.zeros((H, W), np.uint8)
        extrap_full[unobs_island] = 255
        save_png(out_dir / "unseen_mask.png", extrap_full)
        cov = np.zeros((H, W, 3), np.uint8)
        cov[:] = (30, 30, 34)
        cnt_full = np.zeros((H, W), np.int16)
        cnt_full[ys, xs] = np.clip(vis_count, 0, 255)
        cov[island & (cnt_full >= 2)] = (60, 200, 90)
        cov[island & (cnt_full == 1)] = (230, 200, 70)
        cov[unobs_island] = (220, 70, 70)
        save_png(out_dir / "coverage.png", cov)

    for name, img in maps.items():
        save_png(out_dir / f"{name}.png", img)

    # ------------------------------------------------------------------ #
    # recipe + stats
    # ------------------------------------------------------------------ #
    island_count = int(island.sum())
    observed_count = int(observed.sum())
    stats = {
        "atlas_size": atlas_size,
        "island_texels": island_count,
        "observed_texels": observed_count,
        "observed_frac": round(observed_count / max(1, island_count), 4),
        "extrapolated_frac": round(int(unobs_island.sum()) / max(1, island_count), 4),
        "outlier_frac": round(outlier_frac, 4),
        "per_view_texels": per_view_texels,
        "ao_source": ao_source,
        "views_used": [v.name for v in accepted],
        "albedo_mode": settings.albedo_mode.value,
        "remap": rm.model_dump(mode="json"),
        "map_provenance": provenance,
    }

    atomic_write_json(out_dir / "stats.json", stats)
    if albedo_only:
        atomic_write_json(out_dir / "bake_recipe.json", {
            "albedo_only": True,
            "stats": stats,
        })
        return BakeVersion(
            version=0,
            at=_now(),
            recipe="preview/albedo/bake_recipe.json",
            maps={k: f"preview/albedo/{k}.png" for k in maps},
            stats=stats,
            source_views=[v.name for v in accepted],
        )

    source_views = []
    for rec, src in zip(accepted, views_src, strict=True):
        entry: dict[str, Any] = {
            "name": rec.name,
            "generated_sha": file_hash(run_root / rec.generated) if rec.generated else "",
            "registration_conf": src.reg_conf,
            "pbr": {},
        }
        if rec.pbr:
            for cname, ch in rec.pbr.channels.items():
                p = run_root / ch.path
                entry["pbr"][cname] = {"source": ch.source, "fallback": ch.fallback,
                                       "sha": file_hash(p) if p.exists() else ""}
        source_views.append(entry)

    recipe = BakeRecipe(
        version=version,
        atlas_size=atlas_size,
        params={
            "facing_power": settings.facing_power,
            "outlier_sigma": settings.outlier_sigma,
            "edge_conf_px": settings.edge_conf_px,
            "dilate_px": settings.dilate_px,
            "pad_px": settings.pad_px,
            "seam_blend_px": settings.seam_blend_px,
            "include_height": settings.include_height,
            "normal_convention": "OpenGL (+Y green up), tangent space",
        },
        albedo_mode=settings.albedo_mode.value,
        source_views=source_views,
        settings_hash=content_hash(settings.model_dump(mode="json"),
                                   [s.record.name for s in views_src]),
        created_at=_now(),
    )
    atomic_write_json(out_dir / "bake_recipe.json", recipe.model_dump(mode="json"))
    atomic_write_json(out_dir / "stats.json", stats)

    return BakeVersion(
        version=version,
        at=_now(),
        recipe=f"bake/v{version}/bake_recipe.json",
        maps={k: f"bake/v{version}/{k}.png" for k in maps},
        stats=stats,
        source_views=[v.name for v in accepted],
    )


# --------------------------------------------------------------------------- #
def _channel_source(views_src: list[_ViewSources], channel: str) -> str:
    cloud = derived = False
    for s in views_src:
        if channel in s.channels:
            if s.pbr and s.pbr.fallback_used:
                derived = True
            elif s.pbr and s.pbr.provider not in {"derived", ""}:
                cloud = True
            else:
                derived = True
    if cloud:
        return "pbr_cloud"
    if derived:
        return "derived"
    return "fill"


def _load_tangents(run_root: Path, mesh: Mesh) -> tuple[np.ndarray, np.ndarray]:
    path = run_root / "geometry" / "tangents.npz"
    if path.exists():
        data = np.load(path)
        return data["tangent"], data["bitangent"]
    return mesh.tangents()


def _geometry_ao(run_root: Path, mesh: Mesh, face: np.ndarray, bc: np.ndarray) -> np.ndarray | None:
    path = run_root / "geometry" / "vertex_ao.npy"
    if not path.exists():
        return None
    ao = np.load(path)
    if len(ao) != len(mesh.verts):
        return None
    tri = mesh.tris[face]
    return (bc * ao[tri]).sum(axis=1).astype(np.float32)


def _camera_for(rec: ViewRecord, cams: dict[str, Any]) -> dict[str, Any]:
    if rec.name in cams:
        return cams[rec.name]
    raise ValidationError(f"camera missing for view {rec.name}")


def _clay_luminance(run_root: Path, rec: ViewRecord) -> np.ndarray | None:
    path = run_root / "view_packets" / rec.name / "clay.png"
    if not path.exists():
        return None
    rgb = _load_rgb(path).astype(np.float32) / 255.0
    return rgb @ np.array([0.299, 0.587, 0.114], np.float32)


def _view_confidence(
    run_root: Path,
    rec: ViewRecord,
    cam: dict[str, Any],
    mesh: Mesh,
    P: np.ndarray,
    N: np.ndarray,
    face: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    depth: np.ndarray,
    clay_res: int,
    texels_per_face: np.ndarray,
    settings: BakeSettings,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Per-texel (visible, edge, frontality, footprint) confidence for one view."""
    vis_path = run_root / "view_packets" / rec.name / "mask.png"
    depth_path = run_root / "view_packets" / rec.name / "depth.npy"
    zeros_b = np.zeros(len(P), bool)
    zeros_f = np.zeros(len(P), np.float32)
    ones_f = np.ones(len(P), np.float32)
    if not vis_path.exists() or not depth_path.exists():
        return zeros_b, zeros_f, ones_f, ones_f

    mask_img = np.asarray(Image.open(vis_path).convert("L"))
    zbuf = np.load(depth_path).astype(np.float32)
    xi = np.clip(np.rint(x).astype(np.int32), 0, clay_res - 1)
    yi = np.clip(np.rint(y).astype(np.int32), 0, clay_res - 1)
    inb = (x >= 0) & (x < clay_res) & (y >= 0) & (y < clay_res)
    on_obj = mask_img[yi, xi] > 127
    pixel_world = (2.0 * float(cam["ortho_half"])) / clay_res
    # Visible only if this surface point is the front-most surface at that
    # pixel.  zbuf is the minimum depth (closest to camera); the old test
    # (`zbuf <= depth`) marked every occluded back-face as visible too.
    z_ok = np.abs(depth - zbuf[yi, xi]) <= pixel_world * 2.5
    vis = inb & on_obj & z_ok

    dist = distance_transform_edt(mask_img > 127)
    edge_w = np.clip(dist[yi, xi] / max(settings.edge_conf_px, 1e-3), 0.0, 1.0)

    eye = np.asarray(cam["eye_dir"], np.float32)
    front = np.abs(N @ eye)

    # footprint: screen px covered per atlas texel (per face)
    right = np.asarray(cam["right"], np.float64)
    up = np.asarray(cam["up"], np.float64)
    center = np.asarray(cam["center"], np.float64)
    scale = clay_res / (2.0 * float(cam["ortho_half"]))
    rel = mesh.verts[mesh.tris] - center[None, None, :]
    sx = (rel @ right) * scale + clay_res * 0.5
    sy = clay_res * 0.5 - (rel @ up) * scale
    area2 = np.abs((sx[:, 1] - sx[:, 0]) * (sy[:, 2] - sy[:, 0])
                   - (sx[:, 2] - sx[:, 0]) * (sy[:, 1] - sy[:, 0]))
    px_per_texel = (0.5 * area2) / np.maximum(texels_per_face, 1.0)
    fp_face = np.clip(np.sqrt(np.maximum(px_per_texel, 0.0)), 0.0, 1.0)
    fp_w = fp_face[face]

    return vis, edge_w.astype(np.float32), front.astype(np.float32), fp_w.astype(np.float32)
