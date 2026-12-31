#!/usr/bin/env python3
"""Small pre-publication hygiene check for the FastTexture repository.

Checks tracked source files for common secret shapes, accidental runtime folders,
private absolute paths, and unexpectedly large files. It is not a replacement for
GitHub secret scanning or a human review.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = [
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\b(?:AIza|oc_sk_|ghp_|github_pat_)[A-Za-z0-9_\-]{12,}"),
    re.compile(r"(?i)(?:api[_-]?key|token|secret)\s*[:=]\s*['\"][^'\"]{12,}['\"]"),
]
ALLOWLIST = {
    ".env.example", "SECURITY.md", "CONTRIBUTING.md", "docs/release-checklist.md",
    "scripts/check_repo.py",
    # Deliberately embeds a fake secret to assert that share export scrubs it.
    "tests/test_share.py",
}
RUNTIME_PARTS = {".venv", "node_modules", "dist", "runs", "uploads", "web_jobs", "__pycache__"}


def tracked_files() -> list[str]:
    result = subprocess.run(["git", "ls-files"], cwd=ROOT, text=True, capture_output=True, check=True)
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def main() -> int:
    issues: list[str] = []
    for rel in tracked_files():
        path = ROOT / rel
        if any(part in RUNTIME_PARTS for part in Path(rel).parts):
            issues.append(f"runtime/generated path is tracked: {rel}")
            continue
        if not path.is_file():
            continue
        if path.stat().st_size > 20 * 1024 * 1024:
            issues.append(f"file larger than 20 MiB: {rel}")
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".glb", ".npz", ".zip", ".woff", ".woff2"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if rel not in ALLOWLIST:
            for pattern in PATTERNS:
                if pattern.search(text):
                    issues.append(f"possible secret pattern in {rel}: {pattern.pattern}")
        if re.search(r"[A-Za-z]:\\(?:Users|My Drive)\\", text) and rel not in ALLOWLIST:
            issues.append(f"private absolute path in {rel}")
    if issues:
        print("Release hygiene FAILED:")
        for issue in issues:
            print(" -", issue)
        return 1
    print("Release hygiene checks passed (still run full secret/dependency scans).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
