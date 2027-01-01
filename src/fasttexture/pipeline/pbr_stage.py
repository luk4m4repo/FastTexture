"""PBR production stage: cloud PBR on accepted views only, per-channel
fallback to the deterministic derived provider with visible warnings."""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..core.errors import ProviderError, sanitize
from ..core.hashing import file_hash
from ..core.schemas import PBRChannel, PBRRecord, RunDoc, ViewRecord
from ..core.workspace import atomic_write_json
from ..providers.base import PBRRequest
from ..providers.registry import get_pbr_provider

# Channels every packet should end up with (missing ones fall back per-channel).
REQUIRED_CHANNELS = ("basecolor", "roughness", "metallic", "normal", "ao", "height", "uncertainty")
# Channels the baker actually consumes (uncertainty is optional).
CONSUMED = ("roughness", "metallic", "ao", "height", "uncertainty")


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _guide_paths(run_root: Path, view_name: str) -> dict[str, Path]:
    vp = run_root / "view_packets" / view_name
    return {
        "clay": vp / "clay.png",
        "normal": vp / "normal.png",
        "depth": vp / "depth.npy",
        "mask": vp / "mask.png",
        "material_id": vp / "material_id.png",
    }


def _save_channel(path: Path, arr: np.ndarray) -> None:
    if arr.dtype != np.uint8:
        arr = np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        Image.fromarray(arr, mode="L").save(path, format="PNG")
    else:
        Image.fromarray(arr[..., :3]).save(path, format="PNG")


def run_pbr_for_view(store, doc: RunDoc, view: ViewRecord, *, force: bool = False,
                     provider_override: str | None = None) -> PBRRecord:
    """Produce (or reuse) the PBR packet for one accepted view."""
    if view.pbr and not force and provider_override is None:
        return view.pbr

    run_root = store.dir
    out_dir = run_root / "pbr_packets" / view.name
    out_dir.mkdir(parents=True, exist_ok=True)
    guides = _guide_paths(run_root, view.name)
    materials = _materials(run_root)

    req = PBRRequest(
        view=view.name,
        image_path=run_root / view.generated,
        guide_paths=guides,
        materials=materials,
        seed=doc.settings.seed,
        meta={"image_provider": doc.settings.provider.value, "run_id": doc.run_id,
              "pbr_maps": list(doc.settings.pbr_maps)},
    )

    provider_name = provider_override or doc.settings.pbr_provider.value
    warnings: list[str] = []
    fallback_used = False
    channels_np: dict[str, np.ndarray] = {}
    provenance: dict[str, Any] = {"provider": provider_name, "channels": {}}
    paid = False
    cost = 0.0

    if provider_name in {"fal", "image"}:
        try:
            provider = get_pbr_provider(provider_name)
            if not provider.available():
                label = "fal" if provider_name == "fal" else "image"
                raise ProviderError(
                    "fal: no FAL_KEY configured" if provider_name == "fal"
                    else "image PBR: no API image provider configured",
                    provider=label,
                )
            result = provider.generate(req)
            channels_np.update(result.channels)
            provenance = result.provenance
            paid, cost = result.paid, result.cost_usd
        except ProviderError as exc:
            fallback_used = True
            warnings.append(f"{provider_name} PBR failed ({sanitize(exc.message)}); using derived fallback")
            store.add_error(doc, stage=f"pbr:{view.name}", message=exc.message,
                            provider=provider_name, fallback="derived")

    # fill anything missing (or everything, on failure) from the derived provider
    missing = [c for c in REQUIRED_CHANNELS if c not in channels_np]
    if missing or fallback_used:
        derived = get_pbr_provider("derived").generate(req)
        for channel in missing:
            if channel in derived.channels:
                channels_np[channel] = derived.channels[channel]
        if fallback_used:
            derived_prov = derived.provenance.get("channels", {})
            for channel in missing:
                provenance.setdefault("channels", {})[channel] = {
                    "source": derived_prov.get(channel, "derived"),
                    "provider": "derived",
                    "fallback": True,
                }
        else:
            for channel, src in derived.provenance.get("channels", {}).items():
                if channel in channels_np and channel not in provenance.get("channels", {}):
                    provenance.setdefault("channels", {})[channel] = {
                        "source": src, "provider": "derived",
                        "fallback": provider_name != "derived",
                    }

    # persist channels
    pbr_channels: dict[str, PBRChannel] = {}
    for channel, arr in channels_np.items():
        rel = f"pbr_packets/{view.name}/{channel}.png"
        _save_channel(run_root / rel, arr)
        meta = provenance.get("channels", {}).get(channel, {})
        pbr_channels[channel] = PBRChannel(
            path=rel,
            source=meta.get("source", "derived"),
            provider=meta.get("provider", provider_name),
            fallback=bool(meta.get("fallback", provider_name == "fal" and channel != "basecolor"
                                   and channel in missing)),
            warning=(warnings[0] if warnings and channel in missing else None),
        )

    # BaseColor provenance: original generated art by default (preserve_art)
    if "basecolor" in pbr_channels:
        pbr_channels["basecolor"] = PBRChannel(
            path=view.generated, source="art", provider=view.provider or "",
            fallback=False,
        )

    # Cloud PBR (fal / image) must be reviewed in the PBR Acceptance step;
    # deterministic derived maps (including automatic fallbacks) pass directly.
    needs_review = (provider_name in {"fal", "image"} and paid and not fallback_used
                    and not doc.settings.auto_approve)
    record = PBRRecord(
        provider=provider_name,
        at=_now(),
        fallback_used=fallback_used,
        warnings=warnings,
        channels=pbr_channels,
        accepted=not needs_review,
        review_note="cloud PBR maps generated — review before baking" if needs_review else None,
    )

    # surface packet (contract artifact)
    from ..core.schemas import SurfacePacket

    packet = SurfacePacket(
        view=view.name,
        source_image=view.generated,
        source_sha=file_hash(run_root / view.generated) if view.generated else "",
        guide_sha=file_hash(guides["mask"]) if guides["mask"].exists() else "",
        registration=view.registration,
        pbr=record,
        content_hashes={
            ch.path: file_hash(run_root / ch.path)
            for ch in pbr_channels.values()
            if ch.path and (run_root / ch.path).exists()
        },
        created_at=_now(),
    )
    rel_packet = f"pbr_packets/{view.name}/surface_packet.json"
    atomic_write_json(run_root / rel_packet, packet.model_dump(mode="json"))
    record.packet = rel_packet
    view.pbr = record
    if paid:
        from ..core import budgets

        budgets.record(doc, paid=True, cost=cost)
    return record


def _materials(run_root: Path) -> list[dict[str, Any]]:
    path = run_root / "geometry" / "materials.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["materials"]
    return []
