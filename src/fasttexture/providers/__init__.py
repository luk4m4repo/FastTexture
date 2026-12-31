"""Provider adapters (image + PBR). Pipeline code never does raw HTTP."""
from .base import ImageProvider, ImageRequest, ImageResult, PBRProvider, PBRRequest, PBRResult
from .registry import get_image_provider, get_pbr_provider, provider_status

__all__ = [
    "ImageProvider", "ImageRequest", "ImageResult",
    "PBRProvider", "PBRRequest", "PBRResult",
    "get_image_provider", "get_pbr_provider", "provider_status",
]
