"""Evaluate generated BDD tests against trusted Ground Truth outcomes."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GENERATED_TEST_ROOT = PROJECT_ROOT / "tests" / "generated_bdd"
DEFAULT_GROUND_TRUTH_ROOTS = (
    PROJECT_ROOT / "tests" / "aws_ground_truth",
    PROJECT_ROOT / ".cache" / "target_repos" / "fannie-aws-project" / "tests" / "aws_ground_truth",
)

BEHAVIOR_CATEGORIES: dict[str, dict[str, Any]] = {
    "api_workflow": {
        "label": "API workflow",
        "patterns": (
            r"upload(?:s)?[ _-]?init",
            r"upload(?:s)?/.+/file|upload file|csv content",
            r"start(?:s)?(?: the)? job|start-job|/start",
            r"status endpoint|job status|/jobs/.+status",
            r"summary",
            r"results",
        ),
        "min_hits": 4,
    },
    "negative_error_paths": {
        "label": "Negative/error paths",
        "patterns": (
            r"unknown|non[- ]?existent|not found",
            r"404",
            r"409|4xx|client error|conflict",
            r"before upload|without upload|missing columns|failure_reason|failed",
        ),
        "min_hits": 2,
    },
    "audit_lifecycle_evidence": {
        "label": "Audit/lifecycle evidence",
        "patterns": (
            r"created_at",
            r"updated_at",
            r"queued_at",
            r"processing_started_at",
            r"completed_at|terminal",
        ),
        "min_hits": 3,
    },
    "data_persistence": {
        "label": "S3/DynamoDB persistence",
        "patterns": (
            r"\bs3\b|output files|detail\.csv|summary\.json",
            r"dynamodb|result index|result_table",
            r"processed/.+detail\.csv|processed/.+summary\.json",
        ),
        "min_hits": 2,
    },
    "business_logic_data_correctness": {
        "label": "Business logic/data correctness",
        "patterns": (
            r"\bcsv\b|loan tape|known .*input|fixture",
            r"\bltv\b|loan[- ]?to[- ]?value",
            r"risk[_ -]?score",
            r"risk[_ -]?flag|High Risk|Elevated|Normal",
            r"expected .*result|expected .*output|expected .*risk",
            r"average_risk_score|counts_by_risk_flag|high_risk_count",
        ),
        "min_hits": 4,
    },
    "data_validation_edge_cases": {
        "label": "Data validation and edge cases",
        "patterns": (
            r"missing columns|required columns",
            r"extra .*columns|unknown columns",
            r"negative .*numeric|negative .*values",
            r"zero appraisal|zero .*ltv",
            r"threshold|boundary|adjacent",
            r"non[- ]?numeric|invalid numeric",
            r"failed|failure_reason",
        ),
        "min_hits": 4,
    },
    "upload_abuse_resilience": {
        "label": "Upload abuse and resilience",
        "patterns": (
            r"extension|\.exe|\.zip|non[- ]?csv",
            r"content[-_ ]?type|octet-stream|spoof",
            r"path traversal|\.\./|sanitize|sanitized",
            r"binary|non[- ]?utf|malicious",
            r"bulk|many upload|concurrent|100 files|stress",
            r"duplicate file|collision|unique job",
            r"oversized|empty file",
        ),
        "min_hits": 3,
    },
    "exact_output_oracle_style": {
        "label": "Exact output assertions",
        "patterns": (
            r"output csv|detail\.csv|api results",
            r"expected .*ltv|expected .*risk_score|expected .*risk flag|expected .*risk outputs",
            r"assert .*risk|assert .*ltv|assert .*summary",
            r"normalize_results|exact results|matches expected",
        ),
        "min_hits": 2,
    },
    "security_configuration": {
        "label": "Security/configuration",
        "patterns": (
            r"public[- ]?access|block public",
            r"encrypt|kms|server-side encryption",
            r"least[- ]?privilege|iam|wildcard",
            r"tracing|logging",
        ),
        "min_hits": 2,
    },
}

CRITICAL_GENERATED_CATEGORIES = (
    "api_workflow",
    "negative_error_paths",
    "business_logic_data_correctness",
    "data_validation_edge_cases",
    "upload_abuse_resilience",
    "exact_output_oracle_style",
)


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Missing JSON file: {path}")
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise ValueError(f"Expected object JSON at {path}")
    return obj


def _coverage_percent(cov_obj: dict[str, Any]) -> float:
    totals = cov_obj.get("totals", {})
    if isinstance(totals, dict):
        value = totals.get("percent_covered")
        if isinstance(value, (int, float)):
            return float(value)
    return 0.0


def _read_test_text(root: Path) -> str:
    if not root.exists():
        return ""
    files = sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix in {".feature", ".py", ".md"}
    )
    chunks: list[str] = []
    for path in files:
        try:
            chunks.append(path.read_text(encoding="utf-8"))
        except UnicodeDecodeError:
            continue
    return "\n".join(chunks)


def _resolve_ground_truth_root(value: str | None) -> Path | None:
    if value:
        path = Path(value).resolve()
        return path if path.exists() else None
    for candidate in DEFAULT_GROUND_TRUTH_ROOTS:
        if candidate.exists():
            return candidate
    return None


def _category_hits(text: str, patterns: tuple[str, ...]) -> int:
    lowered = text.lower()
    return sum(1 for pattern in patterns if re.search(pattern, lowered, flags=re.IGNORECASE))


def _classify_behaviors(text: str) -> dict[str, Any]:
    categories: dict[str, Any] = {}
    for name, config in BEHAVIOR_CATEGORIES.items():
        hits = _category_hits(text, config["patterns"])
        covered = hits >= int(config["min_hits"])
        categories[name] = {
            "label": config["label"],
            "covered": covered,
            "hits": hits,
            "min_hits": config["min_hits"],
        }
    return categories


def _covered_category_names(categories: dict[str, Any]) -> list[str]:
    return [name for name, result in categories.items() if result.get("covered")]


def _missing_categories(categories: dict[str, Any], required: tuple[str, ...]) -> list[str]:
    return [name for name in required if not categories.get(name, {}).get("covered")]


def _behavioral_quality_summary(
    generated_categories: dict[str, Any],
    ground_truth_categories: dict[str, Any],
) -> dict[str, Any]:
    generated_covered = set(_covered_category_names(generated_categories))
    ground_truth_covered = set(_covered_category_names(ground_truth_categories))
    missing_critical = _missing_categories(generated_categories, CRITICAL_GENERATED_CATEGORIES)
    ground_truth_equivalent_gaps = sorted(ground_truth_covered - generated_covered)
    return {
        "critical_generated_categories": list(CRITICAL_GENERATED_CATEGORIES),
        "generated_covered_categories": sorted(generated_covered),
        "ground_truth_covered_categories": sorted(ground_truth_covered),
        "missing_critical_categories": missing_critical,
        "ground_truth_equivalent_gaps": ground_truth_equivalent_gaps,
        "quality_gate_pass": not missing_critical,
    }


def _alignment_summary(gen: dict[str, Any], gt: dict[str, Any], behavior_quality: dict[str, Any]) -> dict[str, Any]:
    both_passed = bool(gen.get("status") == "pass" and gt.get("status") == "pass")
    return {
        "generated_status": gen.get("status"),
        "ground_truth_status": gt.get("status"),
        "generated_failures": int(gen.get("failed", 0)) + int(gen.get("errors", 0)),
        "ground_truth_failures": int(gt.get("failed", 0)) + int(gt.get("errors", 0)),
        "both_passed": both_passed,
        "behavioral_quality_gate_pass": behavior_quality["quality_gate_pass"],
        "aligned": bool(both_passed and behavior_quality["quality_gate_pass"]),
    }


def _defect_sensitivity(alignment: dict[str, Any], behavior_quality: dict[str, Any]) -> str:
    gen_failures = alignment["generated_failures"]
    gt_failures = alignment["ground_truth_failures"]
    missing_critical = behavior_quality["missing_critical_categories"]
    if missing_critical and gt_failures == 0:
        return (
            "limited (generated tests passed, but missing critical behavior categories: "
            + ", ".join(missing_critical)
            + ")"
        )
    if gt_failures > 0 and gen_failures == 0:
        return "low (generated tests may miss defects detected by Ground Truth)"
    if gt_failures > 0 and gen_failures > 0:
        return "moderate/high (generated tests are detecting at least some failing behavior)"
    if gt_failures == 0 and gen_failures > 0:
        return "unclear (generated suite may be brittle/noisy or finding edge defects not covered by Ground Truth)"
    return "good (no failures in either suite)"


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare generated BDD results against Ground Truth.")
    parser.add_argument("--generated-results", required=True)
    parser.add_argument("--generated-coverage", required=True)
    parser.add_argument("--generated-code-results")
    parser.add_argument("--generated-code-coverage")
    parser.add_argument("--ground-truth-bdd-results")
    parser.add_argument("--ground-truth-bdd-coverage")
    parser.add_argument("--ground-truth-results", required=True)
    parser.add_argument("--ground-truth-coverage", required=True)
    parser.add_argument("--generated-test-root", default=str(DEFAULT_GENERATED_TEST_ROOT))
    parser.add_argument("--ground-truth-root")
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-txt", required=True)
    args = parser.parse_args()

    gen_results = _load_json(Path(args.generated_results).resolve())
    gen_cov = _load_json(Path(args.generated_coverage).resolve())
    gen_code_results = _load_json(Path(args.generated_code_results).resolve()) if args.generated_code_results else None
    gen_code_cov = _load_json(Path(args.generated_code_coverage).resolve()) if args.generated_code_coverage else None
    gt_bdd_results = _load_json(Path(args.ground_truth_bdd_results).resolve()) if args.ground_truth_bdd_results else None
    gt_bdd_cov = _load_json(Path(args.ground_truth_bdd_coverage).resolve()) if args.ground_truth_bdd_coverage else None
    gt_results = _load_json(Path(args.ground_truth_results).resolve())
    gt_cov = _load_json(Path(args.ground_truth_coverage).resolve())
    generated_test_root = Path(args.generated_test_root).resolve()
    ground_truth_root = _resolve_ground_truth_root(args.ground_truth_root)
    generated_text = _read_test_text(generated_test_root)
    ground_truth_text = _read_test_text(ground_truth_root) if ground_truth_root else ""
    generated_categories = _classify_behaviors(generated_text)
    ground_truth_categories = _classify_behaviors(ground_truth_text)
    behavior_quality = _behavioral_quality_summary(generated_categories, ground_truth_categories)

    alignment = _alignment_summary(gen_results, gt_results, behavior_quality)
    payload = {
        "generated_test_quality": {
            "status": gen_results.get("status"),
            "exit_code": gen_results.get("exit_code"),
            "tests": gen_results.get("tests"),
            "passed": gen_results.get("passed"),
            "failed": gen_results.get("failed"),
            "errors": gen_results.get("errors"),
            "skipped": gen_results.get("skipped"),
            "duration_seconds": gen_results.get("duration_seconds"),
            "coverage_percent": round(_coverage_percent(gen_cov), 2),
        },
        "generated_code_coverage": {
            "status": gen_code_results.get("status") if gen_code_results else None,
            "exit_code": gen_code_results.get("exit_code") if gen_code_results else None,
            "tests": gen_code_results.get("tests") if gen_code_results else None,
            "passed": gen_code_results.get("passed") if gen_code_results else None,
            "failed": gen_code_results.get("failed") if gen_code_results else None,
            "errors": gen_code_results.get("errors") if gen_code_results else None,
            "skipped": gen_code_results.get("skipped") if gen_code_results else None,
            "duration_seconds": gen_code_results.get("duration_seconds") if gen_code_results else None,
            "coverage_percent": round(_coverage_percent(gen_code_cov), 2) if gen_code_cov else None,
        },
        "ground_truth_bdd_replay": {
            "status": gt_bdd_results.get("status") if gt_bdd_results else None,
            "exit_code": gt_bdd_results.get("exit_code") if gt_bdd_results else None,
            "tests": gt_bdd_results.get("tests") if gt_bdd_results else None,
            "passed": gt_bdd_results.get("passed") if gt_bdd_results else None,
            "failed": gt_bdd_results.get("failed") if gt_bdd_results else None,
            "errors": gt_bdd_results.get("errors") if gt_bdd_results else None,
            "skipped": gt_bdd_results.get("skipped") if gt_bdd_results else None,
            "duration_seconds": gt_bdd_results.get("duration_seconds") if gt_bdd_results else None,
            "coverage_percent": round(_coverage_percent(gt_bdd_cov), 2) if gt_bdd_cov else None,
        },
        "ground_truth_system_validation": {
            "status": gt_results.get("status"),
            "exit_code": gt_results.get("exit_code"),
            "tests": gt_results.get("tests"),
            "passed": gt_results.get("passed"),
            "failed": gt_results.get("failed"),
            "errors": gt_results.get("errors"),
            "skipped": gt_results.get("skipped"),
            "duration_seconds": gt_results.get("duration_seconds"),
            "coverage_percent": round(_coverage_percent(gt_cov), 2),
        },
        "generated_behavior_coverage": {
            "test_root": str(generated_test_root),
            "categories": generated_categories,
        },
        "ground_truth_behavior_coverage": {
            "test_root": str(ground_truth_root) if ground_truth_root else None,
            "categories": ground_truth_categories,
        },
        "behavior_quality": behavior_quality,
        "behavioral_alignment": alignment,
        "defect_sensitivity": _defect_sensitivity(alignment, behavior_quality),
    }

    out_json = Path(args.out_json).resolve()
    out_txt = Path(args.out_txt).resolve()
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    text = [
        "Generated Test Quality",
        f"- status: {payload['generated_test_quality']['status']}",
        f"- tests: {payload['generated_test_quality']['tests']}",
        f"- passed: {payload['generated_test_quality']['passed']}",
        f"- failed: {payload['generated_test_quality']['failed']}",
        f"- errors: {payload['generated_test_quality']['errors']}",
        f"- coverage_percent: {payload['generated_test_quality']['coverage_percent']}",
        "",
        "Generated Local Code Coverage",
        f"- status: {payload['generated_code_coverage']['status']}",
        f"- tests: {payload['generated_code_coverage']['tests']}",
        f"- passed: {payload['generated_code_coverage']['passed']}",
        f"- failed: {payload['generated_code_coverage']['failed']}",
        f"- errors: {payload['generated_code_coverage']['errors']}",
        f"- coverage_percent: {payload['generated_code_coverage']['coverage_percent']}",
        "",
        "Ground Truth System Validation",
        f"- status: {payload['ground_truth_system_validation']['status']}",
        f"- tests: {payload['ground_truth_system_validation']['tests']}",
        f"- passed: {payload['ground_truth_system_validation']['passed']}",
        f"- failed: {payload['ground_truth_system_validation']['failed']}",
        f"- errors: {payload['ground_truth_system_validation']['errors']}",
        f"- coverage_percent: {payload['ground_truth_system_validation']['coverage_percent']}",
        "",
        "Ground Truth Fixture BDD Replay",
        f"- status: {payload['ground_truth_bdd_replay']['status']}",
        f"- tests: {payload['ground_truth_bdd_replay']['tests']}",
        f"- passed: {payload['ground_truth_bdd_replay']['passed']}",
        f"- failed: {payload['ground_truth_bdd_replay']['failed']}",
        f"- errors: {payload['ground_truth_bdd_replay']['errors']}",
        f"- coverage_percent: {payload['ground_truth_bdd_replay']['coverage_percent']}",
        "",
        "Generated Behavior Coverage",
        f"- covered_categories: {', '.join(payload['behavior_quality']['generated_covered_categories']) or 'none'}",
        f"- missing_critical_categories: {', '.join(payload['behavior_quality']['missing_critical_categories']) or 'none'}",
        f"- ground_truth_equivalent_gaps: {', '.join(payload['behavior_quality']['ground_truth_equivalent_gaps']) or 'none'}",
        f"- quality_gate_pass: {payload['behavior_quality']['quality_gate_pass']}",
        "",
        "Behavioral Alignment",
        f"- both_passed: {payload['behavioral_alignment']['both_passed']}",
        f"- aligned: {payload['behavioral_alignment']['aligned']}",
        f"- behavioral_quality_gate_pass: {payload['behavioral_alignment']['behavioral_quality_gate_pass']}",
        f"- generated_failures: {payload['behavioral_alignment']['generated_failures']}",
        f"- ground_truth_failures: {payload['behavioral_alignment']['ground_truth_failures']}",
        "",
        "Defect Sensitivity",
        f"- {payload['defect_sensitivity']}",
    ]
    out_txt.write_text("\n".join(text) + "\n", encoding="utf-8")
    print(out_txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
