"""Gallery index: every image artifact in a run, tagged for filtering.

Covers generated look sheets/views (all versions), registration overlays,
clay guides, guide maps, PBR maps, bake maps per version, package images and
references.  Each item carries category / view / version / map / stage and a
``current`` flag so the UI can filter or show only the latest set.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path
from typing import Any

_IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}
_VER_RE = re.compile(r"^v(\d+)$")

CATEGORY_ORDER = [
    "look", "views", "registration", "pbr", "bake",
    "package", "clay", "guides", "references", "other",
]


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


def _version_of(name: str) -> int | None:
    m = _VER_RE.match(name)
    return int(m.group(1)) if m else None


def _mtime_iso(p: Path) -> str:
    try:
        return _dt.datetime.fromtimestamp(p.stat().st_mtime, _dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return ""


def _status_value(v: Any) -> str | None:
    return str(getattr(getattr(v, "status", None), "value", getattr(v, "status", "")) or "") or None


def build_gallery(run_root: Path, doc: Any) -> dict[str, Any]:
    root = Path(run_root)
    views = list(getattr(doc, "views", []))
    view_by_name = {v.name: v for v in views}
    view_order = {v.name: i for i, v in enumerate(views)}
    latest_bake = getattr(doc, "latest_bake", None)
    gv = root / "generated_views"

    # Map every generated file to its iteration folder metadata.
    iter_meta: dict[Path, dict[str, Any]] = {}

    def iteration_info(ver_dir: Path, group: str, version: int) -> dict[str, Any]:
        if ver_dir in iter_meta:
            return iter_meta[ver_dir]
        prov = _read_json(ver_dir / "provenance.json", {})
        prompt_p = ver_dir / "prompt.txt"
        prompt = prompt_p.read_text(encoding="utf-8") if prompt_p.is_file() else ""
        refs_raw = _read_json(ver_dir / "refs.json", {})
        refs = refs_raw.get("refs", []) if isinstance(refs_raw, dict) else []
        reg = _read_json(ver_dir / "registration.json", None)
        info = {
            "group": group, "version": version, "provenance": prov, "prompt": prompt,
            "refs": refs, "registration": reg,
        }
        iter_meta[ver_dir] = info
        return info

    items: list[dict[str, Any]] = []
    seen: set[Path] = set()

    def add(path: Path, **kw: Any) -> None:
        try:
            rp = path.resolve()
        except OSError:
            rp = path
        if rp in seen or not path.is_file():
            return
        seen.add(rp)
        rel = _rel(root, path)
        item: dict[str, Any] = {
            "id": rel,
            "image": rel,
            "category": "other",
            "view": "",
            "version": None,
            "map": "",
            "stage": "",
            "label": path.stem,
            "prompt": "",
            "refs": [],
            "provenance": {},
            "registration": None,
            "status": None,
            "active": False,
            "current": False,
            "created_at": _mtime_iso(path),
        }
        item.update(kw)
        items.append(item)

    # ---- generated look sheets + views (every version) ------------------ #
    if gv.is_dir():
        for group_dir in sorted(gv.iterdir()):
            if not group_dir.is_dir():
                continue
            group = group_dir.name
            for ver_dir in sorted(group_dir.iterdir(), key=lambda d: _version_of(d.name) or 0):
                if not ver_dir.is_dir():
                    continue
                version = _version_of(ver_dir.name)
                if version is None:
                    continue
                info = iteration_info(ver_dir, group, version)
                is_style = group == "style"
                vr = view_by_name.get(group)
                image = next((p for p in sorted(ver_dir.iterdir())
                              if p.is_file() and p.suffix.lower() in _IMG_EXT
                              and p.name != "locked.png"), None)
                if is_style:
                    active = bool(getattr(doc, "style_sheet", None)) and (
                        getattr(doc, "style_sheet", None) == _rel(root, image) if image else False)
                    if image is not None:
                        add(image, category="look", stage="style_draft", map="look_sheet",
                            version=version, group=group,
                            label=f"Look sheet · v{version}",
                            provider=(info["provenance"] or {}).get("provider", ""),
                            prompt=info["prompt"], refs=info["refs"],
                            provenance=info["provenance"], registration=info["registration"],
                            active=active, current=active,
                            created_at=(info["provenance"] or {}).get("at") or _mtime_iso(image))
                else:
                    active = bool(vr and image is not None and getattr(vr, "generated", None) == _rel(root, image))
                    if image is not None:
                        add(image, category="views", stage="sequential_views", view=group,
                            map="generated", version=version, group=group,
                            label=f"{group} · v{version}",
                            provider=(info["provenance"] or {}).get("provider", ""),
                            prompt=info["prompt"], refs=info["refs"],
                            provenance=info["provenance"], registration=info["registration"],
                            status=_status_value(vr), active=active, current=active,
                            created_at=(info["provenance"] or {}).get("at") or _mtime_iso(image))
                overlay = ver_dir / "registration_overlay.png"
                if overlay.is_file():
                    add(overlay, category="registration", stage="registration", view="" if is_style else group,
                        map="overlay", version=version, group=group,
                        label=(f"{group} · registration overlay v{version}" if not is_style
                               else f"Look sheet registration overlay v{version}"),
                        provenance=info["provenance"], registration=info["registration"],
                        status=_status_value(vr) if vr else None,
                        created_at=_mtime_iso(overlay))

    # ---- view packets: clay guides + guide maps ------------------------- #
    vp_root = root / "view_packets"
    if vp_root.is_dir():
        turnaround = vp_root / "clay_turnaround.png"
        if turnaround.is_file():
            add(turnaround, category="clay", stage="geometry_prep", map="turnaround",
                label="Clay turnaround (all views)", active=True, current=True)
        for vdir in sorted(vp_root.iterdir()):
            if not vdir.is_dir():
                continue
            vname = vdir.name
            for fname, mapped, label in (
                ("clay.png", "clay", f"{vname} · clay guide"),
                ("normal.png", "guide_normal", f"{vname} · guide normal"),
                ("material_id.png", "material_id", f"{vname} · material ID guide"),
                ("mask.png", "mask", f"{vname} · silhouette mask"),
                ("depth_norm.png", "depth", f"{vname} · depth guide"),
                ("style_ref.png", "style_ref", f"{vname} · style reference panel"),
            ):
                p = vdir / fname
                if p.is_file():
                    add(p, category="clay" if mapped == "clay" else "guides",
                        stage="geometry_prep", view=vname, map=mapped, label=label,
                        active=True, current=True)
            # legacy overlay location
            ov = vdir / "registration_overlay.png"
            if ov.is_file() and not any(i["image"] == _rel(root, ov) for i in items):
                vr = view_by_name.get(vname)
                add(ov, category="registration", stage="registration", view=vname,
                    map="overlay", label=f"{vname} · registration overlay",
                    registration=(vr.registration.model_dump(mode="json")
                                  if vr and vr.registration else None),
                    status=_status_value(vr) if vr else None)

    # ---- PBR packets ----------------------------------------------------- #
    pbr_root = root / "pbr_packets"
    if pbr_root.is_dir():
        for vdir in sorted(pbr_root.iterdir()):
            if not vdir.is_dir():
                continue
            vname = vdir.name
            vr = view_by_name.get(vname)
            accepted_pbr = bool(vr and vr.pbr and getattr(vr.pbr, "accepted", True))
            for p in sorted(vdir.iterdir()):
                if not p.is_file() or p.suffix.lower() not in _IMG_EXT:
                    continue
                map_name = p.stem
                prov: dict[str, Any] = {}
                reg = None
                if vr and vr.pbr and map_name in vr.pbr.channels:
                    ch = vr.pbr.channels[map_name]
                    prov = {"provider": ch.provider, "source": ch.source,
                            "fallback": ch.fallback, "at": vr.pbr.at,
                            "pbr_provider": vr.pbr.provider}
                add(p, category="pbr", stage="pbr", view=vname, map=map_name,
                    label=f"{vname} · {map_name}",
                    provider=(vr.pbr.provider if vr and vr.pbr else ""),
                    provenance=prov, registration=reg,
                    status=("accepted" if accepted_pbr else "needs_review") if vr and vr.pbr else None,
                    active=accepted_pbr, current=bool(vr and vr.pbr and map_name in vr.pbr.channels))

    # ---- bake maps per version ------------------------------------------ #
    bake_root = root / "bake"
    if bake_root.is_dir():
        for bdir in sorted(bake_root.iterdir(), key=lambda d: _version_of(d.name) or 0):
            if not bdir.is_dir():
                continue
            ver = _version_of(bdir.name)
            if ver is None:
                continue
            is_latest = (latest_bake is not None and ver == latest_bake)
            for p in sorted(bdir.iterdir()):
                if not p.is_file() or p.suffix.lower() not in _IMG_EXT:
                    continue
                add(p, category="bake", stage="surface_bake", version=ver,
                    map=p.stem.lower(), label=f"Bake v{ver} · {p.stem}",
                    active=is_latest, current=is_latest)

    # ---- package images -------------------------------------------------- #
    pkg_root = root / "package"
    if pkg_root.is_dir():
        for p in sorted(pkg_root.rglob("*")):
            if p.is_file() and p.suffix.lower() in _IMG_EXT:
                sub = "textures/" if "textures" in p.relative_to(pkg_root).parts else ""
                add(p, category="package", stage="package", map=p.stem,
                    label=f"Package · {sub}{p.stem}", active=True, current=True)

    # ---- reference / input images --------------------------------------- #
    refs_dirs = [root / "refs", root / "inputs"]
    for d in refs_dirs:
        if d.is_dir():
            for p in sorted(d.rglob("*")):
                if p.is_file() and p.suffix.lower() in _IMG_EXT:
                    add(p, category="references", stage="intake", map="reference",
                        label=f"Reference · {p.name}", active=True, current=True)
    for rel_ref in list(getattr(doc, "refs", []) or []):
        p = root / rel_ref
        if p.is_file() and p.suffix.lower() in _IMG_EXT:
            add(p, category="references", stage="intake", map="reference",
                label=f"Reference · {p.name}", active=True, current=True)

    # ---- geometry preview images? (none) + any leftover images ----------- #
    skip_dirs = {"share", "geometry", "jobs", "web_jobs", "coverage", "preview", "previews"}
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in _IMG_EXT:
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in skip_dirs for part in rel_parts):
            continue
        if p.name == "locked.png":
            continue
        add(p, category="other", label=p.name)

    items.sort(key=lambda it: (
        CATEGORY_ORDER.index(it["category"]) if it["category"] in CATEGORY_ORDER else 99,
        view_order.get(it["view"], 999),
        it["version"] if it["version"] is not None else 0,
        it["map"],
        it["label"],
    ))
    return {
        "items": items,
        "count": len(items),
        "categories": {c: sum(1 for i in items if i["category"] == c)
                       for c in CATEGORY_ORDER if any(i["category"] == c for i in items)},
        "views": [v.name for v in views],
        "versions": sorted({i["version"] for i in items if i["version"] is not None}),
    }
