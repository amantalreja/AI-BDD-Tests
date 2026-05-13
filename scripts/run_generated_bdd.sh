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
  echo "[run_generated_bdd] No python interpreter found."
  exit 1
fi

if command -v rg >/dev/null 2>&1; then
  HAS_RG=1
else
  HAS_RG=0
fi

ISSUE_ID="${ISSUE_ID:-KAN-13}"
TARGET_REPO_URL="${TARGET_REPO_URL:-https://github.com/amantalreja/fannie-aws-project}"
TARGET_REF="${TARGET_REF:-main}"
STACK_NAME="${STACK_NAME:-FannieAwsProjectStack}"
RUN_TS="${RUN_TS:-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_ID="${RUN_ID:-${RUN_TS}}"
RUN_ROOT="${RUN_ROOT:-run_stats/${RUN_TS}/generated_bdd}"
SKIP_GENERATION="${SKIP_GENERATION:-0}"
SKIP_COVERAGE_GATE="${SKIP_COVERAGE_GATE:-1}"
DEPLOY_MANIFEST_PATH="${DEPLOY_MANIFEST_PATH:-}"

mkdir -p "${RUN_ROOT}"

ORCH_LOG="${RUN_ROOT}/orchestrator.log"
PYTEST_LOG="${RUN_ROOT}/generated_bdd_pytest.log"
JUNIT_XML="${RUN_ROOT}/generated_bdd_junit.xml"
RESULTS_JSON="${RUN_ROOT}/generated_bdd_results.json"
COVERAGE_JSON="${RUN_ROOT}/generated_bdd_coverage.json"
SUMMARY_TXT="${RUN_ROOT}/summary.txt"

if [[ -z "${DEPLOY_MANIFEST_PATH}" ]]; then
  DEPLOY_MANIFEST_PATH="${RUN_ROOT}/deploy_manifest.json"
  echo "[run_generated_bdd] Generating deploy manifest from stack '${STACK_NAME}'..."
  "${PYTHON_BIN}" -u scripts/generate_deploy_manifest.py --stack-name "${STACK_NAME}" --out "${DEPLOY_MANIFEST_PATH}" | tee "${RUN_ROOT}/manifest_generation.log"
fi

if [[ "${SKIP_GENERATION}" != "1" ]]; then
  echo "[run_generated_bdd] Generating tests via orchestrator..."
  EXTRA_ARGS=()
  if [[ "${SKIP_COVERAGE_GATE}" == "1" ]]; then
    EXTRA_ARGS+=("--skip-coverage-gate")
  fi
  set +e
  "${PYTHON_BIN}" -u main_orchestrator.py \
    --issue-id "${ISSUE_ID}" \
    --target-repo-url "${TARGET_REPO_URL}" \
    --target-ref "${TARGET_REF}" \
    --deploy-manifest "${DEPLOY_MANIFEST_PATH}" \
    "${EXTRA_ARGS[@]}" 2>&1 | tee "${ORCH_LOG}"
  ORCH_EXIT="${PIPESTATUS[0]}"
  set -e
  if [[ "${ORCH_EXIT}" -ne 0 ]]; then
    echo "[run_generated_bdd] Orchestrator failed (exit ${ORCH_EXIT}). Failing fast."
    exit "${ORCH_EXIT}"
  fi
else
  ORCH_EXIT=0
fi

echo "[run_generated_bdd] Verifying generated tests are isolated from ground-truth assets..."
if [[ "${HAS_RG}" -eq 1 ]]; then
  FORBIDDEN_FOUND=$(
    rg -n "aws_ground_truth|expected_.*\.csv|expected_.*\.json" tests/generated_bdd \
      -g '!features/oracle_fixture_replay.feature' \
      -g '!step_defs/test_oracle_fixture_replay.py' || true
  )
else
  FORBIDDEN_FOUND=$(
    find tests/generated_bdd -type f \
      ! -path '*/features/oracle_fixture_replay.feature' \
      ! -path '*/step_defs/test_oracle_fixture_replay.py' \
      -exec grep -n -E "aws_ground_truth|expected_.*\.csv|expected_.*\.json" {} + || true
  )
fi
if [[ -n "${FORBIDDEN_FOUND}" ]]; then
  echo "[run_generated_bdd] Found forbidden Ground Truth references inside tests/generated_bdd."
  echo "${FORBIDDEN_FOUND}"
  exit 2
fi

TARGET_REPO_PATH="${TARGET_REPO_PATH:-${ROOT_DIR}/.cache/target_repos/fannie-aws-project}"
if [[ ! -d "${TARGET_REPO_PATH}" ]]; then
  echo "[run_generated_bdd] Target repo clone not found at ${TARGET_REPO_PATH}"
  exit 2
fi

COV_TARGET_1="${TARGET_REPO_PATH}/lambda_code"
COV_TARGET_2="${TARGET_REPO_PATH}/fannie_aws_project"
if [[ ! -d "${COV_TARGET_1}" || ! -d "${COV_TARGET_2}" ]]; then
  echo "[run_generated_bdd] Coverage targets missing. Expected ${COV_TARGET_1} and ${COV_TARGET_2}"
  exit 2
fi

echo "[run_generated_bdd] Running generated BDD tests..."
if ! "${PYTHON_BIN}" -m pytest --help 2>/dev/null | grep -q -- "--cov"; then
  echo "[run_generated_bdd] pytest-cov is required but not installed in this environment."
  echo "[run_generated_bdd] Install dependencies: ${PYTHON_BIN} -m pip install -r requirements.txt"
  exit 2
fi

export DEPLOY_MANIFEST_PATH="${DEPLOY_MANIFEST_PATH}"
export RUN_ID
export CLOUD_EVIDENCE_PATH="${RUN_ROOT}/cloud_evidence.json"

set +e
"${PYTHON_BIN}" -m pytest -m cloud -v tests/generated_bdd/step_defs \
  --junitxml "${JUNIT_XML}" \
  --cov "${COV_TARGET_1}" \
  --cov "${COV_TARGET_2}" \
  --cov-branch \
  --cov-report "term-missing:skip-covered" \
  --cov-report "json:${COVERAGE_JSON}" 2>&1 | tee "${PYTEST_LOG}"
PYTEST_EXIT="${PIPESTATUS[0]}"
set -e

if [[ -f "${JUNIT_XML}" ]]; then
  "${PYTHON_BIN}" scripts/_pytest_junit_to_json.py \
    --junit "${JUNIT_XML}" \
    --exit-code "${PYTEST_EXIT}" \
    --suite "generated_bdd" \
    --out "${RESULTS_JSON}" >/dev/null
else
  "${PYTHON_BIN}" - <<PY
import json
from pathlib import Path
payload = {
    "suite": "generated_bdd",
    "exit_code": ${PYTEST_EXIT},
    "status": "pass" if ${PYTEST_EXIT} == 0 else "fail",
    "tests": 0,
    "passed": 0,
    "failed": 0,
    "errors": 0,
    "skipped": 0,
    "duration_seconds": 0.0,
    "note": "JUnit XML missing; pytest likely failed before collection."
}
Path("${RESULTS_JSON}").write_text(json.dumps(payload, indent=2), encoding="utf-8")
PY
fi

cat > "${SUMMARY_TXT}" <<EOF
suite: generated_bdd
status: $(if [[ "${PYTEST_EXIT}" -eq 0 ]]; then echo pass; else echo fail; fi)
orchestrator_exit: ${ORCH_EXIT}
pytest_exit: ${PYTEST_EXIT}
results_json: ${RESULTS_JSON}
coverage_json: ${COVERAGE_JSON}
log: ${PYTEST_LOG}
EOF

echo "[run_generated_bdd] Summary: ${SUMMARY_TXT}"
echo "[run_generated_bdd] Results: ${RESULTS_JSON}"
echo "[run_generated_bdd] Coverage: ${COVERAGE_JSON}"
if [[ "${PUBLISH_RUN_ARTIFACTS:-1}" == "1" ]]; then
  "${PYTHON_BIN}" scripts/publish_run_artifacts.py \
    --run-id "${RUN_ID}" \
    --run-root "${RUN_ROOT}" \
    --kind "generated_bdd" \
    --status "$(if [[ "${PYTEST_EXIT}" -eq 0 ]]; then echo pass; else echo fail; fi)" >/dev/null || true
fi
exit "${PYTEST_EXIT}"
