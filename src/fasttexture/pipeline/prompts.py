"""Prompt construction for image providers (style sheet + views)."""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

SHEET_PROMPT = """You are texturing a 3D asset. Create ONE image: a {n}-panel textured \
turnaround sheet laid out in a {cols}-column grid, in this exact order: {order}.

Each panel must show the SAME object from the matching clay reference view with the \
EXACT same silhouette, camera angle, framing and proportions — only the materials, \
colors and surface details change (no geometry edits, no added props, no re-posing).

Art direction:
{art_direction}

Design references are attached. Keep the design language, palette and material feel \
consistent across all panels; this sheet defines the canonical look for every \
later single-view generation."""

VIEW_PROMPT = """Texture ONE view of a 3D asset. The FIRST attached image is the exact \
clay render of this view — it is the authoritative geometry and framing.

Geometry rules (most important):
- Trace the FIRST clay image's silhouette pixel-for-pixel: same outline, same \
proportions, same camera angle, same position, same framing and same pose.
- Do NOT shift, rotate, scale, stretch, thicken, thin, bend, extend, crop or \
re-shape any part. Every fin, antenna, engine, cut-out and protrusion must stay \
in exactly the same place and keep the same shape as in the FIRST image.
- Do NOT add or remove parts, props, ground planes, shadows or background objects.
- Keep the same solid dark background as the clay image outside the silhouette.

Material rules:
- Copy only the palette, materials, wear, decals and surface detail from the \
attached look reference{style_note}. Never copy the reference's outline, pose or \
framing — geometry always comes from the FIRST image.
- Surface detail must sit inside the exact clay silhouette, not extend past it.
- Flat even lighting; no dramatic highlights or cast shadows.

Art direction:
{art_direction}

View: {view}{overlap_note}"""


def style_sheet_prompt(art_direction: str, view_names: Sequence[str], cols: int = 3) -> str:
    n = len(view_names)
    return SHEET_PROMPT.format(
        n=n,
        cols=cols,
        order=", ".join(view_names),
        art_direction=art_direction.strip() or "(none provided)",
    )


def view_prompt(art_direction: str, view_name: str, overlap_view: str | None = None,
                *, has_style_ref: bool = True) -> str:
    note = ""
    if overlap_view:
        note = (f"\n- An attached accepted view ({overlap_view}) shows an overlapping "
                "angle — match its materials for shared surfaces, never its camera.")
    style_note = (" (the SECOND attached image, cropped for this same view)" if has_style_ref
                  else " images")
    return VIEW_PROMPT.format(
        art_direction=art_direction.strip() or "(none provided)",
        view=view_name,
        overlap_note=note,
        style_note=style_note,
    )


def style_panel_crop(style_sheet: Path, out_path: Path, index: int, total: int) -> Path | None:
    """Crop the single-view look reference out of the generated style sheet grid.

    Passing the whole 10-panel sheet to a single-view edit biases the model
    toward redrawing a collage; the matching panel is a much cleaner look
    reference.  Best effort — returns None when the sheet is unreadable.
    """
    try:
        from PIL import Image

        if not style_sheet.exists():
            return None
        img = Image.open(style_sheet).convert("RGB")
        cols = 3 if total <= 6 else 5
        rows = max(1, (total + cols - 1) // cols)
        w, h = img.size
        col, row = index % cols, index // cols
        x0 = int(round(col * w / cols))
        x1 = int(round((col + 1) * w / cols))
        y0 = int(round(row * h / rows))
        y1 = int(round((row + 1) * h / rows))
        # inset slightly so neighbouring panels/labels don't bleed in
        mx, my = max(1, (x1 - x0) // 40), max(1, (y1 - y0) // 40)
        crop = img.crop((x0 + mx, y0 + my, x1 - mx, y1 - my))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        crop.save(out_path, format="PNG")
        return out_path
    except Exception:  # pragma: no cover - best effort
        return None


def read_art_direction(run_root: Path, rel_path: str = "art_direction.md") -> str:
    p = run_root / rel_path
    if p.exists():
        return p.read_text(encoding="utf-8")
    return ""
