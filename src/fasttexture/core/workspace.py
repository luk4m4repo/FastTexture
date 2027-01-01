"""Workspace layout and path-jailing helpers.

The workspace root comes from ``FASTTEXTURE_WORKSPACE`` or ``~/.fasttexture``.
All file access in the backend must go through :func:`safe_join` so that no
API input can escape the workspace (traversal protection).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ..core.errors import PathJailError

ENV_WORKSPACE = "FASTTEXTURE_WORKSPACE"
ENV_HOME = "FASTTEXTURE_HOME"
WORKSPACE_SUBDIRS = ("runs", "uploads", "inbox")

# Run subfolders (contract from PROJECT_PLAN.md §6).
RUN_DIRS = (
    "inputs",
    "refs",
    "view_packets",
    "generated_views",
    "pbr_packets",
    "bake",
    "previews",
    "web_jobs",
    "package",
    "share",
    "jobs",
    "coverage",
)


def control_home() -> Path:
    """Directory holding app config/keys (never moved when workspace changes)."""
    raw = os.environ.get(ENV_HOME) or (Path.home() / ".fasttexture")
    return Path(raw).expanduser().resolve()


def default_workspace() -> Path:
    return control_home()


def workspace_config_path() -> Path:
    return control_home() / "workspace.json"


def saved_workspace_dir() -> str:
    path = workspace_config_path()
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = str(data.get("workspace_dir", "") or "").strip()
        return raw
    except (OSError, json.JSONDecodeError):
        return ""


def workspace_source() -> str:
    if os.environ.get(ENV_WORKSPACE, "").strip():
        return "env"
    if saved_workspace_dir():
        return "config"
    return "default"


def workspace_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the workspace root: explicit > env > saved setting > default."""
    raw = explicit
    if not raw:
        raw = (os.environ.get(ENV_WORKSPACE, "").strip()
               or saved_workspace_dir()
               or str(default_workspace()))
    root = Path(raw).expanduser().resolve()
    return root


def _normalize_workspace_path(raw: str) -> Path:
    from .errors import ValidationError

    text = str(raw or "").strip().strip('"').strip("'")
    if not text:
        return default_workspace()
    if "\x00" in text or "\n" in text or "\r" in text:
        raise ValidationError("workspace path contains invalid characters")
    expanded = os.path.expandvars(os.path.expanduser(text))
    p = Path(expanded)
    if not p.is_absolute():
        raise ValidationError("workspace path must be absolute (e.g. D:\\FastTextureRuns)")
    p = p.resolve()
    if p.exists() and not p.is_dir():
        raise ValidationError(f"workspace path is a file, not a folder: {p}")
    return p


def _copy_workspace_contents(old: Path, new: Path) -> dict[str, int]:
    copied: dict[str, int] = {}
    for sub in WORKSPACE_SUBDIRS:
        src = old / sub
        if not src.is_dir():
            continue
        dst = new / sub
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst, dirs_exist_ok=True)
        copied[sub] = sum(1 for _ in src.rglob("*") if _.is_file())
    return copied


def change_workspace(raw: str, *, migrate: bool = True) -> dict[str, Any]:
    """Validate + persist the workspace folder; optionally copy runs/uploads/inbox."""
    from .errors import ValidationError

    if os.environ.get(ENV_WORKSPACE, "").strip():
        raise ValidationError(
            "workspace is pinned by the FASTTEXTURE_WORKSPACE environment variable; "
            "unset it to change the folder here")
    current = workspace_root()
    target = _normalize_workspace_path(raw)
    if target == current:
        return {"workspace": str(current), "previous": str(current),
                "changed": False, "migrated": False, "copied": {}}
    if target.exists() and not target.is_dir():
        raise ValidationError(f"workspace path is a file, not a folder: {target}")
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".fasttexture_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise ValidationError(f"workspace folder is not writable: {exc}") from exc

    if migrate and current.is_dir():
        if is_inside(current, target) or is_inside(target, current):
            raise ValidationError(
                "the new workspace overlaps the current one; disable copying or pick "
                "a separate folder")
        copied = _copy_workspace_contents(current, target)
    else:
        copied = {}

    cfg = workspace_config_path()
    payload = {
        "workspace_dir": str(target),
        "updated_at": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    atomic_write_json(cfg, payload)
    ensure_workspace(target)
    return {
        "workspace": str(target),
        "previous": str(current),
        "changed": True,
        "migrated": bool(migrate),
        "copied": copied,
    }


def ensure_workspace(root: str | os.PathLike[str] | None = None) -> Path:
    ws = workspace_root(root)
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    (ws / "uploads").mkdir(parents=True, exist_ok=True)
    (ws / "inbox").mkdir(parents=True, exist_ok=True)
    return ws


def runs_dir(root: str | os.PathLike[str] | None = None) -> Path:
    d = workspace_root(root) / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def run_dir(run_id: str, root: str | os.PathLike[str] | None = None) -> Path:
    d = runs_dir(root) / _check_run_id(run_id)
    return d


def ensure_run_dir(run_id: str, root: str | os.PathLike[str] | None = None) -> Path:
    d = run_dir(run_id, root)
    for sub in RUN_DIRS:
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,127}$")


def _check_run_id(run_id: str) -> str:
    if not _RUN_ID_RE.match(run_id or ""):
        raise PathJailError(f"invalid run id: {run_id!r}")
    return run_id


def safe_join(base: str | os.PathLike[str], *parts: str) -> Path:
    """Join *parts* under *base* and verify the result stays inside *base*.

    Raises :class:`PathJailError` on traversal attempts, absolute parts,
    or symlinks resolving outside *base*.
    """
    base_path = Path(base).resolve()
    rel = "/".join(str(p) for p in parts)
    if rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel):
        raise PathJailError(f"absolute paths are not allowed: {rel!r}")
    candidate = (base_path / rel).resolve()
    try:
        candidate.relative_to(base_path)
    except ValueError as exc:  # pragma: no cover - exact message below
        raise PathJailError(f"path escapes workspace: {rel!r}") from exc
    return candidate


def is_inside(base: str | os.PathLike[str], path: str | os.PathLike[str]) -> bool:
    try:
        Path(path).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


def rel_to(base: str | os.PathLike[str], path: str | os.PathLike[str]) -> str:
    """Relative POSIX path of *path* under *base* (falls back to the name)."""
    try:
        return Path(path).resolve().relative_to(Path(base).resolve()).as_posix()
    except ValueError:
        return Path(path).name


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    """Write a text file atomically (tmp file + os.replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: str | os.PathLike[str], data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n")


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def sanitize_filename(name: str, fallback: str = "file") -> str:
    """Strip directories and dangerous characters from an uploaded filename."""
    name = Path(str(name)).name
    name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", name).strip(" .")
    if not name or name in {".", ".."}:
        name = fallback
    if len(name) > 120:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 120 - len(ext) - 1] + dot + ext) if dot else name[:120]
    return name
