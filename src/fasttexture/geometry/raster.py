"""Small CPU rasterizer (NumPy + Pillow only).

Produces, for every camera: z-buffer, face ids, barycentric coordinates,
clay shading, view-space normals, material-ID guide, depth and silhouette.
Also rasterizes the UV atlas (face id + barycentric per texel) which is the
foundation of the baker.  No AI models, fully deterministic.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from PIL import Image

from .cameras import camera_frame, project
from .mesh import Mesh

EPS = 1e-6
BG_COLOR = (24, 26, 30)

# Distinct palette for material-ID guides (index → RGB).
MATERIAL_PALETTE = [
    (214, 69, 65), (66, 135, 245), (66, 214, 96), (240, 198, 66),
    (170, 96, 230), (66, 214, 214), (240, 120, 66), (235, 106, 176),
    (140, 140, 140), (130, 200, 66), (90, 100, 230), (200, 160, 110),
]


def material_color(index: int) -> tuple[int, int, int]:
    return MATERIAL_PALETTE[index % len(MATERIAL_PALETTE)]


def _bbox_and_grid(min_x, min_y, max_x, max_y, res):
    """Clip an AABB to the frame and build a pixel-center grid."""
    minx = max(int(np.floor(min_x)), 0)
    maxx = min(int(np.ceil(max_x)) + 1, res)
    miny = max(int(np.floor(min_y)), 0)
    maxy = min(int(np.ceil(max_y)) + 1, res)
    if minx >= maxx or miny >= maxy:
        return None
    gx, gy = np.meshgrid(np.arange(minx, maxx) + 0.5, np.arange(miny, maxy) + 0.5)
    return minx, maxx, miny, maxy, gx, gy


_TILE = 12  # triangles with a larger screen bbox use the per-triangle path


def _raster_pixels(
    px: np.ndarray,
    py: np.ndarray,
    depth: np.ndarray | None,
    tris: np.ndarray,
    res: int,
    *,
    inclusive_edges: bool,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    """Vectorized triangle rasterizer.

    Small triangles are batched by bbox size into tile grids and splatted in
    one pass; large triangles fall back to a per-triangle loop.  Depth mode
    (``depth`` given) keeps the nearest surface, UV mode keeps the lowest face
    index for each texel.
    """
    if len(tris) == 0:
        face = np.full((res, res), -1, dtype=np.int32)
        bary = np.zeros((res, res, 3), dtype=np.float32)
        return face, bary, (np.full((res, res), np.inf, dtype=np.float32) if depth is not None else None)

    xs = px[tris]                      # (M, 3)
    ys = py[tris]
    x0, x1, x2 = xs[:, 0], xs[:, 1], xs[:, 2]
    y0, y1, y2 = ys[:, 0], ys[:, 1], ys[:, 2]
    floor_ = np.floor
    ceil_ = np.ceil
    minx = np.clip(floor_(xs.min(axis=1)), 0, res).astype(np.int64)
    maxx = np.clip(ceil_(xs.max(axis=1)) + 1, 0, res).astype(np.int64)
    miny = np.clip(floor_(ys.min(axis=1)), 0, res).astype(np.int64)
    maxy = np.clip(ceil_(ys.max(axis=1)) + 1, 0, res).astype(np.int64)
    denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
    ok = (
        (maxx > minx)
        & (maxy > miny)
        & (xs.max(axis=1) >= 0)
        & (xs.min(axis=1) < res)
        & (ys.max(axis=1) >= 0)
        & (ys.min(axis=1) < res)
        & (np.abs(denom) >= 1e-9)
    )
    tri_idx = np.nonzero(ok)[0]
    thr_lo = -EPS if inclusive_edges else EPS
    thr_hi = -EPS if inclusive_edges else EPS

    flat_parts: list[np.ndarray] = []
    z_parts: list[np.ndarray] = []
    face_parts: list[np.ndarray] = []
    bw_parts: list[np.ndarray] = []

    def _collect(x0s, x1s, x2s, y0s, y1s, y2s, dn, mnx, mxx, mny, mxy, fi_idx, gx, gy, flat):
        w0 = ((y1s - y2s) * (gx - x2s) + (x2s - x1s) * (gy - y2s)) / dn
        w1 = ((y2s - y0s) * (gx - x2s) + (x0s - x2s) * (gy - y2s)) / dn
        w2 = 1.0 - w0 - w1
        inside = (w0 >= thr_lo) & (w1 >= thr_lo) & (w2 >= thr_lo)
        if depth is None:
            inside = (w0 > thr_hi) & (w1 > thr_hi) & (w2 > thr_hi)
        if not inside.any():
            return
        fv = np.broadcast_to(np.asarray(fi_idx)[:, None, None], inside.shape)[inside]
        flat_parts.append(flat[inside].astype(np.int32))
        face_parts.append(fv.astype(np.int32))
        b0 = w0[inside].astype(np.float32)
        b1 = w1[inside].astype(np.float32)
        b2 = w2[inside].astype(np.float32)
        bw_parts.append(np.stack([b0, b1, b2], axis=-1))
        if depth is not None:
            z = (
                w0 * depth[tris[fi_idx, 0]][:, None, None]
                + w1 * depth[tris[fi_idx, 1]][:, None, None]
                + w2 * depth[tris[fi_idx, 2]][:, None, None]
            )
            z_parts.append(z[inside].astype(np.float32))

    if len(tri_idx):
        bw_arr = (maxx - minx)[tri_idx]
        bh_arr = (maxy - miny)[tri_idx]
        small = (bw_arr <= _TILE) & (bh_arr <= _TILE)
        small_idx = tri_idx[small]
        small_bw = bw_arr[small]
        small_bh = bh_arr[small]
        # Group small triangles by exact clipped bbox size.
        uniq = np.array([], dtype=np.int64)
        starts = np.array([], dtype=np.int64)
        ends = np.array([], dtype=np.int64)
        idx_sorted = small_idx
        if len(small_idx):
            keys = small_bw * (_TILE + 1) + small_bh
            order = np.argsort(keys, kind="stable")
            keys_sorted = keys[order]
            idx_sorted = small_idx[order]
            uniq, starts = np.unique(keys_sorted, return_index=True)
            ends = np.r_[starts[1:], len(keys_sorted)]
        for key, s, e in zip(uniq, starts, ends, strict=True):
            w = int(key // (_TILE + 1))
            h = int(key % (_TILE + 1))
            fi_idx = idx_sorted[s:e]
            x0s = x0[fi_idx][:, None, None]
            x1s = x1[fi_idx][:, None, None]
            x2s = x2[fi_idx][:, None, None]
            y0s = y0[fi_idx][:, None, None]
            y1s = y1[fi_idx][:, None, None]
            y2s = y2[fi_idx][:, None, None]
            dn = denom[fi_idx][:, None, None]
            mnx = minx[fi_idx][:, None, None]
            mny = miny[fi_idx][:, None, None]
            gx = mnx + (np.arange(w, dtype=np.float64) + 0.5)[None, None, :]
            gy = mny + (np.arange(h, dtype=np.float64) + 0.5)[None, :, None]
            flat = (
                (mny + np.arange(h, dtype=np.int64)[None, :, None]) * res
                + (mnx + np.arange(w, dtype=np.int64)[None, None, :])
            )
            _collect(x0s, x1s, x2s, y0s, y1s, y2s, dn, mnx, maxx[fi_idx][:, None, None],
                     mny, maxy[fi_idx][:, None, None], fi_idx, gx, gy, flat)

        # Large triangles (few): reuse the classic tile loop.
        for fi in tri_idx[~small]:
            grid = _bbox_and_grid(min(xs[fi]), min(ys[fi]), max(xs[fi]), max(ys[fi]), res)
            if grid is None:
                continue
            mnx, mxx, mny, mxy, gx, gy = grid
            gx = gx[None, :, :]
            gy = gy[None, :, :]
            flat = (
                np.arange(mny, mxy, dtype=np.int64)[None, :, None] * res
                + np.arange(mnx, mxx, dtype=np.int64)[None, None, :]
            )
            _collect(
                np.array([[[x0[fi]]]]), np.array([[[x1[fi]]]]), np.array([[[x2[fi]]]]),
                np.array([[[y0[fi]]]]), np.array([[[y1[fi]]]]), np.array([[[y2[fi]]]]),
                np.array([[[denom[fi]]]]), mnx, mxx, mny, mxy, np.array([fi]), gx, gy, flat,
            )

    face_flat = np.full(res * res, -1, dtype=np.int32)
    bary_flat = np.zeros((res * res, 3), dtype=np.float32)
    zbuf_flat: np.ndarray | None = None
    if flat_parts:
        all_flat = np.concatenate(flat_parts)
        all_face = np.concatenate(face_parts)
        all_bary = np.concatenate(bw_parts, axis=0)
        if depth is not None:
            all_z = np.concatenate(z_parts)
            zbuf_flat = np.full(res * res, np.inf, dtype=np.float32)
            np.minimum.at(zbuf_flat, all_flat, all_z)
            win = all_z == zbuf_flat[all_flat]
            if win.any():
                # Resolve equal-depth ties toward the lowest face index.
                wf = all_face[win]
                ord_ = np.argsort(wf, kind="stable")[::-1]
                sel = np.nonzero(win)[0][ord_]
                face_flat[all_flat[sel]] = all_face[sel]
                bary_flat[all_flat[sel]] = all_bary[sel]
        else:
            min_face = np.full(res * res, np.iinfo(np.int32).max, dtype=np.int32)
            np.minimum.at(min_face, all_flat, all_face)
            win = all_face == min_face[all_flat]
            sel = np.nonzero(win)[0]
            face_flat[all_flat[sel]] = all_face[sel]
            bary_flat[all_flat[sel]] = all_bary[sel]

    face_id = face_flat.reshape(res, res)
    bary = bary_flat.reshape(res, res, 3)
    zbuf = zbuf_flat.reshape(res, res) if zbuf_flat is not None else None
    return face_id, bary, zbuf


def rasterize_view(
    mesh: Mesh,
    cam: dict[str, Any],
    resolution: int = 512,
    *,
    want_guides: bool = True,
) -> dict[str, Any]:
    """Rasterize one orthographic view of *mesh*.

    Returns depth, face_id, bary, mask plus optional clay / normal / material
    / depth guide images (uint8 RGB or L) as numpy arrays.
    """
    right, up, forward, _center, _half = camera_frame(cam)
    px, py, depth_v = project(mesh.verts, cam, resolution)
    tris = mesh.tris

    face_id, bary, zbuf = _raster_pixels(px, py, depth_v, tris, resolution, inclusive_edges=True)
    assert zbuf is not None

    mask = face_id >= 0
    out: dict[str, Any] = {
        "depth": zbuf,
        "face_id": face_id,
        "bary": bary,
        "mask": mask,
        "px": px,
        "py": py,
        "depth_v": depth_v,
    }
    if not want_guides:
        return out

    # ---- per-pixel interpolated world normal ---------------------------- #
    world_n = np.zeros((resolution, resolution, 3), dtype=np.float32)
    if mask.any():
        fi = face_id[mask]
        bc = bary[mask]
        tri = tris[fi]                      # (P, 3)
        nrm = mesh.norms[tri]               # (P, 3, 3)
        interp = bc[:, :, None] * nrm       # barycentric blend
        world_n[mask] = interp.sum(axis=1)
        lengths = np.linalg.norm(world_n[mask], axis=1, keepdims=True)
        lengths[lengths < 1e-9] = 1.0
        world_n[mask] = world_n[mask] / lengths
    out["world_normal"] = world_n

    # view-space normal (x=right, y=up, z=toward camera)
    nv = np.zeros_like(world_n)
    nv[..., 0] = world_n @ right
    nv[..., 1] = world_n @ up
    nv[..., 2] = world_n @ (-forward)
    out["view_normal"] = nv

    # ---- clay shading --------------------------------------------------- #
    light = np.array([-0.4, 0.5, 0.75], np.float32)
    light /= np.linalg.norm(light)
    fill = np.array([0.6, -0.3, 0.45], np.float32)
    fill /= np.linalg.norm(fill)
    lam = np.clip(nv @ light, 0, None)
    lam2 = np.clip(nv @ fill, 0, None)
    intensity = 0.22 + 0.78 * lam + 0.16 * lam2
    clay = np.zeros((resolution, resolution, 3), dtype=np.float32)
    clay[:] = np.asarray(BG_COLOR, np.float32) / 255.0
    clay[mask] = np.clip(0.86 * intensity[mask][..., None], 0, 1)
    out["clay"] = (clay * 255.0 + 0.5).astype(np.uint8)

    # ---- material ids --------------------------------------------------- #
    mat = np.full((resolution, resolution), -1, dtype=np.int32)
    if mask.any():
        mat[mask] = mesh.fmat[face_id[mask]]
    out["material_id"] = mat
    mat_rgb = np.zeros((resolution, resolution, 3), dtype=np.uint8)
    mat_rgb[:] = BG_COLOR
    for mi in range(len(mesh.materials)):
        sel = mat == mi
        if sel.any():
            mat_rgb[sel] = material_color(mi)
    out["material_rgb"] = mat_rgb

    # ---- depth preview --------------------------------------------------- #
    if mask.any():
        d = zbuf.copy()
        finite = d[mask]
        lo, hi = float(finite.min()), float(finite.max())
        span = max(hi - lo, 1e-9)
        d = np.where(mask, (d - lo) / span, 1.0)
        out["depth_norm"] = (np.clip(d, 0, 1) * 255).astype(np.uint8)
    else:
        out["depth_norm"] = np.full((resolution, resolution), 255, np.uint8)
    return out


def rasterize_uv(mesh: Mesh, atlas_size: int) -> dict[str, Any]:
    """Rasterize triangles into UV/atlas space.

    Returns face_id (int32, -1 outside), barycentric weights and inside mask.
    """
    res = atlas_size
    uv = mesh.uvs.copy()
    # OBJ UV origin is bottom-left; atlas images are top-left → flip V.
    u = uv[:, 0] * res
    v = (1.0 - uv[:, 1]) * res

    # top-left style rule with a small inset so shared edges don't double-write
    face_id, bary, _ = _raster_pixels(u, v, None, mesh.tris, res, inclusive_edges=False)
    return {"face_id": face_id, "bary": bary, "inside": face_id >= 0}


# --------------------------------------------------------------------------- #
# sampling helpers
# --------------------------------------------------------------------------- #
def sample_nearest(img: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Nearest-neighbour sample at float pixel coords (clamped)."""
    h, w = img.shape[:2]
    xi = np.clip(np.rint(x).astype(np.int32), 0, w - 1)
    yi = np.clip(np.rint(y).astype(np.int32), 0, h - 1)
    return img[yi, xi]


def sample_bilinear(img: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Bilinear sample at float pixel coords (clamped to edges)."""
    h, w = img.shape[:2]
    x = np.clip(x, 0.0, w - 1.001)
    y = np.clip(y, 0.0, h - 1.001)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (x - x0)[..., None] if img.ndim == 3 else (x - x0)
    fy = (y - y0)[..., None] if img.ndim == 3 else (y - y0)
    if img.ndim == 2:
        fx, fy = (x - x0), (y - y0)
    i00 = img[y0, x0].astype(np.float32)
    i01 = img[y0, x1].astype(np.float32)
    i10 = img[y1, x0].astype(np.float32)
    i11 = img[y1, x1].astype(np.float32)
    top = i00 * (1 - fx) + i01 * fx
    bot = i10 * (1 - fx) + i11 * fx
    return top * (1 - fy) + bot * fy


def to_pil(arr: np.ndarray) -> Image.Image:
    if arr.ndim == 2:
        return Image.fromarray(arr)
    return Image.fromarray(arr)


def save_png(path, arr: np.ndarray) -> None:
    to_pil(arr).save(path, format="PNG")


def render_textured(mesh: Mesh, cam: dict[str, Any], resolution: int, atlas: np.ndarray) -> np.ndarray:
    """Render *mesh* from *cam* sampling a baked UV atlas (lit BaseColor)."""
    r = rasterize_view(mesh, cam, resolution, want_guides=True)
    face_id, bary, mask = r["face_id"], r["bary"], r["mask"]
    out = np.zeros((resolution, resolution, 3), dtype=np.float32)
    out[:] = np.asarray(BG_COLOR, np.float32) / 255.0
    if not mask.any():
        return (out * 255).astype(np.uint8)
    fi = face_id[mask]
    bc = bary[mask]
    tri = mesh.tris[fi]
    uv_tri = mesh.uvs[tri]                       # (P, 3, 2)
    uv = (bc[:, :, None] * uv_tri).sum(axis=1)   # (P, 2)
    h, w = atlas.shape[:2]
    ax = np.clip(uv[:, 0], 0, 1) * (w - 1)
    ay = np.clip(1.0 - uv[:, 1], 0, 1) * (h - 1)
    tex = sample_bilinear(atlas.astype(np.float32), ax, ay) / 255.0
    # sRGB → linear, light, back to sRGB
    lin = np.power(np.clip(tex, 0, 1), 2.2)
    nv = r["view_normal"][mask]
    light = np.array([-0.4, 0.5, 0.75], np.float32)
    light /= np.linalg.norm(light)
    lam = 0.3 + 0.7 * np.clip(nv @ light, 0, None)
    lit = np.clip(lin * lam[:, None], 0, 1)
    out[mask] = np.power(lit, 1 / 2.2)
    return (out * 255 + 0.5).astype(np.uint8)
