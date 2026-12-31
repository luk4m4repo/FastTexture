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

VIEW_PROMPT = """Texture this exact clay render of a 3D asset.

Rules:
- Keep the IDENTICAL silhouette, camera angle, framing, proportions and pose as the \
attached clay guide. Only materials, colors and surface details may change.
- Match the attached style sheet exactly: same palette, materials and design language.
- Preserve decals, markings and panel lines in the correct places; do not invent \
new geometry or move features.
- Flat even lighting, no background objects, keep the same background color.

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


def view_prompt(art_direction: str, view_name: str, overlap_view: str | None = None) -> str:
    note = ""
    if overlap_view:
        note = (f"\n- The attached previous view ({overlap_view}) shows an overlapping "
                "angle — match its look exactly for shared surfaces.")
    return VIEW_PROMPT.format(
        art_direction=art_direction.strip() or "(none provided)",
        view=view_name,
        overlap_note=note,
    )


def read_art_direction(run_root: Path, rel_path: str = "art_direction.md") -> str:
    p = run_root / rel_path
    if p.exists():
        return p.read_text(encoding="utf-8")
    return ""
