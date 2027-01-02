"""Prompt construction for image providers (design anchor sheets + views)."""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

#: Axis views used as design anchors, in panel priority order (sides first).
ANCHOR_PRIORITY: tuple[str, ...] = ("front", "right", "back", "left", "top", "bottom")
ANCHOR_MAX_PER_SHEET = 4

SHEET_PROMPT = """You are texturing ONE 3D asset in ONE image. Repaint the attached \
untextured clay reference sheet — a {cols}x{rows} grid of the SAME object from \
different sides — as the finished, textured design.

Panel layout ({cols} columns x {rows} rows, left-to-right then top-to-bottom):
{panel_lines}

Rules:
- Reproduce the attached clay sheet's layout and each panel's silhouette, camera \
angle, framing, proportions and pose pixel-for-pixel (no geometry edits, no added \
or removed parts, no re-posing, no cropping).
- Every panel shows the SAME object with the SAME paint scheme: the same materials, \
colour zones, patterns, markings and wear language must line up across panels, as if \
the object had been painted once and then photographed from each side. A feature \
near the edge of one panel must continue consistently on the neighbouring view.
- Keep the exact grid: no captions, no text labels, no borders or frames, no extra \
panels; leave any unused grid slot as flat dark background.

Art direction:
{art_direction}

Any additional attached images are style / design references only — use them for \
palette, materials and design language, never for layout, outline or framing."""

VIEW_PROMPT = """Texture ONE view of a 3D asset in a consistent multi-view pipeline. \
The FIRST attached image is the exact clay render of this view — it is the authoritative \
geometry and framing.

Geometry rules (most important):
- Trace the FIRST clay image's silhouette pixel-for-pixel: same outline, same \
proportions, same camera angle, same position, same framing and same pose.
- Do NOT shift, rotate, scale, stretch, thicken, thin, bend, extend, crop or \
re-shape any part. Every fin, antenna, engine, cut-out and protrusion must stay \
in exactly the same place and keep the same shape as in the FIRST image.
- Do NOT add or remove parts, props, ground planes, shadows or background objects.
- Keep the same solid dark background as the clay image outside the silhouette.

Consistency rules:
- Copy only the palette, materials, colours, motifs, wear, decals and surface detail \
from the attached look reference{style_note}. Never copy the reference's outline, \
pose or framing — geometry always comes from the FIRST image.
{albedo_block}{curvature_block}{conflict_block}- Surface detail must sit inside the exact clay silhouette, not extend past it.
- Flat even lighting; no dramatic highlights or cast shadows.

Art direction:
{art_direction}

View: {view}{overlap_note}"""


# --------------------------------------------------------------------------- #
# Design anchor sheets
# --------------------------------------------------------------------------- #
def _grid_shape(n: int) -> tuple[int, int]:
    """Grid (cols, rows) that keeps square-ish panels for n anchor views."""
    if n <= 1:
        return 1, 1
    return 2, 2


def plan_design_anchors(view_names: Sequence[str]) -> list[dict]:
    """Plan the design anchor sheet(s) for the selected views.

    Primary sheet: up to the 4 orthographic side views (front/right/back/left)
    as a 2x2 grid. Secondary sheet: remaining axis views (top/bottom), only
    when the selection has more than 4 axis views. If the selection has no
    axis views at all (diagonal-only custom plan), the selected views are used
    directly as anchors instead.
    """
    present = [str(n) for n in view_names]
    present_set = set(present)
    axis = [n for n in ANCHOR_PRIORITY if n in present_set]
    if axis:
        anchors = list(axis)
        # Fill free slots of the primary sheet with other selected views when
        # fewer than 4 axis views are configured — never create an extra sheet
        # just for diagonals on a full 6/10-view run.
        if len(anchors) < ANCHOR_MAX_PER_SHEET:
            for n in present:
                if n not in anchors and len(anchors) < ANCHOR_MAX_PER_SHEET:
                    anchors.append(n)
    else:
        anchors = present
    sheets: list[dict] = []
    for start in range(0, min(len(anchors), ANCHOR_MAX_PER_SHEET * 2), ANCHOR_MAX_PER_SHEET):
        chunk = anchors[start:start + ANCHOR_MAX_PER_SHEET]
        if not chunk:
            break
        cols, rows = _grid_shape(len(chunk))
        positions = [
            {"name": name, "col": i % cols, "row": i // cols}
            for i, name in enumerate(chunk)
        ]
        sheets.append({"views": list(chunk), "cols": cols, "rows": rows,
                       "positions": positions})
    return sheets


def design_sheet_prompt(art_direction: str, views: Sequence[str], cols: int, rows: int) -> str:
    panel_lines = []
    for i, name in enumerate(views):
        col, row = i % cols, i // cols
        pos = ["left", "right"][col] if cols == 2 else "single"
        vert = ["top", "bottom"][row] if rows == 2 else "single"
        where = "center" if cols == 1 and rows == 1 else f"{vert} {pos}"
        panel_lines.append(f"- panel {i + 1} ({where}): {name} view")
    return SHEET_PROMPT.format(
        cols=cols,
        rows=rows,
        panel_lines="\n".join(panel_lines),
        art_direction=art_direction.strip() or "(none provided)",
    )


def style_sheet_prompt(art_direction: str, view_names: Sequence[str], cols: int = 3) -> str:
    """Backward-compatible wrapper: anchor plan for the primary design sheet."""
    plan = plan_design_anchors(view_names)
    if not plan:
        return design_sheet_prompt(art_direction, list(view_names), cols, 1)
    first = plan[0]
    return design_sheet_prompt(art_direction, first["views"], first["cols"], first["rows"])


# --------------------------------------------------------------------------- #
# Views
# --------------------------------------------------------------------------- #
def view_prompt(art_direction: str, view_name: str, overlap_view: str | None = None,
                *, has_style_ref: bool = True, has_albedo_ref: bool = False,
                has_curvature_ref: bool = False, conflict_retry: bool = False,
                style_is_panel: bool = True) -> str:
    note = ""
    if overlap_view:
        note = (f"\n- An attached accepted view ({overlap_view}) shows an overlapping "
                "angle — match its materials for shared surfaces, never its camera.")
    if has_style_ref:
        style_note = (" (the design panel cropped for this same view)" if style_is_panel
                      else " (the design look sheet)")
    else:
        style_note = " images"
    albedo_block = ""
    if has_albedo_ref:
        albedo_block = (
            "- The attached CURRENT ALBEDO render shows this exact view with the surfaces "
            "already textured by earlier views: preserve their colours, materials, patterns, "
            "decals and markings EXACTLY on the corresponding surfaces. Flat mid-grey areas "
            "are still blank — paint only those, in the same design language, matching the "
            "painted neighbours.\n")
    curvature_block = ""
    if has_curvature_ref:
        curvature_block = (
            "- The attached CURVATURE guide comes from the real 3D shape: bright warm ridges "
            "and edges are exposed edges where paint chips, scratches and edge wear belong; "
            "dark blue creases are cavities where grime, dirt and oil collect; flat grey is "
            "a flat surface. Follow this guide for wear/grime placement so it is consistent "
            "from every view.\n")
    conflict_block = ""
    if conflict_retry:
        conflict_block = (
            "- IMPORTANT: a previous attempt disagreed with the established albedo on "
            "overlapping surfaces. Re-use the CURRENT ALBEDO render's colours, materials "
            "and motifs exactly wherever it is painted.\n")
    return VIEW_PROMPT.format(
        art_direction=art_direction.strip() or "(none provided)",
        view=view_name,
        overlap_note=note,
        style_note=style_note,
        albedo_block=albedo_block,
        curvature_block=curvature_block,
        conflict_block=conflict_block,
    )


# --------------------------------------------------------------------------- #
# Panel cropping
# --------------------------------------------------------------------------- #
def style_panel_crop(style_sheet: Path, out_path: Path, index: int, total: int,
                     cols: int | None = None, rows: int | None = None) -> Path | None:
    """Crop one panel out of a design/style sheet grid.

    Passing the whole multi-panel sheet to a single-view edit biases the model
    toward redrawing a collage; the matching panel is a much cleaner look
    reference.  ``cols``/``rows`` describe the sheet grid (legacy sheets omit
    them: 3 columns for <=6 panels, 5 otherwise).  Best effort — returns None
    when the sheet is unreadable.
    """
    try:
        from PIL import Image

        if not style_sheet.exists():
            return None
        img = Image.open(style_sheet).convert("RGB")
        if cols is None:
            cols = 3 if total <= 6 else 5
        if rows is None:
            rows = max(1, (total + cols - 1) // cols)
        w, h = img.size
        col, row = index % cols, index // cols
        if row >= rows:
            return None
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
