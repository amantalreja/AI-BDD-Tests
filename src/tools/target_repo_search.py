"""Tools for selective exploration of checked-out target repositories."""

from __future__ import annotations

import os
from pathlib import Path

from strands import tool

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TARGET_REPO = (PROJECT_ROOT / ".cache" / "target_repos" / "fannie-aws-project").resolve()


def _target_repo_root() -> Path:
    env_path = os.getenv("TARGET_REPO_PATH")
    if env_path:
        return Path(env_path).resolve()
    return DEFAULT_TARGET_REPO


def _resolve_repo_path(path: str) -> Path:
    root = _target_repo_root()
    requested = Path(path)
    if requested.is_absolute():
        resolved = requested.resolve()
    else:
        resolved = (root / requested).resolve()
    if root != resolved and root not in resolved.parents:
        raise ValueError(f"Path must stay within target repo root: {resolved}")
    return resolved


@tool
def list_target_repo_directory(path: str = ".", recursive: bool = False, max_entries: int = 300) -> dict[str, object]:
    """List directory entries within the checked-out target repo."""
    resolved = _resolve_repo_path(path)
    if not resolved.exists():
        raise FileNotFoundError(f"Path does not exist: {resolved}")
    if not resolved.is_dir():
        raise ValueError(f"Path is not a directory: {resolved}")

    entries: list[dict[str, str]] = []
    iterator = resolved.rglob("*") if recursive else resolved.iterdir()
    root = _target_repo_root()
    for idx, entry in enumerate(sorted(iterator), start=1):
        if idx > max_entries:
            break
        entries.append(
            {
                "path": str(entry.relative_to(root)),
                "type": "dir" if entry.is_dir() else "file",
            }
        )
    return {"path": str(resolved.relative_to(root)), "entries": entries}


@tool
def read_target_repo_file(path: str, max_chars: int = 50000) -> dict[str, str]:
    """Read a specific file within the checked-out target repo."""
    resolved = _resolve_repo_path(path)
    if not resolved.exists():
        raise FileNotFoundError(f"File does not exist: {resolved}")
    if not resolved.is_file():
        raise ValueError(f"Path is not a file: {resolved}")
    content = resolved.read_text(encoding="utf-8")
    if len(content) > max_chars:
        content = content[:max_chars]
    return {
        "path": str(resolved.relative_to(_target_repo_root())),
        "content": content,
    }
