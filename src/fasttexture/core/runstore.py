"""Run persistence: run.json (atomic, versioned), RUN.md, logs, staleness.

The :class:`RunStore` is the only component that reads/writes ``run.json``.
Writes are atomic (tmp + os.replace) so a crash never leaves a half-written
document; a crash between provider call and record only loses that one job,
which is resumed by the next ``next``.
"""
from __future__ import annotations

import datetime as _dt
import json
from collections.abc import Iterable
from pathlib import Path

from . import events
from .errors import FastTextureError
from .schemas import (
    NodeRecord,
    NodeStatus,
    RunDoc,
    RunState,
    ViewStatus,
)
from .state_machine import NODE_IDS, NODE_ORDER, active_node
from .workspace import atomic_write_json, atomic_write_text, run_dir, workspace_root

MAX_LOG_LINES = 400


def now_iso() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(text: str, fallback: str = "run") -> str:
    out = "".join(c if c.isalnum() else "_" for c in text.lower()).strip("_")
    while "__" in out:
        out = out.replace("__", "_")
    return out[:60] or fallback


def new_run_id(name: str, root: str | Path | None = None) -> str:
    day = _dt.date.today().isoformat()
    base = f"{day}_{slugify(name)}"
    runs = workspace_root(root) / "runs"
    rid, n = base, 1
    while (runs / rid).exists():
        n += 1
        rid = f"{base}_{n}"
    return rid


class RunStore:
    """Load / save / mutate one run folder."""

    def __init__(self, run_id: str, root: str | Path | None = None) -> None:
        self.run_id = run_id
        self.root = workspace_root(root)
        # resolve only — never create folders for non-existent runs
        self.dir = run_dir(run_id, self.root)
        self.doc_path = self.dir / "run.json"

    # ------------------------------------------------------------------ #
    # load / save
    # ------------------------------------------------------------------ #
    def exists(self) -> bool:
        return self.doc_path.exists()

    def load(self) -> RunDoc:
        if not self.doc_path.exists():
            raise FastTextureError(f"run not found: {self.run_id}")
        data = json.loads(self.doc_path.read_text(encoding="utf-8"))
        doc = RunDoc.model_validate(data)
        if doc.schema_version != RunDoc.model_json_schema().get("properties", {}).get("schema_version", {}).get("default"):
            # Forward/backward compat: accept same major, reject newer.
            if doc.schema_version > 1:
                raise FastTextureError(f"run schema {doc.schema_version} is newer than supported")
        # Always derive the hint from the current run state/staleness so older
        # run.json files cannot show an outdated Next prompt after an upgrade.
        doc.next_action = derive_next_action(doc)
        return doc

    def save(self, doc: RunDoc, *, emit: bool = True) -> None:
        doc.updated_at = now_iso()
        doc.next_action = derive_next_action(doc)
        atomic_write_json(self.doc_path, doc.model_dump(mode="json"))
        self.write_run_md(doc)
        if emit:
            events.append_event(
                self.dir,
                "status",
                {"run_id": self.run_id, "state": doc.state.value, "next_action": doc.next_action},
            )

    # ------------------------------------------------------------------ #
    # logging / errors
    # ------------------------------------------------------------------ #
    def log(self, doc: RunDoc, message: str, level: str = "info") -> None:
        from ..core.errors import sanitize

        entry = {"at": now_iso(), "level": level, "message": sanitize(message)}
        doc.logs.append(entry)
        if len(doc.logs) > MAX_LOG_LINES:
            doc.logs = doc.logs[-MAX_LOG_LINES:]
        events.append_event(self.dir, "log", {"run_id": self.run_id, **entry})

    def add_error(self, doc: RunDoc, stage: str, message: str, *, provider: str = "", fallback: str = "") -> None:
        from ..core.errors import sanitize

        entry = {"at": now_iso(), "stage": stage, "message": sanitize(message)}
        if provider:
            entry["provider"] = provider
        if fallback:
            entry["fallback"] = fallback
        doc.errors.append(entry)
        self.log(doc, f"{stage}: {sanitize(message)}" + (f" (fallback: {fallback})" if fallback else ""), level="error")

    # ------------------------------------------------------------------ #
    # nodes / staleness
    # ------------------------------------------------------------------ #
    def rebuild_nodes(self, doc: RunDoc) -> None:
        """Recompute the node list from state, staleness and view statuses."""
        active = active_node(doc.state)
        active_idx = NODE_IDS.index(active)
        stale = set(doc.stale_nodes)
        existing = {n.id: n for n in doc.nodes}
        nodes: list[NodeRecord] = []
        for idx, (nid, label, ntype) in enumerate(NODE_ORDER):
            prev = existing.get(nid)
            node = prev.model_copy(deep=True) if prev else NodeRecord(id=nid, label=label, type=ntype)
            node.label, node.type = label, ntype
            if nid in stale:
                node.status = NodeStatus.STALE
            elif idx < active_idx:
                node.status = NodeStatus.DONE
            elif idx == active_idx:
                if doc.state in {RunState.NEEDS_STYLE_REVIEW}:
                    node.status = NodeStatus.NEEDS_REVIEW
                elif doc.state == RunState.DONE:
                    node.status = NodeStatus.DONE
                elif doc.state == RunState.FAILED:
                    node.status = NodeStatus.FAILED
                else:
                    node.status = NodeStatus.PENDING
            else:
                node.status = NodeStatus.PENDING
            # Node-level data derived from the run
            self._fill_node(node, doc)
            nodes.append(node)
        doc.nodes = nodes

    def _fill_node(self, node: NodeRecord, doc: RunDoc) -> None:
        if node.id == "sequential_views":
            node.outputs = [v.name for v in doc.views]
            shared = doc.shared_albedo or {}
            node.params = {
                "count": len(doc.views),
                "accepted": sum(1 for v in doc.views if v.status == ViewStatus.ACCEPTED),
                "pending": sum(1 for v in doc.views if v.status in {ViewStatus.PENDING, ViewStatus.STALE}),
                "conflicts": sum(1 for v in doc.views
                                 if v.conflict and v.conflict.get("conflict")),
            }
            if shared.get("known_island_frac") is not None:
                node.params["shared_known"] = shared.get("known_island_frac")
            node.provider = doc.settings.provider
            node.cost = round(sum(v.cost_usd for v in doc.views), 4)
            node.artifacts = [v.generated for v in doc.views if v.generated]
        elif node.id == "registration":
            reg = [v.registration for v in doc.views if v.registration]
            node.params = {"registered": len(reg)}
            node.artifacts = [r.overlay for r in reg if r and r.overlay]
        elif node.id == "albedo_preview":
            ap = doc.albedo_preview or {}
            node.artifacts = [a for a in (ap.get("map"), ap.get("glb")) if a]
            node.params = dict(ap.get("stats") or {})
            node.provider = doc.settings.provider
        elif node.id == "pbr":
            node.provider = doc.settings.pbr_provider.value
            node.params = {
                "views_with_pbr": sum(1 for v in doc.views if v.pbr),
                "fallbacks": sum(1 for v in doc.views if v.pbr and v.pbr.fallback_used),
            }
            node.artifacts = [
                c.path for v in doc.views if v.pbr for c in v.pbr.channels.values() if c.path
            ][:50]
        elif node.id == "pbr_acceptance":
            node.provider = doc.settings.pbr_provider.value
            with_pbr = [v for v in doc.views if v.pbr]
            node.params = {
                "total": len(with_pbr),
                "accepted": sum(1 for v in with_pbr if v.pbr.accepted),
                "pending_review": sum(1 for v in with_pbr if not v.pbr.accepted),
            }
            node.artifacts = [
                c.path for v in with_pbr if not v.pbr.accepted
                for name, c in v.pbr.channels.items()
                if name in {"roughness", "metallic", "normal", "ao"} and c.path
            ][:16]
        elif node.id == "surface_bake" and doc.latest_bake:
            bake = next((b for b in doc.bakes if b.version == doc.latest_bake), None)
            if bake:
                node.artifacts = list(bake.maps.values())
                node.params = {"version": bake.version, **{k: bake.stats.get(k) for k in ("atlas_size", "observed_frac") if k in bake.stats}}
                node.status = NodeStatus.DONE if node.status == NodeStatus.PENDING and doc.state not in {RunState.BAKE} else node.status
        elif node.id == "style_draft":
            sheets = [s.get("path") for s in doc.design_sheets if s.get("path")]
            if not sheets and doc.style_sheet:
                sheets = [doc.style_sheet]
            node.artifacts = sheets
            node.provider = doc.settings.provider
        elif node.id == "coverage_repair" and doc.coverage:
            node.params = doc.coverage.model_dump()
            node.artifacts = [doc.coverage.report_path] if doc.coverage.report_path else []
        elif node.id == "share" and doc.share:
            node.artifacts = [doc.share.get("path", "")]
        elif node.id == "art_direction":
            node.artifacts = [doc.art_direction_path]
        elif node.id in {"geometry_prep", "geometry_maps"}:
            node.artifacts = [
                p for p in ("geometry/mesh_packet.npz", "geometry/cameras.json", "geometry/materials.json")
                if (self.dir / p).exists()
            ]

    def mark_stale(self, doc: RunDoc, node_ids: Iterable[str]) -> list[str]:
        """Mark nodes stale (and everything downstream of the first one)."""
        from .state_machine import NODE_IDS as _IDS

        ids = list(node_ids)
        if not ids:
            return []
        start = min(_IDS.index(i) for i in ids if i in _IDS)
        newly = []
        for nid in _IDS[start:]:
            if nid not in doc.stale_nodes:
                doc.stale_nodes.append(nid)
                newly.append(nid)
        return newly

    def clear_stale(self, doc: RunDoc, node_ids: Iterable[str]) -> None:
        want = set(node_ids)
        doc.stale_nodes = [n for n in doc.stale_nodes if n not in want]

    # ------------------------------------------------------------------ #
    # RUN.md — human next action
    # ------------------------------------------------------------------ #
    def write_run_md(self, doc: RunDoc) -> None:
        lines = [
            f"# Run {doc.run_id}",
            "",
            f"- **State:** `{doc.state.value}`",
            f"- **Asset:** {doc.asset.name} ({doc.asset.triangle_count} tris, "
            f"{'UVs ok' if doc.asset.uv_present else 'NO UVs'})",
            f"- **Provider:** {doc.settings.provider} / PBR: {doc.settings.pbr_provider.value}",
            f"- **Budget:** {doc.budget.paid_calls}/{doc.budget.max_paid_calls} paid calls, "
            f"${doc.budget.cost_usd:.3f}/${doc.budget.max_cost_usd:.2f}",
            "",
            f"## Next action\n\n{doc.next_action or '—'}",
            "",
        ]
        needs = [v for v in doc.views if v.status == ViewStatus.NEEDS_REVIEW]
        if needs:
            lines += ["## Waiting on you", ""]
            for v in needs:
                reason = v.registration.reason if v.registration else "review"
                lines.append(f"- view **{v.name}** — {reason} "
                             f"(accept/reject via `fasttexture next` UI action or API `accept_view`/`reject_view`)")
            lines.append("")
        if doc.state == RunState.NEEDS_STYLE_REVIEW:
            lines += [
                "## Style gate",
                "",
                "- Inspect the two draft views, edit `art_direction.md` if needed, then run",
                "  `fasttexture next` (it approves from the CLI) or send the API action",
                "  `approve_style` from the UI.",
                "",
            ]
        pending_jobs = sorted((self.dir / "web_jobs").glob("*/prompt.txt")) if (self.dir / "web_jobs").exists() else []
        pending_jobs = [p for p in pending_jobs if not (p.parent / "result.png").exists()]
        if pending_jobs:
            lines += ["## Manual web jobs (no paid calls)", ""]
            for p in pending_jobs:
                lines.append(f"- `{p.parent.name}` — see {p.parent.relative_to(self.dir).as_posix()}/README.md")
            lines += ["", "Drop results in the job folder as `result.png` (or the inbox) and run "
                      "`fasttexture import-web " + doc.run_id + "`.", ""]
        if doc.errors:
            lines += ["## Recent errors", ""]
            for e in doc.errors[-5:]:
                lines.append(f"- `{e.get('stage','')}` {e.get('message','')}")
            lines.append("")
        if doc.stale_nodes:
            lines += ["## Stale (re-run to refresh)", "", ", ".join(f"`{n}`" for n in doc.stale_nodes), ""]
        atomic_write_text(self.dir / "RUN.md", "\n".join(lines))


# --------------------------------------------------------------------------- #
# next-action text
# --------------------------------------------------------------------------- #
def derive_next_action(doc: RunDoc) -> str:
    s = doc.state
    if "style_draft" in doc.stale_nodes:
        if doc.settings.provider == "web_manual":
            return ("Style look sheet is stale (art direction/provider changed) — "
                    "regenerate the manual web job, then import-web.")
        return ("Style look sheet is stale (art direction/provider changed) — "
                "Next regenerates the style look sheet (1 image).")
    if s == RunState.INTAKE:
        return "Run `fasttexture next` to validate the mesh and build clay views (free)."
    if s == RunState.PREPARE:
        return "Run `fasttexture next` to render clay views and plan cameras (free)."
    if s == RunState.STYLE_DRAFT:
        if doc.settings.provider == "web_manual":
            return "Manual web mode: fill the job folders under web_jobs/ then `fasttexture import-web`."
        if not doc.style_sheet:
            return ("Next: generate the design anchor sheet — 2x2 orthographic look sheet "
                    "(the canonical design seed for every view).")
        return ("Style look sheet ready — Next generates all views in one consistent run "
                "(design seed + shared albedo + curvature guides; one paid image per view).")
    if s == RunState.NEEDS_STYLE_REVIEW:
        return "Review the look sheet; edit art_direction.md if needed, then approve the style (action: approve_style)."
    if s == RunState.VIEWS:
        pending = [v for v in doc.views if v.status in {ViewStatus.PENDING, ViewStatus.STALE, ViewStatus.FAILED}]
        if pending:
            if doc.settings.provider == "web_manual":
                return f"Manual web mode: complete pending web_jobs ({len(pending)} view(s) left), then import-web, then next."
            return (f"Next generates all {len(pending)} remaining view(s) in one batch — "
                    "review the set afterwards and Retry any you dislike.")
        conflicts = [v.name for v in doc.views
                     if v.status == ViewStatus.NEEDS_REVIEW
                     and v.conflict and v.conflict.get("conflict")]
        if conflicts:
            return (f"Overlap conflict flagged for {', '.join(conflicts)} — they disagree with "
                    "the established albedo; accept (accept_view) or Retry/Reject them, then Next.")
        return ("All views generated — review the set, Retry/Reject any view you want to redo, "
                "then Next bakes the Albedo Preview (BaseColor-only 3D preview, free).")
    if s == RunState.ALBEDO_REVIEW:
        n = sum(1 for v in doc.views if v.status == ViewStatus.ACCEPTED)
        return (f"Albedo Preview ready — inspect the 3D model (BaseColor only, no PBR maps yet). "
                f"If satisfied, Next computes PBR maps for {n} accepted view(s) "
                f"({doc.settings.pbr_provider.value}); Retry/Reject a view first to change it.")
    if s == RunState.PBR:
        left = [v.name for v in doc.views if v.status == ViewStatus.ACCEPTED and not v.pbr]
        return f"Next: compute PBR maps for {len(left)} accepted view(s) ({doc.settings.pbr_provider.value})."
    if s == RunState.PBR_REVIEW:
        pending = [v.name for v in doc.views
                   if v.status == ViewStatus.ACCEPTED and v.pbr and not v.pbr.accepted]
        if pending:
            return (f"Review PBR maps for {len(pending)} view(s) — accept/reject them "
                    "(or Accept all PBR), then Next bakes.")
        return "PBR maps accepted — Next starts the bake (free)."
    if s == RunState.BAKE:
        return "Run `fasttexture next` (or `fasttexture bake`) to bake the UV atlas — free, repeatable."
    if s == RunState.COVERAGE:
        cov = doc.coverage
        if cov and cov.observed_frac < doc.settings.bake.coverage_accept_threshold and not cov.accepted_extrapolation:
            return ("Coverage is below threshold — `fasttexture next` schedules repair views "
                    "if budget allows, otherwise accepts extrapolation.")
        return "Coverage accepted — run `fasttexture next` to package textures."
    if s == RunState.PACKAGE:
        return "Run `fasttexture next` to build the package (manifest, contact sheet, preview.glb)."
    if s == RunState.SHARE:
        return "Run `fasttexture share` to export the sanitized static share bundle."
    if s == RunState.DONE:
        return "Done. Re-bake any time for free with `fasttexture bake`."
    if s == RunState.FAILED:
        return "Run failed — inspect errors below, fix the cause, then `fasttexture retry`."
    return ""


def list_runs(root: str | Path | None = None) -> list[str]:
    runs = workspace_root(root) / "runs"
    if not runs.exists():
        return []
    out = []
    for d in sorted(runs.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if d.is_dir() and (d / "run.json").exists():
            out.append(d.name)
    return out


def load_run(run_id: str, root: str | Path | None = None) -> RunDoc:
    return RunStore(run_id, root).load()


def save_run(doc: RunDoc, root: str | Path | None = None) -> None:
    RunStore(doc.run_id, root).save(doc)


def touch(doc: RunDoc) -> None:
    doc.updated_at = now_iso()
