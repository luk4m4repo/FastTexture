"""Run event log (append-only JSONL) used by the SSE endpoint and the CLI."""
from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any


def append_event(run_root: str | Path, event_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Append one event to ``events.jsonl`` inside the run folder."""
    run_root = Path(run_root)
    event = {"ts": time.time(), "type": event_type, "data": data or {}}
    run_root.mkdir(parents=True, exist_ok=True)
    path = run_root / "events.jsonl"
    line = json.dumps(event, ensure_ascii=False, default=str)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    return event


def event_count(run_root: str | Path) -> int:
    """Number of lines currently in events.jsonl (0 when missing)."""
    path = Path(run_root) / "events.jsonl"
    if not path.exists():
        return 0
    with open(path, encoding="utf-8") as fh:
        return sum(1 for _ in fh)


def read_events(run_root: str | Path, after: int = 0, limit: int = 500) -> list[tuple[int, dict[str, Any]]]:
    """Read events with line number > *after* (line numbers are 1-based)."""
    path = Path(run_root) / "events.jsonl"
    out: list[tuple[int, dict[str, Any]]] = []
    if not path.exists():
        return out
    with open(path, encoding="utf-8") as fh:
        for idx, line in enumerate(fh, start=1):
            if idx <= after:
                continue
            line = line.strip()
            if not line:
                continue
            try:
                out.append((idx, json.loads(line)))
            except json.JSONDecodeError:
                continue
            if len(out) >= limit:
                break
    return out


def iter_events(run_root: str | Path, after: int = 0, poll: float = 0.4) -> Iterator[tuple[int, dict[str, Any]]]:
    """Yield events as they appear (used by the SSE endpoint)."""
    pos = after
    while True:
        batch = read_events(run_root, after=pos)
        if batch:
            for idx, ev in batch:
                pos = idx
                yield idx, ev
        else:
            time.sleep(poll)
