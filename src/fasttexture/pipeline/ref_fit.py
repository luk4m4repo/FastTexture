"""Fit reference images to a provider's reference-count limit.

Some image-edit models accept only one reference image (e.g. FLUX Kontext) or
fewer references than the pipeline sends (clay guide + style panel + overlap
view + art reference).  Instead of dropping the style reference, the refs are
composed into a labelled reference sheet and the prompt gets a short addendum
explaining the layout.  FastTexture's own reference priority is preserved:
the clay guide always stays the authoritative geometry panel.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image, ImageDraw

BG = (20, 22, 26)
FG = (232, 234, 238)
BORDER = (90, 98, 112)


def _open_rgb(path: Path) -> Image.Image | None:
    try:
        img = Image.open(path)
        return img.convert("RGB")
    except Exception:  # noqa: BLE001 - corrupt/unreadable ref skipped in merge
        return None


def _contain(img: Image.Image, box_w: int, box_h: int) -> Image.Image:
    """Scale image to fit inside (box_w, box_h) without distortion."""
    w, h = img.size
    if w <= 0 or h <= 0:
        return Image.new("RGB", (box_w, box_h), BG)
    scale = min(box_w / w, box_h / h)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    tile = Image.new("RGB", (box_w, box_h), BG)
    tile.paste(resized, ((box_w - nw) // 2, (box_h - nh) // 2))
    return tile


def _label(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, size: int = 24) -> None:
    try:
        from PIL import ImageFont

        font = ImageFont.truetype("arial.ttf", size)
    except Exception:  # noqa: BLE001 - fallback default bitmap font
        try:
            from PIL import ImageFont

            font = ImageFont.load_default(size=size)
        except Exception:  # noqa: BLE001
            font = None
    draw.text(xy, text, fill=FG, font=font)


def _grid(images: list[Image.Image], size: int = 1024, cols: int | None = None) -> Image.Image:
    """Compose images into a square grid of tiles."""
    n = len(images)
    if n == 0:
        return Image.new("RGB", (size, size), BG)
    cols = cols or max(1, int(n ** 0.5 + 0.999))
    cols = min(cols, n)
    rows = (n + cols - 1) // cols
    tile_w = size // cols
    tile_h = size // rows
    sheet = Image.new("RGB", (size, size), BG)
    for i, img in enumerate(images):
        r, c = divmod(i, cols)
        tile = _contain(img, tile_w - 8, tile_h - 8)
        sheet.paste(tile, (c * tile_w + 4, r * tile_h + 4))
    return sheet


def _look_label(path: Path) -> str:
    n = path.name.lower()
    if "curvature" in n:
        return "CURVATURE — wear at bright, grime in dark"
    if "albedo_condition" in n or "anchored" in n:
        return "CURRENT ALBEDO — preserve painted areas"
    return "LOOK REFERENCE"


def _geometry_look_sheet(geometry: Image.Image, looks: list[Image.Image],
                         labels: list[str] | None = None,
                         size: int = 1024) -> Image.Image:
    """Two-column reference sheet: LEFT = clay geometry, RIGHT = look refs."""
    sheet = Image.new("RGB", (size, size), BG)
    draw = ImageDraw.Draw(sheet)
    half = size // 2
    header = 44
    body = size - header - 8
    # left: authoritative geometry, as large as possible
    left = _contain(geometry, half - 12, body)
    sheet.paste(left, (6, header))
    draw.rectangle((0, 0, half - 2, size - 1), outline=BORDER, width=2)
    _label(draw, (12, 10), "GEOMETRY — trace this", 22)
    # right: look / albedo / wear references only (labelled so the model can
    # tell the current-albedo and curvature panels apart)
    right_x = half + 6
    right_w = half - 12
    panel_n = min(4, len(looks))
    if panel_n == 1:
        right = _contain(looks[0], right_w, body)
        sheet.paste(right, (right_x, header))
        if labels:
            _label(draw, (right_x + 6, header + 6), labels[0][:30], 18)
    else:
        cols = 2
        rows = (panel_n + cols - 1) // cols
        tile_w = right_w // cols
        tile_h = body // rows
        for i in range(panel_n):
            r, c = divmod(i, cols)
            tile = _contain(looks[i], tile_w - 8, tile_h - 8)
            x = right_x + c * tile_w + 4
            y = header + r * tile_h + 4
            sheet.paste(tile, (x, y))
            if labels and i < len(labels):
                _label(draw, (x + 4, y + 4), labels[i][:26], 16)
    _label(draw, (half + 12, 10), "STYLE — colors/materials only", 22)
    return sheet


def _refs_sheet(images: list[Image.Image], labels: list[str] | None = None) -> Image.Image:
    """Generic square reference sheet with up to 4 panels + optional header."""
    sheet = _grid(images[:4], size=1024)
    if labels:
        draw = ImageDraw.Draw(sheet)
        n = min(4, len(images))
        cols = max(1, min(n, int(n ** 0.5 + 0.999)))
        rows = (n + cols - 1) // cols
        for i, label in enumerate(labels[:4]):
            r, c = divmod(i, cols)
            _label(draw, (c * (1024 // cols) + 10, r * (1024 // rows) + 8), label, 18)
    return sheet


def _save(img: Image.Image, run_root: Path, view: str, key: str) -> Path:
    folder = run_root / "view_packets" / (view or "style")
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
    out = folder / f"refs_merged_{digest}.png"
    img.save(out, format="PNG")
    return out


def _fingerprint(paths: list[Path]) -> str:
    h = hashlib.sha1()
    for p in paths:
        h.update(str(p.name).encode("utf-8"))
        try:
            h.update(p.read_bytes()[:65536])
            h.update(str(p.stat().st_size).encode("ascii"))
        except OSError:
            h.update(b"missing")
    return h.hexdigest()


def fit_refs_for_provider(*, kind: str, view: str, prompt: str, refs: list[Path],
                          max_refs: int, run_root: Path) -> tuple[list[Path], str]:
    """Return (refs, prompt) adapted to a provider's ``max_refs`` limit.

    When the limit is 0 or refs already fit, returns the inputs unchanged.
    """
    refs = [Path(r) for r in refs]
    if max_refs <= 0 or len(refs) <= max_refs:
        return refs, prompt
    valid = [(p, _open_rgb(p)) for p in refs]
    valid = [(p, img) for p, img in valid if img is not None]
    if len(valid) <= max_refs:
        # not enough readable refs to merge; drop unreadable ones / trim
        return [p for p, _ in valid][:max_refs] or refs[:max_refs], prompt
    fp = _fingerprint([p for p, _ in valid])

    if kind == "view":
        geometry = valid[0][1]
        looks = [img for _, img in valid[1:]]
        labels = [_look_label(p) for p, _ in valid[1:]]
        if max_refs == 1:
            sheet = _geometry_look_sheet(geometry, looks, labels=labels)
            out = _save(sheet, run_root, view, f"{fp}:geo-look:{view}")
            suffix = (
                "\n\nIMPORTANT reference layout: the single attached image is a two-panel "
                "reference sheet. The LEFT panel is the exact clay render (authoritative "
                "geometry, camera angle and framing) — trace its silhouette pixel-for-pixel. "
                "The RIGHT panel is the style look reference only (palette, materials, wear) — "
                "never copy its shape, framing or composition. Labelled sub-panels on the "
                "right may include the CURRENT ALBEDO render (preserve the colours, materials "
                "and motifs already painted there; flat mid-grey means still blank) and/or a "
                "CURVATURE guide (bright ridges = edge wear/chips, dark creases = grime). "
                "Output ONLY the single textured view described above, filling the whole "
                "frame; do not reproduce the two-panel layout, borders, labels or background "
                "from the reference sheet."
            )
            return [out], prompt + suffix
        # max_refs >= 2: keep clay + first look refs; merge the rest into one look sheet
        keep_n = max_refs - 1
        keep = [p for p, _ in valid[:keep_n]]
        rest = [img for _, img in valid[keep_n:]]
        rest_labels = labels[keep_n:]
        sheet = _refs_sheet(rest, rest_labels or ["LOOK REFERENCE"] * len(rest))
        out = _save(sheet, run_root, view, f"{fp}:looks:{keep_n}:{view}")
        merged = keep + [out]
        if keep_n == 1:
            suffix = (
                "\n\nIMPORTANT reference layout: the SECOND attached image is a combined "
                "look-reference sheet (style panel + other look references). Use its panels "
                "only for palette, materials, surface detail and wear — never for geometry, "
                "silhouette or framing; the FIRST attached image (clay) remains authoritative. "
                "Labelled panels may include the CURRENT ALBEDO render (preserve the painted "
                "colours, materials and motifs; flat mid-grey = still blank) and/or a "
                "CURVATURE guide (bright ridges = edge wear, dark creases = grime)."
            )
        else:
            suffix = (
                "\n\nThe LAST attached image is a combined look-reference sheet containing "
                "several references — use it only for palette, materials and surface detail "
                "(CURRENT ALBEDO panels preserve already-painted areas; CURVATURE panels "
                "guide wear/grime placement); never copy its layout or silhouette."
            )
        return merged, prompt + suffix

    # style_sheet / pbr_maps / other kinds: merge overflow refs into one sheet
    if max_refs == 1:
        imgs = [img for _, img in valid]
        sheet = _refs_sheet(imgs, ["REFERENCE"] * len(imgs))
        out = _save(sheet, run_root, view, f"{fp}:all:{kind}:{view}")
        suffix = (
            "\n\nThe single attached image is a combined reference sheet with multiple "
            "panels — use all panels only for design, palette and material guidance."
        )
        return [out], prompt + suffix
    keep = [p for p, _ in valid[: max_refs - 1]]
    rest = [img for _, img in valid[max_refs - 1:]]
    sheet = _refs_sheet(rest, ["REFERENCE"] * len(rest))
    out = _save(sheet, run_root, view, f"{fp}:rest:{max_refs}:{kind}:{view}")
    suffix = ("\n\nThe LAST attached image is a combined reference sheet containing "
              "several references — use it only as design/palette reference.")
    return keep + [out], prompt + suffix
