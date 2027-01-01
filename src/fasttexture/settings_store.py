"""Non-secret runtime settings and write-only local credential storage."""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

from .core.errors import ValidationError
from .core.workspace import (
    atomic_write_text,
    change_workspace,
    control_home,
    default_workspace,
    workspace_config_path,
    workspace_root,
    workspace_source,
)
from .env import load_env
from .geometry.fbx import ENV_BLENDER, blender_available

KEY_FIELDS: dict[str, str] = {
    "opencode_api_key": "OPENCODE_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "fal_api_key": "FAL_KEY",
}
_KNOWN_ENV = {ENV_BLENDER, *KEY_FIELDS.values()}


def settings_env_path() -> Path:
    """Return the .env file that settings edits (same precedence as loading).

    Lives in the app config home (~/.fasttexture) — never inside the movable
    workspace — so changing the runs folder keeps credentials/Blender config.
    """
    explicit = os.environ.get("FASTTEXTURE_ENV_FILE", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    cwd_env = Path.cwd() / ".env"
    if cwd_env.is_file():
        return cwd_env
    return control_home() / ".env"


def read_public_settings() -> dict[str, Any]:
    """Return safe settings/status only — never credential values."""
    from .restart import restart_supported

    blender = os.environ.get(ENV_BLENDER, "").strip()
    return {
        "workspace": str(workspace_root()),
        "default_workspace": str(default_workspace()),
        "config_home": str(control_home()),
        "workspace_source": workspace_source(),
        "workspace_locked": bool(os.environ.get("FASTTEXTURE_WORKSPACE", "").strip()),
        "workspace_config_file": str(workspace_config_path()),
        "env_file": str(settings_env_path()),
        "blender_path": blender,
        "blender_available": blender_available(),
        "keys_configured": {
            "opencode": bool(os.environ.get("OPENCODE_API_KEY")),
            "gemini": bool(os.environ.get("GEMINI_API_KEY")),
            "fal": bool(os.environ.get("FAL_KEY")),
        },
        "restart_supported": restart_supported(),
    }


def _safe_key_value(name: str, value: str) -> str:
    val = value.strip()
    if not val:
        return ""
    if len(val) > 4096:
        raise ValidationError(f"{name} is too long")
    if any(ch.isspace() for ch in val) or "\x00" in val:
        raise ValidationError(f"{name} must not contain whitespace or control characters")
    return val


def _resolve_blender(value: str) -> str:
    raw = value.strip().strip('"').strip("'")
    if not raw:
        return ""
    if "\n" in raw or "\r" in raw or "\x00" in raw:
        raise ValidationError("Blender path contains invalid characters")
    expanded = os.path.expandvars(os.path.expanduser(raw))
    candidate = Path(expanded)
    if candidate.is_file():
        return str(candidate.resolve())
    found = shutil.which(expanded)
    if found:
        return found
    raise ValidationError(f"Blender executable not found: {raw}")


def _upsert_env(path: Path, updates: dict[str, str | None]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        text = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    except OSError as exc:
        raise ValidationError(f"cannot read settings file: {exc}") from exc
    lines = text.splitlines()

    for key, value in updates.items():
        pattern = re.compile(r"^\s*(?:export\s+)?" + re.escape(key) + r"\s*=")
        matches = [i for i, line in enumerate(lines) if pattern.match(line)]
        formatted = f"{key}={value}" if value is not None else None
        if formatted is None:
            lines = [line for i, line in enumerate(lines) if i not in matches]
            continue
        if matches:
            lines[matches[0]] = formatted
            for i in reversed(matches[1:]):
                del lines[i]
        else:
            lines.append(formatted)
    content = "\n".join(lines).rstrip("\n") + "\n"
    try:
        atomic_write_text(path, content)
        if os.name != "nt":
            os.chmod(path, 0o600)
    except OSError as exc:
        raise ValidationError(f"cannot write settings file: {exc}") from exc


def update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply non-secret settings and write-only keys to the local .env file."""
    updates: dict[str, str | None] = {}
    workspace_change: dict[str, Any] | None = None

    if "workspace_dir" in payload and payload["workspace_dir"] is not None:
        migrate = payload.get("migrate_workspace")
        workspace_change = change_workspace(
            str(payload["workspace_dir"]),
            migrate=True if migrate is None else bool(migrate),
        )

    if "blender_path" in payload and payload["blender_path"] is not None:
        resolved = _resolve_blender(str(payload["blender_path"]))
        updates[ENV_BLENDER] = resolved or None

    for field, env_key in KEY_FIELDS.items():
        if field in payload and payload[field] is not None:
            val = _safe_key_value(field, str(payload[field]))
            if val:  # blank means "leave existing key unchanged"
                updates[env_key] = val

    if updates:
        path = settings_env_path()
        _upsert_env(path, updates)
        for key, value in updates.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        # keep any other newly written workspace environment available too
        load_env()

    result = read_public_settings()
    if workspace_change is not None:
        result["workspace_changed"] = workspace_change
    return result
