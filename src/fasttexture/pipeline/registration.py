"""Generated-view registration: aspect normalization, silhouette crop/scale/
translate fit, and accept / needs_review / reject decisions.

A generated view that moves or deforms the object is never allowed to reach
the baker: IoU after a *tolerance-limited* fit decides the outcome.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..core.errors import ValidationError
from ..core.schemas import RegistrationResult

DEFAULT_PARAMS: dict[str, Any] = {
    # Silhouette lock (see lock_view_to_clay) fixes the outline for accepted
    # views, so raw-shape thresholds focus on rejecting genuinely wrong poses
    # rather than minor AI redraw drift.
    "accept_iou": 0.80,
    "review_iou": 0.60,
    "max_translate_frac": 0.12,     # of the smaller silhouette dimension
    "min_scale": 0.90,
    "max_scale": 1.11,
    "bg_tol": 30.0,                 # colour distance for background segmentation
    "aspect_tol": 0.02,             # relative aspect mismatch tolerated after normalize
}


def _load(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path))


def extract_silhouette(img: np.ndarray, bg_tol: float) -> np.ndarray:
    """Object mask from alpha (if present) or border connected background.

    Background in AI renders is rarely perfectly flat: it can carry a subtle
    gradient, vignette or soft contact shadow around the object.  A plain
    colour-distance threshold to the border median then classifies that halo
    as foreground (a huge blob instead of the object silhouette).  Instead,
    background pixels are border-connected pixels that are (a) still within
    ``bg_tol`` colour distance of the border colour (allows the smooth
    gradient/shadow) AND (b) locally smooth (low colour gradient).  The
    object's outline is a sharp edge, which acts as the barrier, so enclosed
    dark object areas stay foreground and also stop the flood.
    """
    if img.ndim == 2:
        return img > 127
    if img.shape[2] == 4:
        alpha = img[..., 3]
        if (alpha < 250).any():
            return alpha > 127
        rgb = img[..., :3]
    else:
        rgb = img[..., :3]
    h, w, _ = rgb.shape
    k = max(2, min(h, w) // 20)
    border = np.concatenate([
        rgb[:k].reshape(-1, 3), rgb[-k:].reshape(-1, 3),
        rgb[:, :k].reshape(-1, 3), rgb[:, -k:].reshape(-1, 3),
    ]).astype(np.float32)
    bg = np.median(border, axis=0)
    border_dist = np.linalg.norm(border - bg, axis=1)
    # Background variation allowance: keeps the caller's tolerance but never
    # drops below the soft shadow/gradient budget that AI renders produce.
    bg_max = max(float(bg_tol), 20.0)
    # tight tolerance for pixels that essentially ARE the background colour
    # (an anti-aliased pixel next to a sharp object edge has a high local
    # gradient but its own colour is still the background colour)
    border_p99 = float(np.percentile(border_dist, 99)) if len(border_dist) else 0.0
    tol_strict = max(4.0, min(float(bg_tol), 8.5, max(4.0, border_p99 * 2.0)))

    from scipy.ndimage import gaussian_filter
    from scipy.ndimage import label as _label

    rgb_f = rgb.astype(np.float32)
    dist = np.linalg.norm(rgb_f - bg.astype(np.float32), axis=2)
    # local colour gradient on a lightly smoothed copy (ignores JPEG noise)
    sm = np.stack([gaussian_filter(rgb_f[..., c], sigma=0.8) for c in range(3)], axis=-1)
    dx = np.zeros((h, w), np.float32)
    dy = np.zeros((h, w), np.float32)
    dx[:, 1:] = np.linalg.norm(sm[:, 1:] - sm[:, :-1], axis=2)
    dy[1:, :] = np.linalg.norm(sm[1:, :] - sm[:-1, :], axis=2)
    edge = np.maximum(dx, dy)
    border_edge = np.concatenate([
        edge[:k].ravel(), edge[-k:].ravel(), edge[:, :k].ravel(), edge[:, -k:].ravel(),
    ])
    be_p99 = float(np.percentile(border_edge, 99)) if len(border_edge) else 0.0
    edge_thr = max(3.0, min(8.0, be_p99 * 3.0 + 1.5))
    passable = (dist <= tol_strict) | ((dist <= bg_max) & (edge <= edge_thr))

    lbl, n = _label(passable)
    if n:
        edge_labels = set(np.unique(np.concatenate([lbl[0], lbl[-1], lbl[:, 0], lbl[:, -1]])))
        edge_labels.discard(0)
        bg_mask = np.isin(lbl, list(edge_labels))
    else:
        bg_mask = np.zeros((h, w), bool)
    fg = ~bg_mask
    if not fg.any():
        # Fallback if the flood fill consumed everything (very noisy image).
        fg = dist > float(bg_tol)

    lbl, n = _label(fg)
    if n > 1:
        sizes = np.bincount(lbl.ravel())
        sizes[0] = 0
        largest = sizes.max()
        keep = sizes >= max(largest * 0.5, 0.005 * h * w)
        fg = keep[lbl]
    return fg


def _bbox(mask: np.ndarray) -> tuple[float, float, float, float] | None:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())


def _aspect_normalize(img: np.ndarray, target_aspect: float) -> tuple[np.ndarray, bool]:
    """Pad/crop the generated image to the clay guide's aspect ratio."""
    h, w = img.shape[:2]
    ar = w / h
    if abs(ar - target_aspect) <= DEFAULT_PARAMS["aspect_tol"] * max(target_aspect, 1e-6):
        return img, True
    # pad with border colour (letterbox) rather than crop content
    if ar < target_aspect:      # too narrow → add columns
        new_w = int(round(h * target_aspect))
        pad = new_w - w
        left = pad // 2
        right = pad - left
        if img.ndim == 3:
            edge = img[:, :1, :]
            out = np.concatenate([np.repeat(edge, left, axis=1), img,
                                  np.repeat(img[:, -1:, :], right, axis=1)], axis=1)
        else:
            out = np.concatenate([np.repeat(img[:, :1], left, axis=1), img,
                                  np.repeat(img[:, -1:], right, axis=1)], axis=1)
        return out, False
    new_h = int(round(w / target_aspect))  # too wide → crop rows
    top = max(0, (h - new_h) // 2)
    return img[top:top + new_h], False


def register_view(
    generated_path: str | Path,
    clay_mask_path: str | Path,
    *,
    overlay_path: str | Path | None = None,
    params: dict[str, Any] | None = None,
    view_name: str = "",
) -> RegistrationResult:
    """Register a generated view against its clay guide and decide."""
    p = {**DEFAULT_PARAMS, **(params or {})}
    if not Path(generated_path).exists():
        raise ValidationError(f"generated image missing for view {view_name or '?'}")
    if not Path(clay_mask_path).exists():
        raise ValidationError(f"clay mask missing for view {view_name or '?'}")

    clay = _load(clay_mask_path)
    clay_mask = clay[..., 3] > 127 if clay.ndim == 3 and clay.shape[2] == 4 else (
        clay > 127 if clay.ndim == 2 else np.any(clay[..., :3] != 0, axis=2))
    ch, cw = clay_mask.shape

    gen = _load(generated_path)
    target_aspect = cw / ch
    gen, aspect_ok = _aspect_normalize(gen, target_aspect)
    gen_mask = extract_silhouette(gen, float(p["bg_tol"]))

    c_box = _bbox(clay_mask)
    g_box = _bbox(gen_mask)
    if c_box is None:
        raise ValidationError("clay mask is empty")
    if g_box is None:
        return RegistrationResult(
            decision="reject", iou=0.0, confidence=0.0,
            reason="no silhouette found in generated image",
            aspect_ok=aspect_ok, silhouette_px=0,
            params={k: p[k] for k in ("accept_iou", "review_iou")},
        )

    cx0, cy0, cx1, cy1 = c_box
    gx0, gy0, gx1, gy1 = g_box
    wc, hc = max(cx1 - cx0, 1.0), max(cy1 - cy0, 1.0)
    wg, hg = max(gx1 - gx0, 1.0), max(gy1 - gy0, 1.0)

    # Framing scale per axis (gen px per clay px).  AI renders can be a few
    # percent wider/taller than the guide; fitting x and y independently
    # (within the same bounded tolerance) avoids false mismatches.
    gh, gw = gen_mask.shape[:2]
    res_x = gw / max(cw, 1)
    res_y = gh / max(ch, 1)
    framing_x = (wg / wc) / max(res_x, 1e-9)
    framing_y = (hg / hc) / max(res_y, 1e-9)
    framing_x_c = min(max(framing_x, float(p["min_scale"])), float(p["max_scale"]))
    framing_y_c = min(max(framing_y, float(p["min_scale"])), float(p["max_scale"]))
    scale_x = framing_x_c * res_x
    scale_y = framing_y_c * res_y
    framing = 0.5 * (framing_x + framing_y)
    framing_c = 0.5 * (framing_x_c + framing_y_c)
    scale = 0.5 * (scale_x + scale_y)

    # centre alignment, clamped to the allowed translation
    c_cx, c_cy = (cx0 + cx1) / 2, (cy0 + cy1) / 2
    g_cx, g_cy = (gx0 + gx1) / 2, (gy0 + gy1) / 2
    d_x = g_cx / scale_x - c_cx
    d_y = g_cy / scale_y - c_cy
    max_shift = float(p["max_translate_frac"]) * min(wc, hc)
    d_x_c = min(max(d_x, -max_shift), max_shift)
    d_y_c = min(max(d_y, -max_shift), max_shift)
    # residual displacement that registration cannot (and must not) correct
    offset_x = g_cx - scale_x * (c_cx + (d_x - d_x_c))
    offset_y = g_cy - scale_y * (c_cy + (d_y - d_y_c))

    # warp generated silhouette into clay space with the fitted transform
    gy_i, gx_i = np.mgrid[0:ch, 0:cw]
    src_x = np.clip((scale_x * gx_i + offset_x).astype(np.int32), 0, gw - 1)
    src_y = np.clip((scale_y * gy_i + offset_y).astype(np.int32), 0, gh - 1)
    warped = gen_mask[src_y, src_x]

    inter = int(np.logical_and(warped, clay_mask).sum())
    union = int(np.logical_or(warped, clay_mask).sum())
    iou = inter / union if union else 0.0

    if iou >= float(p["accept_iou"]):
        decision, reason = "accept", f"IoU {iou:.3f} ≥ accept threshold"
    elif iou >= float(p["review_iou"]):
        decision, reason = "needs_review", f"IoU {iou:.3f} in review band — verify manually"
    else:
        decision, reason = "reject", (
            f"pose/geometry mismatch: IoU {iou:.3f} < {p['review_iou']} after "
            f"framing {framing:.3f} (clamped {framing_c:.3f}) and translation clamp {max_shift:.1f}px"
        )

    if overlay_path is not None:
        _write_overlay(overlay_path, clay_mask, warped)

    return RegistrationResult(
        decision=decision,
        iou=round(iou, 4),
        scale=round(scale, 5),
        scale_x=round(scale_x, 6),
        scale_y=round(scale_y, 6),
        offset=[round(offset_x, 2), round(offset_y, 2)],
        confidence=round(min(1.0, iou), 4),
        reason=reason,
        aspect_ok=aspect_ok,
        silhouette_px=int(clay_mask.sum()),
        params={
            "raw_scale": round(0.5 * (wg / wc + hg / hc), 4),
            "raw_framing": round(framing, 4),
            "clamped_framing": round(framing_c, 4),
            "raw_framing_xy": [round(framing_x, 4), round(framing_y, 4)],
            "clamped_framing_xy": [round(framing_x_c, 4), round(framing_y_c, 4)],
            "max_shift_px": round(max_shift, 2),
            "residual_shift": [round(d_x - d_x_c, 2), round(d_y - d_y_c, 2)],
            "accept_iou": p["accept_iou"],
            "review_iou": p["review_iou"],
        },
    )


def lock_view_to_clay(
    generated_path: str | Path,
    clay_mask_path: str | Path,
    *,
    scale: float,
    offset_x: float,
    offset_y: float,
    out_path: str | Path,
    bg_tol: float = 30.0,
) -> Path:
    """Warp the generated image into clay space and snap it to the clay silhouette.

    Output has exactly the clay canvas size and mask: pixels inside the mask
    come from the transformed generated image (filled from the nearest
    generated pixel when the AI silhouette was smaller), everything outside
    the mask becomes the plain background colour.  Downstream PBR/bake can
    then treat the image as identity-aligned with the clay guides.
    """
    clay = _load(clay_mask_path)
    clay_mask = clay[..., 3] > 127 if clay.ndim == 3 and clay.shape[2] == 4 else (
        clay > 127 if clay.ndim == 2 else np.any(clay[..., :3] != 0, axis=2))
    ch, cw = clay_mask.shape

    gen = _load(generated_path)
    if gen.ndim == 2:
        gen = np.repeat(gen[..., None], 3, axis=2)
    if gen.shape[2] == 4:
        # flatten alpha on a dark background
        a = gen[..., 3:4].astype(np.float32) / 255.0
        gen = (gen[..., :3] * a + 24.0 * (1 - a)).astype(np.uint8)
    rgb = np.ascontiguousarray(gen[..., :3])
    rgb, _ = _aspect_normalize(rgb, cw / ch)
    gh, gw, _ = rgb.shape
    gen_mask = extract_silhouette(rgb, bg_tol)

    k = max(2, min(gh, gw) // 20)
    border = np.concatenate([
        rgb[:k].reshape(-1, 3), rgb[-k:].reshape(-1, 3),
        rgb[:, :k].reshape(-1, 3), rgb[:, -k:].reshape(-1, 3),
    ])
    bg = np.median(border, axis=0)

    gy, gx = np.mgrid[0:ch, 0:cw].astype(np.float64)
    sx = scale * gx + offset_x
    sy = scale * gy + offset_y
    in_bounds = (sx >= 0) & (sx <= gw - 1) & (sy >= 0) & (sy <= gh - 1)
    sxi = np.clip(np.rint(sx).astype(np.int32), 0, gw - 1)
    syi = np.clip(np.rint(sy).astype(np.int32), 0, gh - 1)
    warped_rgb = rgb[syi, sxi].astype(np.float32)
    warped_mask = gen_mask[syi, sxi] & in_bounds

    known = clay_mask & warped_mask
    unknown = clay_mask & ~warped_mask
    filled = warped_rgb
    if unknown.any():
        if known.any():
            from scipy.ndimage import distance_transform_edt

            _, (iy, ix) = distance_transform_edt(~known, return_indices=True)
            filled = warped_rgb.copy()
            filled[unknown] = warped_rgb[iy[unknown], ix[unknown]]
        else:
            src = rgb[gen_mask]
            fill = np.median(src, axis=0) if len(src) else bg
            filled = warped_rgb.copy()
            filled[unknown] = fill

    out = np.empty((ch, cw, 3), dtype=np.uint8)
    out[:] = np.clip(bg + 0.5, 0, 255).astype(np.uint8)
    out[clay_mask] = np.clip(filled[clay_mask] + 0.5, 0, 255).astype(np.uint8)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(out).save(out_path, format="PNG")
    return out_path


def _write_overlay(path: str | Path, clay_mask: np.ndarray, warped: np.ndarray) -> None:
    h, w = clay_mask.shape
    out = np.zeros((h, w, 3), np.uint8)
    out[clay_mask] = (40, 90, 60)                 # clay = dark green
    out[warped] = (160, 70, 60)                   # generated = red
    out[np.logical_and(clay_mask, warped)] = (90, 170, 110)  # agreement = green
    Image.fromarray(out).save(path, format="PNG")
