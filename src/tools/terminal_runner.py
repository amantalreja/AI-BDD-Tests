"""Tool for deterministic pytest execution."""

from __future__ import annotations

import subprocess
from pathlib import Path

from strands import tool

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@tool
def run_pytest(command: str = "pytest -v tests/") -> dict[str, str | int]:
    """Run pytest and return raw stdout/stderr and exit code."""
    completed = subprocess.run(
        ["bash", "-lc", command],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "command": command,
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }
