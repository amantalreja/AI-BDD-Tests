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
  echo "[evaluate] No python interpreter found."
  exit 1
fi

RUN_TS="${RUN_TS:-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_ID="${RUN_ID:-${RUN_TS}}"
RUN_ROOT="${RUN_ROOT:-run_stats/${RUN_ID}}"
GEN_ROOT="${RUN_ROOT}/generated_bdd"
GEN_CODE_ROOT="${RUN_ROOT}/generated_code_coverage"
GT_BDD_ROOT="${RUN_ROOT}/ground_truth_bdd"
GT_ROOT="${RUN_ROOT}/ground_truth"
REPORT_ROOT="${RUN_ROOT}/evaluation/report"
mkdir -p "${GEN_ROOT}" "${GEN_CODE_ROOT}" "${GT_BDD_ROOT}" "${GT_ROOT}" "${REPORT_ROOT}"

echo "[evaluate] Step 1/5: run generated BDD cloud suite..."
set +e
RUN_TS="${RUN_TS}" RUN_ID="${RUN_ID}" RUN_ROOT="${GEN_ROOT}" ./scripts/run_generated_bdd.sh
GEN_EXIT=$?
set -e

DEPLOY_MANIFEST_FOR_BDD="${DEPLOY_MANIFEST_PATH:-${GEN_ROOT}/deploy_manifest.json}"

echo "[evaluate] Step 2/5: run generated local code coverage suite with infra checks..."
set +e
RUN_TS="${RUN_TS}" RUN_ID="${RUN_ID}" RUN_ROOT="${GEN_CODE_ROOT}" ./scripts/run_generated_code_coverage.sh
GEN_CODE_EXIT=$?
set -e

echo "[evaluate] Step 3/5: replay available Ground Truth fixture through generated BDD..."
set +e
RUN_TS="${RUN_TS}" RUN_ID="${RUN_ID}" RUN_ROOT="${GT_BDD_ROOT}" DEPLOY_MANIFEST_PATH="${DEPLOY_MANIFEST_FOR_BDD}" ./scripts/run_ground_truth_bdd.sh
GT_BDD_EXIT=$?
set -e

echo "[evaluate] Step 4/5: run trusted Ground Truth suite..."
set +e
RUN_TS="${RUN_TS}" RUN_ID="${RUN_ID}" RUN_ROOT="${GT_ROOT}" ./scripts/run_ground_truth.sh
GT_EXIT=$?
set -e

GEN_RESULTS="${GEN_ROOT}/generated_bdd_results.json"
GEN_COV="${GEN_ROOT}/generated_bdd_coverage.json"
GEN_CODE_RESULTS="${GEN_CODE_ROOT}/generated_code_coverage_results.json"
GEN_CODE_COV="${GEN_CODE_ROOT}/generated_code_coverage_coverage.json"
GT_BDD_RESULTS="${GT_BDD_ROOT}/ground_truth_bdd_results.json"
GT_BDD_COV="${GT_BDD_ROOT}/ground_truth_bdd_coverage.json"
GT_RESULTS="${GT_ROOT}/ground_truth_results.json"
GT_COV="${GT_ROOT}/ground_truth_coverage.json"

if [[ ! -f "${GEN_RESULTS}" || ! -f "${GEN_COV}" || ! -f "${GEN_CODE_RESULTS}" || ! -f "${GEN_CODE_COV}" || ! -f "${GT_BDD_RESULTS}" || ! -f "${GT_BDD_COV}" || ! -f "${GT_RESULTS}" || ! -f "${GT_COV}" ]]; then
  echo "[evaluate] Missing required artifacts for comparison."
  echo "[evaluate] Expected:"
  echo "  ${GEN_RESULTS}"
  echo "  ${GEN_COV}"
  echo "  ${GEN_CODE_RESULTS}"
  echo "  ${GEN_CODE_COV}"
  echo "  ${GT_BDD_RESULTS}"
  echo "  ${GT_BDD_COV}"
  echo "  ${GT_RESULTS}"
  echo "  ${GT_COV}"
  exit 2
fi

echo "[evaluate] Step 5/5: compare generated suites against Ground Truth..."
"${PYTHON_BIN}" scripts/evaluate_generated_vs_ground_truth.py \
  --generated-results "${GEN_RESULTS}" \
  --generated-coverage "${GEN_COV}" \
  --generated-code-results "${GEN_CODE_RESULTS}" \
  --generated-code-coverage "${GEN_CODE_COV}" \
  --ground-truth-bdd-results "${GT_BDD_RESULTS}" \
  --ground-truth-bdd-coverage "${GT_BDD_COV}" \
  --ground-truth-results "${GT_RESULTS}" \
  --ground-truth-coverage "${GT_COV}" \
  --generated-test-root "tests/generated_bdd" \
  --ground-truth-root "${TARGET_REPO_PATH:-${ROOT_DIR}/.cache/target_repos/fannie-aws-project}/tests/aws_ground_truth" \
  --out-json "${REPORT_ROOT}/evaluation.json" \
  --out-txt "${REPORT_ROOT}/evaluation.txt" >/dev/null

echo "[evaluate] Evaluation report:"
echo "  ${REPORT_ROOT}/evaluation.txt"
echo "  ${REPORT_ROOT}/evaluation.json"
echo "[evaluate] generated_exit=${GEN_EXIT} generated_code_exit=${GEN_CODE_EXIT} ground_truth_bdd_exit=${GT_BDD_EXIT} ground_truth_exit=${GT_EXIT}"

"${PYTHON_BIN}" scripts/publish_run_artifacts.py \
  --run-id "${RUN_ID}" \
  --run-root "${RUN_ROOT}" \
  --kind "evaluation" \
  --status "$(if [[ "${GEN_EXIT}" -eq 0 && "${GEN_CODE_EXIT}" -eq 0 && "${GT_BDD_EXIT}" -eq 0 && "${GT_EXIT}" -eq 0 ]]; then echo pass; else echo fail; fi)" >/dev/null || true

# Non-zero if either suite failed so CI can fail fast while still producing a report.
if [[ "${GEN_EXIT}" -ne 0 || "${GEN_CODE_EXIT}" -ne 0 || "${GT_BDD_EXIT}" -ne 0 || "${GT_EXIT}" -ne 0 ]]; then
  exit 3
fi
exit 0
