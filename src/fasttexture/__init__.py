"""FastTexture — local-first, cloud-assisted PBR texturing pipeline."""
from __future__ import annotations

from .env import load_env

# Load local .env before provider modules capture model/endpoint constants.
load_env()

__version__ = "0.1.0"

__all__ = ["__version__"]
