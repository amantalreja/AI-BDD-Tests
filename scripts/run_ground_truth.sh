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
  echo "[run_ground_truth] No python interpreter found."
  exit 1
fi

RUN_TS="${RUN_TS:-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_ID="${RUN_ID:-${RUN_TS}}"
RUN_ROOT="${RUN_ROOT:-run_stats/${RUN_TS}/ground_truth}"
mkdir -p "${RUN_ROOT}"

TARGET_REPO_PATH="${TARGET_REPO_PATH:-${ROOT_DIR}/.cache/target_repos/fannie-aws-project}"
GROUND_TRUTH_PATH="${GROUND_TRUTH_PATH:-tests/aws_ground_truth}"
if [[ ! -d "${GROUND_TRUTH_PATH}" && -d "${TARGET_REPO_PATH}/tests/aws_ground_truth" ]]; then
  GROUND_TRUTH_PATH="${TARGET_REPO_PATH}/tests/aws_ground_truth"
fi
if [[ ! -d "${GROUND_TRUTH_PATH}" ]]; then
  echo "[run_ground_truth] Missing Ground Truth suite. Checked tests/aws_ground_truth and ${TARGET_REPO_PATH}/tests/aws_ground_truth."
  exit 2
fi

PYTEST_LOG="${RUN_ROOT}/ground_truth_pytest.log"
JUNIT_XML="${RUN_ROOT}/ground_truth_junit.xml"
RESULTS_JSON="${RUN_ROOT}/ground_truth_results.json"
COVERAGE_JSON="${RUN_ROOT}/ground_truth_coverage.json"
SUMMARY_TXT="${RUN_ROOT}/summary.txt"

COV_TARGET_1="${TARGET_REPO_PATH}/lambda_code"
COV_TARGET_2="${TARGET_REPO_PATH}/fannie_aws_project"
if [[ ! -d "${COV_TARGET_1}" || ! -d "${COV_TARGET_2}" ]]; then
  echo "[run_ground_truth] Coverage targets missing. Expected ${COV_TARGET_1} and ${COV_TARGET_2}"
  exit 2
fi

echo "[run_ground_truth] Running trusted Ground Truth suite..."
if ! "${PYTHON_BIN}" -m pytest --help 2>/dev/null | rg -q -- "--cov"; then
  echo "[run_ground_truth] pytest-cov is required but not installed in this environment."
  echo "[run_ground_truth] Install dependencies: ${PYTHON_BIN} -m pip install -r requirements.txt"
  exit 2
fi

set +e
"${PYTHON_BIN}" -m pytest -v "${GROUND_TRUTH_PATH}" \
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
    --suite "ground_truth" \
    --out "${RESULTS_JSON}" >/dev/null
else
  "${PYTHON_BIN}" - <<PY
import json
from pathlib import Path
payload = {
    "suite": "ground_truth",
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
suite: ground_truth
status: $(if [[ "${PYTEST_EXIT}" -eq 0 ]]; then echo pass; else echo fail; fi)
pytest_exit: ${PYTEST_EXIT}
ground_truth_path: ${GROUND_TRUTH_PATH}
results_json: ${RESULTS_JSON}
coverage_json: ${COVERAGE_JSON}
log: ${PYTEST_LOG}
EOF

echo "[run_ground_truth] Summary: ${SUMMARY_TXT}"
echo "[run_ground_truth] Results: ${RESULTS_JSON}"
echo "[run_ground_truth] Coverage: ${COVERAGE_JSON}"
if [[ "${PUBLISH_RUN_ARTIFACTS:-1}" == "1" ]]; then
  "${PYTHON_BIN}" scripts/publish_run_artifacts.py \
    --run-id "${RUN_ID}" \
    --run-root "${RUN_ROOT}" \
    --kind "ground_truth" \
    --status "$(if [[ "${PYTEST_EXIT}" -eq 0 ]]; then echo pass; else echo fail; fi)" >/dev/null || true
fi
exit "${PYTEST_EXIT}"
