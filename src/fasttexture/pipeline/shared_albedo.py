"""Design-seeded shared albedo: automatic 3D consistency loop.

The design anchor sheets (2x2 large orthographic panels) are projected onto a
shared UV atlas once ("design seed").  Every generated view is conditioned on
that shared albedo re-rendered from its own camera, and each accepted view is
projected back only where the atlas is still blank (sticky), with an overlap
conflict check against what is already established.  All of this is free CPU
work — no extra paid calls.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt

from ..core.errors import ValidationError
from ..core.hashing import content_hash, file_hash
from ..core.schemas import RunDoc, ViewRecord, ViewStatus
from ..core.workspace import atomic_write_json, rel_to
from ..geometry import cameras as cameras_mod
from ..geometry.cameras import project
from ..geometry.mesh import Mesh
from ..geometry.raster import rasterize_uv, rasterize_view, sample_bilinear, sample_nearest, save_png
from . import palette as palette_mod
from . import prompts
from .registration import extract_silhouette, register_view

BG = np.array([24.0, 26.0, 30.0], np.float32)
BLANK = np.array([128.0, 128.0, 132.0], np.float32)
EDGE_CONF_PX = 6.0


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_rgb(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"))


# --------------------------------------------------------------------------- #
# Design sheet layout helpers
# --------------------------------------------------------------------------- #
def design_sheets_for(doc: RunDoc, run_root: Path) -> list[dict]:
    """Persisted design anchor sheets (legacy runs: infer the old grid layout)."""
    out: list[dict] = []
    for sheet in doc.design_sheets or []:
        p = sheet.get("path")
        if p and (run_root / p).exists():
            out.append(sheet)
    if out:
        return out
    if doc.style_sheet and (run_root / doc.style_sheet).exists():
        names = [v.name for v in doc.views]
        if not names:
            return []
        cols = 3 if len(names) <= 6 else 5
        rows = max(1, (len(names) + cols - 1) // cols)
        return [{
            "path": doc.style_sheet, "views": names, "cols": cols, "rows": rows,
            "positions": [{"name": n, "col": i % cols, "row": i // cols}
                          for i, n in enumerate(names)],
            "legacy": True,
        }]
    return []


def anchor_views(doc: RunDoc, run_root: Path) -> list[str]:
    seen: list[str] = []
    for sheet in design_sheets_for(doc, run_root):
        for name in sheet.get("views") or []:
            if name not in seen:
                seen.append(name)
    return seen


def panel_for_view(doc: RunDoc, run_root: Path, view_name: str) -> Path | None:
    """Crop (and cache) the design panel matching *view_name* if it is an anchor."""
    for sheet in design_sheets_for(doc, run_root):
        views = list(sheet.get("views") or [])
        if view_name not in views:
            continue
        idx = views.index(view_name)
        cols = int(sheet.get("cols") or 2)
        rows = int(sheet.get("rows") or 2)
        sheet_path = run_root / sheet["path"]
        out = run_root / "view_packets" / view_name / "design_panel.png"
        crop = prompts.style_panel_crop(
            sheet_path, out, idx, len(views), cols=cols, rows=rows)
        return crop
    return None


def panel_entries(doc: RunDoc, run_root: Path) -> list[dict]:
    """All (sheet, view, index) anchor panel entries in deterministic order."""
    entries: list[dict] = []
    for sheet in design_sheets_for(doc, run_root):
        views = list(sheet.get("views") or [])
        cols = int(sheet.get("cols") or 2)
        rows = int(sheet.get("rows") or 2)
        for idx, name in enumerate(views):
            entries.append({"view": name, "index": idx, "cols": cols, "rows": rows,
                            "total": len(views), "sheet": sheet["path"]})
    return entries


# --------------------------------------------------------------------------- #
# Atlas context / projection
# --------------------------------------------------------------------------- #
class AtlasContext:
    """UV atlas texel attributes at the shared-albedo resolution."""

    def __init__(self, run_root: Path, res: int) -> None:
        self.run_root = run_root
        self.res = res
        self.mesh = Mesh.load_npz(run_root / "geometry" / "mesh_packet.npz")
        self.cams = {c["name"]: c for c in cameras_mod.load_cameras(
            run_root / "geometry" / "cameras.json")}
        uv = rasterize_uv(self.mesh, res)
        self.island = uv["inside"]
        self.ys, self.xs = np.nonzero(self.island)
        face = uv["face_id"][self.ys, self.xs]
        bc = uv["bary"][self.ys, self.xs]
        self.face = face
        tri = self.mesh.tris[face]
        if len(face) == 0:
            self.P = np.zeros((0, 3), np.float32)
            self.N = np.zeros((0, 3), np.float32)
        else:
            P = (bc[:, :, None] * self.mesh.verts[tri]).sum(axis=1)
            N = (bc[:, :, None] * self.mesh.norms[tri]).sum(axis=1)
            nlen = np.linalg.norm(N, axis=1, keepdims=True)
            nlen[nlen < 1e-9] = 1.0
            self.P = P.astype(np.float32)
            self.N = (N / nlen).astype(np.float32)
        self.T = len(face)
        self._buffers: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}

    def view_buffers(self, view_name: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if view_name not in self._buffers:
            vp = self.run_root / "view_packets" / view_name
            mask_img = np.asarray(Image.open(vp / "mask.png").convert("L"))
            zbuf = np.load(vp / "depth.npy").astype(np.float32)
            dist = distance_transform_edt(mask_img > 127).astype(np.float32)
            self._buffers[view_name] = (mask_img, zbuf, dist)
        return self._buffers[view_name]

    def full_atlas(self, texel_values: np.ndarray, neutral: np.ndarray) -> np.ndarray:
        out = np.empty((self.res, self.res, 3), np.float32)
        out[:] = neutral
        if self.T:
            out[self.ys, self.xs] = texel_values
        return out

    def known_full(self, texel_known: np.ndarray) -> np.ndarray:
        out = np.zeros((self.res, self.res), bool)
        if self.T:
            out[self.ys, self.xs] = texel_known
        return out


def _project(ctx: AtlasContext, view_name: str, cam: dict[str, Any],
             reg: Any, clay_res: int, image: np.ndarray, valid: np.ndarray
             ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Project an image (via its registration) onto atlas texels.

    Returns ``(colors[T,3] float32, weights[T] float32, vis[T] bool)``.
    """
    T = ctx.T
    colors = np.zeros((T, 3), np.float32)
    weights = np.zeros(T, np.float32)
    vis_all = np.zeros(T, bool)
    if T == 0:
        return colors, weights, vis_all
    mask_img, zbuf, dist = ctx.view_buffers(view_name)
    x, y, depth = project(ctx.P, cam, clay_res)
    xi = np.clip(np.rint(x).astype(np.int32), 0, clay_res - 1)
    yi = np.clip(np.rint(y).astype(np.int32), 0, clay_res - 1)
    inb = (x >= 0) & (x < clay_res) & (y >= 0) & (y < clay_res)
    on_obj = mask_img[yi, xi] > 127
    pixel_world = (2.0 * float(cam["ortho_half"])) / clay_res
    z_ok = np.abs(depth - zbuf[yi, xi]) <= pixel_world * 2.5
    vis = inb & on_obj & z_ok
    sx = float(getattr(reg, "scale_x", None) or reg.scale or 1.0)
    sy = float(getattr(reg, "scale_y", None) or reg.scale or 1.0)
    off = list(reg.offset or [0.0, 0.0])
    gx = off[0] + sx * x
    gy = off[1] + sy * y
    h, w = image.shape[:2]
    inside = (gx >= 0) & (gx < w - 1) & (gy >= 0) & (gy < h - 1)
    vis &= inside
    if vis.any():
        valid_sample = sample_nearest(valid.astype(np.float32), gx, gy) > 0.5
        vis &= valid_sample
    if not vis.any():
        return colors, weights, vis_all
    edge_w = np.clip(dist[yi[vis], xi[vis]] / EDGE_CONF_PX, 0.0, 1.0)
    eye = np.asarray(cam["eye_dir"], np.float32)
    front = np.abs(ctx.N[vis] @ eye)
    reg_conf = max(float(getattr(reg, "confidence", 0.0) or 0.0), 0.05)
    wgt = vis.astype(np.float32)
    wgt[vis] = (front ** 2) * edge_w * reg_conf
    colors[vis] = sample_bilinear(image.astype(np.float32), gx[vis], gy[vis])
    weights = wgt
    vis_all = vis
    return colors, weights, vis_all


def _apply_sticky(flat_rgb: np.ndarray, flat_known: np.ndarray,
                  colors: np.ndarray, weights: np.ndarray, vis: np.ndarray,
                  *, force: bool = False) -> int:
    """Fill unknown texels only (sticky): established paint is never overwritten."""
    if not vis.any():
        return 0
    if not force:
        sel = vis & (weights > 0) & ~flat_known
    else:
        sel = vis & (weights > 0)
    n = int(sel.sum())
    if n:
        flat_rgb[sel] = colors[sel]
        flat_known[sel] = True
    return n


# --------------------------------------------------------------------------- #
# Shared albedo state files
# --------------------------------------------------------------------------- #
def _dirs(run_root: Path) -> tuple[Path, Path]:
    return run_root / "shared_albedo", run_root / "design"


def reset_outputs(run_root: Path) -> None:
    """Remove derived shared-albedo / design artifacts (cheap, rebuildable)."""
    import shutil

    for sub in ("shared_albedo", "design"):
        shutil.rmtree(run_root / sub, ignore_errors=True)
    for name in ("design_panel.png", "albedo_condition.png", "anchored.png"):
        for p in run_root.glob(f"view_packets/*/{name}"):
            try:
                p.unlink()
            except OSError:
                pass


def _meta_path(run_root: Path) -> Path:
    return run_root / "shared_albedo" / "meta.json"


def _load_meta(run_root: Path) -> dict | None:
    p = _meta_path(run_root)
    if not p.exists():
        return None
    try:
        import json

        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_atlas(run_root: Path) -> tuple[np.ndarray, np.ndarray] | None:
    ap = run_root / "shared_albedo" / "atlas.png"
    kp = run_root / "shared_albedo" / "known.png"
    if not ap.exists() or not kp.exists():
        return None
    atlas = np.asarray(Image.open(ap).convert("RGB")).astype(np.float32)
    known = np.asarray(Image.open(kp).convert("L")) > 127
    return atlas, known


def _write_state(run_root: Path, ctx: AtlasContext, flat_rgb: np.ndarray,
                 flat_known: np.ndarray, meta: dict) -> None:
    out = run_root / "shared_albedo"
    out.mkdir(parents=True, exist_ok=True)
    atlas = ctx.full_atlas(flat_rgb, BG)
    known = ctx.known_full(flat_known)
    save_png(out / "atlas.png", np.clip(atlas + 0.5, 0, 255).astype(np.uint8))
    save_png(out / "known.png", (known.astype(np.uint8)) * 255)
    island_known = int((flat_known).sum())
    meta["known_island_frac"] = round(island_known / max(1, ctx.T), 4)
    meta["updated_at"] = _now()
    atomic_write_json(out / "meta.json", meta)


def _seed_key(run_root: Path, sheets: list[dict], res: int) -> str:
    parts = []
    for sheet in sheets:
        p = run_root / sheet["path"]
        try:
            fh = file_hash(p)
        except OSError:
            fh = "missing"
        parts.append({"path": sheet["path"], "hash": fh,
                      "views": sheet.get("views"), "cols": sheet.get("cols"),
                      "rows": sheet.get("rows")})
    return content_hash({"sheets": parts, "res": res})


def _palette_from_entries(ctx: AtlasContext, run_root: Path,
                          entries: list[dict]) -> tuple[dict, list[np.ndarray]]:
    """Extract canonical palette from design panels; returns (palette, pixels)."""
    chunks: list[np.ndarray] = []
    panel_cache: dict[str, np.ndarray] = {}
    for e in entries:
        view = e["view"]
        panel_path = _crop_panel(run_root, e)
        if panel_path is None or not panel_path.exists():
            continue
        rgb = _load_rgb(panel_path)
        panel_cache[view] = rgb
        mask = extract_silhouette(rgb, 30.0)
        if mask.any():
            px = rgb[mask].reshape(-1, 3)
            if len(px) > 8000:
                idx = np.linspace(0, len(px) - 1, 8000).astype(np.int64)
                px = px[idx]
            chunks.append(px)
    pal = palette_mod.extract_palette(chunks, colors=6, seed=0)
    return pal, chunks


def _crop_panel(run_root: Path, entry: dict) -> Path | None:
    sheet_path = run_root / entry["sheet"]
    out = run_root / "view_packets" / entry["view"] / "design_panel.png"
    return prompts.style_panel_crop(
        sheet_path, out, entry["index"], entry["total"],
        cols=entry["cols"], rows=entry["rows"])


def _summary(run_root: Path, meta: dict) -> dict:
    return {
        "atlas": "shared_albedo/atlas.png",
        "known": "shared_albedo/known.png",
        "seed_key": meta.get("seed_key"),
        "res": meta.get("res"),
        "views": list(meta.get("order") or []),
        "known_island_frac": meta.get("known_island_frac", 0.0),
        "conflicts": dict(meta.get("conflicts") or {}),
        "updated_at": meta.get("updated_at"),
    }


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def sync(store, doc: RunDoc, *, pending_add: str | None = None) -> dict | None:
    """Ensure the shared albedo exists and matches the accepted view set.

    Builds/rebuilds from the design seed + currently accepted views when the
    design sheets or the accepted views changed.  Cheap no-op otherwise.
    ``pending_add`` is the view currently being ingested (ignored by the
    "new accepted view" consistency test so ingestion stays incremental).
    """
    cfg = doc.settings.consistency
    if not cfg.shared_albedo or not cfg.design_anchors:
        return None
    run_root = store.dir
    sheets = design_sheets_for(doc, run_root)
    if not sheets:
        return None
    res = int(cfg.shared_albedo_res)
    seed_key = _seed_key(run_root, sheets, res)
    meta = _load_meta(run_root)
    accepted = {v.name: v for v in doc.views
                if v.status == ViewStatus.ACCEPTED and v.generated}
    if meta is not None and meta.get("seed_key") == seed_key and meta.get("res") == res:
        views_meta = meta.get("views") or {}
        order = list(meta.get("order") or [])
        consistent = True
        for name in order:
            v = accepted.get(name)
            ent = views_meta.get(name) or {}
            if v is None or ent.get("version") != v.version or ent.get("generated") != v.generated:
                consistent = False
                break
        if consistent:
            for name, v in accepted.items():
                if name == pending_add or name in order:
                    continue
                ent = views_meta.get(name) or {}
                known_conflict = (ent.get("conflict") and ent.get("version") == v.version
                                  and ent.get("generated") == v.generated)
                if not known_conflict:
                    consistent = False
                    break
        if consistent and _read_atlas(run_root) is not None:
            doc.shared_albedo = _summary(run_root, meta)
            return meta
    return _rebuild(store, doc, sheets, seed_key, res)


def _rebuild(store, doc: RunDoc, sheets: list[dict], seed_key: str, res: int) -> dict | None:
    run_root = store.dir
    ctx = AtlasContext(run_root, res)
    if ctx.T == 0:
        return None
    entries = panel_entries(doc, run_root)
    pal, chunks = _palette_from_entries(ctx, run_root, entries)
    design_dir = run_root / "design"
    design_dir.mkdir(parents=True, exist_ok=True)
    if chunks:
        atomic_write_json(design_dir / "palette.json", pal)
    doc.design_palette = [list(map(int, c)) for c in pal.get("swatches", [])]

    flat_rgb = np.zeros((ctx.T, 3), np.float32)
    flat_known = np.zeros(ctx.T, bool)
    clay_res = int(doc.settings.clay_resolution)

    # ---- 1) design seed from the anchor panels --------------------------- #
    seed_best = np.zeros(ctx.T, np.float32)
    seed_colors = np.zeros((ctx.T, 3), np.float32)
    seeded_views: list[str] = []
    for e in entries:
        view = e["view"]
        cam = ctx.cams.get(view)
        if cam is None:
            continue
        panel_path = _crop_panel(run_root, e)
        if panel_path is None or not panel_path.exists():
            continue
        mask_path = run_root / "view_packets" / view / "mask.png"
        if not mask_path.exists():
            continue
        try:
            reg = register_view(panel_path, mask_path, view_name=view)
        except ValidationError:
            continue
        if reg.decision == "reject":
            store.log(doc, f"design seed: panel {view} did not register "
                           f"(IoU {reg.iou:.3f}) — skipped", level="warning")
            continue
        rgb = _load_rgb(panel_path)
        valid = extract_silhouette(rgb, 30.0)
        colors, weights, vis = _project(ctx, view, cam, reg, clay_res, rgb, valid)
        sel = vis & (weights > 0) & (weights > seed_best)
        seed_colors[sel] = colors[sel]
        seed_best[sel] = weights[sel]
        if sel.any() and view not in seeded_views:
            seeded_views.append(view)
    seed_mask = seed_best > 0
    flat_rgb[seed_mask] = seed_colors[seed_mask]
    flat_known[seed_mask] = True

    # ---- 2) accepted views (palette-anchored, sticky) -------------------- #
    old_meta = _load_meta(run_root) or {}
    order_prev = list(old_meta.get("order") or [])
    prev_views_meta = dict(old_meta.get("views") or {})
    accepted = {v.name: v for v in doc.views
                if v.status == ViewStatus.ACCEPTED and v.generated}
    candidates = [n for n in order_prev if n in accepted]
    for v in doc.views:
        if v.name in accepted and v.name not in candidates:
            candidates.append(v.name)

    views_meta: dict[str, dict] = {}
    order: list[str] = []
    for name in candidates:
        v = accepted[name]
        prev = prev_views_meta.get(name) or {}
        was_accepted_conflict = bool(prev.get("accepted_conflict"))
        info = _project_and_ingest(
            ctx, run_root, doc, v, flat_rgb, flat_known, pal,
            commit=True, force=was_accepted_conflict)
        if was_accepted_conflict and info.get("conflict"):
            info["conflict"] = False
            info["accepted_conflict"] = True
            info["resolved"] = True
        views_meta[name] = info
        if not info.get("conflict"):
            order.append(name)

    conflicts = {name: ent for name, ent in views_meta.items()
                 if ent.get("conflict") and not ent.get("resolved")}
    meta = {
        "seed_key": seed_key,
        "res": res,
        "seed_views": seeded_views,
        "order": order,
        "views": views_meta,
        "conflicts": conflicts,
        "palette": pal,
        "at": _now(),
    }
    _write_state(run_root, ctx, flat_rgb, flat_known, meta)
    doc.shared_albedo = _summary(run_root, meta)
    store.log(doc, f"shared albedo rebuilt: seed from {len(seeded_views)} panel(s) "
                   f"({', '.join(seeded_views) or 'none'}), "
                   f"{len(order)} accepted view(s), "
                   f"known {meta['known_island_frac'] * 100:.1f}% of island")
    return meta


def _project_and_ingest(ctx: AtlasContext, run_root: Path, doc: RunDoc, view: ViewRecord,
                        flat_rgb: np.ndarray, flat_known: np.ndarray, pal: dict,
                        *, commit: bool, force: bool) -> dict:
    cfg = doc.settings.consistency
    info: dict[str, Any] = {
        "version": view.version, "generated": view.generated, "at": _now(),
        "delta_e": None, "overlap_texels": 0, "overlap_frac": 0.0,
        "conflict": False, "committed": False,
    }
    cam = ctx.cams.get(view.name)
    if cam is None:
        return info
    gen_path = run_root / (view.generated or "")
    if not view.generated or not gen_path.exists():
        return info
    raw = _load_rgb(gen_path)
    valid = extract_silhouette(raw, 30.0)
    image = raw
    anchored_rel = None
    if cfg.palette_lock and pal.get("swatches"):
        anchored = palette_mod.anchor_to_palette(raw, valid, pal, cfg.palette_strength)
        out = run_root / "view_packets" / view.name / "anchored.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(anchored).save(out, format="PNG")
        anchored_rel = rel_to(run_root, out)
        image = anchored
    info["anchored"] = anchored_rel
    reg = view.registration
    if reg is None:
        return info
    colors, weights, vis = _project(
        ctx, view.name, cam, reg, int(doc.settings.clay_resolution), image, valid)
    vis = vis & (weights > 0)
    vis_count = int(vis.sum())
    if vis_count == 0:
        return info
    # ---- overlap conflict check ----------------------------------------- #
    overlap = vis & flat_known
    overlap_n = int(overlap.sum())
    overlap_frac = overlap_n / max(1, vis_count)
    delta = None
    if overlap_n >= 20:
        lab_new = palette_mod.rgb_to_lab(colors[overlap].astype(np.float64))
        lab_old = palette_mod.rgb_to_lab(flat_rgb[overlap].astype(np.float64))
        de = palette_mod.delta_e(lab_new, lab_old)
        w = weights[overlap].astype(np.float64)
        delta = float((de * w).sum() / max(w.sum(), 1e-9))
    conflict = False
    if (cfg.overlap_conflict_check and delta is not None
            and overlap_frac >= float(cfg.conflict_min_overlap)
            and delta > float(cfg.conflict_delta_e)):
        conflict = True
    info.update({
        "delta_e": None if delta is None else round(delta, 2),
        "overlap_texels": overlap_n,
        "overlap_frac": round(overlap_frac, 4),
        "conflict": conflict,
        "threshold": float(cfg.conflict_delta_e),
    })
    # ---- sticky commit (never overwrites established paint) -------------- #
    if commit and (not conflict or force):
        n = _apply_sticky(flat_rgb, flat_known, colors, weights, vis, force=force)
        info["committed"] = bool(n > 0 or int((vis & flat_known).sum()) > 0)
    return info


def ingest(store, doc: RunDoc, view: ViewRecord, *, commit_if_clean: bool = True,
           accept_conflict: bool = False) -> dict | None:
    """Project one accepted view into the shared albedo and score its overlap.

    A conflicting view is NOT committed (sticky atlas stays clean) unless
    ``accept_conflict=True`` (operator explicitly accepted it).
    """
    cfg = doc.settings.consistency
    if not cfg.shared_albedo or not cfg.design_anchors:
        return None
    meta = sync(store, doc, pending_add=view.name)
    if meta is None:
        return None
    run_root = store.dir
    state = _read_atlas(run_root)
    if state is None:
        return None
    atlas_img, known_img = state
    ctx = AtlasContext(run_root, int(meta["res"]))
    if ctx.T == 0:
        return None
    flat_rgb = atlas_img[ctx.ys, ctx.xs].astype(np.float32)
    flat_known = known_img[ctx.ys, ctx.xs].copy()
    pal = meta.get("palette") or {}

    existing = (meta.get("views") or {}).get(view.name)
    if (not accept_conflict and existing
            and existing.get("version") == view.version
            and existing.get("generated") == view.generated
            and (existing.get("committed") or existing.get("conflict"))):
        return existing

    info = _project_and_ingest(
        ctx, run_root, doc, view, flat_rgb, flat_known, pal,
        commit=commit_if_clean, force=accept_conflict)
    if accept_conflict:
        info["conflict"] = False
        info["accepted_conflict"] = True
        info["resolved"] = True

    views_meta = dict(meta.get("views") or {})
    views_meta[view.name] = info
    order = [n for n in (meta.get("order") or []) if n != view.name]
    if not info.get("conflict"):
        order.append(view.name)
    conflicts = {name: ent for name, ent in views_meta.items()
                 if ent.get("conflict") and not ent.get("resolved")}
    meta.update({"views": views_meta, "order": order, "conflicts": conflicts})
    _write_state(run_root, ctx, flat_rgb, flat_known, meta)
    doc.shared_albedo = _summary(run_root, meta)
    return info


def condition_for_view(store, doc: RunDoc, view_name: str) -> dict | None:
    """Render the current shared albedo from *view_name*'s camera.

    Returns ``{"path": rel, "known_fraction": f}`` or None when nothing is
    known yet / the shared albedo is disabled.
    """
    cfg = doc.settings.consistency
    if not cfg.shared_albedo or not cfg.design_anchors:
        return None
    meta = sync(store, doc)
    if meta is None:
        return None
    run_root = store.dir
    state = _read_atlas(run_root)
    if state is None:
        return None
    atlas_img, known_img = state
    cam_path = run_root / "geometry" / "cameras.json"
    if not cam_path.exists():
        return None
    cams = {c["name"]: c for c in cameras_mod.load_cameras(cam_path)}
    cam = cams.get(view_name)
    if cam is None:
        return None
    res = int(doc.settings.clay_resolution)
    mesh = Mesh.load_npz(run_root / "geometry" / "mesh_packet.npz")
    r = rasterize_view(mesh, cam, res, want_guides=False)
    mask = r["mask"]
    if not mask.any():
        return None
    face = r["face_id"][mask]
    bc = r["bary"][mask]
    tri = mesh.tris[face]
    uv = (bc[:, :, None] * mesh.uvs[tri]).sum(axis=1)
    ah, aw = atlas_img.shape[:2]
    ax = np.clip(uv[:, 0], 0.0, 1.0) * (aw - 1)
    ay = np.clip(1.0 - uv[:, 1], 0.0, 1.0) * (ah - 1)
    known_vals = sample_nearest(known_img.astype(np.float32), ax, ay) > 0.5
    known_fraction = float(known_vals.mean()) if len(known_vals) else 0.0
    if known_fraction < 0.005:
        return None
    colors = sample_bilinear(atlas_img.astype(np.float32), ax, ay)
    out = np.empty((res, res, 3), np.float32)
    out[:] = BG
    obj = np.empty((len(face), 3), np.float32)
    obj[:] = BLANK
    obj[known_vals] = colors[known_vals]
    out[mask] = obj
    path = run_root / "view_packets" / view_name / "albedo_condition.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    save_png(path, np.clip(out + 0.5, 0, 255).astype(np.uint8))
    return {"path": rel_to(run_root, path), "known_fraction": round(known_fraction, 4)}


# --------------------------------------------------------------------------- #
# Visibility helpers (3D overlap ordering — not silhouette IoU)
# --------------------------------------------------------------------------- #
def visible_faces(run_root: Path, view_name: str) -> np.ndarray:
    p = run_root / "geometry" / "visibility" / f"{view_name}.npz"
    if not p.exists():
        return np.zeros(0, np.int64)
    try:
        data = np.load(p)
        face_id = data["face_id"]
        mask = data["mask"]
        if mask.any():
            return np.unique(face_id[mask])
    except (OSError, KeyError, ValueError):
        pass
    return np.zeros(0, np.int64)
