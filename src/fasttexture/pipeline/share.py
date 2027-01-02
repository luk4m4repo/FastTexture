"""Static share export: sanitized, relative-only, secret-free.

Produces ``share/<run_id>/`` with index.html (static report + instructions),
assets (preview.glb, textures, views), manifest.md, ``share_data.json`` /
``run.json`` (sanitized), and ``serve.py`` for local viewing.
"""
from __future__ import annotations

import datetime as _dt
import html
import json
import re
import shutil
from pathlib import Path
from typing import Any

from ..core.errors import ValidationError, sanitize
from ..core.schemas import RunDoc
from ..core.workspace import atomic_write_text, workspace_root

_ABS_PATTERNS = [
    re.compile(r"[A-Za-z]:\\[^\s\"'<>|]+"),
    re.compile(r"(?<![\w:/])/home/[^\s\"'<>|]+"),
    re.compile(r"(?<![\w:/])/Users/[^\s\"'<>|]+"),
    re.compile(r"(?<![\w:/])/etc/[^\s\"'<>|]+"),
    re.compile(r"(?<![\w:/])/var/[^\s\"'<>|]+"),
    re.compile(r"(?<![\w:/])/tmp/[^\s\"'<>|]+"),
]
_SENSITIVE_KEY = re.compile(r"(?i)(api[_-]?key|apikey|token|secret|password|authorization|cookie|headers?)$")


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%d %H:%M UTC")


# --------------------------------------------------------------------------- #
# sanitization
# --------------------------------------------------------------------------- #
def sanitize_for_share(doc: RunDoc, run_root: Path, ws_root: Path | None = None) -> dict[str, Any]:
    """Deep-clean the run document: no secrets, no absolute private paths."""
    ws = (ws_root or workspace_root()).resolve()
    rr = run_root.resolve()
    data = doc.model_dump(mode="json")

    def clean_key(key: str) -> str:
        return "[removed]" if _SENSITIVE_KEY.search(key) else key

    def clean_str(s: str) -> str:
        # strip known roots first (both separators), then generic redaction
        for root in (rr, ws):
            try:
                s = s.replace(str(root), "").replace(str(root).replace("\\", "/"), "")
            except Exception:  # pragma: no cover
                pass
        s = sanitize(s, limit=2000)
        for pat in _ABS_PATTERNS:
            s = pat.sub("", s)
        return s

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            return {clean_key(str(k)): walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        if isinstance(node, str):
            return clean_str(node)
        return node

    cleaned = walk(data)
    # final belt-and-braces sweep
    text = json.dumps(cleaned, ensure_ascii=False, default=str)
    for pat in _ABS_PATTERNS:
        text = pat.sub("", text)
    return json.loads(text)


# --------------------------------------------------------------------------- #
# export
# --------------------------------------------------------------------------- #
def run_share(store, doc: RunDoc) -> str:
    """Export the sanitized static share bundle; returns its relative path."""
    run_root = store.dir
    if doc.latest_bake is None:
        raise ValidationError("nothing to share yet — bake first")
    pkg = run_root / "package"
    if not pkg.exists():
        raise ValidationError("package missing — run package first")

    share = run_root / "share"
    if share.exists():
        shutil.rmtree(share)
    assets = share / "assets"
    (assets / "textures").mkdir(parents=True)
    (assets / "views").mkdir(parents=True)

    # textures
    tex_src = pkg / "textures"
    if tex_src.exists():
        for p in tex_src.glob("*.png"):
            shutil.copy2(p, assets / "textures" / p.name)
    # views (clay + generated)
    for v in doc.views:
        clay = run_root / "view_packets" / v.name / "clay.png"
        if clay.exists():
            shutil.copy2(clay, assets / "views" / f"{v.name}_clay.png")
        if v.generated and (run_root / v.generated).exists():
            shutil.copy2(run_root / v.generated, assets / "views" / f"{v.name}.png")
    # preview glb + contact sheet + preview png
    for rel in ("package/preview.glb", "package/contact_sheet.png", "package/preview.png"):
        src = run_root / rel
        if src.exists():
            dest = share / "assets" / src.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    latest = next((b for b in doc.bakes if b.version == doc.latest_bake), None)
    if latest:
        for name in ("coverage.png", "coverage_report.json"):
            src = run_root / "bake" / f"v{latest.version}" / name
            if src.exists():
                shutil.copy2(src, assets / name)
    manifest_src = pkg / "manifest.md"
    if manifest_src.exists():
        shutil.copy2(manifest_src, share / "manifest.md")

    # sanitized run data (both contract names)
    cleaned = sanitize_for_share(doc, run_root)
    payload = json.dumps(cleaned, indent=2, ensure_ascii=False, default=str)
    atomic_write_text(share / "run.json", payload)
    share_payload = _build_share_payload(doc, cleaned, run_root)
    atomic_write_text(share / "share_data.json", json.dumps(share_payload, indent=2, ensure_ascii=False, default=str))

    # The built workbench provides the interactive, read-only 3D/map report.
    # Keep the small HTML report too as a no-JavaScript fallback.
    ui_dist = Path(__file__).resolve().parents[3] / "ui" / "dist"
    if (ui_dist / "index.html").is_file():
        for item in ui_dist.iterdir():
            if item.name == "index.html":
                continue
            if item.is_dir():
                shutil.copytree(item, share / item.name, dirs_exist_ok=True)
            else:
                shutil.copy2(item, share / item.name)
        index = (ui_dist / "index.html").read_text(encoding="utf-8")
        index = index.replace(
            "<head>",
            "<head>\n<script>window.__FASTTEXTURE_SHARE__ = true;</script>",
            1,
        )
        index = index.replace(
            "<body>",
            "<body>\n<noscript><p>This report needs JavaScript for the interactive viewer. "
            "Open <a href=\"report.html\">the static report</a> or download "
            "<a href=\"assets/preview.glb\">preview.glb</a>.</p></noscript>",
            1,
        )
        atomic_write_text(share / "index.html", index)
    else:
        atomic_write_text(share / "index.html", _index_html(doc, cleaned, run_root))
    atomic_write_text(share / "report.html", _index_html(doc, cleaned, run_root))
    atomic_write_text(share / "serve.py", _SERVE_PY)
    atomic_write_text(share / "README.txt", _README_TXT)

    rel = "share"   # flat: the run folder already namespaces this run
    doc.share = {"path": rel, "at": _now()}
    return rel


# --------------------------------------------------------------------------- #
# UI share payload (relative, sanitized workbench data)
# --------------------------------------------------------------------------- #
def _scrub_text(text: str) -> str:
    text = sanitize(text, limit=20000)
    for pat in _ABS_PATTERNS:
        text = pat.sub("", text)
    return text


def _build_share_payload(doc: RunDoc, cleaned: dict[str, Any], run_root: Path) -> dict[str, Any]:
    """Shape the sanitized run for the interactive static workbench."""
    bakes = cleaned.get("bakes") or []
    latest = next((b for b in bakes if b.get("version") == cleaned.get("latest_bake")), None)
    if latest is None and bakes:
        latest = bakes[-1]

    def map_name(rel: str) -> str:
        # Package filenames include the asset prefix; bake filenames do not.
        base = Path(rel).name
        asset = (cleaned.get("asset") or {}).get("name") or cleaned.get("name") or "asset"
        packaged = f"{asset}_{base}"
        if (run_root / "share" / "assets" / "textures" / packaged).is_file():
            return f"textures/{packaged}"
        return f"textures/{base}"

    versions = []
    for b in bakes:
        versions.append({
            "id": f"v{b.get('version')}",
            "version": b.get("version"),
            "label": f"Bake v{b.get('version')}",
            "created_at": b.get("at"),
            "glb_path": "preview.glb" if b.get("preview_glb") else None,
            "maps": {k: map_name(v) for k, v in (b.get("maps") or {}).items()},
            "stats": b.get("stats") or {},
        })

    views = []
    for v in cleaned.get("views", []):
        item = dict(v)
        item["id"] = v.get("name")
        item["generated_path"] = f"views/{v.get('name')}.png" if v.get("generated") else None
        item["clay_path"] = f"views/{v.get('name')}_clay.png" if v.get("clay") else None
        views.append(item)

    art = run_root / cleaned.get("art_direction_path", "art_direction.md")
    art_text = _scrub_text(art.read_text(encoding="utf-8")) if art.is_file() else ""
    stats = (latest or {}).get("stats") or {}
    coverage = dict(cleaned.get("coverage") or {})
    if stats:
        coverage.update({
            "percent": stats.get("observed_frac", coverage.get("observed_frac", 0)),
            "observed_frac": stats.get("observed_frac", 0),
            "extrapolated_frac": stats.get("extrapolated_frac", 0),
        })
    if (run_root / "share" / "assets" / "coverage.png").is_file():
        coverage["image"] = "coverage.png"
    manifest_path = run_root / "share" / "manifest.md"
    manifest = _scrub_text(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None

    run = {
        "id": cleaned.get("run_id"),
        "run_id": cleaned.get("run_id"),
        "status": cleaned.get("state"),
        "state": cleaned.get("state"),
        "name": cleaned.get("name"),
        "provider": (cleaned.get("settings") or {}).get("provider"),
        "pbr_provider": (cleaned.get("settings") or {}).get("pbr_provider"),
        "seed": (cleaned.get("settings") or {}).get("seed"),
        "created_at": cleaned.get("created_at"),
        "updated_at": cleaned.get("updated_at"),
        "art_direction": art_text,
        "references": cleaned.get("refs") or [],
        "nodes": cleaned.get("nodes") or [],
        "views": views,
        "bake_versions": versions,
        "latest_preview_glb": "preview.glb",
        "atlas": {k: map_name(v) for k, v in ((latest or {}).get("maps") or {}).items()},
        "coverage": coverage,
        "logs": cleaned.get("logs") or [],
        "next_action": cleaned.get("next_action", ""),
    }
    payload = dict(cleaned)
    payload.update({
        "generated_at": _now(),
        "share_base": "assets/",
        "run": run,
        "manifest": manifest,
        "coverage": coverage,
    })
    return payload


# --------------------------------------------------------------------------- #
# static report
# --------------------------------------------------------------------------- #
def _e(text: Any) -> str:
    return html.escape(str(text if text is not None else ""))


def _index_html(doc: RunDoc, cleaned: dict[str, Any], run_root: Path) -> str:
    stats = {}
    if doc.latest_bake:
        bake = next((b for b in doc.bakes if b.version == doc.latest_bake), None)
        stats = (bake.stats if bake else {}) or {}
    has_preview_png = (run_root / "package" / "preview.png").exists()
    has_preview_glb = (run_root / "package" / "preview.glb").exists()

    tex_rows = "".join(
        f"<tr><td><code>{_e(Path(p).name)}</code></td><td>{_e(m)}</td>"
        f"<td><img src='assets/textures/{_e(Path(p).name)}' width='96' alt='{_e(m)}'></td></tr>"
        for m, p in _textures_by_map(cleaned)
    )
    views = []
    for v in cleaned.get("views", []):
        name = v.get("name", "")
        if v.get("generated"):
            views.append(f"{name}.png")
        else:
            views.append(f"{name}_clay.png")
    view_cells = "".join(
        f"<figure><img src='assets/views/{_e(v)}' alt='{_e(v)}'>"
        f"<figcaption>{_e(Path(v).stem)}</figcaption></figure>"
        for v in views
    )
    prov_rows = "".join(
        f"<tr><td>{_e(k)}</td><td>{_e(v)}</td></tr>"
        for k, v in (stats.get("map_provenance") or {}).items()
    )
    warn = []
    if float(stats.get("extrapolated_frac", 0) or 0) > 0.02:
        warn.append(f"{float(stats['extrapolated_frac']) * 100:.1f}% of UV texels extrapolated")
    for v in cleaned.get("views", []):
        if v.get("status") == "rejected":
            warn.append(f"view {v.get('name')} rejected at registration")
        pbr = v.get("pbr") or {}
        if pbr.get("fallback_used"):
            warn.append(f"view {v.get('name')}: PBR used derived fallback")
    warn_html = "".join(f"<li>{_e(w)}</li>" for w in warn) or "<li>none</li>"

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(doc.name or doc.run_id)} — FastTexture run report</title>
<style>
 body {{ font-family: ui-sans-serif, system-ui, sans-serif; margin: 0; background:#141416; color:#e8e8ea; }}
 header {{ padding: 24px 32px; border-bottom:1px solid #2a2a2e; }}
 h1 {{ margin:0 0 4px; font-size:22px; }} h2 {{ font-size:16px; margin:34px 32px 10px; }}
 .meta {{ color:#9a9aa2; font-size:13px; }}
 main {{ padding: 0 32px 48px; }}
 table {{ border-collapse: collapse; font-size:13px; width:100%; max-width:960px; }}
 td, th {{ border:1px solid #2a2a2e; padding:6px 10px; text-align:left; }}
 img {{ background:#000; border:1px solid #2a2a2e; border-radius:6px; }}
 figure {{ display:inline-block; margin:4px; text-align:center; }}
 figcaption {{ font-size:11px; color:#9a9aa2; margin-top:4px; }}
 .grid img {{ width:120px; height:120px; object-fit:contain; }}
 .warn {{ background:#3a2b12; border:1px solid #7a5b1e; padding:10px 16px; border-radius:8px; max-width:960px; }}
 code {{ color:#8fd3ff; }}
 a {{ color:#8fd3ff; }}
</style></head><body>
<header>
  <h1>{_e(doc.name or doc.run_id)}</h1>
  <div class="meta">run <code>{_e(doc.run_id)}</code> · state <code>{_e(doc.state.value)}</code>
   · exported {_now()} · providers { _e(doc.settings.provider) } / { _e(doc.settings.pbr_provider.value) }
   · { _e(doc.budget.paid_calls) } paid calls</div>
</header>
<main>
 <h2>Warnings</h2><div class="warn"><ul>{warn_html}</ul></div>
 <h2>Textured preview</h2>
 {"<img src='assets/preview.png' width='480' alt='preview'>" if has_preview_png else "<p>No preview.png available.</p>"}
 {"<p><a href='assets/preview.glb'>preview.glb</a> — open with any glTF viewer (Blender, three.js, Windows 3D Viewer).</p>" if has_preview_glb else ""}
 <h2>Generated views</h2><div class="grid">{view_cells}</div>
 <h2>Maps</h2>
 <table><tr><th>file</th><th>map</th><th>preview</th></tr>{tex_rows}</table>
 <h2>Per-map provenance</h2>
 <table><tr><th>map</th><th>source</th></tr>{prov_rows}</table>
 <h2>Static report</h2>
 <p>Everything here is static: <code>share_data.json</code> (sanitized run data),
    <code>manifest.md</code>, <code>assets/</code>. To browse locally, run
    <code>python serve.py</code> in this folder and open the printed URL.
    No secrets, API keys or local paths are included in this export.</p>
</main></body></html>
"""


def _textures_by_map(cleaned: dict[str, Any]) -> list[tuple[str, str]]:
    bakes = cleaned.get("bakes") or []
    latest = cleaned.get("latest_bake")
    bake = next((b for b in bakes if b.get("version") == latest), bakes[-1] if bakes else None)
    if not bake:
        return []
    out = []
    for map_name, rel in (bake.get("maps") or {}).items():
        out.append((map_name, Path(rel).name))
    return out


_SERVE_PY = '''#!/usr/bin/env python3
"""Tiny static server for this share folder (stdlib only).

Usage:  python serve.py [port]     # default 8000
Then open http://127.0.0.1:8000/ in your browser.
"""
import http.server
import os
import sys

port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
os.chdir(os.path.dirname(os.path.abspath(__file__)))
class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        # share bundles are rewritten in place on re-export: never cache
        self.send_header("Cache-Control", "no-store, max-age=0")
        super().end_headers()

handler = Handler
print(f"Serving share bundle on http://127.0.0.1:{port}/  (Ctrl-C to stop)")
http.server.HTTPServer(("127.0.0.1", port), handler).serve_forever()
'''

_README_TXT = """FastTexture share bundle
========================

This folder is a self-contained static report for one texturing run.

- index.html        interactive read-only report (3D/GLB, atlas, views, coverage)
- report.html       lightweight static fallback (no JavaScript required)
- share_data.json   sanitized workbench data (no secrets, no local paths)
- run.json          sanitized raw run data
- manifest.md       texture manifest (files, color spaces, provenance)
- assets/           preview.glb, preview.png, textures/, views/
- serve.py          optional local viewer:  python serve.py [port]

Host it anywhere that serves static files (GitHub Pages, S3, ...).
Nothing in this bundle executes code in the browser and no external
CDN scripts are used.
"""
