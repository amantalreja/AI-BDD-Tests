#!/usr/bin/env python
"""Preflight checks for the Strands + BDD orchestrator runtime."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

EXPECTED_CONDA_ENV = "aws-strands-bdd"
COMMON_REQUIRED_IMPORTS = ("strands", "jira", "pytest_bdd", "boto3")
ANTHROPIC_REQUIRED_IMPORTS = ("anthropic",)
COMMON_REQUIRED_ENV_VARS = (
    "JIRA_SERVER_URL",
    "JIRA_EMAIL",
    "JIRA_API_KEY",
    "JIRA_PROJECT_KEY",
)


def _project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _load_dotenv_if_present() -> None:
    env_path = _project_root() / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        # Strip inline comments from values like "x # note"
        if " #" in value:
            value = value.split(" #", 1)[0]
        os.environ.setdefault(key, value.strip())


def _check_conda_env(strict: bool) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    conda_prefix = os.getenv("CONDA_PREFIX")
    conda_env = os.getenv("CONDA_DEFAULT_ENV")

    if not conda_prefix:
        message = (
            "Conda environment is not active (missing CONDA_PREFIX). "
            f"Recommended: conda activate {EXPECTED_CONDA_ENV}"
        )
        if strict:
            errors.append(message)
        else:
            warnings.append(message)
        return errors, warnings

    if conda_env != EXPECTED_CONDA_ENV:
        message = (
            f"Active conda env is '{conda_env}', expected '{EXPECTED_CONDA_ENV}'. "
            f"Recommended: conda activate {EXPECTED_CONDA_ENV}"
        )
        if strict:
            errors.append(message)
        else:
            warnings.append(message)
    return errors, warnings


def _check_imports() -> list[str]:
    errors: list[str] = []
    provider = os.getenv("LLM_PROVIDER", "bedrock").strip().lower()
    required_imports = list(COMMON_REQUIRED_IMPORTS)
    if provider == "anthropic":
        required_imports.extend(ANTHROPIC_REQUIRED_IMPORTS)
    for module_name in required_imports:
        try:
            __import__(module_name)
        except Exception as exc:  # pragma: no cover - runtime environment check
            errors.append(f"Import failed for '{module_name}': {exc}")
    return errors


def _check_env_vars() -> list[str]:
    provider = os.getenv("LLM_PROVIDER", "bedrock").strip().lower()
    required_env_vars = list(COMMON_REQUIRED_ENV_VARS)
    if provider == "anthropic":
        required_env_vars.append("ANTHROPIC_API_KEY")
    missing = [name for name in required_env_vars if not os.getenv(name)]
    if not missing:
        return []
    return [f"Missing required environment variable: {name}" for name in missing]


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Preflight checks for orchestrator runtime.")
    parser.add_argument(
        "--allow-non-conda",
        action="store_true",
        help="Warn instead of fail when expected conda env is not active.",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    _load_dotenv_if_present()
    print("Preflight: AWS Strands + BDD runtime checks")
    print(f"Python executable: {sys.executable}")
    print(f"Python version   : {sys.version.split()[0]}")
    print(f"Conda env        : {os.getenv('CONDA_DEFAULT_ENV', '<none>')}")
    print(f"LLM provider     : {os.getenv('LLM_PROVIDER', 'bedrock')}")

    errors: list[str] = []
    warnings: list[str] = []
    conda_errors, conda_warnings = _check_conda_env(strict=not args.allow_non_conda)
    errors.extend(conda_errors)
    warnings.extend(conda_warnings)
    errors.extend(_check_imports())
    errors.extend(_check_env_vars())

    if warnings:
        print("\nPreflight WARNINGS")
        for idx, warning in enumerate(warnings, start=1):
            print(f"{idx}. {warning}")

    if errors:
        print("\nPreflight FAILED")
        for idx, err in enumerate(errors, start=1):
            print(f"{idx}. {err}")
        return 1

    print("\nPreflight PASSED")
    print(
        "Runtime looks consistent. You can run: "
        "python main_orchestrator.py --deploy-manifest <path-to-manifest.json>"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
