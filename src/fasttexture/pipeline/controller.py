"""Run controller: state machine execution, idempotent provider calls,
registration gates, PBR fallback, coverage repair, packaging/sharing.

Only registered, typed actions run here; nothing executes arbitrary code.
Paid calls are content-hash idempotent: repeating ``next`` never duplicates
a paid job.
"""
from __future__ import annotations

import json
import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..core import budgets, events
from ..core.errors import (
    BudgetExceeded,
    ProviderError,
    StateError,
    ValidationError,
)
from ..core.hashing import content_hash, file_hash
from ..core.runstore import RunStore, new_run_id, now_iso, slugify
from ..core.schemas import (
    PBRProviderName,
    RegistrationResult,
    RunDoc,
    RunSettings,
    RunState,
    ViewRecord,
    ViewStatus,
)
from ..core.state_machine import NODE_IDS, check_action
from ..core.workspace import (
    atomic_write_json,
    ensure_run_dir,
    ensure_workspace,
    rel_to,
    safe_join,
    sanitize_filename,
)
from ..providers.base import ImageRequest, ImageResult, cost_per_image
from ..providers.registry import get_image_provider, get_provider_spec
from . import packaging, prompts, shared_albedo, webjobs
from . import share as share_mod
from .pbr_stage import run_pbr_for_view
from .registration import register_view

# providers tried in order when the configured one fails (every fallback logged).
# Providers not listed here never fall back to another provider (privacy: images
# are only sent to the provider the operator selected).
_PROVIDER_CHAIN: dict[str, list[str]] = {
    "gemini": ["gemini", "opencode", "web_manual"],
    "opencode": ["opencode", "web_manual"],
    "web_manual": ["web_manual"],
    "demo": ["demo"],
}


def _provider_chain(name: str) -> list[str]:
    return _PROVIDER_CHAIN.get(name, [name])


def _now() -> str:
    return now_iso()


# --------------------------------------------------------------------------- #
# run creation
# --------------------------------------------------------------------------- #
def _image_provider_name(name: str) -> str:
    """Accept the public `web` alias; validate against the provider catalog."""
    from ..providers.catalog import canonical_image_provider, image_provider_ids

    key = "web_manual" if name == "web" else str(name)
    canonical = canonical_image_provider(key)
    if not canonical:
        raise ValidationError(
            f"unknown image provider: {name!r} (choose from {', '.join(image_provider_ids())})")
    return canonical


def create_run(
    root: str | Path | None = None,
    *,
    name: str = "asset",
    mesh_path: str | Path | None = None,
    reference_paths: Iterable[str | Path] | None = None,
    provider: str = "demo",
    art_direction: str = "",
    auto_approve: bool = False,
    demo: bool = False,
    sample: str = "synthetic",
    views: int = 10,
    view_names: Iterable[str] | None = None,
    seed: int = 0,
    pbr_provider: str = "derived",
    settings: RunSettings | None = None,
) -> str:
    """Create a new run folder and its versioned run.json (state=intake)."""
    ws = ensure_workspace(root)
    try:
        _image_provider_name(provider)
    except ValueError as exc:
        raise ValidationError(f"unknown image provider: {provider!r}") from exc
    try:
        PBRProviderName(pbr_provider)
    except ValueError as exc:
        raise ValidationError(f"unknown PBR provider: {pbr_provider!r}") from exc

    if demo:
        from ..demo.sample import (
            SAMPLE_KINDS,
            build_sample_assets,
            sample_art_direction,
        )

        if sample not in SAMPLE_KINDS:
            raise ValidationError(f"unknown demo sample: {sample!r} (use {', '.join(SAMPLE_KINDS)})")
        mesh_rel, ref_rels = build_sample_assets(ws, name=name or "demo_sample", sample=sample)
        mesh_path = mesh_rel
        reference_paths = ref_rels
        if not art_direction:
            art_direction = sample_art_direction(sample) or DEFAULT_ART_DIRECTION

    if not mesh_path:
        raise ValidationError("a mesh is required (or demo=true for the built-in sample)")

    name = name or Path(str(mesh_path)).stem
    run_id = new_run_id(name, ws)
    run_root = ensure_run_dir(run_id, ws)

    # copy mesh + refs into the run folder (immutability, share sanitization)
    mp = Path(str(mesh_path))
    if mp.is_absolute():
        src_mesh = mp.resolve()          # CLI convenience: operator's own file
        if not src_mesh.exists():
            raise ValidationError(f"mesh not found: {src_mesh.name}")
    else:
        src_mesh = safe_join(ws, str(mp))  # workspace-jailed (API path)
        if not src_mesh.exists():
            raise ValidationError(f"mesh not found inside workspace: {mp}")
    mesh_dest = run_root / "inputs" / sanitize_filename(src_mesh.name, "mesh.obj")
    shutil.copy2(src_mesh, mesh_dest)

    ref_rels_out: list[str] = []
    for i, ref in enumerate(reference_paths or []):
        ref_p = Path(str(ref))
        if not ref_p.is_absolute():
            ref_p = safe_join(ws, str(ref))
        if not ref_p.exists():
            raise ValidationError(f"reference image not found: {ref_p.name}")
        dest = run_root / "refs" / f"{i:02d}_{sanitize_filename(ref_p.name)}"
        shutil.copy2(ref_p, dest)
        ref_rels_out.append(rel_to(run_root, dest))

    from ..geometry.cameras import normalize_views, resolve_views

    if settings is None:
        settings = RunSettings(
            provider=_image_provider_name(provider),
            pbr_provider=PBRProviderName(pbr_provider),
            seed=seed,
            views=views if views in (6, 10) else 10,
            auto_approve=auto_approve,
            style_review=not auto_approve,
        )
    else:
        settings.provider = _image_provider_name(provider)
        settings.auto_approve = auto_approve
    if view_names is not None:
        selected = normalize_views(list(view_names))
        settings.view_names = selected
        settings.views = len(selected)
    elif settings.view_names:
        selected = normalize_views(list(settings.view_names))
        settings.view_names = selected
        settings.views = len(selected)
    view_list = resolve_views(settings.view_names or None, settings.views)

    doc = RunDoc(
        run_id=run_id,
        name=name,
        created_at=_now(),
        state=RunState.INTAKE,
        asset=_asset_info(name, mesh_dest, run_root),
        settings=settings,
        art_direction_path="art_direction.md",
        refs=ref_rels_out,
        views=[
            ViewRecord(name=vn, index=i, created_at=_now(), updated_at=_now())
            for i, vn in enumerate(view_list)
        ],
    )
    (run_root / "art_direction.md").write_text(
        art_direction or DEFAULT_ART_DIRECTION, encoding="utf-8")
    if demo:
        (run_root / "inputs" / "demo_sample.json").write_text(
            json.dumps({"sample": sample}), encoding="utf-8")

    store = RunStore(run_id, ws)
    store.log(doc, f"run created (provider={settings.provider}, "
                   f"pbr={settings.pbr_provider.value}, views={settings.views})")
    store.rebuild_nodes(doc)
    store.save(doc, emit=True)
    return run_id


def _asset_info(name: str, mesh_dest: Path, run_root: Path) -> Any:
    from ..core.schemas import AssetInfo

    return AssetInfo(name=slugify(name, "asset"), mesh_path=rel_to(run_root, mesh_dest),
                     mesh_format=mesh_dest.suffix.lower().lstrip("."))


DEFAULT_ART_DIRECTION = """# Art direction

Describe the object, palette, materials, wear level and any decals/markings
that must be preserved. Example:

- Sci-fi courier drone, matte white shell with orange trim
- Brushed aluminium joints, dark rubber grips
- Stencilled numbers on both sides, small warning labels
- Clean to slightly worn; no heavy damage
"""


# --------------------------------------------------------------------------- #
# controller
# --------------------------------------------------------------------------- #
class RunController:
    def __init__(self, run_id: str, root: str | Path | None = None,
                 image_provider: Any = None, pbr_provider: Any = None) -> None:
        self.store = RunStore(run_id, root)
        self.run_id = run_id
        self._image_override = image_provider
        self._pbr_override = pbr_provider
        self._mask_cache: dict[str, np.ndarray] = {}
        self._faces_cache: dict[str, np.ndarray] = {}

    # ------------------------------------------------------------------ #
    @property
    def dir(self) -> Path:
        return self.store.dir

    def load(self) -> RunDoc:
        return self.store.load()

    # ------------------------------------------------------------------ #
    # action dispatch
    # ------------------------------------------------------------------ #
    def action(self, action: str, *, view: str | None = None, note: str | None = None,
               locked: bool | None = None) -> dict[str, Any]:
        doc = self.store.load()
        check_action(doc.state, action)
        result: dict[str, Any] = {"action": action, "run_id": self.run_id}

        try:
            if action == "next":
                result["message"] = self._next(doc)
            elif action == "approve_style":
                result["message"] = self._approve_style(doc)
            elif action == "retry":
                result["message"] = self._retry(doc, view=view, note=note)
            elif action == "retry_all_views":
                result["message"] = self._retry_all_views(doc)
            elif action == "accept_pbr":
                result["message"] = self._accept_pbr(doc, view, note)
            elif action == "reject_pbr":
                result["message"] = self._reject_pbr(doc, view)
            elif action == "retry_pbr":
                result["message"] = self._retry_pbr(doc, view)
            elif action == "accept_all_pbr":
                result["message"] = self._accept_all_pbr(doc)
            elif action == "bake":
                result["message"] = self._do_bake(doc)
            elif action == "package":
                result["message"] = self._do_package(doc)
            elif action == "share":
                result["message"] = self._do_share(doc)
            elif action == "lock":
                result["message"] = self._set_lock(doc, view, bool(locked))
            elif action == "accept_view":
                result["message"] = self._accept_view(doc, view, note)
            elif action == "reject_view":
                result["message"] = self._reject_view(doc, view, note)
            elif action == "web_jobs":
                result["message"] = self._web_jobs(doc)
            elif action == "import_web":
                result["message"] = self._import_web(doc)
            else:  # pragma: no cover - allowlist enforced by state_machine
                raise StateError(f"unknown action: {action!r}")
        finally:  # always persist (view failures, budget errors, logs)
            self._finalize(doc)

        result["state"] = doc.state.value
        result["next_action"] = doc.next_action
        return result

    def _finalize(self, doc: RunDoc) -> None:
        self.store.rebuild_nodes(doc)
        self.store.save(doc)

    # ------------------------------------------------------------------ #
    # state units
    # ------------------------------------------------------------------ #
    def _next(self, doc: RunDoc) -> str:
        st = doc.state
        # Self-heal runs left with a stale style look sheet (e.g. art direction
        # changed before this invalidation existed): Next must regenerate the
        # style sheet, never skip to views with the outdated look reference.
        if "style_draft" in doc.stale_nodes:
            self._invalidate_from_style(doc, "style look sheet marked stale")
            st = doc.state
        if st == RunState.INTAKE:
            self._check_intake(doc)
            doc.state = RunState.PREPARE
            return "mesh and references validated — preparing geometry (free)"
        if st == RunState.PREPARE:
            return self._do_prepare(doc)
        if st == RunState.STYLE_DRAFT:
            return self._style_unit(doc)
        if st == RunState.NEEDS_STYLE_REVIEW:
            if doc.settings.auto_approve:
                return self._approve_style(doc)
            raise StateError("style review pending — approve the look (action: approve_style) "
                             "or edit art_direction.md first")
        if st == RunState.VIEWS:
            return self._views_unit(doc)
        if st == RunState.ALBEDO_REVIEW:
            return self._approve_albedo_into_pbr(doc)
        if st == RunState.PBR:
            return self._pbr_unit(doc)
        if st == RunState.PBR_REVIEW:
            return self._pbr_review_unit(doc)
        if st == RunState.BAKE:
            return self._do_bake(doc)
        if st == RunState.COVERAGE:
            return self._coverage_unit(doc)
        if st == RunState.PACKAGE:
            return self._do_package(doc)
        if st == RunState.SHARE:
            return self._do_share(doc)
        if st == RunState.DONE:
            raise StateError("run is complete — re-bake or re-share as needed")
        raise StateError(f"cannot advance from state {st.value!r}")

    # ---- intake / prepare ---------------------------------------------- #
    def _check_intake(self, doc: RunDoc) -> None:
        mesh = safe_join(self.dir, doc.asset.mesh_path)
        if not mesh.exists():
            raise ValidationError(f"mesh missing: {doc.asset.mesh_path}")
        for ref in doc.refs:
            if not (self.dir / ref).exists():
                raise ValidationError(f"reference missing: {ref}")

    def _do_prepare(self, doc: RunDoc) -> str:
        from ..geometry.views import prepare_geometry

        events.append_event(self.dir, "progress", {"stage": "prepare", "run_id": self.run_id})
        self.store.log(doc, f"Preparing geometry from {doc.asset.mesh_path} (free)…")
        summary = prepare_geometry(self.store, doc)
        # pick the two most informative (dissimilar) views for the style draft
        drafts = self._choose_draft_views(doc)
        node = doc.node("style_draft")
        if node:
            node.params["draft_views"] = drafts
        msg = (f"geometry ready: {summary['triangles']} tris, "
               f"{len(summary['cameras'])} cameras, style draft will use {', '.join(drafts)}")
        doc.state = RunState.STYLE_DRAFT
        self.store.log(doc, msg)
        return msg

    def _choose_draft_views(self, doc: RunDoc) -> list[str]:
        names = [v.name for v in doc.views]
        if len(names) < 2:
            return names
        masks = {n: self._small_mask(n) for n in names}
        best, best_iou = (names[0], names[1]), 1.0
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                iou = self._iou(masks[names[i]], masks[names[j]])
                if iou < best_iou:
                    best, best_iou = (names[i], names[j]), iou
        return list(best)

    # ---- style draft ---------------------------------------------------- #
    def _style_unit(self, doc: RunDoc) -> str:
        """Generate the style look sheet, then hand over to full view generation.

        The style sheet is a *look reference* (palette / materials / wear)
        attached to every view prompt — not a separate approval gate.  Once
        it exists, the next step generates every view at once so the operator
        can review the whole set and selectively retry what they dislike.
        """
        # 1) style look sheet
        if not doc.style_sheet or not (self.dir / doc.style_sheet).exists():
            return self._gen_style_sheet(doc)

        # 2) look sheet done → generate all views in one batch
        if not doc.style_approved:
            doc.style_approved = True
            self.store.clear_stale(doc, ["style_draft"])
            doc.state = RunState.VIEWS
            self.store.log(doc, "style look sheet ready — generating all views")
        return self._views_unit(doc)

    def _build_clay_anchor_sheet(self, doc: RunDoc, plan: dict, sheet_index: int) -> Path | None:
        """Compose the untextured clay panels in the exact design sheet grid."""
        cols, rows = int(plan["cols"]), int(plan["rows"])
        size = 1024
        sheet = Image.new("RGB", (size, size), (24, 26, 30))
        cw, ch = max(1, size // cols), max(1, size // rows)
        placed = 0
        for i, name in enumerate(plan.get("views") or []):
            clay = self.dir / "view_packets" / name / "clay.png"
            if not clay.exists():
                continue
            try:
                img = Image.open(clay).convert("RGB")
            except OSError:
                continue
            margin = max(1, min(cw, ch) // 40)
            tw, th = max(1, cw - 2 * margin), max(1, ch - 2 * margin)
            scale = min(tw / max(img.width, 1), th / max(img.height, 1))
            nw = max(1, int(round(img.width * scale)))
            nh = max(1, int(round(img.height * scale)))
            resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
            col, row = i % cols, i // cols
            sheet.paste(resized, (col * cw + (cw - nw) // 2, row * ch + (ch - nh) // 2))
            placed += 1
        if not placed:
            return None
        out = self.dir / "design" / "anchors" / f"clay_sheet_{sheet_index}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(out, format="PNG")
        return out

    def _gen_style_sheet(self, doc: RunDoc) -> str:
        self.store.log(doc, f"Requesting design anchor sheet from {doc.settings.provider}…")
        art = prompts.read_art_direction(self.dir, doc.art_direction_path)
        names = [v.name for v in doc.views]
        cfg = doc.settings.consistency
        if cfg.design_anchors:
            plans = prompts.plan_design_anchors(names)
        else:
            cols = 3 if len(names) <= 6 else 5
            rows = max(1, (len(names) + cols - 1) // cols)
            plans = [{
                "views": names, "cols": cols, "rows": rows,
                "positions": [{"name": n, "col": i % cols, "row": i // cols}
                              for i, n in enumerate(names)],
            }]
        if not plans:
            raise ValidationError("no views configured — cannot build a design anchor sheet")
        node = doc.node("style_draft")
        chain = _provider_chain(doc.settings.provider)
        spec = get_provider_spec(chain[0]) if chain else None
        paid = bool(getattr(spec, "paid", False))
        sheets: list[dict] = []
        for i, plan in enumerate(plans):
            sheet_key = "" if i == 0 else f"style{i + 1}"
            if i > 0:
                if not cfg.extra_anchor_sheet or doc.settings.provider == "web_manual":
                    break
                if paid:
                    try:
                        budgets.check(doc, paid=True, cost=cost_per_image())
                    except BudgetExceeded as exc:
                        self.store.log(
                            doc, f"secondary design anchor sheet skipped: {exc}", level="warning")
                        break
            clay_sheet = self._build_clay_anchor_sheet(doc, plan, i)
            prompt = prompts.design_sheet_prompt(
                art, plan["views"], int(plan["cols"]), int(plan["rows"]))
            refs: list[Path] = []
            if clay_sheet is not None:
                refs.append(clay_sheet)
            refs += [self.dir / r for r in doc.refs]
            meta: dict[str, Any] = {
                "kind": "style_sheet",
                "run_root": str(self.dir),
                "run_id": self.run_id,
                "panels": [
                    {"name": v.name,
                     "clay": str(self.dir / "view_packets" / v.name / "clay.png"),
                     "material_id": str(self.dir / "view_packets" / v.name / "material_id.png")}
                    for v in doc.views
                ],
                "design_anchor": {
                    "sheet_index": i, "cols": plan["cols"], "rows": plan["rows"],
                    "views": list(plan["views"]), "positions": plan["positions"],
                },
                "materials": self._material_names(),
                "palette": self._material_palette(),
                "turnaround_refs": [str(clay_sheet)] if clay_sheet else [],
            }
            outcome = self._generate_image(doc, kind="style_sheet", view_name=sheet_key,
                                           prompt=prompt, refs=refs, meta=meta)
            if outcome["status"] == "pending":
                self.store.log(doc, outcome["message"])
                return outcome["message"]
            if outcome["status"] == "failed":
                if i == 0:
                    raise ProviderError(outcome["message"], provider=doc.settings.provider)
                self.store.log(doc, f"secondary design anchor sheet failed: "
                                    f"{outcome['message']} — continuing with the primary sheet",
                               level="warning")
                break
            sheets.append({
                "path": outcome["path"],
                "views": list(plan["views"]),
                "cols": plan["cols"],
                "rows": plan["rows"],
                "positions": plan["positions"],
                "sheet_index": i,
            })
            if node:
                if i == 0:
                    node.params["sheet_version"] = outcome.get("version", 1)
                else:
                    versions = dict(node.params.get("sheet_versions") or {})
                    versions[sheet_key] = outcome.get("version", 1)
                    node.params["sheet_versions"] = versions
                node.params["design_sheets"] = [s["path"] for s in sheets]
        if not sheets:
            raise ProviderError("no design anchor sheet generated", provider=doc.settings.provider)
        doc.design_sheets = sheets
        doc.style_sheet = sheets[0]["path"]
        doc.shared_albedo = None
        doc.design_palette = []
        try:
            shared_albedo.reset_outputs(self.dir)
        except OSError:
            pass
        self.store.log(doc, f"design anchor sheet ready ({len(sheets)} sheet(s): "
                            + "; ".join(", ".join(s["views"]) for s in sheets) + ")")
        return (f"style sheet ready: {doc.style_sheet} — next: draft views "
                f"({len(sheets)} design sheet(s))")

    # ---- views ---------------------------------------------------------- #
    def _views_unit(self, doc: RunDoc) -> str:
        """Generate every pending view in one action, then pause for review.

        The whole set is produced first so the operator can look at all views
        together and selectively Retry / Reject / Accept any of them.  A
        second Next moves the accepted set on to PBR.
        """
        # register anything that arrived (imports, crashes)
        for v in doc.views:
            if v.generated and v.status in {ViewStatus.GENERATED, ViewStatus.GENERATING}:
                self._register(doc, v)

        # consistency: build the design seed + shared albedo before views
        self._consistency_prepare(doc)
        self._ingest_pending_accepted(doc)

        generated_names: list[str] = []
        while True:
            pending = [v for v in doc.views
                       if v.status in {ViewStatus.PENDING, ViewStatus.STALE,
                                       ViewStatus.FAILED, ViewStatus.GENERATING}]
            if not pending:
                break
            target = self._choose_next_view(doc, pending)
            msg = self._gen_view(doc, target, role="view")
            if target.status == ViewStatus.PENDING:
                # manual web fallback: one job folder at a time, stop the batch
                return msg
            generated_names.append(target.name)
            if target.status == ViewStatus.ACCEPTED and target.conflict and target.conflict.get("conflict"):
                self._settle_view_consistency(doc, target)

        # Registration's "needs_review" band is informational once the whole
        # set exists: keep the view usable and let the operator override with
        # Reject / Retry instead of approving every single view.  Overlap
        # conflict flags (consistency) are NOT auto-accepted — they need a
        # decision.
        soft_review = [v for v in doc.views if v.status == ViewStatus.NEEDS_REVIEW
                       and not (v.conflict and v.conflict.get("conflict"))]
        for v in soft_review:
            v.status = ViewStatus.ACCEPTED
            v.note = "accepted in review band — reject or retry to override"
            iou = v.registration.iou if v.registration else 0.0
            self.store.log(doc, f"registration {v.name}: accepted in review band (IoU {iou:.3f})")
            self._ingest_view_into_shared(doc, v)
            if v.conflict and v.conflict.get("conflict"):
                self._settle_view_consistency(doc, v)

        conflict_pending = [v.name for v in doc.views
                            if v.status == ViewStatus.NEEDS_REVIEW
                            and v.conflict and v.conflict.get("conflict")]
        accepted = [v for v in doc.views if v.status == ViewStatus.ACCEPTED]
        rejected = [v.name for v in doc.views if v.status == ViewStatus.REJECTED]

        if conflict_pending:
            msg = (f"overlap conflict flagged for {len(conflict_pending)} view(s): "
                   f"{', '.join(conflict_pending)} — they disagree with the established albedo. "
                   "Accept (Action: accept_view) or Retry/Reject them, then Next.")
            self.store.log(doc, msg, level="warning")
            return msg
        if generated_names:
            # Pause here: the whole set is now visible for review.
            msg = (f"generated {len(generated_names)} view(s): {', '.join(generated_names)} — "
                   f"{len(accepted)} accepted"
                   + (f", {len(rejected)} rejected ({', '.join(rejected)})" if rejected else "")
                   + ". Review and Retry/Reject any view you dislike; "
                   "Next builds the Albedo Preview (BaseColor-only 3D preview, free)")
            self.store.log(doc, msg)
            return msg

        if not accepted:
            raise ValidationError("no accepted views — retry rejected views or fix registration")
        # All views are resolved: bake a BaseColor-only atlas + preview GLB
        # FIRST (free) and stop for operator review before any PBR map
        # generation — no point spending PBR tokens on a colouring you reject.
        return self._do_albedo_preview(doc)

    # ---- albedo preview (before PBR maps) -------------------------------- #
    def _clear_albedo_preview(self, doc: RunDoc) -> None:
        doc.albedo_preview = None
        if doc.latest_preview_glb in {"preview/albedo.glb", None}:
            doc.latest_preview_glb = None

    def _do_albedo_preview(self, doc: RunDoc) -> str:
        import io

        from PIL import Image

        from ..bake import run_bake
        from ..geometry.glb import glb_from_mesh_packet

        events.append_event(self.dir, "progress", {"stage": "albedo_preview", "run_id": self.run_id})
        self.store.log(doc, "Baking Albedo Preview (BaseColor only, free)…")
        bake = run_bake(self.store, doc, albedo_only=True)
        base_rel = bake.maps["BaseColor"]
        base_path = self.dir / base_rel
        if not base_path.exists():
            raise ValidationError("albedo preview bake produced no BaseColor atlas")
        # Neutral matte metallic-roughness so the preview shows the ALBEDO
        # colours/patterns only (no PBR maps have been generated yet).
        mr = io.BytesIO()
        Image.new("RGB", (2, 2), (255, 140, 0)).save(mr, format="PNG")
        glb_rel = "preview/albedo.glb"
        glb_from_mesh_packet(
            self.dir / "geometry" / "mesh_packet.npz",
            self.dir / glb_rel,
            base_color_png=base_path.read_bytes(),
            metallic_roughness_png=mr.getvalue(),
            name=doc.asset.name,
        )
        doc.albedo_preview = {
            "map": base_rel,
            "glb": glb_rel,
            "at": _now(),
            "stats": {
                "observed_frac": bake.stats.get("observed_frac"),
                "outlier_frac": bake.stats.get("outlier_frac"),
                "per_view_texels": bake.stats.get("per_view_texels"),
            },
        }
        doc.latest_preview_glb = glb_rel
        doc.state = RunState.ALBEDO_REVIEW
        obs = bake.stats.get("observed_frac", 0)
        msg = (f"Albedo preview ready (BaseColor only, observed {obs * 100:.1f}%) — "
               "inspect the 3D model; if satisfied, Next computes PBR maps "
               f"({doc.settings.pbr_provider.value})")
        self.store.log(doc, msg)
        return msg

    def _approve_albedo_into_pbr(self, doc: RunDoc) -> str:
        accepted = [v.name for v in doc.views if v.status == ViewStatus.ACCEPTED]
        doc.state = RunState.PBR
        self.store.log(doc, "albedo preview approved — generating PBR maps")
        msg = self._pbr_unit(doc)
        return f"albedo approved ({len(accepted)} view(s)) — {msg}"

    # ---- consistency helpers (shared albedo / design seed) --------------- #
    def _shared_enabled(self, doc: RunDoc) -> bool:
        cfg = doc.settings.consistency
        return bool(cfg.shared_albedo and cfg.design_anchors
                    and not (doc.shared_albedo or {}).get("disabled"))

    def _disable_shared(self, doc: RunDoc, reason: str) -> None:
        doc.shared_albedo = {"disabled": True, "error": reason[:300]}
        self.store.log(doc, f"shared albedo disabled for this run: {reason}", level="warning")

    def _consistency_prepare(self, doc: RunDoc) -> None:
        if not self._shared_enabled(doc):
            return
        try:
            shared_albedo.sync(self.store, doc)
        except Exception as exc:  # consistency must never break the run
            self._disable_shared(doc, f"seed sync failed: {exc}")

    def _ingest_view_into_shared(self, doc: RunDoc, view: ViewRecord, *,
                                 conflict_retry: bool = False,
                                 accept_conflict: bool = False) -> dict | None:
        if not self._shared_enabled(doc):
            return None
        try:
            info = shared_albedo.ingest(
                self.store, doc, view,
                commit_if_clean=True, accept_conflict=accept_conflict)
        except Exception as exc:
            self._disable_shared(doc, f"projection failed for {view.name}: {exc}")
            return None
        if info is not None:
            if conflict_retry:
                info["retried"] = True
            view.conflict = info
        return info

    def _ingest_pending_accepted(self, doc: RunDoc) -> None:
        """Ingest accepted views that are not yet reflected in the shared albedo."""
        if not self._shared_enabled(doc):
            return
        meta_views = (doc.shared_albedo or {}).get("views") or []
        for v in doc.views:
            if v.status == ViewStatus.ACCEPTED and v.generated and v.name not in meta_views:
                self._ingest_view_into_shared(doc, v)

    def _can_auto_retry_conflict(self, doc: RunDoc, view: ViewRecord) -> bool:
        cfg = doc.settings.consistency
        if not cfg.auto_retry_conflicts or doc.settings.provider == "web_manual":
            return False
        chain = _provider_chain(doc.settings.provider)
        spec = get_provider_spec(chain[0]) if chain else None
        paid = bool(getattr(spec, "paid", False))
        if paid and not budgets.can_spend(doc, paid=True, cost=cost_per_image()):
            return False
        return True

    def _flag_conflict(self, doc: RunDoc, view: ViewRecord) -> None:
        info = view.conflict or {}
        view.status = ViewStatus.NEEDS_REVIEW
        de = info.get("delta_e")
        thr = info.get("threshold", 0.0)
        view.note = (f"overlap conflict with established albedo "
                     f"(ΔE {de:.1f} > {thr:.0f}) — accept or retry"
                     if de is not None else "overlap conflict — review")
        self.store.log(doc, f"view {view.name}: {view.note}", level="warning")

    def _settle_view_consistency(self, doc: RunDoc, view: ViewRecord) -> None:
        """Auto-retry once on overlap conflict, otherwise flag for review."""
        info = view.conflict or {}
        if not info.get("conflict"):
            return
        if not info.get("retried") and self._can_auto_retry_conflict(doc, view):
            view.conflict = {**info, "retried": True}
            self.store.log(
                doc,
                f"overlap conflict on {view.name} (ΔE {info.get('delta_e')} > "
                f"{info.get('threshold')}) — auto-retrying once with the established albedo",
                level="warning")
            self._gen_view(doc, view, role="view", conflict_retry=True)
            info = view.conflict or {}
            if not info.get("conflict") and view.status == ViewStatus.ACCEPTED:
                return
        if info.get("conflict") and view.status == ViewStatus.ACCEPTED:
            self._flag_conflict(doc, view)

    def _visible_faces(self, view_name: str) -> np.ndarray:
        if view_name not in self._faces_cache:
            self._faces_cache[view_name] = shared_albedo.visible_faces(self.dir, view_name)
        return self._faces_cache[view_name]

    # ---- view ordering --------------------------------------------------- #
    def _choose_next_view(self, doc: RunDoc, pending: list[ViewRecord]) -> ViewRecord:
        if len(pending) == 1:
            return pending[0]
        if not self._shared_enabled(doc):
            accepted = [v for v in doc.views if v.status == ViewStatus.ACCEPTED]
            if not accepted:
                return pending[0]
            acc_masks = [self._small_mask(v.name) for v in accepted]
            best, best_score = pending[0], -1.0
            for cand in pending:
                m = self._small_mask(cand.name)
                score = max(self._iou(m, am) for am in acc_masks)
                if score > best_score:
                    best, best_score = cand, score
            return best
        # 1) seeded anchor views first (they carry a design panel), in sheet order
        anchors = shared_albedo.anchor_views(doc, self.dir)
        anchor_rank = {n: i for i, n in enumerate(anchors)}
        anchor_pending = [v for v in pending if v.name in anchor_rank]
        if anchor_pending:
            return min(anchor_pending, key=lambda v: (anchor_rank[v.name], v.index))
        # 2) then the view whose visible 3D surface is best covered already
        #    (real face visibility, never silhouette IoU — front/back confusion)
        covered: set[int] = set()
        for name in anchors:
            faces = self._visible_faces(name)
            if len(faces):
                covered.update(int(x) for x in faces)
        for v in doc.views:
            if v.status == ViewStatus.ACCEPTED and v.generated:
                faces = self._visible_faces(v.name)
                if len(faces):
                    covered.update(int(x) for x in faces)
        covered_arr = np.fromiter(sorted(covered), dtype=np.int64) if covered else np.zeros(0, np.int64)
        best, best_key = pending[0], (-1.0, -pending[0].index)
        for cand in pending:
            faces = self._visible_faces(cand.name)
            if len(faces) and len(covered_arr):
                overlap = float(np.isin(faces, covered_arr).sum()) / max(1, len(faces))
            else:
                acc_masks = [self._small_mask(v.name) for v in doc.views
                             if v.status == ViewStatus.ACCEPTED]
                m = self._small_mask(cand.name)
                overlap = max((self._iou(m, am) for am in acc_masks), default=0.0)
            key = (round(overlap, 6), -cand.index)
            if key > best_key:
                best, best_key = cand, key
        return best

    def _best_overlap(self, doc: RunDoc, view: ViewRecord) -> ViewRecord | None:
        accepted = [v for v in doc.views
                    if v.status == ViewStatus.ACCEPTED and v.name != view.name and v.generated]
        if not accepted:
            return None
        m = self._small_mask(view.name)
        best, best_iou = accepted[0], -1.0
        for acc in accepted:
            iou = self._iou(m, self._small_mask(acc.name))
            if iou > best_iou:
                best, best_iou = acc, iou
        return best

    def _gen_view(self, doc: RunDoc, view: ViewRecord, *, role: str,
                  conflict_retry: bool = False) -> str:
        art = prompts.read_art_direction(self.dir, doc.art_direction_path)
        cfg = doc.settings.consistency
        shared_on = self._shared_enabled(doc)
        overlap = None if shared_on else self._best_overlap(doc, view)

        # Look reference: the matching design panel for anchor views (a whole
        # multi-panel sheet biases toward redrawing a collage); otherwise the
        # shared-albedo render carries the look.
        style_ref: Path | None = None
        style_is_panel = False
        try:
            if cfg.design_anchors:
                style_ref = shared_albedo.panel_for_view(doc, self.dir, view.name)
                style_is_panel = style_ref is not None
        except Exception:
            style_ref = None
        if style_ref is None and not cfg.design_anchors and doc.style_sheet \
                and (self.dir / doc.style_sheet).exists():
            # legacy mode: crop the matching panel from the old multi-view sheet
            style_path = self.dir / doc.style_sheet
            crop = prompts.style_panel_crop(
                style_path,
                self.dir / "view_packets" / view.name / "style_ref.png",
                view.index, len(doc.views),
            )
            style_ref = crop or style_path
            style_is_panel = crop is not None

        # Current shared-albedo re-render from this camera (preserve painted
        # surfaces; flat grey = still blank)
        albedo_ref: Path | None = None
        if shared_on:
            try:
                cond = shared_albedo.condition_for_view(self.store, doc, view.name)
            except Exception as exc:
                self._disable_shared(doc, f"condition render failed: {exc}")
                cond = None
                shared_on = False
                overlap = self._best_overlap(doc, view)
            if cond is not None:
                albedo_ref = self.dir / cond["path"]
        if style_ref is None and albedo_ref is None and doc.style_sheet \
                and (self.dir / doc.style_sheet).exists():
            # last-resort look reference: the primary design sheet itself
            style_ref = self.dir / doc.style_sheet
            style_is_panel = False

        # Procedural curvature/cavity wear guide
        curv_ref: Path | None = None
        if cfg.curvature_guides:
            cp = self.dir / "view_packets" / view.name / "curvature.png"
            if cp.exists():
                curv_ref = cp

        prompt = prompts.view_prompt(
            art, view.name,
            overlap_view=overlap.name if overlap else None,
            has_style_ref=style_ref is not None,
            has_albedo_ref=albedo_ref is not None,
            has_curvature_ref=curv_ref is not None,
            conflict_retry=conflict_retry,
            style_is_panel=style_is_panel,
        )
        # The clay render comes FIRST: it is the authoritative geometry guide.
        refs: list[Path] = []
        clay = self.dir / "view_packets" / view.name / "clay.png"
        if clay.exists():
            refs.append(clay)
        elif style_ref is not None:
            refs.append(style_ref)
        if clay.exists() and style_ref is not None:
            refs.append(style_ref)
        if albedo_ref is not None:
            refs.append(albedo_ref)
        if curv_ref is not None:
            refs.append(curv_ref)
        if overlap and overlap.generated:
            refs.append(self.dir / overlap.generated)
        if doc.refs:
            refs.append(self.dir / doc.refs[0])

        meta = {"kind": "view", "view": view.name, "run_root": str(self.dir),
                "run_id": self.run_id, "role": role,
                "clay": str(clay),
                "material_id": str(self.dir / "view_packets" / view.name / "material_id.png"),
                "materials": self._material_names(),
                "palette": self._material_palette()}
        view.status = ViewStatus.GENERATING
        self.store.log(doc, f"Requesting view '{view.name}' ({role}) from "
                            f"{doc.settings.provider}…")
        outcome = self._generate_image(doc, kind="view", view_name=view.name,
                                       prompt=prompt, refs=refs, meta=meta,
                                       view=view)
        if outcome["status"] == "pending":
            view.status = ViewStatus.PENDING
            view.note = f"manual web job pending: {outcome.get('job_dir', '')}"
            return outcome["message"]
        if outcome["status"] == "failed":
            view.status = ViewStatus.FAILED
            view.error = outcome["message"]
            raise ProviderError(f"view {view.name}: {outcome['message']}",
                                provider=doc.settings.provider)
        view.generated = outcome["path"]
        view.version = outcome["version"]
        view.provider = outcome["provider"]
        view.seed = doc.settings.seed
        view.cost_usd += outcome.get("cost", 0.0)
        view.job_key = outcome.get("key")
        view.error = None
        view.conflict = None
        view.updated_at = _now()
        self._register(doc, view)
        if view.status == ViewStatus.ACCEPTED:
            self._ingest_view_into_shared(doc, view, conflict_retry=conflict_retry)
        return (f"view {view.name}: {view.registration.decision if view.registration else 'generated'}"
                f" (IoU {view.registration.iou:.3f})") if view.registration \
            else f"view {view.name} generated"

    def _register(self, doc: RunDoc, view: ViewRecord) -> RegistrationResult:
        mask = self.dir / "view_packets" / view.name / "mask.png"
        overlay = self.dir / "view_packets" / view.name / "registration_overlay.png"
        reg = register_view(self.dir / view.generated, mask, overlay_path=overlay,
                            view_name=view.name)
        reg.overlay = rel_to(self.dir, overlay)
        view.registration = reg

        auto = doc.settings.auto_approve
        if reg.decision == "accept" or (auto and reg.decision == "needs_review"):
            view.status = ViewStatus.ACCEPTED
            if auto and reg.decision == "needs_review":
                view.note = "auto-approved after review band"
        elif reg.decision == "needs_review":
            view.status = ViewStatus.NEEDS_REVIEW
        else:
            view.status = ViewStatus.REJECTED

        # Keep registration output next to the iteration image for a
        # self-contained gallery folder (image + prompt + refs + overlay).
        try:
            import shutil as _shutil

            out_dir = (self.dir / view.generated).parent
            if out_dir.is_dir():
                (out_dir / "registration.json").write_text(
                    json.dumps(reg.model_dump(mode="json"), indent=2, default=str),
                    encoding="utf-8")
                if overlay.exists():
                    _shutil.copy2(overlay, out_dir / "registration_overlay.png")
        except OSError:
            pass
        view.updated_at = _now()
        self.store.log(doc, f"registration {view.name}: {reg.decision} (IoU {reg.iou:.3f})",
                       level="info" if reg.decision != "reject" else "warning")
        return reg

    # ---- PBR ------------------------------------------------------------- #
    def _pbr_unit(self, doc: RunDoc) -> str:
        processed: list[str] = []
        failed: list[str] = []
        while True:
            target = next((v for v in doc.views
                           if v.status == ViewStatus.ACCEPTED and v.generated and not v.pbr
                           and not (v.note or "").startswith("pbr_failed")), None)
            if target is None:
                break
            if doc.settings.pbr_provider in {PBRProviderName.FAL, PBRProviderName.IMAGE}:
                budgets.check(doc, paid=True)
            self.store.log(doc, f"Computing PBR for {target.name} via "
                                f"{doc.settings.pbr_provider.value}…")
            try:
                rec = run_pbr_for_view(self.store, doc, target)
            except (ProviderError, ValidationError) as exc:
                # per-channel fallback already applied inside pbr_stage; only a
                # total failure lands here — keep the run alive and skip ahead
                self.store.add_error(doc, stage=f"pbr:{target.name}", message=str(exc.message),
                                     provider=doc.settings.pbr_provider.value,
                                     fallback="derived-unavailable")
                target.note = "pbr_failed"
                failed.append(target.name)
                continue
            processed.append(target.name)
            note = " (fallback used)" if rec.fallback_used else ""
            self.store.log(doc, f"PBR for {target.name} done via {rec.provider}{note}")

        done = sum(1 for v in doc.views if v.pbr)
        if failed and doc.settings.pbr_provider in {PBRProviderName.FAL, PBRProviderName.IMAGE}:
            # Do not batch through paid failures blindly; let the user inspect.
            return (f"PBR done for {done} view(s); failed: {', '.join(failed)} — "
                    "check errors, then next to continue")
        doc.state = RunState.PBR_REVIEW
        pending = [v.name for v in doc.views
                   if v.status == ViewStatus.ACCEPTED and v.pbr and not v.pbr.accepted]
        msg = (f"PBR complete for {done} view(s)"
               + (f" (fallbacks/failed: {', '.join(failed)})" if failed else "")
               + (" — review PBR maps (accept/reject), then Next bakes"
                  if pending else " — maps accepted automatically — Next bakes (free)"))
        self.store.log(doc, msg)
        return msg

    # ---- PBR acceptance --------------------------------------------------- #
    def _pbr_review_unit(self, doc: RunDoc) -> str:
        pending = [v.name for v in doc.views
                   if v.status == ViewStatus.ACCEPTED and v.pbr and not v.pbr.accepted]
        if pending:
            return (f"PBR maps awaiting review: {', '.join(pending)} — accept/reject them "
                    "(or Accept all PBR), then Next bakes")
        done = sum(1 for v in doc.views if v.status == ViewStatus.ACCEPTED and v.pbr)
        doc.state = RunState.BAKE
        msg = f"PBR accepted for {done} view(s) — ready to bake (free)"
        self.store.log(doc, msg)
        return msg

    def _pbr_target(self, doc: RunDoc, view: str | None) -> ViewRecord:
        if not view:
            raise ValidationError("a view name is required")
        rec = doc.view(view)
        if rec is None:
            raise ValidationError(f"unknown view: {view}")
        if rec.pbr is None:
            raise ValidationError(f"view {view} has no PBR maps")
        return rec

    def _accept_pbr(self, doc: RunDoc, view: str | None, note: str | None) -> str:
        rec = self._pbr_target(doc, view)
        rec.pbr.accepted = True
        rec.pbr.review_note = note or "accepted by operator"
        self.store.log(doc, f"PBR accepted for {rec.name}")
        return f"PBR maps for {rec.name} accepted"

    def _reject_pbr(self, doc: RunDoc, view: str | None) -> str:
        rec = self._pbr_target(doc, view)
        # Rejecting cloud maps replaces them with the deterministic derived packet.
        new_rec = run_pbr_for_view(self.store, doc, rec, force=True, provider_override="derived")
        new_rec.accepted = True
        new_rec.review_note = "cloud PBR rejected — using derived maps"
        self.store.log(doc, f"PBR rejected for {rec.name} — derived fallback applied",
                       level="warning")
        return f"PBR maps for {rec.name} rejected — using derived maps"

    def _retry_pbr(self, doc: RunDoc, view: str | None) -> str:
        rec = self._pbr_target(doc, view)
        if doc.settings.pbr_provider in {PBRProviderName.FAL, PBRProviderName.IMAGE}:
            budgets.check(doc, paid=True)
        new_rec = run_pbr_for_view(self.store, doc, rec, force=True)
        if new_rec.accepted:
            return f"PBR recomputed for {rec.name} ({new_rec.provider}) — accepted"
        return f"PBR recomputed for {rec.name} ({new_rec.provider}) — awaiting review"

    def _accept_all_pbr(self, doc: RunDoc) -> str:
        n = 0
        for v in doc.views:
            if v.status == ViewStatus.ACCEPTED and v.pbr and not v.pbr.accepted:
                v.pbr.accepted = True
                v.pbr.review_note = "accepted by operator (accept all)"
                n += 1
        if n:
            self.store.log(doc, f"PBR accepted for {n} view(s) (accept all)")
        return f"accepted PBR maps for {n} view(s)" if n else "no PBR maps awaiting review"

    # ---- coverage -------------------------------------------------------- #
    def _coverage_unit(self, doc: RunDoc) -> str:
        from ..coverage.report import build_coverage_report, save_report, summarize

        if doc.latest_bake is None:
            raise ValidationError("no bake yet")
        report = build_coverage_report(self.store, doc, doc.latest_bake)
        threshold = doc.settings.bake.coverage_accept_threshold
        below = report.observed_frac < threshold
        repairs_made = sum(1 for v in doc.views if v.source == "repair")
        can_repair = (below and report.proposals
                      and repairs_made < doc.settings.bake.max_repair_views)
        if can_repair:
            self._schedule_repairs(doc, report)
            rel = save_report(self.store, report)
            doc.coverage = summarize(report, accepted_extrapolation=False)
            doc.state = RunState.VIEWS
            msg = (f"coverage {report.observed_frac * 100:.1f}% < {threshold * 100:.0f}% — "
                   f"scheduled {min(len(report.proposals), doc.settings.bake.max_repair_views - repairs_made)} "
                   f"repair view(s) (report: {rel})")
            self.store.log(doc, msg, level="warning")
            return msg
        if below:
            report.accepted_extrapolation = True
        rel = save_report(self.store, report)
        doc.coverage = summarize(report, accepted_extrapolation=below)
        doc.state = RunState.PACKAGE
        msg = (f"coverage {report.observed_frac * 100:.1f}% "
               + ("— extrapolation accepted" if below else "OK")
               + f" (report: {rel}) — packaging")
        self.store.log(doc, msg, level="warning" if below else "info")
        return msg

    def _schedule_repairs(self, doc: RunDoc, report: Any) -> None:
        from ..geometry.cameras import add_repair_cameras, load_cameras, save_cameras
        from ..geometry.mesh import Mesh
        from ..geometry.views import render_camera_guides

        cams_path = self.dir / "geometry" / "cameras.json"
        cams = load_cameras(cams_path)
        repairs = [p.model_dump() for p in report.proposals]
        already = {c["name"] for c in cams}
        repairs = [r for r in repairs if r["name"] not in already]
        max_new = doc.settings.bake.max_repair_views - sum(
            1 for v in doc.views if v.source == "repair")
        repairs = repairs[:max(0, max_new)]
        if not repairs:
            return
        new_cams = add_repair_cameras(cams, repairs)
        save_cameras(cams_path, new_cams, doc.settings.clay_resolution)
        mesh = Mesh.load_npz(self.dir / "geometry" / "mesh_packet.npz")
        from ..core.hashing import file_hash

        mesh_hash = file_hash(self.dir / "geometry" / "mesh_packet.npz")
        for cam in new_cams[len(cams):]:
            render_camera_guides(self.dir, mesh, cam,
                                 doc.settings.clay_resolution, mesh_hash)
            doc.views.append(ViewRecord(
                name=cam["name"], index=len(doc.views), source="repair",
                status=ViewStatus.PENDING,
                clay=f"view_packets/{cam['name']}/clay.png",
                packet=f"view_packets/{cam['name']}/view_packet.json",
                created_at=_now(), updated_at=_now(),
            ))

    # ---- package / share -------------------------------------------------- #
    def _do_bake(self, doc: RunDoc) -> str:
        from ..bake import run_bake

        events.append_event(self.dir, "progress", {"stage": "bake", "run_id": self.run_id})
        self.store.log(doc, f"Baking UV atlas at {doc.settings.bake.atlas_size}px (free)…")
        bake = run_bake(self.store, doc)
        doc.bakes.append(bake)
        doc.latest_bake = bake.version
        doc.latest_preview_glb = None
        self.store.clear_stale(doc, ["surface_bake", "geometry_maps", "coverage_repair"])
        doc.state = RunState.COVERAGE
        obs = bake.stats.get("observed_frac", 0)
        msg = f"bake v{bake.version} done ({bake.stats.get('atlas_size')}px, observed {obs * 100:.1f}%)"
        self.store.log(doc, msg)
        return msg

    def _do_package(self, doc: RunDoc) -> str:
        events.append_event(self.dir, "progress", {"stage": "package", "run_id": self.run_id})
        result = packaging.run_package(self.store, doc)
        doc.latest_preview_glb = result.get("preview_glb")
        node = doc.node("package")
        if node:
            node.artifacts = [v for v in result.values() if isinstance(v, str)] + \
                             [p for p in result.get("textures", {}).values()]
        self.store.clear_stale(doc, ["package"])
        doc.state = RunState.SHARE
        msg = f"package ready (manifest, contact sheet, {len(result['textures'])} textures)"
        self.store.log(doc, msg)
        return msg

    def _do_share(self, doc: RunDoc) -> str:
        events.append_event(self.dir, "progress", {"stage": "share", "run_id": self.run_id})
        rel = share_mod.run_share(self.store, doc)
        self.store.clear_stale(doc, ["share"])
        doc.state = RunState.DONE
        msg = f"share bundle exported: {rel}"
        self.store.log(doc, msg)
        return msg

    # ---- review / locks --------------------------------------------------- #
    def _approve_style(self, doc: RunDoc) -> str:
        if doc.state not in {RunState.NEEDS_STYLE_REVIEW, RunState.STYLE_DRAFT}:
            raise StateError(f"cannot approve style in state {doc.state.value!r}")
        doc.style_approved = True
        self.store.clear_stale(doc, ["style_draft"])
        doc.state = RunState.VIEWS
        self.store.log(doc, "style look approved — generating all views")
        return "style look approved — generating all views"

    def _set_lock(self, doc: RunDoc, view: str | None, locked: bool) -> str:
        if not view:
            raise ValidationError("lock requires a view name")
        rec = doc.view(view)
        if rec is None:
            raise ValidationError(f"unknown view: {view}")
        rec.locked = locked
        return f"view {view} {'locked' if locked else 'unlocked'}"

    def _accept_view(self, doc: RunDoc, view: str | None, note: str | None) -> str:
        if not view:
            raise ValidationError("accept_view requires a view name")
        rec = doc.view(view)
        if rec is None:
            raise ValidationError(f"unknown view: {view}")
        if not rec.generated:
            raise ValidationError(f"view {view} has no generated image")
        if rec.status == ViewStatus.GENERATED or rec.registration is None:
            self._register(doc, rec)
        was_conflict = bool(rec.conflict and rec.conflict.get("conflict"))
        rec.status = ViewStatus.ACCEPTED
        rec.note = note or rec.note
        if self._shared_enabled(doc):
            info = self._ingest_view_into_shared(doc, rec, accept_conflict=True)
            if info is not None:
                if was_conflict or (rec.conflict and rec.conflict.get("conflict")):
                    rec.conflict = {**(rec.conflict or info), "conflict": False,
                                    "accepted_conflict": True, "resolved": True}
                    rec.note = note or "accepted despite overlap conflict"
                    self.store.log(doc, f"view {rec.name}: overlap conflict accepted by "
                                        "operator — unknown areas projected into shared albedo")
                else:
                    rec.conflict = info
        self._maybe_advance_views(doc)
        return f"view {view} accepted" + (f" ({note})" if note else "")

    def _reject_view(self, doc: RunDoc, view: str | None, note: str | None) -> str:
        if not view:
            raise ValidationError("reject_view requires a view name")
        rec = doc.view(view)
        if rec is None:
            raise ValidationError(f"unknown view: {view}")
        rec.status = ViewStatus.REJECTED
        rec.conflict = None
        rec.note = note or "rejected by operator"
        self._maybe_advance_views(doc)
        return f"view {view} rejected" + (f" ({note})" if note else "")

    def _maybe_advance_views(self, doc: RunDoc) -> None:
        # Views changed → any existing albedo preview is outdated. Keep the
        # run in VIEWS; Next rebuilds the free Albedo Preview with the updated
        # accepted set (still before PBR map generation).
        if doc.state == RunState.ALBEDO_REVIEW:
            self._clear_albedo_preview(doc)
            doc.state = RunState.VIEWS
        if doc.state != RunState.VIEWS:
            return
        # No automatic transition to PBR: the next Next (VIEWS) bakes the
        # albedo-only preview and pauses in ALBEDO_REVIEW for inspection.

    # ---- web jobs --------------------------------------------------------- #
    def _web_jobs(self, doc: RunDoc) -> str:
        if doc.settings.provider != "web_manual":
            raise StateError("web_jobs only applies to the web_manual provider")
        # ensure the next unit's job folder exists (idempotent)
        if doc.state == RunState.STYLE_DRAFT:
            msg = self._style_unit(doc)
        elif doc.state == RunState.VIEWS:
            msg = self._views_unit(doc)
        elif doc.state == RunState.NEEDS_STYLE_REVIEW:
            msg = "style review pending"
        else:
            msg = f"no manual jobs needed in state {doc.state.value!r}"
        jobs = webjobs.jobs_status(self.store, doc)
        pending = sum(1 for j in jobs if not j.get("has_result"))
        return f"{msg} — {len(jobs)} job folder(s), {pending} awaiting results"

    def _import_web(self, doc: RunDoc) -> str:
        result = webjobs.import_web_results(self.store, doc)
        # style sheet import has no view record — pick it up here
        if not doc.style_sheet:
            for p in sorted(self.dir.glob("generated_views/style*/**/image.*")):
                doc.style_sheet = rel_to(self.dir, p)
                break
        msg = result["message"]
        if result["imported"]:
            msg += ": " + ", ".join(result["imported"])
        self.store.log(doc, msg)
        return msg

    # ---- settings / art direction ---------------------------------------- #
    def _has_style_outputs(self, doc: RunDoc) -> bool:
        return bool(
            doc.style_sheet
            or any(v.generated or v.registration or v.pbr for v in doc.views)
            or doc.bakes
            or doc.coverage
            or doc.share
        )

    def _invalidate_from_style(self, doc: RunDoc, reason: str) -> list[str]:
        """Reset the run to the style-sheet step after a prompt/provider change.

        The style look sheet and everything generated from it (views,
        registration, PBR, current coverage/share) no longer match the new
        input, so Next must regenerate the style sheet first — never skip
        straight to view generation with the old look reference.
        """
        from ..core.state_machine import NODE_IDS

        start = NODE_IDS.index("style_draft")
        invalidated = list(NODE_IDS[start:])
        doc.style_sheet = None
        doc.design_sheets = []
        doc.style_approved = False
        doc.shared_albedo = None
        doc.design_palette = []
        now = _now()
        for v in doc.views:
            v.generated = None
            v.registration = None
            v.pbr = None
            v.status = ViewStatus.PENDING
            v.error = None
            v.note = reason
            v.job_key = None
            v.provider = None
            v.locked = False
            v.conflict = None
            v.updated_at = now
        doc.latest_bake = None
        doc.latest_preview_glb = None
        doc.albedo_preview = None
        doc.coverage = None
        doc.share = None
        doc.stale_nodes = []
        try:
            shared_albedo.reset_outputs(self.dir)
        except OSError:
            pass
        doc.state = RunState.STYLE_DRAFT
        self.store.log(
            doc,
            f"{reason} — style look sheet invalidated; regenerate it before views "
            f"({len(doc.views)} view(s) reset to pending)",
        )
        return invalidated

    def put_art_direction(self, text: str) -> dict[str, Any]:
        doc = self.store.load()
        art_path = self.dir / doc.art_direction_path
        old_text = art_path.read_text(encoding="utf-8") if art_path.exists() else ""
        art_path.write_text(text, encoding="utf-8")
        invalidated: list[str] = []
        if text != old_text and self._has_style_outputs(doc):
            invalidated = self._invalidate_from_style(doc, "art direction changed")
        self._finalize(doc)
        return {"stale_nodes": invalidated, "state": doc.state.value,
                "next_action": doc.next_action}

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        doc = self.store.load()
        changed: list[str] = []
        stale: list[str] = []
        if "provider" in payload and payload["provider"] is not None:
            new = _image_provider_name(payload["provider"])
            if new != doc.settings.provider:
                doc.settings.provider = new
                changed.append("provider")
                if self._has_style_outputs(doc):
                    stale = self._invalidate_from_style(doc, "image provider changed")
        if "view_names" in payload and payload["view_names"] is not None:
            from ..geometry.cameras import normalize_views, resolve_views

            new_names = normalize_views(list(payload["view_names"]))
            current = resolve_views(doc.settings.view_names or None, doc.settings.views)
            if new_names != current:
                self._apply_view_selection(doc, new_names)
                changed.append("view_names")
        pbr_invalidate = False
        if "pbr_provider" in payload and payload["pbr_provider"] is not None:
            new_pbr = PBRProviderName(payload["pbr_provider"])
            if new_pbr != doc.settings.pbr_provider:
                doc.settings.pbr_provider = new_pbr
                changed.append("pbr_provider")
                pbr_invalidate = True
        if "pbr_maps" in payload and payload["pbr_maps"] is not None:
            from ..core.schemas import PBR_MAP_KEYS

            raw_maps = [str(m).strip().lower() for m in payload["pbr_maps"]]
            unknown = [m for m in raw_maps if m not in PBR_MAP_KEYS]
            if unknown:
                raise ValidationError(
                    f"unknown PBR map(s): {', '.join(unknown)} (choose from {', '.join(PBR_MAP_KEYS)})")
            normalized = [m for m in PBR_MAP_KEYS if m in raw_maps]
            if not normalized:
                raise ValidationError("select at least one PBR map to generate")
            if normalized != doc.settings.pbr_maps:
                doc.settings.pbr_maps = normalized
                changed.append("pbr_maps")
                pbr_invalidate = True
        if pbr_invalidate and any(v.pbr for v in doc.views):
            # Invalidate cached PBR packets so the new provider/map selection is
            # actually used on the next PBR pass (otherwise views keep old packets).
            for v in doc.views:
                v.pbr = None
            if doc.state in {RunState.PBR, RunState.PBR_REVIEW, RunState.BAKE,
                             RunState.COVERAGE, RunState.PACKAGE, RunState.SHARE,
                             RunState.DONE, RunState.VIEWS}:
                doc.state = RunState.PBR
            changed.append("pbr_recompute")
        if payload.get("seed") is not None:
            doc.settings.seed = int(payload["seed"])
            changed.append("seed")
        if payload.get("max_paid_calls") is not None:
            new_max = int(payload["max_paid_calls"])
            if new_max < doc.budget.paid_calls:
                raise ValidationError(
                    f"max_paid_calls ({new_max}) cannot be lower than calls already used "
                    f"({doc.budget.paid_calls})")
            if new_max != doc.budget.max_paid_calls:
                doc.budget.max_paid_calls = new_max
                changed.append("max_paid_calls")
        if payload.get("bake"):
            from ..core.schemas import BakeSettings

            current = doc.settings.bake.model_dump(mode="json")
            bake_payload = dict(payload["bake"])
            if isinstance(bake_payload.get("remap"), dict):
                bake_payload["remap"] = {
                    **current.get("remap", {}), **bake_payload["remap"],
                }
            merged = {**current, **bake_payload}
            doc.settings.bake = BakeSettings.model_validate(merged)
            changed.append("bake")
            if doc.latest_bake is not None:
                stale = sorted(set(stale) | set(
                    self.store.mark_stale(doc, ["surface_bake"])))
        self._finalize(doc)
        return {"changed": changed, "stale_nodes": stale,
                "settings": doc.settings.model_dump(mode="json"),
                "next_action": doc.next_action}

    def _apply_view_selection(self, doc: RunDoc, names: list[str]) -> None:
        """Store an explicit view selection; clear prepared data if geometry exists."""
        import shutil

        cleared = False
        for sub in ("geometry", "view_packets", "generated_views", "pbr_packets",
                    "bake", "package", "share", "coverage", "preview", "previews",
                    "shared_albedo", "design"):
            target = self.dir / sub
            if target.exists():
                cleared = True
            shutil.rmtree(target, ignore_errors=True)
        doc.settings.view_names = list(names)
        doc.settings.views = len(names)
        doc.views = [
            ViewRecord(name=vn, index=i, created_at=_now(), updated_at=_now())
            for i, vn in enumerate(names)
        ]
        if cleared:
            doc.state = RunState.INTAKE
            doc.style_sheet = None
            doc.design_sheets = []
            doc.style_approved = False
            doc.bakes = []
            doc.latest_bake = None
            doc.latest_preview_glb = None
            doc.albedo_preview = None
            doc.shared_albedo = None
            doc.design_palette = []
            doc.coverage = None
            doc.share = None
            doc.errors = []
            doc.stale_nodes = []
            self.store.log(doc, f"view selection changed to {len(names)} views "
                                f"({', '.join(names)}) — geometry and downstream outputs cleared; "
                                "back to intake")
        else:
            self.store.log(doc, f"view selection set to {len(names)} views ({', '.join(names)})")

    def replace_mesh(self, rel_mesh_path: str) -> dict[str, Any]:
        """Swap the run's mesh and clear every downstream output (back to intake)."""
        import shutil

        doc = self.store.load()
        src = safe_join(self.dir, rel_mesh_path)
        if not src.is_file():
            raise ValidationError(f"mesh file missing: {rel_mesh_path}")
        if src.suffix.lower() not in {".obj", ".fbx", ".glb", ".gltf", ".stl", ".ply",
                                      ".usd", ".usda", ".usdc", ".usdz"}:
            raise ValidationError(
                "mesh must be .obj, .fbx, .glb, .gltf, .stl, .ply or .usd/.usda/.usdc/.usdz")
        prev_name = doc.asset.name
        for sub in ("geometry", "view_packets", "generated_views", "pbr_packets",
                    "bake", "package", "share", "coverage", "preview", "previews",
                    "shared_albedo", "design"):
            shutil.rmtree(self.dir / sub, ignore_errors=True)
        inputs = self.dir / "inputs"
        if inputs.is_dir():
            for p in inputs.glob("*_converted.*"):
                try:
                    p.unlink()
                except OSError:
                    pass
        doc.asset = _asset_info(prev_name, src, self.dir)
        doc.asset.name = prev_name or doc.asset.name
        doc.state = RunState.INTAKE
        doc.style_sheet = None
        doc.design_sheets = []
        doc.style_approved = False
        doc.bakes = []
        doc.latest_bake = None
        doc.latest_preview_glb = None
        doc.albedo_preview = None
        doc.shared_albedo = None
        doc.design_palette = []
        doc.coverage = None
        doc.share = None
        doc.errors = []
        doc.stale_nodes = []
        for v in doc.views:
            v.generated = None
            v.registration = None
            v.pbr = None
            v.status = ViewStatus.PENDING
            v.error = None
            v.note = "mesh replaced"
            v.version = 0
            v.generated = None
            v.provider = None
            v.cost_usd = 0.0
            v.job_key = None
            v.conflict = None
            v.updated_at = _now()
        self.store.log(doc, f"mesh replaced with {rel_mesh_path} — all downstream output "
                            "(geometry, views, PBR, bakes, package, share) cleared; back to intake")
        self._finalize(doc)
        return {"message": "mesh replaced — downstream stages marked stale/cleared",
                "state": doc.state.value, "mesh_path": doc.asset.mesh_path}

    # ---- retry ------------------------------------------------------------ #
    def _retry(self, doc: RunDoc, *, view: str | None = None, note: str | None = None) -> str:
        if view:
            rec = doc.view(view)
            if rec is None:
                raise ValidationError(f"unknown view: {view}")
            if rec.locked:
                raise StateError(f"view {view} is locked — unlock before retrying")
            rec.generated = None
            rec.registration = None
            rec.pbr = None
            rec.status = ViewStatus.PENDING
            rec.error = None
            rec.conflict = None
            rec.note = note or "retry requested"
            rec.updated_at = _now()
            self.store.mark_stale(doc, ["surface_bake"])
            self._clear_albedo_preview(doc)
            if doc.state in {RunState.PBR, RunState.PBR_REVIEW, RunState.BAKE,
                             RunState.COVERAGE, RunState.PACKAGE, RunState.SHARE,
                             RunState.DONE, RunState.ALBEDO_REVIEW}:
                doc.state = RunState.VIEWS
            self._consistency_prepare(doc)
            self.store.log(doc, f"retrying view {view}"
                                + (f": {note}" if note else "") + "…")
            # Retry regenerates the view immediately (one image call) so the
            # operator sees progress right away instead of a silent queue.
            msg = self._gen_view(doc, rec, role="view")
            if rec.status == ViewStatus.ACCEPTED and rec.conflict and rec.conflict.get("conflict"):
                self._settle_view_consistency(doc, rec)
            return f"view {view} retried: {msg}"

        # global retry: failed views first
        failed = [v for v in doc.views if v.status == ViewStatus.FAILED]
        for rec in failed:
            if not rec.locked:
                rec.generated = None
                rec.registration = None
                rec.pbr = None
                rec.status = ViewStatus.PENDING
                rec.error = None
        if failed:
            self._clear_albedo_preview(doc)
            if doc.state in {RunState.PBR, RunState.PBR_REVIEW, RunState.BAKE,
                             RunState.COVERAGE, RunState.PACKAGE, RunState.SHARE,
                             RunState.DONE, RunState.ALBEDO_REVIEW}:
                doc.state = RunState.VIEWS
            self.store.log(doc, f"retry: reset {len(failed)} failed view(s)")
            return f"reset {len(failed)} failed view(s) — run next"

        if doc.stale_nodes:
            earliest = min(doc.stale_nodes, key=NODE_IDS.index)
            state_for = {
                "style_draft": RunState.STYLE_DRAFT,
                "sequential_views": RunState.VIEWS,
                "registration": RunState.VIEWS,
                "albedo_preview": RunState.VIEWS,
                "pbr": RunState.PBR,
                "pbr_acceptance": RunState.PBR_REVIEW,
                "surface_bake": RunState.BAKE,
                "coverage_repair": RunState.COVERAGE,
                "package": RunState.PACKAGE,
                "share": RunState.SHARE,
            }
            target = state_for.get(earliest, RunState.STYLE_DRAFT)
            if earliest == "style_draft" and (doc.style_sheet or any(v.generated for v in doc.views)):
                # force fresh style work: clear outputs that depend on art direction
                node = doc.node("style_draft")
                if node:
                    node.params["nonce"] = int(_now().replace("-", "").replace(":", "").replace("T", "")[:14])
                doc.style_sheet = None
                doc.design_sheets = []
                doc.shared_albedo = None
                doc.design_palette = []
                try:
                    shared_albedo.reset_outputs(self.dir)
                except OSError:
                    pass
            doc.stale_nodes = []
            doc.state = target
            self.store.log(doc, f"retry: re-running from {earliest} ({target.value})")
            return f"re-running from {earliest} — run next"

        if doc.state == RunState.FAILED:
            doc.state = self._resume_state(doc)
            self.store.log(doc, f"retry: resuming at {doc.state.value}")
            return f"resuming at {doc.state.value} — run next"

        raise StateError("nothing to retry")

    def _retry_all_views(self, doc: RunDoc) -> str:
        """Reset every unlocked view and regenerate the whole set in one action."""
        count = 0
        skipped = 0
        for rec in doc.views:
            if rec.locked:
                skipped += 1
                continue
            rec.generated = None
            rec.registration = None
            rec.pbr = None
            rec.status = ViewStatus.PENDING
            rec.error = None
            rec.conflict = None
            rec.note = "retry all requested"
            rec.updated_at = _now()
            count += 1
        self.store.mark_stale(doc, ["surface_bake"])
        self._clear_albedo_preview(doc)
        doc.state = RunState.VIEWS
        self.store.log(doc, f"retry all: reset {count} view(s)"
                            + (f" ({skipped} locked skipped)" if skipped else ""))
        if count == 0:
            raise ValidationError("all views are locked — unlock one before retrying")
        msg = self._views_unit(doc)
        return f"retry all ({count} views): {msg}"

    @staticmethod
    def _resume_state(doc: RunDoc) -> RunState:
        if any(v.status == ViewStatus.ACCEPTED and not v.pbr for v in doc.views):
            return RunState.ALBEDO_REVIEW if doc.albedo_preview else RunState.VIEWS
        if any(v.status == ViewStatus.ACCEPTED and v.pbr and not v.pbr.accepted
               for v in doc.views):
            return RunState.PBR_REVIEW
        drafts = _draft_names(doc)
        if drafts and all(
            doc.view(n) is not None
            and doc.view(n).status in {ViewStatus.ACCEPTED, ViewStatus.REJECTED}
            for n in drafts
        ):
            return RunState.VIEWS if doc.style_approved else RunState.NEEDS_STYLE_REVIEW
        geo = doc.node("geometry_prep")
        if geo and geo.status.value == "done":
            return RunState.STYLE_DRAFT
        return RunState.PREPARE

    # ---- image generation core (idempotency) ------------------------------ #
    def _generate_image(self, doc: RunDoc, *, kind: str, view_name: str, prompt: str,
                        refs: list[Path], meta: dict[str, Any],
                        view: ViewRecord | None = None) -> dict[str, Any]:
        """Run (or reuse) one image job.  Content-hash keyed: no duplicates."""
        run_root = self.dir
        nonce = 0
        if view is not None:
            version = view.version + 1
        elif kind == "style_sheet":
            node = doc.node("style_draft")
            key_name = view_name or "primary"
            if key_name == "primary":
                version = int(node.params.get("sheet_version", 0) if node else 0) + 1
            else:
                # Only bump the secondary sheet's version on an explicit
                # regeneration (doc.style_sheet already set); crash recovery
                # with style_sheet=None must reuse cached jobs.
                versions = (node.params.get("sheet_versions") or {}) if node else {}
                # Crash recovery (style_sheet=None but design_sheets still
                # recorded) must reuse cached jobs; explicit regeneration
                # bumps the version.
                fresh_gen = bool(doc.style_sheet) or not any(
                    s.get("path") for s in (doc.design_sheets or []))
                version = (int(versions.get(key_name, 0)) + 1) if fresh_gen else 1
            nonce = int(node.params.get("nonce", 0)) if node else 0
        else:
            version = 1

        chain = _provider_chain(doc.settings.provider)
        spec = get_provider_spec(chain[0]) if chain else None
        max_refs = int(spec.max_refs) if spec is not None else 0
        if max_refs > 0 and refs and len(refs) > max_refs:
            from .ref_fit import fit_refs_for_provider

            refs, prompt = fit_refs_for_provider(
                kind=kind, view=view_name, prompt=prompt, refs=refs,
                max_refs=max_refs, run_root=run_root,
            )

        ref_hashes = []
        for r in refs:
            try:
                ref_hashes.append(file_hash(r))
            except OSError:
                ref_hashes.append(str(r))

        key = content_hash({
            "kind": kind, "view": view_name, "prompt": prompt, "refs": ref_hashes,
            "seed": doc.settings.seed, "aspect": doc.settings.gen_aspect,
            "image_size": doc.settings.gen_image_size, "version": version,
            "nonce": nonce, "chain": chain,
        })
        job_path = run_root / "jobs" / f"{key}.json"
        if job_path.exists():
            try:
                rec = json.loads(job_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                rec = None
            if rec and rec.get("status") == "done" and rec.get("outputs"):
                return {"status": "done", "path": rec["outputs"][0],
                        "version": rec.get("version", version),
                        "provider": rec.get("provider", ""),
                        "cost": rec.get("cost_usd", 0.0), "key": key,
                        "message": f"cached job reused ({key[:8]})"}
            if rec and rec.get("status") == "pending":
                # manual web job — check whether the operator imported it
                imported = self._try_finish_pending(doc, rec, view, kind, version)
                if imported:
                    return imported
                # A pending web_manual job created as a fallback must not block
                # a retry once the configured primary provider is usable again
                # (e.g. an earlier provider error was fixed or a key was added).
                retry_primary = False
                if rec.get("provider") == "web_manual" and chain and chain[0] != "web_manual":
                    try:
                        primary = (self._image_override if self._image_override is not None
                                   else get_image_provider(chain[0]))
                        retry_primary = bool(primary.available())
                    except Exception:
                        retry_primary = False
                if not retry_primary:
                    return {"status": "pending", "job_dir": rec.get("outputs", [""])[0],
                            "key": key,
                            "message": (f"waiting for manual web job "
                                        f"{rec.get('outputs', [''])[0]} — save result.png "
                                        "then run import-web (no paid calls)")}

        last_error = ""
        # one key everywhere: controller job record, job folder and importer
        # must agree, otherwise imports never close the pending record
        meta = {**meta, "key": key, "version": version,
                "kind": kind, "view": view_name}
        for attempt, provider_name in enumerate(chain):
            try:
                provider = (self._image_override if (self._image_override is not None
                                                     and provider_name == chain[0])
                            else get_image_provider(provider_name))
                if not provider.available():
                    from ..providers.catalog import unavailable_message

                    raise ProviderError(unavailable_message(provider_name), provider=provider_name)
                paid = bool(getattr(provider, "paid", False))
                estimator = getattr(provider, "estimate_cost", None)
                cost = (float(estimator()) if callable(estimator) else cost_per_image()) if paid else 0.0
                budgets.check(doc, paid=paid, cost=cost)
                req = ImageRequest(
                    prompt=prompt, refs=refs, seed=doc.settings.seed,
                    aspect=doc.settings.gen_aspect, image_size=doc.settings.gen_image_size,
                    kind=kind, view=view_name, meta=meta,
                )
                result = provider.generate(req)
            except ProviderError as exc:
                last_error = exc.message
                fallback = chain[attempt + 1] if attempt + 1 < len(chain) else ""
                self.store.add_error(doc, stage=f"image:{kind}:{view_name or 'style'}",
                                     message=exc.message, provider=provider_name,
                                     fallback=fallback)
                if fallback:
                    continue
                return {"status": "failed", "message": last_error, "key": key}
            except BudgetExceeded as exc:  # type: ignore[name-defined]
                return {"status": "failed", "message": str(exc), "key": key}
            return self._store_image_job(doc, result, key, kind, view_name, version,
                                         provider_name, job_path, attempt, chain,
                                         prompt=prompt, refs=refs)

        return {"status": "failed", "message": last_error, "key": key}

    def _store_image_job(self, doc: RunDoc, result: ImageResult, key: str, kind: str,
                         view_name: str, version: int, provider_name: str,
                         job_path: Path, attempt: int, chain: list[str], *,
                         prompt: str = "", refs: list[Path] | None = None) -> dict[str, Any]:
        from ..core.workspace import atomic_write_json as _write_json
        run_root = self.dir
        if result.pending:
            rec = {
                "key": key, "kind": kind, "provider": provider_name, "status": "pending",
                "outputs": [result.job_dir or ""], "provenance": result.provenance,
                "cost_usd": 0.0, "paid": False, "at": _now(),
                "version": version, "view": view_name,
            }
            job_path.parent.mkdir(parents=True, exist_ok=True)
            job_path.write_text(json.dumps(rec, indent=2, default=str), encoding="utf-8")
            return {"status": "pending", "job_dir": rec["outputs"][0], "key": key,
                    "message": (f"manual web job created: {rec['outputs'][0]} — "
                                "no paid API call was made")}

        out_dir = run_root / "generated_views" / (view_name or "style") / f"v{version}"
        out_dir.mkdir(parents=True, exist_ok=True)
        # If this job previously fell back to a pending manual web job, mark
        # that manual job superseded once the API provider succeeds.
        prev_manual_dir = ""
        if job_path.exists():
            try:
                prev = json.loads(job_path.read_text(encoding="utf-8"))
                if prev.get("status") == "pending" and prev.get("provider") == "web_manual":
                    prev_manual_dir = str((prev.get("outputs") or [""])[0] or "")
            except (OSError, json.JSONDecodeError):
                prev_manual_dir = ""
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(
            result.mime, ".png")
        img_path = out_dir / f"image{ext}"
        img_path.write_bytes(result.data)
        rel = rel_to(run_root, img_path)
        prov = dict(result.provenance)
        if attempt > 0:
            prov["fallback_from"] = chain[:attempt + 1]
        (out_dir / "provenance.json").write_text(
            json.dumps(prov, indent=2, default=str), encoding="utf-8")
        # Self-describing iteration folder: exact prompt + reference manifest.
        if prompt:
            (out_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
        ref_list = []
        for rp in refs or []:
            try:
                rel_rp = rel_to(run_root, Path(rp))
            except Exception:
                rel_rp = str(rp)
            ref_list.append(rel_rp)
        _write_json(out_dir / "refs.json", {"refs": ref_list})

        rec = {
            "key": key, "kind": kind, "provider": prov.get("provider", provider_name),
            "model": prov.get("model"), "status": "done", "outputs": [rel],
            "provenance": prov, "cost_usd": result.cost_usd, "paid": result.paid,
            "at": _now(), "version": version, "view": view_name,
        }
        job_path.parent.mkdir(parents=True, exist_ok=True)
        job_path.write_text(json.dumps(rec, indent=2, default=str), encoding="utf-8")
        if prev_manual_dir:
            meta_path = self.dir / prev_manual_dir / "job.json"
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if meta.get("status") == "pending":
                    meta["status"] = "superseded"
                    meta["superseded_at"] = _now()
                    meta["superseded_by"] = rec["provider"]
                    atomic_write_json(meta_path, meta)
            except (OSError, json.JSONDecodeError):
                pass
        if result.paid:
            budgets.record(doc, paid=True, cost=result.cost_usd)
        return {"status": "done", "path": rel, "version": version,
                "provider": rec["provider"], "cost": result.cost_usd, "key": key,
                "message": f"image generated via {rec['provider']}"}

    def _try_finish_pending(self, doc: RunDoc, rec: dict[str, Any], view: ViewRecord | None,
                            kind: str, version: int) -> dict[str, Any] | None:
        """After an import, a pending job may now have its image."""
        job_dir = rec.get("outputs", [""])[0]
        if not job_dir:
            return None
        # the importer rewrites the job record to done — re-read it
        key = rec.get("key", "")
        job_path = self.dir / "jobs" / f"{key}.json"
        if job_path.exists():
            fresh = json.loads(job_path.read_text(encoding="utf-8"))
            if fresh.get("status") == "done" and fresh.get("outputs"):
                return {"status": "done", "path": fresh["outputs"][0],
                        "version": fresh.get("version", version),
                        "provider": fresh.get("provider", "web_manual"),
                        "cost": 0.0, "key": key,
                        "message": "imported web job image reused"}
        return None

    def _has_pending_job(self, doc: RunDoc, view_name: str) -> bool:
        for p in (self.dir / "jobs").glob("*.json") if (self.dir / "jobs").exists() else []:
            try:
                rec = json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if rec.get("view") == view_name and rec.get("status") == "pending":
                return True
        return False

    # ---- misc helpers ------------------------------------------------------ #
    def _material_names(self) -> list[str]:
        p = self.dir / "geometry" / "materials.json"
        if p.exists():
            return [m["name"] for m in json.loads(p.read_text(encoding="utf-8"))["materials"]]
        return ["default"]

    def _material_palette(self) -> dict[str, list[int]]:
        p = self.dir / "geometry" / "materials.json"
        if p.exists():
            return {m["name"]: m["color"]
                    for m in json.loads(p.read_text(encoding="utf-8"))["materials"]}
        return {}

    def _small_mask(self, view_name: str) -> np.ndarray:
        if view_name in self._mask_cache:
            return self._mask_cache[view_name]
        path = self.dir / "view_packets" / view_name / "mask.png"
        if not path.exists():
            m = np.zeros((64, 64), bool)
        else:
            img = Image.open(path).convert("L").resize((64, 64), Image.Resampling.NEAREST)
            m = np.asarray(img) > 127
        self._mask_cache[view_name] = m
        return m

    @staticmethod
    def _iou(a: np.ndarray, b: np.ndarray) -> float:
        inter = np.logical_and(a, b).sum()
        union = np.logical_or(a, b).sum()
        return float(inter) / float(union) if union else 0.0


def _draft_names(doc: RunDoc) -> list[str]:
    node = doc.node("style_draft")
    if node:
        return list(node.params.get("draft_views") or [])
    return []
