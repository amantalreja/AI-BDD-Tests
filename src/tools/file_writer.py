"""Tool for writing generated test files."""

from __future__ import annotations

from pathlib import Path

from strands import tool

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TESTS_ROOT = (PROJECT_ROOT / "tests").resolve()


def _resolve_tests_path(filepath: str) -> Path:
    requested = Path(filepath)
    if requested.is_absolute():
        resolved = requested.resolve()
    else:
        resolved = (PROJECT_ROOT / requested).resolve()

    if TESTS_ROOT != resolved and TESTS_ROOT not in resolved.parents:
        raise ValueError(f"Refusing to write outside tests/: {resolved}")
    return resolved


@tool
def write_test_file(filepath: str, content: str) -> dict[str, str]:
    """Write content into tests/ only. Supports .feature and .py generation."""
    target = _resolve_tests_path(filepath)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"status": "ok", "filepath": str(target)}
