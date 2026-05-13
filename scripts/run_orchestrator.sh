#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ -x "${ROOT_DIR}/.venv/bin/python" ]]; then
  PYTHON_BIN="${ROOT_DIR}/.venv/bin/python"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
  echo "python not found; using python3 fallback."
else
  echo "Neither python nor python3 command is available."
  echo "Install Python and/or activate your environment first."
  exit 1
fi

"$PYTHON_BIN" scripts/preflight_check.py --allow-non-conda
"$PYTHON_BIN" main_orchestrator.py "$@"
