"""Typed Pydantic schemas for runs, views, surfaces, bakes and coverage.

These models are the single contract between the pipeline, the CLI and the
API.  ``run.json`` is a :class:`RunDoc`; ``view_packet.json`` a
:class:`ViewPacket`; ``surface_packet.json`` a :class:`SurfacePacket`;
``bake_recipe.json`` a :class:`BakeRecipe`; ``coverage_report.json`` a
:class:`CoverageReport`.
"""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = 1


# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #
class RunState(StrEnum):
    INTAKE = "intake"
    PREPARE = "prepare"
    STYLE_DRAFT = "style_draft"
    NEEDS_STYLE_REVIEW = "needs_style_review"
    VIEWS = "views"
    ALBEDO_REVIEW = "albedo_review"
    PBR = "pbr"
    PBR_REVIEW = "pbr_review"
    BAKE = "bake"
    COVERAGE = "coverage"
    PACKAGE = "package"
    SHARE = "share"
    DONE = "done"
    FAILED = "failed"


class NodeStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"
    STALE = "stale"
    LOCKED = "locked"
    DONE = "done"
    SKIPPED = "skipped"


class ViewStatus(StrEnum):
    PENDING = "pending"
    GENERATING = "generating"
    GENERATED = "generated"
    NEEDS_REVIEW = "needs_review"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    FAILED = "failed"
    STALE = "stale"


class ImageProviderName(StrEnum):
    GEMINI = "gemini"
    OPENCODE = "opencode"
    WEB_MANUAL = "web_manual"
    DEMO = "demo"


PBR_MAP_KEYS: tuple[str, ...] = ("roughness", "metallic", "normal", "ao", "height")


class PBRProviderName(StrEnum):
    DERIVED = "derived"
    IMAGE = "image"   # same image provider/key as the views (AI PBR map sheet)
    FAL = "fal"


class AlbedoMode(StrEnum):
    PRESERVE_ART = "preserve_art"   # default: original generated art
    DELIGHT_FULL = "delight_full"   # low-frequency delight only after comparison


# --------------------------------------------------------------------------- #
# Budgets / settings / asset
# --------------------------------------------------------------------------- #
class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_paid_calls: int = 30
    max_cost_usd: float = 5.0
    paid_calls: int = 0
    cost_usd: float = 0.0

    @property
    def remaining_calls(self) -> int:
        return max(0, self.max_paid_calls - self.paid_calls)


class MapRemapSettings(BaseModel):
    """Value remaps applied to PBR maps at bake time (and previewed live)."""
    model_config = ConfigDict(extra="forbid")

    roughness_min: float = 0.0
    roughness_max: float = 1.0
    metallic_min: float = 0.0
    metallic_max: float = 1.0
    ao_strength: float = 1.0          # 0 = flat white AO, 1 = original, >1 deeper
    normal_strength: float = 1.0      # multiplies tangent-space XY slope
    basecolor_brightness: float = 1.0
    basecolor_contrast: float = 1.0


class BakeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    atlas_size: int = 1024                # practical default; 2048/4096 optional
    facing_power: float = 2.0
    outlier_sigma: float = 2.5
    edge_conf_px: float = 6.0
    dilate_px: int = 14
    pad_px: int = 18
    seam_blend_px: int = 6
    include_height: bool = False
    albedo_mode: AlbedoMode = AlbedoMode.PRESERVE_ART
    coverage_accept_threshold: float = 0.85   # below this, report extrapolation
    max_repair_views: int = 0                 # 0 = never auto-spend on extra repair views
    remap: MapRemapSettings = Field(default_factory=MapRemapSettings)


class ConsistencySettings(BaseModel):
    """Cross-view consistency pipeline knobs (all free CPU work, no extra paid calls
    except the optional secondary design anchor sheet)."""
    model_config = ConfigDict(extra="forbid")

    design_anchors: bool = True        # 2x2 design anchor sheet(s) instead of the tiny grid
    extra_anchor_sheet: bool = True    # secondary anchor sheet (top/bottom) when budget allows
    shared_albedo: bool = True         # design seed + shared-albedo conditioning of views
    curvature_guides: bool = True      # procedural curvature/cavity wear guide per view
    palette_lock: bool = True          # gentle palette anchoring before shared-albedo projection
    palette_strength: float = 0.45     # 0 = off, 1 = full statistical colour transfer
    overlap_conflict_check: bool = True
    conflict_delta_e: float = 18.0     # Lab ΔE threshold on overlapping texels
    conflict_min_overlap: float = 0.02 # min fraction of a view's texels overlapping known albedo
    auto_retry_conflicts: bool = True  # retry once automatically on overlap conflict
    shared_albedo_res: int = 256       # atlas resolution used for the shared albedo render


class RunSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = "demo"                 # catalog provider id (see providers/catalog.py)
    pbr_provider: PBRProviderName = PBRProviderName.DERIVED
    pbr_maps: list[str] = Field(
        default_factory=lambda: ["roughness", "metallic", "normal", "ao"]
    )
    seed: int = 0
    views: int = 10                       # legacy count (6 or 10); mirrors len(view_names) when set
    view_names: list[str] = Field(default_factory=list)  # explicit selection; [] => legacy default
    clay_resolution: int = 512
    auto_approve: bool = False
    style_review: bool = True             # operator gate after the style draft
    gen_aspect: str = "1:1"
    gen_image_size: str = "1024x1024"
    bake: BakeSettings = Field(default_factory=BakeSettings)
    consistency: ConsistencySettings = Field(default_factory=ConsistencySettings)


class AssetInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    mesh_path: str                        # workspace-relative
    mesh_format: str = "obj"
    triangle_count: int = 0
    vertex_count: int = 0
    uv_present: bool = False
    materials: list[str] = Field(default_factory=list)
    bounds: list[float] = Field(default_factory=list)  # [minx,miny,minz,maxx,maxy,maxz]


# --------------------------------------------------------------------------- #
# Views
# --------------------------------------------------------------------------- #
class RegistrationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = "pending"            # accept | needs_review | reject
    iou: float = 0.0
    scale: float = 1.0
    scale_x: float | None = None         # per-axis fit (gen px per clay px)
    scale_y: float | None = None
    offset: list[float] = Field(default_factory=lambda: [0.0, 0.0])
    confidence: float = 0.0
    reason: str = ""
    aspect_ok: bool = True
    silhouette_px: int = 0
    params: dict[str, Any] = Field(default_factory=dict)
    overlay: str | None = None        # workspace-relative debug overlay


class PBRChannel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str                            # workspace-relative
    source: str                          # pbr_cloud | derived | geometry | art | fill
    provider: str = ""
    fallback: bool = False
    warning: str | None = None


class PBRRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    at: str
    fallback_used: bool = False
    warnings: list[str] = Field(default_factory=list)
    channels: dict[str, PBRChannel] = Field(default_factory=dict)
    packet: str | None = None         # surface_packet.json rel path
    accepted: bool = True             # PBR acceptance gate (cloud PBR starts unreviewed)
    review_note: str | None = None


class ViewRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    index: int
    source: str = "plan"                 # plan | repair
    status: ViewStatus = ViewStatus.PENDING
    locked: bool = False
    clay: str | None = None           # clay guide rel path
    packet: str | None = None         # view_packet.json rel path
    generated: str | None = None      # accepted generated image rel path
    version: int = 0                     # provider output version (retry bumps)
    registration: RegistrationResult | None = None
    pbr: PBRRecord | None = None
    provider: str | None = None
    seed: int | None = None
    cost_usd: float = 0.0
    job_key: str | None = None
    refs: list[str] = Field(default_factory=list)
    prompt_hash: str | None = None
    error: str | None = None
    note: str | None = None
    conflict: dict[str, Any] | None = None   # overlap conflict vs shared albedo (consistency)
    created_at: str = ""
    updated_at: str = ""


# --------------------------------------------------------------------------- #
# Nodes (graph UI)
# --------------------------------------------------------------------------- #
class NodeRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    type: str
    status: NodeStatus = NodeStatus.PENDING
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    artifacts: list[str] = Field(default_factory=list)
    error: str | None = None
    provider: str | None = None
    cost: float = 0.0


# --------------------------------------------------------------------------- #
# Jobs (content-hash idempotency cache, stored under run/jobs/<key>.json)
# --------------------------------------------------------------------------- #
class JobRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    kind: str                            # style_sheet | view | pbr
    provider: str
    model: str | None = None
    status: str = "done"                 # done | failed
    outputs: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    cost_usd: float = 0.0
    paid: bool = False
    at: str = ""
    error: str | None = None


# --------------------------------------------------------------------------- #
# Bake / coverage
# --------------------------------------------------------------------------- #
class BakeVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    at: str
    recipe: str                          # bake_recipe.json rel path
    maps: dict[str, str] = Field(default_factory=dict)
    stats: dict[str, Any] = Field(default_factory=dict)
    source_views: list[str] = Field(default_factory=list)
    preview_glb: str | None = None


class CoverageSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observed_frac: float = 0.0
    unseen_frac: float = 0.0
    extrapolated_frac: float = 0.0
    exterior_unseen_faces: int = 0
    sealed_faces: int = 0
    proposals: int = 0
    accepted_extrapolation: bool = False
    report_path: str | None = None


# --------------------------------------------------------------------------- #
# Run document
# --------------------------------------------------------------------------- #
class RunDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    run_id: str
    name: str = ""
    created_at: str = ""
    updated_at: str = ""
    state: RunState = RunState.INTAKE
    asset: AssetInfo
    settings: RunSettings = Field(default_factory=RunSettings)
    budget: Budget = Field(default_factory=Budget)
    art_direction_path: str = "art_direction.md"
    refs: list[str] = Field(default_factory=list)
    style_sheet: str | None = None
    design_sheets: list[dict[str, Any]] = Field(default_factory=list)
    style_approved: bool = False
    views: list[ViewRecord] = Field(default_factory=list)
    nodes: list[NodeRecord] = Field(default_factory=list)
    stale_nodes: list[str] = Field(default_factory=list)
    bakes: list[BakeVersion] = Field(default_factory=list)
    latest_bake: int | None = None
    latest_preview_glb: str | None = None
    albedo_preview: dict[str, Any] | None = None
    shared_albedo: dict[str, Any] | None = None
    design_palette: list[list[int]] = Field(default_factory=list)
    coverage: CoverageSummary | None = None
    errors: list[dict[str, Any]] = Field(default_factory=list)
    logs: list[dict[str, Any]] = Field(default_factory=list)
    share: dict[str, Any] | None = None
    next_action: str = ""

    # convenience ----------------------------------------------------------- #
    def view(self, name: str) -> ViewRecord | None:
        for v in self.views:
            if v.name == name:
                return v
        return None

    def node(self, node_id: str) -> NodeRecord | None:
        for n in self.nodes:
            if n.id == node_id:
                return n
        return None


# --------------------------------------------------------------------------- #
# Per-artifact schemas (files written into the run folder)
# --------------------------------------------------------------------------- #
class ViewPacket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    name: str
    camera: dict[str, Any] = Field(default_factory=dict)
    resolution: int = 512
    aspect: float = 1.0
    guides: dict[str, str] = Field(default_factory=dict)   # rel paths
    mesh_hash: str = ""
    visible_frac: float = 0.0
    created_at: str = ""


class SurfacePacket(BaseModel):
    """Accepted source image + registration + PBR outputs + hashes."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    view: str
    source_image: str
    source_sha: str = ""
    guide_sha: str = ""
    registration: RegistrationResult | None = None
    pbr: PBRRecord
    content_hashes: dict[str, str] = Field(default_factory=dict)
    created_at: str = ""


class BakeRecipe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    version: int
    atlas_size: int = 512
    params: dict[str, Any] = Field(default_factory=dict)
    albedo_mode: str = AlbedoMode.PRESERVE_ART.value
    source_views: list[dict[str, Any]] = Field(default_factory=list)
    settings_hash: str = ""
    created_at: str = ""


class RepairProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    eye_dir: list[float]
    reason: str = ""
    estimated_gain: float = 0.0


class CoverageReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    bake_version: int = 0
    island_texels: int = 0
    observed_texels: int = 0
    observed_frac: float = 0.0
    extrapolated_texels: int = 0
    extrapolated_frac: float = 0.0
    outside_texels: int = 0
    per_view_texels: dict[str, int] = Field(default_factory=dict)
    unseen_faces: int = 0
    exterior_unseen_faces: int = 0
    sealed_faces: int = 0
    proposals: list[RepairProposal] = Field(default_factory=list)
    accepted_extrapolation: bool = False
    created_at: str = ""
