"""Coverage reporting and targeted repair-camera proposals.

Reads the latest bake's per-view visibility caches (saved during prep) to
classify every face as observed / exterior-unseen / sealed, and proposes
repair cameras aimed at uncovered exterior surfaces.
"""
from __future__ import annotations

import datetime as _dt
import json
from typing import Any

import numpy as np

from ..core.schemas import CoverageReport, CoverageSummary, RepairProposal, RunDoc, ViewStatus
from ..core.workspace import atomic_write_json


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_coverage_report(store, doc: RunDoc, bake_version: int) -> CoverageReport:
    run_root = store.dir
    stats_path = run_root / "bake" / f"v{bake_version}" / "stats.json"
    stats: dict[str, Any] = {}
    if stats_path.exists():
        stats = json.loads(stats_path.read_text(encoding="utf-8"))

    mesh_path = run_root / "geometry" / "mesh_packet.npz"
    vis_dir = run_root / "geometry" / "visibility"
    face_seen = np.zeros(0, np.int32)
    centers = None
    fnormals = None
    if mesh_path.exists():
        from ..geometry.mesh import Mesh

        mesh = Mesh.load_npz(mesh_path)
        face_seen = np.zeros(mesh.n_triangles, np.int32)
        # only views that actually reached the bake contribute coverage
        used = set(stats.get("views_used", [])) or {
            v.name for v in doc.views if v.status == ViewStatus.ACCEPTED}
        for name in sorted(used):
            npz_path = vis_dir / f"{name}.npz"
            if not npz_path.exists():
                continue
            npz = np.load(npz_path)
            mask = npz["mask"]
            ids = npz["face_id"]
            if mask.any():
                face_seen[np.unique(ids[mask])] += 1
        centers = mesh.face_centers()
        fnormals = mesh.face_normals()

    unseen = face_seen == 0 if len(face_seen) else np.zeros(0, bool)
    exterior = sealed = 0
    proposals: list[RepairProposal] = []
    if centers is not None and fnormals is not None and unseen.any():
        # outward direction ≈ face centroid relative to mesh center
        mesh_center = centers.mean(axis=0)
        outward = centers - mesh_center
        ol = np.linalg.norm(outward, axis=1, keepdims=True)
        ol[ol < 1e-9] = 1.0
        outward = outward / ol
        is_ext = np.sum(fnormals * outward, axis=1) > 0.15
        ext_mask = unseen & is_ext
        seal_mask = unseen & ~is_ext
        exterior = int(ext_mask.sum())
        sealed = int(seal_mask.sum())
        if ext_mask.any():
            proposals = _cluster_proposals(centers[ext_mask], fnormals[ext_mask])

    island = int(stats.get("island_texels", 0))
    observed = int(stats.get("observed_texels", 0))
    report = CoverageReport(
        bake_version=bake_version,
        island_texels=island,
        observed_texels=observed,
        observed_frac=float(stats.get("observed_frac", 0.0)),
        extrapolated_texels=int(round(float(stats.get("extrapolated_frac", 0.0)) * island)),
        extrapolated_frac=float(stats.get("extrapolated_frac", 0.0)),
        per_view_texels=dict(stats.get("per_view_texels", {})),
        unseen_faces=int(unseen.sum()) if len(unseen) else 0,
        exterior_unseen_faces=exterior,
        sealed_faces=sealed,
        proposals=proposals,
        created_at=_now(),
    )
    return report


def save_report(store, report: CoverageReport) -> str:
    run_root = store.dir
    rel = f"bake/v{report.bake_version}/coverage_report.json"
    path = run_root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, report.model_dump(mode="json"))
    return rel


def summarize(report: CoverageReport, accepted_extrapolation: bool) -> CoverageSummary:
    return CoverageSummary(
        observed_frac=report.observed_frac,
        unseen_frac=round(1.0 - report.observed_frac, 4),
        extrapolated_frac=report.extrapolated_frac,
        exterior_unseen_faces=report.exterior_unseen_faces,
        sealed_faces=report.sealed_faces,
        proposals=len(report.proposals),
        accepted_extrapolation=accepted_extrapolation,
        report_path=f"bake/v{report.bake_version}/coverage_report.json",
    )


def _cluster_proposals(centers: np.ndarray, normals: np.ndarray, max_props: int = 4,
                       ) -> list[RepairProposal]:
    """Group uncovered exterior faces by direction and propose one camera each."""
    if len(centers) == 0:
        return []
    # simple deterministic clustering on the outward direction
    dirs = normals.copy()
    nl = np.linalg.norm(dirs, axis=1, keepdims=True)
    nl[nl < 1e-9] = 1.0
    dirs = dirs / nl
    clusters: list[list[int]] = []
    for i in range(len(dirs)):
        for c in clusters:
            if float(np.dot(dirs[c[0]], dirs[i])) > 0.80:
                c.append(i)
                break
        else:
            clusters.append([i])
    clusters.sort(key=len, reverse=True)
    proposals = []
    for n, c in enumerate(clusters[:max_props]):
        mean_dir = dirs[c].mean(axis=0)
        ml = float(np.linalg.norm(mean_dir))
        if ml < 1e-9:
            continue
        mean_dir = mean_dir / ml
        gain = len(c) / max(1, len(dirs))
        proposals.append(RepairProposal(
            name=f"repair_{n + 1}",
            eye_dir=[round(float(x), 6) for x in mean_dir],
            reason=f"{len(c)} uncovered exterior faces",
            estimated_gain=round(gain, 4),
        ))
    return proposals
