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
  echo "[run_ground_truth_bdd] No python interpreter found."
  exit 1
fi

RUN_TS="${RUN_TS:-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_ID="${RUN_ID:-${RUN_TS}}"
RUN_ROOT="${RUN_ROOT:-run_stats/${RUN_TS}/ground_truth_bdd}"
TARGET_REPO_PATH="${TARGET_REPO_PATH:-${ROOT_DIR}/.cache/target_repos/fannie-aws-project}"
FIXTURE_ROOT="${TARGET_REPO_PATH}/tests/aws_ground_truth/fixtures"

mkdir -p "${RUN_ROOT}"

PYTEST_LOG="${RUN_ROOT}/ground_truth_bdd_pytest.log"
JUNIT_XML="${RUN_ROOT}/ground_truth_bdd_junit.xml"
RESULTS_JSON="${RUN_ROOT}/ground_truth_bdd_results.json"
COVERAGE_JSON="${RUN_ROOT}/ground_truth_bdd_coverage.json"
SUMMARY_TXT="${RUN_ROOT}/summary.txt"
EVIDENCE_JSON="${RUN_ROOT}/cloud_evidence.json"

if [[ -z "${DEPLOY_MANIFEST_PATH:-}" || ! -f "${DEPLOY_MANIFEST_PATH}" ]]; then
  echo "[run_ground_truth_bdd] DEPLOY_MANIFEST_PATH must point to a deploy manifest JSON."
  exit 2
fi
if [[ ! -d "${TARGET_REPO_PATH}" ]]; then
  echo "[run_ground_truth_bdd] Target repo clone not found at ${TARGET_REPO_PATH}"
  exit 2
fi

export BDD_FIXTURE_ROOT="${BDD_FIXTURE_ROOT:-${FIXTURE_ROOT}}"

if [[ -n "${BDD_INPUT_CSV_PATH:-}" || -n "${BDD_EXPECTED_DETAIL_CSV_PATH:-}" || -n "${BDD_EXPECTED_SUMMARY_JSON_PATH:-}" ]]; then
  for required_file in "${BDD_INPUT_CSV_PATH:-}" "${BDD_EXPECTED_DETAIL_CSV_PATH:-}" "${BDD_EXPECTED_SUMMARY_JSON_PATH:-}"; do
    if [[ -z "${required_file}" || ! -f "${required_file}" ]]; then
      echo "[run_ground_truth_bdd] Missing custom fixture artifact: ${required_file}"
      exit 2
    fi
  done
else
  if [[ -z "${BDD_FIXTURE_CASES:-}" && -z "${BDD_FIXTURE_CASE:-}" ]]; then
    BDD_FIXTURE_CASES="$(
      "${PYTHON_BIN}" - <<'PY'
import os
from pathlib import Path

root = Path(os.environ["BDD_FIXTURE_ROOT"])
cases = []
if root.exists():
    for csv_path in sorted(root.glob("*.csv")):
        case = csv_path.stem
        if case.endswith(".expected"):
            continue
        if (root / f"{case}.expected.csv").exists() and (root / f"{case}.expected.json").exists():
            cases.append(case)
print(",".join(cases))
PY
    )"
    export BDD_FIXTURE_CASES
  elif [[ -z "${BDD_FIXTURE_CASES:-}" ]]; then
    export BDD_FIXTURE_CASES="${BDD_FIXTURE_CASE}"
  fi

  if [[ -z "${BDD_FIXTURE_CASES:-}" ]]; then
    echo "[run_ground_truth_bdd] No complete success fixture triples found under ${BDD_FIXTURE_ROOT}."
    echo "[run_ground_truth_bdd] Expected case.csv + case.expected.csv + case.expected.json."
    exit 2
  fi
fi

COV_TARGET_1="${TARGET_REPO_PATH}/lambda_code"
COV_TARGET_2="${TARGET_REPO_PATH}/fannie_aws_project"
if [[ ! -d "${COV_TARGET_1}" || ! -d "${COV_TARGET_2}" ]]; then
  echo "[run_ground_truth_bdd] Coverage targets missing. Expected ${COV_TARGET_1} and ${COV_TARGET_2}"
  exit 2
fi
if ! "${PYTHON_BIN}" -m pytest --help 2>/dev/null | grep -q -- "--cov"; then
  echo "[run_ground_truth_bdd] pytest-cov is required but not installed in this environment."
  echo "[run_ground_truth_bdd] Install dependencies: ${PYTHON_BIN} -m pip install -r requirements.txt"
  exit 2
fi

echo "[run_ground_truth_bdd] Running generated BDD against fixture cases '${BDD_FIXTURE_CASES:-custom}'..."
export RUN_ID
export TARGET_REPO_PATH
export BDD_ORACLE_REPLAY_ENABLED=1
export CLOUD_EVIDENCE_PATH="${EVIDENCE_JSON}"

set +e
"${PYTHON_BIN}" -m pytest -m cloud -v tests/generated_bdd/step_defs \
  -k "available_oracle_fixture_input" \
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
    --suite "ground_truth_bdd" \
    --out "${RESULTS_JSON}" >/dev/null
else
  "${PYTHON_BIN}" - <<PY
import json
from pathlib import Path
payload = {
    "suite": "ground_truth_bdd",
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
suite: ground_truth_bdd
status: $(if [[ "${PYTEST_EXIT}" -eq 0 ]]; then echo pass; else echo fail; fi)
pytest_exit: ${PYTEST_EXIT}
fixture_root: ${BDD_FIXTURE_ROOT}
fixture_cases: ${BDD_FIXTURE_CASES:-custom}
custom_input_csv: ${BDD_INPUT_CSV_PATH:-}
custom_expected_detail_csv: ${BDD_EXPECTED_DETAIL_CSV_PATH:-}
custom_expected_summary_json: ${BDD_EXPECTED_SUMMARY_JSON_PATH:-}
results_json: ${RESULTS_JSON}
coverage_json: ${COVERAGE_JSON}
log: ${PYTEST_LOG}
EOF

if [[ "${PUBLISH_RUN_ARTIFACTS:-1}" == "1" ]]; then
  "${PYTHON_BIN}" scripts/publish_run_artifacts.py \
    --run-id "${RUN_ID}" \
    --run-root "${RUN_ROOT}" \
    --kind "ground_truth_bdd" \
    --status "$(if [[ "${PYTEST_EXIT}" -eq 0 ]]; then echo pass; else echo fail; fi)" >/dev/null || true
fi

echo "[run_ground_truth_bdd] Summary: ${SUMMARY_TXT}"
echo "[run_ground_truth_bdd] Results: ${RESULTS_JSON}"
echo "[run_ground_truth_bdd] Coverage: ${COVERAGE_JSON}"
exit "${PYTEST_EXIT}"
