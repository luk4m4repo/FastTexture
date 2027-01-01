"""Provider registry: catalog-driven image providers, PBR factories, status."""
from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from ..core.errors import ValidationError
from ..core.schemas import ImageProviderName, PBRProviderName
from .base import ImageProvider, PBRProvider
from .catalog import (
    IMAGE_SPECS,
    ProviderSpec,
    canonical_image_provider,
    get_spec,
    image_catalog_public,
    provider_available,
    provider_kind,
    secret_key_fields,
)
from .image.demo import DemoImageProvider
from .image.fal_image import FalImageProvider
from .image.gemini import GeminiImageProvider
from .image.openai_compat import OpenAIChatImageProvider, OpenAIImagesProvider
from .image.opencode import OpencodeImageProvider
from .image.web_manual import WebManualImageProvider
from .pbr.derived import DerivedPBRProvider
from .pbr.fal_patina import FalPatinaPBR
from .pbr.image_ai import ImageAiPBR

# Legacy/fixed-kind providers (keep exact classes — tests and behavior rely on them)
_LEGACY_IMAGE: dict[str, Callable[[], ImageProvider]] = {
    "gemini": GeminiImageProvider,
    "opencode": OpencodeImageProvider,
    "web_manual": WebManualImageProvider,
    "demo": DemoImageProvider,
}

PBR_PROVIDERS: dict[str, Callable[[], PBRProvider]] = {
    "derived": DerivedPBRProvider,
    "image": ImageAiPBR,
    "fal": FalPatinaPBR,
}


def get_image_provider(name: str | ImageProviderName) -> ImageProvider:
    key = name.value if isinstance(name, ImageProviderName) else str(name)
    canonical = canonical_image_provider(key)
    if not canonical:
        raise ValidationError(f"unknown image provider: {key!r}")
    spec = get_spec(canonical)
    assert spec is not None
    legacy = _LEGACY_IMAGE.get(spec.id)
    if legacy is not None:
        return legacy()
    kind = provider_kind(spec)
    if kind == "openai_images":
        return OpenAIImagesProvider(spec)
    if kind == "openai_chat":
        return OpenAIChatImageProvider(spec)
    if kind == "fal":
        return FalImageProvider(spec)
    raise ValidationError(f"unknown image provider: {key!r}")


def get_provider_spec(name: str | ImageProviderName) -> ProviderSpec | None:
    key = name.value if isinstance(name, ImageProviderName) else str(name)
    return get_spec(key)


def get_pbr_provider(name: str | PBRProviderName) -> PBRProvider:
    key = name.value if isinstance(name, PBRProviderName) else str(name)
    factory = PBR_PROVIDERS.get(key)
    if factory is None:
        raise ValidationError(f"unknown PBR provider: {key!r}")
    return factory()


def provider_status() -> dict[str, Any]:
    """Booleans only — never secrets, never key material."""
    image: dict[str, bool] = {}
    for spec in IMAGE_SPECS:
        enabled = bool(provider_available(spec))
        image[spec.id] = enabled
        for alias in spec.aliases:
            image[alias] = enabled
    pbr = {name: bool(f().available()) for name, f in PBR_PROVIDERS.items()}
    env_keys: list[str] = []
    for spec in IMAGE_SPECS:
        if spec.env_key and spec.env_key not in env_keys:
            env_keys.append(spec.env_key)
    if "FAL_KEY" not in env_keys:
        env_keys.append("FAL_KEY")
    env = {key: bool(os.environ.get(key)) for key in env_keys}
    return {
        "image": image,
        "pbr": pbr,
        "env": env,
    }


def provider_catalog() -> dict[str, Any]:
    """Public catalog (safe for the web UI): labels, models, booleans only."""
    return {
        "image": image_catalog_public(),
        "pbr": [
            {"id": "derived", "label": "Derived — free local heuristics", "paid": False},
            {"id": "image", "label": "Image — same API image provider (AI PBR sheet)", "paid": True},
            {"id": "fal", "label": "fal.ai — hosted PATINA PBR", "paid": True},
        ],
        "key_fields": public_key_fields(),
    }


def public_key_fields() -> list[dict[str, Any]]:
    """Grouped API-key inputs for Settings (field name, env var, label, configured)."""
    fields = secret_key_fields()
    out: list[dict[str, Any]] = []
    for field_name, env_key in fields.items():
        labels = []
        for spec in IMAGE_SPECS:
            if spec.key_field == field_name and spec.label not in labels:
                labels.append(spec.label)
        out.append({
            "field": field_name,
            "env_key": env_key,
            "labels": labels,
            "configured": bool(os.environ.get(env_key)),
        })
    return out
