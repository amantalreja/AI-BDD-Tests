#!/usr/bin/env python3
"""Publish per-run artifacts into run_stats and run_history indexes."""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUN_HISTORY_DIR = PROJECT_ROOT / "run_history"
RUN_STATS_DIR = PROJECT_ROOT / "run_stats"


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _project_rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path.resolve())


def _load_json(path: Path) -> dict[str, Any] | None:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


def _discover_suites(run_root: Path) -> dict[str, Any]:
    suites: dict[str, Any] = {}
    for result_path in sorted(run_root.rglob("*_results.json")):
        payload = _load_json(result_path) or {}
        suite_name = str(payload.get("suite") or result_path.stem.removesuffix("_results"))
        suite_root = result_path.parent
        coverage_candidates = sorted(suite_root.glob("*_coverage.json"))
        log_candidates = sorted(suite_root.glob("*_pytest.log"))
        suites[suite_name] = {
            "status": payload.get("status"),
            "exit_code": payload.get("exit_code"),
            "tests": payload.get("tests"),
            "passed": payload.get("passed"),
            "failed": payload.get("failed"),
            "errors": payload.get("errors"),
            "skipped": payload.get("skipped"),
            "duration_seconds": payload.get("duration_seconds"),
            "results_json": _project_rel(result_path),
            "coverage_json": _project_rel(coverage_candidates[0]) if coverage_candidates else None,
            "pytest_log": _project_rel(log_candidates[0]) if log_candidates else None,
        }

    evaluation_path = run_root / "evaluation" / "report" / "evaluation.json"
    if evaluation_path.exists():
        suites["evaluation"] = {
            "status": "complete",
            "evaluation_json": _project_rel(evaluation_path),
            "evaluation_txt": _project_rel(evaluation_path.with_suffix(".txt")),
        }
    return suites


def _copy_artifacts(run_root: Path, history_dir: Path) -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    for source in sorted(path for path in run_root.rglob("*") if path.is_file()):
        rel = source.relative_to(run_root)
        dest = history_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if source.resolve() != dest.resolve():
            shutil.copy2(source, dest)
        artifacts.append(
            {
                "run_stats_path": _project_rel(source),
                "run_history_path": _project_rel(dest),
                "size_bytes": source.stat().st_size,
            }
        )
    return artifacts


def main() -> int:
    parser = argparse.ArgumentParser(description="Create per-run run_stats/run_history indexes.")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-root", required=True)
    parser.add_argument("--kind", default="run")
    parser.add_argument("--status", default="complete")
    args = parser.parse_args()

    run_root = Path(args.run_root).resolve()
    if not run_root.exists():
        raise FileNotFoundError(f"Run root does not exist: {run_root}")

    history_dir = RUN_HISTORY_DIR / args.run_id
    history_dir.mkdir(parents=True, exist_ok=True)
    artifacts = _copy_artifacts(run_root, history_dir)

    index = {
        "run_id": args.run_id,
        "kind": args.kind,
        "status": args.status,
        "published_at": _utc_now_iso(),
        "run_stats_dir": _project_rel(run_root),
        "run_history_dir": _project_rel(history_dir),
        "suites": _discover_suites(run_root),
        "artifacts": artifacts,
    }

    stats_index = run_root / "run_index.json"
    history_index = history_dir / "run_index.json"
    stats_index.write_text(json.dumps(index, indent=2), encoding="utf-8")
    history_index.write_text(json.dumps(index, indent=2), encoding="utf-8")
    (RUN_STATS_DIR / "latest_run_index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    (RUN_HISTORY_DIR / "latest_run_index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(_project_rel(stats_index))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
