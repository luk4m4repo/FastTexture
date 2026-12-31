"""PBR failure → per-channel derived fallback with a visible warning."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import small_settings

from fasttexture.core.errors import ProviderError
from fasttexture.core.schemas import PBRProviderName, RunState
from fasttexture.pipeline import pbr_stage
from fasttexture.pipeline.controller import RunController, create_run


def _run_to_accepted_views(workspace: Path, sample_assets) -> RunController:
    mesh_rel, refs = sample_assets
    run_id = create_run(workspace, name="pbr_run", mesh_path=mesh_rel,
                        reference_paths=refs, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())
    ctrl = RunController(run_id)
    for _ in range(40):
        doc = ctrl.load()
        if doc.state == RunState.VIEWS and any(
                v.status.value == "accepted" for v in doc.views):
            break
        ctrl.action("next")
    doc = ctrl.load()
    if doc.state == RunState.NEEDS_STYLE_REVIEW:
        ctrl.action("approve_style")
    assert any(v.status.value == "accepted" for v in ctrl.load().views)
    return ctrl


def _derived():
    from fasttexture.providers.pbr.derived import DerivedPBRProvider

    return DerivedPBRProvider()


class BrokenFal:
    name = "fal"
    paid = True

    def available(self) -> bool:
        return True

    def generate(self, req):
        raise ProviderError("fal: HTTP 400 — invalid model output", provider="fal")


class PartialFal:
    """Returns only basecolor — every other channel must fall back."""

    name = "fal"
    paid = True

    def __init__(self):
        self._derived = _derived()

    def available(self) -> bool:
        return True

    def generate(self, req):
        from fasttexture.providers.base import PBRResult

        base = self._derived.generate(req)
        return PBRResult(channels={"basecolor": base.channels["basecolor"]},
                         provenance={**base.provenance,
                                     "provider": "fal",
                                     "channels": {"basecolor": {"source": "pbr_cloud",
                                                                "provider": "fal"}}},
                         paid=True, cost_usd=0.0)


def test_total_pbr_failure_falls_back_per_channel(workspace: Path, sample_assets,
                                                   monkeypatch: pytest.MonkeyPatch):
    ctrl = _run_to_accepted_views(workspace, sample_assets)
    doc = ctrl.load()
    target = next(v for v in doc.views if v.status.value == "accepted")
    doc.settings.pbr_provider = PBRProviderName.FAL
    monkeypatch.setattr(pbr_stage, "get_pbr_provider",
                        lambda name: BrokenFal() if name == "fal" else _derived())

    rec = pbr_stage.run_pbr_for_view(ctrl.store, doc, doc.view(target.name))
    ctrl.store.save(doc, emit=False)

    assert rec.fallback_used is True
    assert rec.warnings and "derived fallback" in rec.warnings[0]
    for ch in ("basecolor", "roughness", "metallic", "normal", "ao", "height"):
        assert ch in rec.channels, f"missing channel {ch}"
        assert (ctrl.dir / rec.channels[ch].path).exists()
    rough = rec.channels["roughness"]
    assert rough.fallback is True
    assert rough.source in {"derived", "geometry"}
    assert rec.packet and (ctrl.dir / rec.packet).exists()
    packet = json.loads((ctrl.dir / rec.packet).read_text(encoding="utf-8"))
    assert packet["source_sha"]
    assert packet["content_hashes"]

    saved = ctrl.load()
    assert saved.view(target.name).pbr is not None
    assert any(e.get("provider") == "fal" and e.get("fallback") == "derived"
               for e in saved.errors), "fallback must be visible in run errors"


def test_partial_pbr_fills_missing_channels(workspace: Path, sample_assets,
                                            monkeypatch: pytest.MonkeyPatch):
    ctrl = _run_to_accepted_views(workspace, sample_assets)
    doc = ctrl.load()
    target = next(v for v in doc.views if v.status.value == "accepted")
    doc.settings.pbr_provider = PBRProviderName.FAL
    monkeypatch.setattr(pbr_stage, "get_pbr_provider",
                        lambda name: PartialFal() if name == "fal" else _derived())

    rec = pbr_stage.run_pbr_for_view(ctrl.store, doc, doc.view(target.name))
    # basecolor provenance kept as original art; missing channels fall back
    assert rec.channels["basecolor"].source == "art"
    assert rec.channels["roughness"].fallback is True
    assert rec.channels["metallic"].fallback is True
    assert rec.channels["normal"].path.endswith("normal.png")
    assert rec.channels["ao"].path.endswith("ao.png")


def test_derived_pbr_is_deterministic(workspace: Path, sample_assets):
    """Same inputs → byte-identical derived output (offline, no keys)."""
    ctrl = _run_to_accepted_views(workspace, sample_assets)
    doc = ctrl.load()
    target = next(v for v in doc.views if v.status.value == "accepted")
    shutil.rmtree(ctrl.dir / "pbr_packets" / target.name, ignore_errors=True)

    rec1 = pbr_stage.run_pbr_for_view(ctrl.store, doc, doc.view(target.name))
    path1 = ctrl.dir / rec1.channels["roughness"].path
    bytes1 = path1.read_bytes()

    doc2 = ctrl.load()
    shutil.rmtree(ctrl.dir / "pbr_packets" / target.name, ignore_errors=True)
    rec2 = pbr_stage.run_pbr_for_view(ctrl.store, doc2, doc2.view(target.name))
    bytes2 = (ctrl.dir / rec2.channels["roughness"].path).read_bytes()
    assert bytes1 == bytes2, "derived PBR must be deterministic"
    assert rec2.provider == "derived"
    assert rec2.fallback_used is False
