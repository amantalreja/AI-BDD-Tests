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
  echo "[run_generated_code_coverage] No python interpreter found."
  exit 1
fi

RUN_TS="${RUN_TS:-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_ID="${RUN_ID:-${RUN_TS}}"
RUN_ROOT="${RUN_ROOT:-run_stats/${RUN_TS}/generated_code_coverage}"
TARGET_REPO_PATH="${TARGET_REPO_PATH:-${ROOT_DIR}/.cache/target_repos/fannie-aws-project}"
mkdir -p "${RUN_ROOT}"

PYTEST_LOG="${RUN_ROOT}/generated_code_coverage_pytest.log"
JUNIT_XML="${RUN_ROOT}/generated_code_coverage_junit.xml"
RESULTS_JSON="${RUN_ROOT}/generated_code_coverage_results.json"
COVERAGE_JSON="${RUN_ROOT}/generated_code_coverage_coverage.json"
SUMMARY_TXT="${RUN_ROOT}/summary.txt"

if [[ ! -d "${TARGET_REPO_PATH}" ]]; then
  echo "[run_generated_code_coverage] Target repo clone not found at ${TARGET_REPO_PATH}"
  exit 2
fi
if [[ ! -d "${TARGET_REPO_PATH}/tests/aws_ground_truth/fixtures" ]]; then
  echo "[run_generated_code_coverage] Ground Truth fixtures missing at ${TARGET_REPO_PATH}/tests/aws_ground_truth/fixtures"
  exit 2
fi
if [[ ! -d "tests/generated_code_coverage" ]]; then
  echo "[run_generated_code_coverage] Missing tests/generated_code_coverage."
  exit 2
fi
if ! "${PYTHON_BIN}" -m pytest --help 2>/dev/null | grep -q -- "--cov"; then
  echo "[run_generated_code_coverage] pytest-cov is required but not installed in this environment."
  echo "[run_generated_code_coverage] Install dependencies: ${PYTHON_BIN} -m pip install -r requirements.txt"
  exit 2
fi
if ! "${PYTHON_BIN}" - <<'PY' >/dev/null 2>&1
import aws_cdk
import constructs
PY
then
  if [[ -f "${TARGET_REPO_PATH}/requirements.txt" ]]; then
    echo "[run_generated_code_coverage] Installing target repo requirements for local infra coverage..."
    "${PYTHON_BIN}" -m pip install -r "${TARGET_REPO_PATH}/requirements.txt"
  else
    echo "[run_generated_code_coverage] aws-cdk-lib/constructs are required for infra code coverage and target requirements.txt is missing."
    exit 2
  fi
fi

COV_TARGET_1="${TARGET_REPO_PATH}/lambda_code"
COV_TARGET_2="${TARGET_REPO_PATH}/fannie_aws_project"
if [[ ! -d "${COV_TARGET_1}" || ! -d "${COV_TARGET_2}" ]]; then
  echo "[run_generated_code_coverage] Coverage targets missing. Expected ${COV_TARGET_1} and ${COV_TARGET_2}"
  exit 2
fi

echo "[run_generated_code_coverage] Running generated local code coverage suite..."
export TARGET_REPO_PATH
set +e
"${PYTHON_BIN}" -m pytest -v tests/generated_code_coverage \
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
    --suite "generated_code_coverage" \
    --out "${RESULTS_JSON}" >/dev/null
else
  "${PYTHON_BIN}" - <<PY
import json
from pathlib import Path
payload = {
    "suite": "generated_code_coverage",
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
suite: generated_code_coverage
status: $(if [[ "${PYTEST_EXIT}" -eq 0 ]]; then echo pass; else echo fail; fi)
pytest_exit: ${PYTEST_EXIT}
target_repo_path: ${TARGET_REPO_PATH}
results_json: ${RESULTS_JSON}
coverage_json: ${COVERAGE_JSON}
log: ${PYTEST_LOG}
EOF

echo "[run_generated_code_coverage] Summary: ${SUMMARY_TXT}"
echo "[run_generated_code_coverage] Results: ${RESULTS_JSON}"
echo "[run_generated_code_coverage] Coverage: ${COVERAGE_JSON}"
if [[ "${PUBLISH_RUN_ARTIFACTS:-1}" == "1" ]]; then
  "${PYTHON_BIN}" scripts/publish_run_artifacts.py \
    --run-id "${RUN_ID}" \
    --run-root "${RUN_ROOT}" \
    --kind "generated_code_coverage" \
    --status "$(if [[ "${PYTEST_EXIT}" -eq 0 ]]; then echo pass; else echo fail; fi)" >/dev/null || true
fi
exit "${PYTEST_EXIT}"
