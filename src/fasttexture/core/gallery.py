"""Gallery index: every generated image iteration with its prompt + refs.

The on-disk layout is deliberately simple and self-describing per iteration::

    generated_views/<style|view>/v<N>/
        image.jpg            generated image
        provenance.json      provider / model / timing / cost
        prompt.txt           exact prompt sent for this iteration
        refs.json            reference images attached to the prompt
        registration.json    silhouette alignment check (views only)
        registration_overlay.png

The gallery endpoint scans those folders so old iterations stay browsable
even after a view is retried to v2, v3, ...
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
_VER_RE = re.compile(r"^v(\d+)$")


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _rel(run_root: Path, p: Path) -> str:
    try:
        return p.relative_to(run_root).as_posix()
    except ValueError:
        return p.as_posix()


def _version_of(name: str) -> int:
    m = _VER_RE.match(name)
    return int(m.group(1)) if m else 0


def build_gallery(run_root: Path, doc: Any) -> dict[str, Any]:
    """Return every generated iteration ordered look-sheet first, then views."""
    root = Path(run_root)
    gv = root / "generated_views"
    view_names = [v.name for v in getattr(doc, "views", [])]
    view_by_name = {v.name: v for v in getattr(doc, "views", [])}
    items: list[dict[str, Any]] = []

    if gv.is_dir():
        for group_dir in gv.iterdir():
            if not group_dir.is_dir():
                continue
            group = group_dir.name
            for ver_dir in group_dir.iterdir():
                if not ver_dir.is_dir():
                    continue
                version = _version_of(ver_dir.name)
                if version <= 0:
                    continue
                image = next(
                    (p for p in sorted(ver_dir.iterdir())
                     if p.is_file() and p.suffix.lower() in _IMAGE_EXT),
                    None,
                )
                if image is None:
                    continue
                rel_image = _rel(root, image)
                locked_path = ver_dir / "locked.png"
                locked_rel = _rel(root, locked_path) if locked_path.is_file() else None
                prov = _read_json(ver_dir / "provenance.json", {})
                prompt_path = ver_dir / "prompt.txt"
                prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else ""
                refs_raw = _read_json(ver_dir / "refs.json", {})
                refs = refs_raw.get("refs", []) if isinstance(refs_raw, dict) else []
                reg = _read_json(ver_dir / "registration.json", None)

                is_style = group == "style"
                vr = view_by_name.get(group)
                if is_style:
                    active = bool(getattr(doc, "style_sheet", None)) and (
                        getattr(doc, "style_sheet", None) == rel_image)
                    label = f"Style look sheet · v{version}"
                    order = 0
                else:
                    active = bool(vr and getattr(vr, "generated", None) in {rel_image, locked_rel})
                    label = f"{group} · v{version}"
                    order = 1 + (view_names.index(group) if group in view_names else 999)

                clay = None
                overlay = None
                if not is_style:
                    clay_p = root / "view_packets" / group / "clay.png"
                    if clay_p.is_file():
                        clay = _rel(root, clay_p)
                    ov_p = ver_dir / "registration_overlay.png"
                    if ov_p.is_file():
                        overlay = _rel(root, ov_p)
                    elif reg and isinstance(reg, dict) and reg.get("overlay"):
                        overlay = str(reg["overlay"])

                items.append({
                    "id": f"{group}/{ver_dir.name}",
                    "kind": "style_sheet" if is_style else "view",
                    "group": group,
                    "view": "" if is_style else group,
                    "version": version,
                    "label": label,
                    "image": rel_image,
                    "locked": locked_rel,
                    "prompt": prompt,
                    "refs": refs,
                    "provenance": prov,
                    "registration": reg,
                    "status": ("style" if is_style else getattr(
                        getattr(vr, "status", None), "value", getattr(vr, "status", None))),
                    "active": active,
                    "stale": bool(not active and not is_style),
                    "clay": clay,
                    "overlay": overlay,
                    "created_at": (prov or {}).get("at", ""),
                    "_order": (order, version),
                })

    items.sort(key=lambda it: (it["_order"][0], it["_order"][1], it["group"]))
    for it in items:
        it.pop("_order", None)
    return {"items": items, "count": len(items)}
