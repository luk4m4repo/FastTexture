"""Provider registry: availability status (booleans only) and factory."""
from __future__ import annotations

import os
from collections.abc import Callable

from ..core.errors import ValidationError
from ..core.schemas import ImageProviderName, PBRProviderName
from .base import ImageProvider, PBRProvider
from .image.demo import DemoImageProvider
from .image.gemini import GeminiImageProvider
from .image.opencode import OpencodeImageProvider
from .image.web_manual import WebManualImageProvider
from .pbr.derived import DerivedPBRProvider
from .pbr.fal_patina import FalPatinaPBR
from .pbr.image_ai import ImageAiPBR

IMAGE_PROVIDERS: dict[str, Callable[[], ImageProvider]] = {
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
    factory = IMAGE_PROVIDERS.get(key)
    if factory is None:
        raise ValidationError(f"unknown image provider: {key!r}")
    return factory()


def get_pbr_provider(name: str | PBRProviderName) -> PBRProvider:
    key = name.value if isinstance(name, PBRProviderName) else str(name)
    factory = PBR_PROVIDERS.get(key)
    if factory is None:
        raise ValidationError(f"unknown PBR provider: {key!r}")
    return factory()


def provider_status() -> dict[str, dict[str, bool]]:
    """Booleans only — never secrets, never key material."""
    image = {name: bool(f().available()) for name, f in IMAGE_PROVIDERS.items()}
    image["web"] = image.get("web_manual", False)  # public alias used by the UI
    pbr = {name: bool(f().available()) for name, f in PBR_PROVIDERS.items()}
    return {
        "image": image,
        "pbr": pbr,
        "env": {
            "GEMINI_API_KEY": bool(os.environ.get("GEMINI_API_KEY")),
            "OPENCODE_API_KEY": bool(os.environ.get("OPENCODE_API_KEY")),
            "FAL_KEY": bool(os.environ.get("FAL_KEY")),
        },
    }
