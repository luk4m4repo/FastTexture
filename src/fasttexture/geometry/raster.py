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

    zbuf = np.full((resolution, resolution), np.inf, dtype=np.float32)
    face_id = np.full((resolution, resolution), -1, dtype=np.int32)
    bary = np.zeros((resolution, resolution, 3), dtype=np.float32)

    for fi in range(len(tris)):
        a, b, c = tris[fi]
        xs = (px[a], px[b], px[c])
        ys = (py[a], py[b], py[c])
        if max(xs) < 0 or min(xs) >= resolution or max(ys) < 0 or min(ys) >= resolution:
            continue
        grid = _bbox_and_grid(min(xs), min(ys), max(xs), max(ys), resolution)
        if grid is None:
            continue
        minx, maxx, miny, maxy, gx, gy = grid
        x0, y0, x1, y1, x2, y2 = xs[0], ys[0], xs[1], ys[1], xs[2], ys[2]
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) < 1e-9:
            continue
        w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
        w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -EPS) & (w1 >= -EPS) & (w2 >= -EPS)
        if not inside.any():
            continue
        z = w0 * depth_v[a] + w1 * depth_v[b] + w2 * depth_v[c]
        sub_z = zbuf[miny:maxy, minx:maxx]
        update = inside & (z < sub_z)
        if not update.any():
            continue
        sub_z[update] = z[update]
        face_id[miny:maxy, minx:maxx][update] = fi
        sub_b = bary[miny:maxy, minx:maxx]
        sub_b[update] = np.stack([w0[update], w1[update], w2[update]], axis=-1)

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

    face_id = np.full((res, res), -1, dtype=np.int32)
    bary = np.zeros((res, res, 3), dtype=np.float32)
    tris = mesh.tris
    for fi in range(len(tris)):
        a, b, c = tris[fi]
        xs = (u[a], u[b], u[c])
        ys = (v[a], v[b], v[c])
        if max(xs) < 0 or min(xs) >= res or max(ys) < 0 or min(ys) >= res:
            continue
        grid = _bbox_and_grid(min(xs), min(ys), max(xs), max(ys), res)
        if grid is None:
            continue
        minx, maxx, miny, maxy, gx, gy = grid
        x0, y0, x1, y1, x2, y2 = xs[0], ys[0], xs[1], ys[1], xs[2], ys[2]
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) < 1e-9:
            continue
        w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
        w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
        w2 = 1.0 - w0 - w1
        # top-left style rule with a small inset so shared edges don't double-write
        inside = (w0 > EPS) & (w1 > EPS) & (w2 > EPS)
        if not inside.any():
            continue
        sub = face_id[miny:maxy, minx:maxx]
        free = inside & (sub < 0)
        if not free.any():
            continue
        sub[free] = fi
        sub_b = bary[miny:maxy, minx:maxx]
        sub_b[free] = np.stack([w0[free], w1[free], w2[free]], axis=-1)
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
