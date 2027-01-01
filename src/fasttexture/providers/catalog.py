"""Data-driven provider catalog.

Single source of truth for image-generation providers: ids, labels, protocol
kinds, default models/endpoints, key env vars, reference-image limits and
privacy notes.  The registry, API, CLI and web UI all read from here, so adding
a provider is one entry (plus a protocol adapter only for a new protocol).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    kind: str                  # protocol: gemini | opencode | openai_images | openai_chat | fal | web_manual | demo
    env_key: str = ""          # env var holding the API key
    key_field: str = ""        # settings form field name for the key (write-only)
    default_model: str = ""
    base_url: str = ""
    max_refs: int = 0          # 0 = no practical limit; >0 => merge refs into a combined sheet
    paid: bool = True
    notes: str = ""
    privacy_note: str = ""
    model_env: str = ""
    base_url_env: str = ""
    aliases: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)


IMAGE_SPECS: list[ProviderSpec] = [
    ProviderSpec(
        id="demo",
        label="Offline demo (bundled Spaceship sample)",
        kind="demo",
        paid=False,
        notes="Replays bundled images — no network, no API keys, zero paid calls.",
        privacy_note="Fully offline: nothing leaves your machine.",
    ),
    ProviderSpec(
        id="web_manual",
        label="Gemini web — manual queue (free)",
        kind="web_manual",
        paid=False,
        aliases=("web",),
        notes="Creates job folders you fill in the Gemini web UI; no paid API calls.",
        privacy_note="No API calls: you copy images into the provider's web UI yourself.",
    ),
    ProviderSpec(
        id="gemini",
        label="Google Gemini — Nano Banana (direct)",
        kind="gemini",
        env_key="GEMINI_API_KEY",
        key_field="gemini_api_key",
        default_model="gemini-nano-banana-3",
        base_url="https://generativelanguage.googleapis.com",
        model_env="FASTTEXTURE_GEMINI_MODEL",
        base_url_env="FASTTEXTURE_GEMINI_BASE_URL",
        notes="Direct Gemini API; supports multiple reference images per call.",
        privacy_note="Sends clay/style/view images to Google Gemini (generativelanguage.googleapis.com).",
    ),
    ProviderSpec(
        id="opencode",
        label="OpenCode — Nano Banana (OpenCode inference)",
        kind="opencode",
        env_key="OPENCODE_API_KEY",
        key_field="opencode_api_key",
        default_model="gemini-nano-banana-3",
        base_url="https://opencode.ai/inference/google/v1beta",
        model_env="FASTTEXTURE_OPENCODE_MODEL",
        base_url_env="FASTTEXTURE_OPENCODE_URL",
        notes="Same Gemini payload sent to OpenCode's inference endpoint.",
        privacy_note="Sends clay/style/view images to opencode.ai inference.",
    ),
    ProviderSpec(
        id="openai",
        label="OpenAI — gpt-image",
        kind="openai_images",
        env_key="OPENAI_API_KEY",
        key_field="openai_api_key",
        default_model="gpt-image-1",
        base_url="https://api.openai.com/v1",
        max_refs=16,
        model_env="FASTTEXTURE_OPENAI_MODEL",
        base_url_env="FASTTEXTURE_OPENAI_BASE_URL",
        extra={
            "sizes": ("1024x1024", "1536x1024", "1024x1536", "auto"),
            "timeout": 180.0,
        },
        notes="OpenAI Images edit endpoint (/images/edits) with reference images; default model gpt-image-1.",
        privacy_note="Sends clay/style/view images to OpenAI (api.openai.com).",
    ),
    ProviderSpec(
        id="openrouter",
        label="OpenRouter — image chat models",
        kind="openai_chat",
        env_key="OPENROUTER_API_KEY",
        key_field="openrouter_api_key",
        default_model="google/gemini-2.5-flash-image-preview",
        base_url="https://openrouter.ai/api/v1",
        max_refs=3,
        model_env="FASTTEXTURE_OPENROUTER_MODEL",
        base_url_env="FASTTEXTURE_OPENROUTER_BASE_URL",
        extra={
            "modalities": True,
            "timeout": 180.0,
            "headers": {"X-Title": "FastTexture"},
        },
        notes="OpenAI-style chat completions with image output; pick any image-capable model via FASTTEXTURE_OPENROUTER_MODEL.",
        privacy_note="Sends images to OpenRouter, which forwards them to the selected model provider.",
    ),
    ProviderSpec(
        id="fal",
        label="fal.ai — Nano Banana Edit (multi-reference)",
        kind="fal",
        env_key="FAL_KEY",
        key_field="fal_api_key",
        default_model="fal-ai/nano-banana/edit",
        base_url="https://queue.fal.run",
        max_refs=3,
        model_env="FASTTEXTURE_FAL_IMAGE_MODEL",
        extra={"image_field": "image_urls", "multi": True, "timeout": 180.0},
        notes="fal queue image-edit model accepting several reference images (image_urls).",
        privacy_note="Uploads images to fal.ai and the model provider behind that endpoint.",
    ),
    ProviderSpec(
        id="fal_kontext",
        label="fal.ai — FLUX.1 Kontext (1 reference)",
        kind="fal",
        env_key="FAL_KEY",
        key_field="fal_api_key",
        default_model="fal-ai/flux-pro/kontext",
        base_url="https://queue.fal.run",
        max_refs=1,
        model_env="FASTTEXTURE_FAL_KONTEXT_MODEL",
        extra={"image_field": "image_url", "multi": False, "timeout": 180.0},
        notes="Single-image edit model: clay + style are merged into one reference sheet automatically.",
        privacy_note="Uploads images to fal.ai and Black Forest Labs (FLUX) via fal.",
    ),
    ProviderSpec(
        id="fal_seedream",
        label="fal.ai — Seedream v4 Edit",
        kind="fal",
        env_key="FAL_KEY",
        key_field="fal_api_key",
        default_model="fal-ai/bytedance/seedream/v4/edit",
        base_url="https://queue.fal.run",
        max_refs=4,
        model_env="FASTTEXTURE_FAL_SEEDREAM_MODEL",
        extra={"image_field": "image_urls", "multi": True, "timeout": 180.0},
        notes="Seedream multi-reference image edit via fal queue.",
        privacy_note="Uploads images to fal.ai and ByteDance (Seedream) via fal.",
    ),
    ProviderSpec(
        id="custom",
        label="Custom OpenAI-compatible endpoint",
        kind="custom",
        env_key="FASTTEXTURE_CUSTOM_API_KEY",
        key_field="custom_api_key",
        default_model="",
        base_url="",
        max_refs=1,
        model_env="FASTTEXTURE_CUSTOM_MODEL",
        base_url_env="FASTTEXTURE_CUSTOM_BASE_URL",
        extra={"custom": True, "timeout": 180.0},
        notes="Bring your own endpoint (OpenAI Images edit or chat-completions image models). "
              "Set base URL, model and mode in Settings; refs are merged into one reference sheet.",
        privacy_note="Sends images only to the base URL you configure in Settings.",
    ),
]

IMAGE_BY_ID: dict[str, ProviderSpec] = {s.id: s for s in IMAGE_SPECS}


def canonical_image_provider(name: str) -> str:
    """Resolve a provider id or alias to its catalog id ('' when unknown)."""
    key = str(name or "").strip()
    if key in IMAGE_BY_ID:
        return key
    for spec in IMAGE_SPECS:
        if key in spec.aliases:
            return spec.id
    return ""


def get_spec(name: str) -> ProviderSpec | None:
    key = canonical_image_provider(name)
    return IMAGE_BY_ID.get(key) if key else None


def image_provider_ids() -> list[str]:
    return [s.id for s in IMAGE_SPECS]


def provider_kind(spec: ProviderSpec) -> str:
    """Protocol kind for the spec (custom reads its mode from env)."""
    if spec.id == "custom":
        mode = os.environ.get("FASTTEXTURE_CUSTOM_MODE", "").strip().lower()
        return mode if mode in {"openai_images", "openai_chat"} else "openai_images"
    return spec.kind


def provider_model(spec: ProviderSpec) -> str:
    if spec.id == "custom":
        return os.environ.get("FASTTEXTURE_CUSTOM_MODEL", "").strip() or spec.default_model
    if spec.model_env:
        val = os.environ.get(spec.model_env, "").strip()
        if val:
            return val
    return spec.default_model


def provider_base_url(spec: ProviderSpec) -> str:
    if spec.id == "custom":
        return os.environ.get("FASTTEXTURE_CUSTOM_BASE_URL", "").strip()
    if spec.base_url_env:
        val = os.environ.get(spec.base_url_env, "").strip()
        if val:
            return val
    return spec.base_url


def provider_key(spec: ProviderSpec) -> str:
    if not spec.env_key:
        return ""
    return os.environ.get(spec.env_key, "").strip()


def provider_available(spec: ProviderSpec) -> bool:
    if spec.id in {"demo", "web_manual"}:
        return True
    if not provider_key(spec):
        return False
    if spec.id == "custom":
        return bool(provider_base_url(spec)) and bool(provider_model(spec))
    return True


def provider_cost(spec: ProviderSpec) -> float:
    """Estimated USD per image call.

    Precedence: ``FASTTEXTURE_<ID>_COST`` > ``FASTTEXTURE_COST_PER_IMAGE`` > 0.
    """
    if not spec.paid:
        return 0.0
    candidates = [f"FASTTEXTURE_{spec.id.upper()}_COST", "FASTTEXTURE_COST_PER_IMAGE"]
    for key in candidates:
        raw = os.environ.get(key, "").strip()
        if not raw:
            continue
        try:
            return max(0.0, float(raw))
        except ValueError:
            return 0.0
    return 0.0


def unavailable_message(spec_or_name: ProviderSpec | str) -> str:
    spec = spec_or_name if isinstance(spec_or_name, ProviderSpec) else get_spec(spec_or_name)
    if spec is None:
        return f"unknown image provider: {spec_or_name!r}"
    if spec.id == "custom":
        missing = []
        if not provider_key(spec):
            missing.append(spec.env_key)
        if not provider_base_url(spec):
            missing.append("FASTTEXTURE_CUSTOM_BASE_URL (base URL)")
        if not provider_model(spec):
            missing.append("FASTTEXTURE_CUSTOM_MODEL (model)")
        if not missing:
            missing.append("custom provider configuration")
        return (f"{spec.id}: not available — configure "
                + ", ".join(missing) + " in Settings → Integrations & local settings")
    return (f"{spec.id}: not available — set {spec.env_key} in Settings → "
            "Integrations & local settings (or in your .env)")


def secret_key_fields() -> dict[str, str]:
    """Settings field name → env var for every catalog API key (deduped)."""
    out: dict[str, str] = {}
    for spec in IMAGE_SPECS:
        if spec.key_field and spec.env_key:
            out.setdefault(spec.key_field, spec.env_key)
    return out


def public_spec(spec: ProviderSpec) -> dict[str, Any]:
    """Safe catalog entry for the UI/API — booleans only, never key material."""
    custom = bool(spec.extra.get("custom"))
    return {
        "id": spec.id,
        "label": spec.label,
        "kind": provider_kind(spec),
        "env_key": spec.env_key,
        "key_field": spec.key_field,
        "key_configured": bool(provider_key(spec)) if spec.env_key else False,
        "available": bool(provider_available(spec)),
        "model": provider_model(spec),
        "default_model": spec.default_model,
        "base_url": provider_base_url(spec) if custom else spec.base_url,
        "max_refs": spec.max_refs,
        "paid": spec.paid,
        "notes": spec.notes,
        "privacy_note": spec.privacy_note,
        "custom": custom,
    }


def image_catalog_public() -> list[dict[str, Any]]:
    return [public_spec(s) for s in IMAGE_SPECS]
