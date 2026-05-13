#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

if [[ -x "${ROOT_DIR}/.venv/bin/python" ]]; then
  PYTHON_BIN="${ROOT_DIR}/.venv/bin/python"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
else
  echo "[run_kan13] No python interpreter found. Create/activate .venv first."
  exit 1
fi

STACK_NAME="${1:-${STACK_NAME:-FannieAwsProjectStack}}"
ISSUE_ID="${ISSUE_ID:-KAN-13}"
TARGET_REPO_URL="${TARGET_REPO_URL:-https://github.com/amantalreja/fannie-aws-project}"
TARGET_REF="${TARGET_REF:-main}"
export LLM_PROVIDER="${LLM_PROVIDER:-bedrock}"
export BEDROCK_MODEL_ID="${BEDROCK_MODEL_ID:-amazon.nova-pro-v1:0}"
export BEDROCK_MAX_TOKENS="${BEDROCK_MAX_TOKENS:-8192}"
export BEDROCK_CONTEXT_WINDOW_LIMIT="${BEDROCK_CONTEXT_WINDOW_LIMIT:-160000}"

TS="$(date -u +%Y%m%dT%H%M%SZ)"
RUN_ROOT="run_stats/${TS}"
MANIFEST_PATH="${RUN_ROOT}/deploy_manifest.json"
MANIFEST_LOG="${RUN_ROOT}/manifest_generation.log"
ORCH_LOG="${RUN_ROOT}/orchestrator.log"
SUMMARY_TXT="${RUN_ROOT}/summary.txt"

mkdir -p "${RUN_ROOT}"

echo "[run_kan13] Generating deploy manifest from stack '${STACK_NAME}'..."
set +e
"${PYTHON_BIN}" -u scripts/generate_deploy_manifest.py \
  --stack-name "${STACK_NAME}" \
  --out "${MANIFEST_PATH}" 2>&1 | tee "${MANIFEST_LOG}"
MANIFEST_EXIT="${PIPESTATUS[0]}"
set -e

if [[ "${MANIFEST_EXIT}" -ne 0 ]]; then
  echo "run_id: unavailable" > "${SUMMARY_TXT}"
  echo "status: failed" >> "${SUMMARY_TXT}"
  echo "error: manifest_generation_failed" >> "${SUMMARY_TXT}"
  echo "stack_name: ${STACK_NAME}" >> "${SUMMARY_TXT}"
  echo "[run_kan13] Manifest generation failed. Summary written: ${SUMMARY_TXT}"
  exit "${MANIFEST_EXIT}"
fi

echo "[run_kan13] Running orchestrator for issue '${ISSUE_ID}'..."
set +e
"${PYTHON_BIN}" -u main_orchestrator.py \
  --issue-id "${ISSUE_ID}" \
  --target-repo-url "${TARGET_REPO_URL}" \
  --target-ref "${TARGET_REF}" \
  --deploy-manifest "${MANIFEST_PATH}" 2>&1 | tee "${ORCH_LOG}"
ORCH_EXIT="${PIPESTATUS[0]}"
set -e

RUN_ID_FROM_LOG="$(sed -n 's#.*run_history/\([0-9TZ]\+\)/metrics.json.*#\1#p' "${ORCH_LOG}" | tail -n 1 || true)"

"${PYTHON_BIN}" -u - "${RUN_ROOT}" "${SUMMARY_TXT}" "${RUN_ID_FROM_LOG}" <<'PY'
import json
import shutil
import sys
from pathlib import Path

run_root = Path(sys.argv[1]).resolve()
summary_txt = Path(sys.argv[2]).resolve()
run_id_from_log = (sys.argv[3] or "").strip()
latest_metrics_path = Path("run_history/latest_metrics.json").resolve()
metrics_path = None

if run_id_from_log:
    candidate = Path("run_history").resolve() / run_id_from_log / "metrics.json"
    if candidate.exists():
        metrics_path = candidate

if metrics_path is None and latest_metrics_path.exists():
    metrics_path = latest_metrics_path

if metrics_path is None:
    summary_txt.write_text("No run metrics file found for this run.\n", encoding="utf-8")
    print(f"[run_kan13] Summary written: {summary_txt}")
    sys.exit(0)

metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
run_id = metrics.get("run_id", "unknown")
status = metrics.get("status")
exit_code = metrics.get("exit_code")
error = metrics.get("error")
agent_stats = metrics.get("agent_retry_stats", {})
coverage_attempts = len(metrics.get("coverage_attempts", []))
execution_attempts = len(metrics.get("execution_attempts", []))
duration = metrics.get("duration_seconds")

run_history_dir = Path("run_history").resolve() / run_id
if run_history_dir.exists():
    for name in ("metrics.json", "cloud_evidence.json"):
        src = run_history_dir / name
        if src.exists():
            shutil.copy2(src, run_root / name)

lines = [
    f"run_id: {run_id}",
    f"status: {status}",
    f"exit_code: {exit_code}",
    f"error: {error}",
    f"duration_seconds: {duration}",
    f"coverage_attempts: {coverage_attempts}",
    f"execution_attempts: {execution_attempts}",
    "",
    "agent_retry_stats:",
]

for agent_name in ("BA Agent", "PO Agent", "QA Agent", "Evaluator Agent", "Execution Agent"):
    stats = agent_stats.get(agent_name, {})
    lines.append(
        f"- {agent_name}: calls={stats.get('calls', 0)}, retries={stats.get('retries', 0)}, "
        f"failures={stats.get('failures', 0)}, max_token_failures={stats.get('max_token_failures', 0)}"
    )

summary_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"[run_kan13] Summary written: {summary_txt}")
PY

echo "[run_kan13] Run folder: ${RUN_ROOT}"
echo "[run_kan13] Console log: ${ORCH_LOG}"
echo "[run_kan13] Quick summary: ${SUMMARY_TXT}"

exit "${ORCH_EXIT}"
