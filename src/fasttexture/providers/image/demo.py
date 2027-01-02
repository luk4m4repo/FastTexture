"""Deterministic **offline** demo provider.

Clearly labeled non-AI: it synthesizes views from the clay + material-ID
guides with NumPy/Pillow only — exact silhouettes, deterministic per seed,
zero network.  Used by ``fasttexture demo`` and tests.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ...core.errors import ProviderError
from ..base import ImageProvider, ImageRequest, ImageResult, now_iso, refs_digest

BADGE = "DEMO / NOT AI"


def _rng(*parts: Any) -> np.random.Generator:
    h = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).digest()
    return np.random.default_rng(int.from_bytes(h[:8], "little"))


def _material_colors(materials: list[str], seed: int) -> dict[int, tuple[int, int, int]]:
    """Curated demo palette, with deterministic HSV fallback for other assets."""
    curated = {
        "body": (82, 108, 138),
        "belt": (218, 132, 52),
        "caps": (172, 178, 182),
    }
    colors: dict[int, tuple[int, int, int]] = {}
    for i, name in enumerate(materials):
        if name in curated:
            colors[i] = curated[name]
            continue
        rng = _rng("color", name, seed)
        hue = float(rng.random())
        colors[i] = _hsv_to_rgb(hue, 0.35 + 0.25 * float(rng.random()), 0.45 + 0.35 * float(rng.random()))
    return colors


def _hsv_to_rgb(h: float, s: float, v: float) -> tuple[int, int, int]:
    i = int(h * 6.0) % 6
    f = h * 6.0 - int(h * 6.0)
    p, q, t = v * (1 - s), v * (1 - f * s), v * (1 - (1 - f) * s)
    r, g, b = [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][i]
    return int(r * 255), int(g * 255), int(b * 255)


def _nearest_material(mat_rgb: np.ndarray, palette: list[tuple[int, int, int]]) -> np.ndarray:
    """Map an encoded material-ID image back to material indices (-1 bg)."""
    h, w, _ = mat_rgb.shape
    flat = mat_rgb.reshape(-1, 3).astype(np.int16)
    pal = np.asarray(palette, np.int16)
    # background is exactly the rasterizer's BG color
    bg = np.array([24, 26, 30], np.int16)
    is_bg = np.all(flat == bg, axis=1)
    d = np.linalg.norm(flat[:, None, :] - pal[None, :, :], axis=2)
    idx = d.argmin(axis=1)
    idx[is_bg] = -1
    return idx.reshape(h, w)


def _pattern(material: int, name: str, seed: int, shape: tuple[int, int]) -> np.ndarray:
    """Deterministic per-material pattern in [0, 1] (detail overlay)."""
    h, w = shape
    kind = int(hashlib.sha256(f"{name}|{seed}".encode()).hexdigest()[:4], 16) % 3
    rng = _rng("pattern", name, seed)
    if kind == 0:      # diagonal stripes
        yy, xx = np.mgrid[0:h, 0:w]
        period = 18 + int(rng.integers(4, 14))
        stripes = 0.5 + 0.5 * np.sin((xx + yy) * (2 * np.pi / period))
        return 0.75 + 0.25 * stripes
    if kind == 1:      # checker
        cell = 10 + int(rng.integers(3, 10))
        yy, xx = np.mgrid[0:h, 0:w]
        checker = ((xx // cell) + (yy // cell)) % 2
        return np.where(checker, 0.95, 0.78).astype(np.float32)
    # speckled noise
    noise = rng.random((h, w)).astype(np.float32)
    from scipy.ndimage import uniform_filter
    smooth = uniform_filter(noise, size=5)
    return 0.78 + 0.22 * smooth.astype(np.float32)


def _colorize(clay: np.ndarray, mat_idx: np.ndarray, colors: dict[int, tuple[int, int, int]],
              materials: list[str], seed: int) -> np.ndarray:
    h, w, _ = clay.shape
    out = clay.astype(np.float32)
    lum = out @ np.array([0.299, 0.587, 0.114], np.float32)
    mask = mat_idx >= 0
    if mask.any():
        obj_mean = float(lum[mask].mean()) or 1.0
        shade = np.clip(0.35 + 0.85 * (lum / obj_mean), 0.35, 1.25)
    else:
        shade = np.ones((h, w), np.float32)
    for mi, color in colors.items():
        sel = mat_idx == mi
        if not sel.any():
            continue
        name = materials[mi] if mi < len(materials) else str(mi)
        pat = _pattern(mi, name, seed, (h, w))
        base = np.asarray(color, np.float32)
        rgb = base[None, None, :] * pat[..., None] * shade[..., None]
        out[sel] = np.clip(rgb[sel], 0, 255)
    # keep background untouched
    out[~mask] = clay[~mask]
    return np.clip(out, 0, 255).astype(np.uint8)


def _stamp_badge(img: np.ndarray, text: str) -> np.ndarray:
    pil = Image.fromarray(img)
    draw = ImageDraw.Draw(pil)
    try:
        font = ImageFont.load_default(size=14)
    except TypeError:  # older Pillow
        font = ImageFont.load_default()
    tw = draw.textlength(text, font=font)
    x, y = pil.width - tw - 8, pil.height - 20
    draw.rectangle([x - 4, y - 3, x + tw + 4, y + 16], fill=(0, 0, 0))
    draw.text((x, y), text, fill=(255, 220, 90), font=font)
    return np.asarray(pil)


def _load(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"))


class DemoImageProvider(ImageProvider):
    """Offline synthetic generation from clay/material-ID guides."""

    name = "demo"
    paid = False

    def available(self) -> bool:
        return True

    def generate(self, req: ImageRequest) -> ImageResult:
        prov: dict[str, Any] = {
            "provider": self.name, "model": "fasttexture-synthetic-v1",
            "seed": req.seed, "kind": req.kind, "view": req.view,
            "ai": False, "paid": False, "cost_usd": 0.0, "at": now_iso(),
            "refs_sha": refs_digest(list(req.refs)),
            "note": "deterministic offline synthesis — NOT AI-generated",
        }
        meta = req.meta
        bundled = self._bundled(meta, req)
        if bundled is not None:
            data, mime = bundled
            prov.update({
                "model": "fasttexture-spaceship-demo-bundle",
                "ai": True, "paid": False, "bundled": True,
                "note": ("bundled Spaceship demo image (pre-generated, replayed "
                         "offline — no paid calls)"),
            })
            return ImageResult(data=data, mime=mime, provenance=prov, paid=False, cost_usd=0.0)
        if req.kind == "style_sheet":
            data = self._style_sheet(meta, req.seed)
        else:
            data = self._view(meta, req.seed)
        return ImageResult(data=data, mime="image/png", provenance=prov, paid=False, cost_usd=0.0)

    @staticmethod
    def _bundled(meta: dict[str, Any], req: ImageRequest) -> tuple[bytes, str] | None:
        """Return bundled latest Spaceship sample artwork for spaceship demo runs."""
        run_root = meta.get("run_root")
        if not run_root:
            return None
        marker = Path(run_root) / "inputs" / "demo_sample.json"
        if not marker.is_file():
            return None
        try:
            sample = json.loads(marker.read_text(encoding="utf-8")).get("sample")
        except (OSError, json.JSONDecodeError):
            return None
        if sample != "spaceship":
            return None
        bundle = Path(__file__).resolve().parents[2] / "demo" / "spaceship"
        if req.kind == "style_sheet":
            anchor = meta.get("design_anchor")
            if isinstance(anchor, dict):
                names = [str(n) for n in anchor.get("views") or []]
                cols, rows = int(anchor.get("cols") or 2), int(anchor.get("rows") or 2)
                imgs = []
                for name in names:
                    vp = bundle / "views" / f"{name}.jpg"
                    if not vp.is_file():
                        imgs = []
                        break
                    imgs.append(_load(vp))
                if imgs:
                    data = _compose_design_sheet(imgs, cols, rows)
                    if data is not None:
                        return _png(data), "image/png"
            p = bundle / "style.jpg"
        else:
            view = req.view or str(meta.get("view", ""))
            p = bundle / "views" / f"{view}.jpg"
            if not p.is_file():
                p = bundle / "style.jpg" if req.kind == "style_sheet" else p
        if p.is_file():
            return p.read_bytes(), "image/jpeg"
        return None

    # ------------------------------------------------------------------ #
    def _view(self, meta: dict[str, Any], seed: int) -> bytes:
        clay_path = meta.get("clay")
        mat_path = meta.get("material_id")
        if not clay_path or not Path(clay_path).exists():
            raise ProviderError("demo: missing clay guide meta", provider=self.name)
        clay = _load(clay_path)
        materials = list(meta.get("materials") or ["default"])
        colors = _material_colors(materials, seed)
        if mat_path and Path(mat_path).exists():
            palette = [tuple(meta.get("palette", {}).get(m, (24, 26, 30))) for m in materials]
            # palette entries come back as lists from JSON
            palette = [tuple(int(c) for c in col) for col in palette]
            mat_idx = _nearest_material(_load(mat_path), palette)
        else:
            mat_idx = np.full(clay.shape[:2], -1, np.int32)
        out = _colorize(clay, mat_idx, colors, materials, seed)
        out = _stamp_badge(out, BADGE)
        return _png(out)

    # ------------------------------------------------------------------ #
    def _style_sheet(self, meta: dict[str, Any], seed: int) -> bytes:
        panels = meta.get("panels") or []
        by_name = {str(p.get("name")): p for p in panels}
        anchor = meta.get("design_anchor") if isinstance(meta.get("design_anchor"), dict) else None
        if anchor:
            names = [str(n) for n in anchor.get("views") or []]
            cols, rows = int(anchor.get("cols") or 2), int(anchor.get("rows") or 2)
            ordered = [by_name[n] for n in names if n in by_name]
        else:
            ordered = list(panels)
            cols = 3 if len(ordered) <= 6 else 5
            rows = max(1, (len(ordered) + cols - 1) // cols)
        images: list[np.ndarray] = []
        for panel in ordered:
            clay_path = panel.get("clay")
            if not clay_path or not Path(clay_path).exists():
                continue
            clay = _load(clay_path)
            materials = list(meta.get("materials") or ["default"])
            colors = _material_colors(materials, seed)
            mat_path = panel.get("material_id")
            if mat_path and Path(mat_path).exists():
                palette = [tuple(int(c) for c in meta.get("palette", {}).get(m, (24, 26, 30)))
                           for m in materials]
                mat_idx = _nearest_material(_load(mat_path), palette)
            else:
                mat_idx = np.full(clay.shape[:2], -1, np.int32)
            images.append(_colorize(clay, mat_idx, colors, materials, seed))
        if not images:
            # fall back to whatever reference was passed
            for ref in meta.get("turnaround_refs", []):
                if Path(ref).exists():
                    images.append(_load(ref))
        if not images:
            raise ProviderError("demo: no panels available for style sheet", provider=self.name)

        res = images[0].shape[0]
        rows = max(rows, (len(images) + cols - 1) // cols)
        sheet = np.full((rows * res, cols * res, 3), 24, np.uint8)
        for i, img in enumerate(images):
            if img.shape[0] != res:
                img = np.asarray(Image.fromarray(img).resize((res, res), Image.Resampling.BILINEAR))
            r, c = divmod(i, cols)
            sheet[r * res:(r + 1) * res, c * res:(c + 1) * res] = img
        sheet = _stamp_badge(sheet, "DEMO STYLE SHEET / NOT AI")
        return _png(sheet)


def _compose_design_sheet(images: list[np.ndarray], cols: int, rows: int,
                          size: int = 1024) -> np.ndarray | None:
    """Compose bundled final views into the design anchor sheet grid."""
    if not images:
        return None
    cols = max(1, cols)
    rows = max(1, rows)
    cw, ch = size // cols, size // rows
    sheet = Image.new("RGB", (size, size), (24, 26, 30))
    for i, arr in enumerate(images):
        col, row = i % cols, i // cols
        if row >= rows:
            break
        img = Image.fromarray(arr).convert("RGB")
        scale = min(cw / max(img.width, 1), ch / max(img.height, 1))
        nw, nh = max(1, int(round(img.width * scale))), max(1, int(round(img.height * scale)))
        img = img.resize((nw, nh), Image.Resampling.LANCZOS)
        sheet.paste(img, (col * cw + (cw - nw) // 2, row * ch + (ch - nh) // 2))
    return np.asarray(sheet)


def _png(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()
