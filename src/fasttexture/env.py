"""Tiny, side-effect-free-by-default local `.env` loader.

The application intentionally does not log values or overwrite environment
variables that are already set by the operating system/shell. Secrets stay
local in an ignored `.env` file or the user's FastTexture workspace.
"""
from __future__ import annotations

import os
from pathlib import Path

_ENV_KEYS = {
    "FASTTEXTURE_WORKSPACE",
    "FASTTEXTURE_HOME",
    "FASTTEXTURE_HOST",
    "FASTTEXTURE_PORT",
    "FASTTEXTURE_API_TOKEN",
    "GEMINI_API_KEY",
    "OPENCODE_API_KEY",
    "FAL_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "FASTTEXTURE_CUSTOM_API_KEY",
    "FASTTEXTURE_CUSTOM_BASE_URL",
    "FASTTEXTURE_CUSTOM_MODEL",
    "FASTTEXTURE_CUSTOM_MODE",
    "FASTTEXTURE_OPENAI_MODEL",
    "FASTTEXTURE_OPENAI_BASE_URL",
    "FASTTEXTURE_OPENROUTER_MODEL",
    "FASTTEXTURE_OPENROUTER_BASE_URL",
    "FASTTEXTURE_FAL_IMAGE_MODEL",
    "FASTTEXTURE_FAL_KONTEXT_MODEL",
    "FASTTEXTURE_FAL_SEEDREAM_MODEL",
    "FASTTEXTURE_GEMINI_BASE_URL",
    "FASTTEXTURE_GEMINI_MODEL",
    "FASTTEXTURE_OPENCODE_URL",
    "FASTTEXTURE_OPENCODE_MODEL",
    "FASTTEXTURE_FAL_MODEL",
    "FASTTEXTURE_FAL_QUEUE_BASE",
    "FASTTEXTURE_FAL_UPLOAD_URL",
    "FASTTEXTURE_BLENDER",
    "FASTTEXTURE_MAX_UPLOAD_MB",
    "FASTTEXTURE_COST_PER_IMAGE",
}


def env_file_candidates() -> list[Path]:
    """Candidate env files in precedence order (first value wins)."""
    candidates: list[Path] = []
    explicit = os.environ.get("FASTTEXTURE_ENV_FILE", "").strip()
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.append(Path.cwd() / ".env")
    ws = os.environ.get("FASTTEXTURE_WORKSPACE", "").strip()
    if ws:
        candidates.append(Path(ws).expanduser() / ".env")
    candidates.append(Path.home() / ".fasttexture" / ".env")
    home = os.environ.get("FASTTEXTURE_HOME", "").strip()
    if home:
        candidates.append(Path(home).expanduser() / ".env")
    # de-duplicate resolved paths while keeping order
    seen: set[str] = set()
    out: list[Path] = []
    for p in candidates:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def load_env(*, override: bool = False) -> list[Path]:
    """Load simple KEY=VALUE lines from local env files.

    Only known FastTexture/provider keys are accepted. Existing process
    environment variables win by default. Returns the files that were read.
    """
    loaded: list[Path] = []
    assigned: set[str] = set()
    for path in env_file_candidates():
        try:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            key, val = line.split("=", 1)
            key = key.strip()
            if key not in _ENV_KEYS or key in assigned:
                continue
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
                val = val[1:-1]
            if override or key not in os.environ:
                os.environ[key] = val
                assigned.add(key)
            elif key in os.environ:
                # A pre-existing process variable wins; lower-precedence files
                # must not override it, even when override=True.
                assigned.add(key)
        loaded.append(path.resolve())
    return loaded
