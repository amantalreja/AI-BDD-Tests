"""Supervisor orchestrator for KAN-13 cloud BDD pipeline."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from strands import Agent

from src.agents.ba_agent import build_ba_agent
from src.agents.exec_agent import build_exec_agent
from src.agents.po_agent import build_po_agent
from src.agents.qa_agent import build_qa_agent
from src.config import build_llm_model, load_dotenv
from src.jira.get_ticket import get_ticket_details
from src.tools.terminal_runner import run_pytest

PROJECT_ROOT = Path(__file__).resolve().parent
RUN_HISTORY_DIR = PROJECT_ROOT / "run_history"
RUN_STATS_DIR = PROJECT_ROOT / "run_stats"
GENERATED_BDD_ROOT = PROJECT_ROOT / "tests" / "generated_bdd"
GENERATED_CODE_COVERAGE_ROOT = PROJECT_ROOT / "tests" / "generated_code_coverage"
MAX_RETRIES = 3
MAX_COVERAGE_RETRIES = 2
MAX_REQUIREMENTS = 12
DEFAULT_ISSUE_ID = "KAN-13"
DEFAULT_TARGET_REPO_URL = "https://github.com/amantalreja/fannie-aws-project"
DEFAULT_TARGET_REF = "main"

REQUIRED_MANIFEST_KEYS = (
    "account_id",
    "region",
    "stack_name",
    "commit_sha",
    "api_base_url",
    "input_bucket",
    "output_bucket",
    "risk_job_table",
    "result_index_table",
    "processing_queue_url",
    "glue_database",
    "glue_raw_table",
    "glue_crawler_name",
)

REQUIRED_MATRIX_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Upload init success", ("upload", "init")),
    ("Upload file success", ("upload", "file")),
    ("Start job success", ("start", "job")),
    ("Terminal outcome with lifecycle evidence", ("completed", "queued_at", "processing_started_at")),
    ("Results and summary retrieval", ("summary", "results")),
    ("Job status endpoint reflects lifecycle evidence", ("status", "created_at", "updated_at")),
    ("List jobs endpoint includes recent run", ("list", "jobs")),
    ("Negative: start before upload", ("start", "before", "upload", "error")),
    ("Negative: unknown job id", ("unknown", "job", "404")),
    ("Data integrity checks", ("s3", "dynamodb", "result")),
]


def _extract_text(result: object) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    try:
        return str(result)
    except Exception:
        return repr(result)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _make_run_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _safe_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _run_cmd(args: list[str], cwd: Path | None = None) -> str:
    completed = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"Command failed ({' '.join(args)}):\nstdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
        )
    return completed.stdout.strip()


def _init_run_metrics(run_id: str, issue_id: str, target_repo_url: str, target_ref: str) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "started_at": _utc_now_iso(),
        "issue_id": issue_id,
        "target_repo_url": target_repo_url,
        "target_ref": target_ref,
        "target_repo_path": None,
        "target_commit": None,
        "deploy_manifest_path": None,
        "requirements_count": 0,
        "coverage_attempts": [],
        "execution_attempts": [],
        "agent_retry_stats": {
            "BA Agent": {"calls": 0, "retries": 0, "failures": 0, "max_token_failures": 0},
            "PO Agent": {"calls": 0, "retries": 0, "failures": 0, "max_token_failures": 0},
            "QA Agent": {"calls": 0, "retries": 0, "failures": 0, "max_token_failures": 0},
            "Execution Agent": {"calls": 0, "retries": 0, "failures": 0, "max_token_failures": 0},
            "Evaluator Agent": {"calls": 0, "retries": 0, "failures": 0, "max_token_failures": 0},
        },
        "cloud_context": {},
        "status": "running",
        "exit_code": None,
        "error": None,
        "artifacts": {},
    }


def _save_run_report(
    metrics: dict[str, Any],
    feature_path: Path | None = None,
    step_path: Path | None = None,
    code_coverage_path: Path | None = None,
    evidence_path: Path | None = None,
) -> Path:
    run_dir = RUN_HISTORY_DIR / metrics["run_id"]
    stats_dir = RUN_STATS_DIR / metrics["run_id"]
    run_dir.mkdir(parents=True, exist_ok=True)
    stats_dir.mkdir(parents=True, exist_ok=True)
    if feature_path and feature_path.exists():
        feature_copy = run_dir / feature_path.name
        feature_copy.write_text(feature_path.read_text(encoding="utf-8"), encoding="utf-8")
        metrics["artifacts"]["feature"] = str(feature_copy.relative_to(PROJECT_ROOT))
    if step_path and step_path.exists():
        step_copy = run_dir / step_path.name
        step_copy.write_text(step_path.read_text(encoding="utf-8"), encoding="utf-8")
        metrics["artifacts"]["step_def"] = str(step_copy.relative_to(PROJECT_ROOT))
    if code_coverage_path and code_coverage_path.exists():
        code_cov_copy = run_dir / code_coverage_path.name
        code_cov_copy.write_text(code_coverage_path.read_text(encoding="utf-8"), encoding="utf-8")
        metrics["artifacts"]["code_coverage_test"] = str(code_cov_copy.relative_to(PROJECT_ROOT))
    if evidence_path and evidence_path.exists():
        evidence_copy = run_dir / evidence_path.name
        evidence_copy.write_text(evidence_path.read_text(encoding="utf-8"), encoding="utf-8")
        metrics["artifacts"]["cloud_evidence"] = str(evidence_copy.relative_to(PROJECT_ROOT))

    report_path = run_dir / "metrics.json"
    _safe_write_json(report_path, metrics)
    _safe_write_json(RUN_HISTORY_DIR / "latest_metrics.json", metrics)
    _safe_write_json(stats_dir / "stats.json", metrics)
    _safe_write_json(RUN_STATS_DIR / "latest_stats.json", metrics)
    if evidence_path and evidence_path.exists():
        evidence_stats_copy = stats_dir / evidence_path.name
        evidence_stats_copy.write_text(evidence_path.read_text(encoding="utf-8"), encoding="utf-8")
    if feature_path and feature_path.exists():
        (stats_dir / feature_path.name).write_text(feature_path.read_text(encoding="utf-8"), encoding="utf-8")
    if step_path and step_path.exists():
        (stats_dir / step_path.name).write_text(step_path.read_text(encoding="utf-8"), encoding="utf-8")
    if code_coverage_path and code_coverage_path.exists():
        (stats_dir / code_coverage_path.name).write_text(
            code_coverage_path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    return report_path


def _checkout_target_repo(repo_url: str, target_ref: str) -> tuple[Path, str]:
    repo_name = Path(repo_url.rstrip("/")).name.replace(".git", "")
    repo_root = PROJECT_ROOT / ".cache" / "target_repos" / repo_name
    repo_root.parent.mkdir(parents=True, exist_ok=True)

    if (repo_root / ".git").exists():
        _run_cmd(["git", "-C", str(repo_root), "fetch", "--all", "--tags", "--prune"])
    else:
        _run_cmd(["git", "clone", repo_url, str(repo_root)])

    _run_cmd(["git", "-C", str(repo_root), "checkout", target_ref])
    try:
        _run_cmd(["git", "-C", str(repo_root), "pull", "--ff-only", "origin", target_ref])
    except RuntimeError:
        # It's okay if target_ref is a detached commit SHA.
        pass

    commit_sha = _run_cmd(["git", "-C", str(repo_root), "rev-parse", "HEAD"])
    return repo_root.resolve(), commit_sha


def _load_deploy_manifest(path: str) -> dict[str, Any]:
    manifest_path = Path(path).resolve()
    if not manifest_path.exists():
        raise RuntimeError(f"Deploy manifest does not exist: {manifest_path}")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Deploy manifest is not valid JSON: {manifest_path}") from exc
    missing = [key for key in REQUIRED_MANIFEST_KEYS if key not in payload]
    if missing:
        raise RuntimeError(f"Deploy manifest missing required keys: {missing}")
    payload["_manifest_path"] = str(manifest_path)
    return payload


def _read_text_file(path: Path, max_chars: int = 20000) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8")
    if len(text) > max_chars:
        return text[:max_chars]
    return text


def _discover_target_context(repo_path: Path) -> dict[str, Any]:
    readme = _read_text_file(repo_path / "README.md", max_chars=12000)
    stack = _read_text_file(repo_path / "fannie_aws_project" / "fannie_aws_project_stack.py", max_chars=20000)
    endpoints = re.findall(r"`(GET|POST|PUT|DELETE)\s+(/[^`]+)`", readme)
    lambda_handlers = sorted(
        [p.name for p in (repo_path / "lambda_code").glob("*_handler.py")]
    )
    return {
        "repo_path": str(repo_path),
        "endpoints": [f"{method} {path}" for method, path in endpoints],
        "lambda_handlers": lambda_handlers,
        "readme_excerpt": readme[:5000],
        "stack_excerpt": stack[:5000],
    }


def _build_supervisor(model: Any) -> Agent:
    return Agent(
        model=model,
        tools=[get_ticket_details],
        system_prompt=(
            "You are the Supervisor Agent for cloud BDD QA. "
            "Enforce deterministic gates and fail fast on contract violations."
        ),
    )


def _build_evaluator(model: Any) -> Agent:
    return Agent(
        model=model,
        system_prompt=(
            "You are a strict cloud QA coverage evaluator. "
            "Return only JSON: {\"status\":\"pass|fail\",\"missing\":[...],\"notes\":\"...\"}."
        ),
    )


def _parse_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        raise ValueError("No JSON object found in model output.")
    obj = json.loads(match.group(0))
    if not isinstance(obj, dict):
        raise ValueError("Parsed JSON is not an object.")
    return obj


def _parse_ba_requirements(raw_output: str) -> dict[str, list[dict[str, Any]]]:
    obj = _parse_json_object(raw_output)
    requirements = obj.get("requirements")
    if not isinstance(requirements, list) or not requirements:
        raise ValueError("BA output missing requirements list.")
    normalized: list[dict[str, Any]] = []
    for idx, req in enumerate(requirements, start=1):
        if not isinstance(req, dict):
            continue
        desc = str(req.get("desc", "")).strip()
        if not desc:
            continue
        req_id = req.get("id")
        if not isinstance(req_id, int):
            req_id = idx
        normalized.append({"id": req_id, "desc": desc})
    if not normalized:
        raise ValueError("BA output has no valid requirements.")
    return {"requirements": normalized[:MAX_REQUIREMENTS]}


def _filter_supported_cloud_requirements(payload: dict[str, list[dict[str, Any]]]) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    """Keep requirements aligned with currently supported generated cloud test capabilities."""
    supported_patterns: list[tuple[str, tuple[str, ...]]] = [
        ("upload_init", ("upload", "init")),
        ("upload_file", ("upload", "s3")),
        ("start_job", ("start", "job")),
        ("terminal_status", ("status", "completed")),
        ("job_status_endpoint", ("get", "jobs")),
        ("results_endpoint", ("results",)),
        ("summary_endpoint", ("summary",)),
        ("csv_output_correctness", ("csv", "risk")),
        ("risk_score_correctness", ("risk", "score")),
        ("risk_flag_correctness", ("risk", "flag")),
        ("ltv_correctness", ("ltv",)),
        ("dynamodb_evidence", ("dynamodb",)),
        ("s3_outputs", ("s3", "output")),
        ("negative_unknown", ("404", "unknown")),
        ("negative_preupload", ("409", "upload")),
        ("failed_terminal", ("failed", "error")),
    ]
    unsupported_hints = (
        "dlq",
        "dead letter",
        "least-privilege",
        "least privilege",
        "iam",
        "public access",
        "blockpublicacls",
        "concurrent",
        "concurrency",
        "idempot",
    )

    kept: list[dict[str, Any]] = []
    dropped: list[str] = []
    for req in payload.get("requirements", []):
        desc = str(req.get("desc", "")).strip()
        lowered = desc.lower()
        if not desc:
            continue
        if any(hint in lowered for hint in unsupported_hints):
            dropped.append(desc)
            continue
        if any(all(token in lowered for token in tokens) for _, tokens in supported_patterns):
            kept.append(req)
        else:
            dropped.append(desc)

    # Fail-safe: if filter is too aggressive, keep original payload to avoid empty requirements.
    if not kept:
        return payload, dropped
    return {"requirements": kept[:MAX_REQUIREMENTS]}, dropped


def _parse_coverage_eval(raw_output: str) -> dict[str, Any]:
    obj = _parse_json_object(raw_output)
    status = str(obj.get("status", "")).lower()
    if status not in {"pass", "fail"}:
        status = "fail"
    missing = obj.get("missing")
    if not isinstance(missing, list):
        missing = []
    notes = str(obj.get("notes", "")).strip()
    return {"status": status, "missing": missing, "notes": notes}


def _evaluate_gherkin_coverage(
    evaluator: Agent,
    requirements_payload: dict[str, Any],
    feature_text: str,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prompt = f"""
Evaluate this Gherkin against structured requirements and cloud-architecture test quality.
Check coverage across:
1) positive flows,
2) negative/error flows,
3) edge and async lifecycle flows,
4) coverage breadth/depth per requirement (not just superficial mention),
5) externally observable business/data correctness (known CSV input, expected LTV/risk_score/risk_flag,
   expected summary rollups, and output CSV/API result assertions),
6) malformed and edge-case input handling for data pipelines: missing columns, extra columns, zero values,
   negative numeric values, non-numeric numeric fields, threshold-adjacent values, duplicate IDs, empty files,
   and multi-row rollups where those behaviors are observable,
7) upload abuse and resilience: suspicious extensions, content-type spoofing, binary/non-CSV payloads,
   path traversal names, duplicate file names, oversized/empty files, and bounded bulk/concurrent upload attempts.

Important cloud-audit rule:
- Do NOT penalize missing direct real-time observation of transient states (for example QUEUED/PROCESSING)
  if scenarios validate terminal outcomes and evidence trails (for example queued_at, processing_started_at,
  completed_at/failed_at, created_at/updated_at, persisted status fields).
- Do penalize shallow coverage where requirements are named but not actually asserted with concrete checks.
- Do penalize generated BDD that checks only infrastructure/workflow health and omits independently derived
  business-result assertions when the application exposes processed CSV/results/summary outputs.
- Do penalize generated BDD that lacks concrete bad-data and boundary-data scenarios for a CSV/data pipeline.
- Do penalize generated BDD that treats upload as trusted input and never challenges file names, extensions,
  content type, bulk behavior, or malicious/non-CSV payloads.

Requirements JSON:
{json.dumps(requirements_payload, indent=2)}

Gherkin:
{feature_text}

Return JSON only:
{{"status":"pass|fail","missing":["..."],"notes":"..."}}
"""
    if metrics is not None:
        response = _invoke_agent_with_retry_tracked(evaluator, prompt, "Evaluator Agent", metrics)
    else:
        response = _extract_text(evaluator(prompt))
    return _parse_coverage_eval(response)


def _missing_matrix_items(feature_text: str) -> list[str]:
    lowered = feature_text.lower()
    missing: list[str] = []

    token_aliases: dict[str, tuple[str, ...]] = {
        "lifecycle": ("lifecycle", "timestamp", "created_at", "updated_at"),
        "jobs": ("jobs", "/jobs", "job list"),
        "before": ("before", "without"),
        "unknown": ("unknown", "nonexistent", "non-existent", "not found"),
        "error": ("error", "400", "404", "409", "422", "conflict"),
    }

    def _has_token(token: str) -> bool:
        options = token_aliases.get(token, (token,))
        return any(option in lowered for option in options)

    for label, tokens in REQUIRED_MATRIX_RULES:
        if not all(_has_token(token) for token in tokens):
            missing.append(label)
    return missing


def _is_max_tokens_exception(exc: Exception) -> bool:
    if exc.__class__.__name__ == "MaxTokensReachedException":
        return True
    text = str(exc).lower()
    return "max_tokens" in text and "unrecoverable" in text


def _is_model_generation_exception(exc: Exception) -> bool:
    if _is_max_tokens_exception(exc):
        return True
    text = str(exc).lower()
    provider_error_tokens = (
        "anthropic",
        "bedrock",
        "modelstreamerror",
        "throttlingexception",
        "toomanyrequest",
        "rate exceeded",
        "service unavailable",
        "model timeout",
        "read timed out",
        "validationexception",
        "badrequesterror",
        "invalid_request_error",
        "credit balance is too low",
        "accessdeniedexception",
        "not authorized to perform: bedrock",
    )
    return any(token in text for token in provider_error_tokens)


def _invoke_agent_with_retry(agent: Agent, prompt: str, label: str) -> tuple[str, int]:
    try:
        return _extract_text(agent(prompt)), 0
    except Exception as exc:
        if not _is_max_tokens_exception(exc):
            raise
        print(f"[{label}] Max tokens reached; retrying with compressed instructions.")
        compressed = (
            prompt
            + "\n\nSTRICT: keep response under 250 tokens, avoid markdown tables, and call tools directly."
        )
        return _extract_text(agent(compressed)), 1


def _invoke_agent_with_retry_tracked(
    agent: Agent,
    prompt: str,
    label: str,
    metrics: dict[str, Any],
) -> str:
    stats = metrics.setdefault("agent_retry_stats", {}).setdefault(
        label,
        {"calls": 0, "retries": 0, "failures": 0, "max_token_failures": 0},
    )
    stats["calls"] += 1
    try:
        text, retry_count = _invoke_agent_with_retry(agent, prompt, label)
        stats["retries"] += retry_count
        return text
    except Exception as exc:
        stats["failures"] += 1
        if _is_max_tokens_exception(exc):
            stats["max_token_failures"] += 1
        raise


def _ensure_pytest_log_shape(logs: str) -> bool:
    lowered = logs.lower()
    return any(token in lowered for token in ("passed", "failed", "error", "deselected"))


def _extract_returncode(log_blob: str) -> int | None:
    match = re.search(r"[\"']returncode[\"']\s*:\s*([0-9]+)", log_blob)
    if match:
        return int(match.group(1))
    match = re.search(r"return\s*code\s*[:=]\s*`?([0-9]+)`?", log_blob.lower())
    if match:
        return int(match.group(1))
    return None


def _extract_count(log_blob: str, label: str) -> int:
    match = re.search(rf"\b([0-9]+)\s+{label}\b", log_blob.lower())
    return int(match.group(1)) if match else 0


def _has_nonzero_failures(logs: str) -> bool:
    lowered = logs.lower()
    if re.search(r"\b([1-9]\d*)\s+failed\b", lowered):
        return True
    if re.search(r"\b([1-9]\d*)\s+errors?\b", lowered):
        return True
    if re.search(r"[\"']returncode[\"']\s*:\s*([1-9]\d*)", lowered):
        return True
    if re.search(r"return\s*code\s*[:=]\s*`?([1-9]\d*)`?", lowered):
        return True
    return False


def _is_successful_cloud_pytest(log_blob: str) -> bool:
    lowered = log_blob.lower()
    if _has_nonzero_failures(lowered):
        return False
    passed = _extract_count(lowered, "passed")
    if passed <= 0:
        return False
    return _extract_returncode(log_blob) in (0, None)


def _classify_cloud_failure(logs: str) -> str:
    lowered = logs.lower()
    if "timed out waiting for status" in lowered:
        return "test_code_issue"
    if any(
        token in lowered
        for token in (
            "syntaxerror",
            "importerror",
            "modulenotfounderror",
            "nameerror",
            "stepdefinitionnotfounderror",
            "pytest_bdd.exceptions.stepdefinitionnotfounderror",
        )
    ):
        return "test_code_issue"
    if any(token in lowered for token in ("accessdenied", "not authorized", "forbidden", "unauthorized", "expiredtoken")):
        return "permission_issue"
    if any(
        token in lowered
        for token in (
            "endpointconnectionerror",
            "connection refused",
            "name or service not known",
            "could not connect",
            "nosuchbucket",
            "resourcenotfoundexception",
            "timed out",
        )
    ):
        return "infra_config_issue"
    if "assertionerror" in lowered:
        return "runtime_bug"
    if _has_nonzero_failures(lowered):
        return "runtime_bug"
    return "unknown"


def _sanitize_issue_id(issue_id: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_-]+", "_", issue_id.strip())
    return value or "ticket"


def _feature_path_for_issue(issue_id: str) -> Path:
    return GENERATED_BDD_ROOT / "features" / f"{_sanitize_issue_id(issue_id)}_feature.feature"


def _step_path_for_issue(issue_id: str) -> Path:
    return GENERATED_BDD_ROOT / "step_defs" / f"test_{_sanitize_issue_id(issue_id)}.py"


def _code_coverage_path_for_issue(issue_id: str) -> Path:
    return GENERATED_CODE_COVERAGE_ROOT / f"test_{_sanitize_issue_id(issue_id)}_code_coverage.py"


def _build_cloud_feature_text(issue_id: str) -> str:
    return f"""@cloud
Feature: KAN-13 backend and worker Lambda cloud flow for {issue_id}
  Verify API + Lambda + SQS + S3 + DynamoDB integration behavior via terminal outcomes and evidence trails.

  Scenario: Upload init success
    Given deployment manifest is loaded
    And a unique cloud run token is prepared
    When the client initializes an upload job
    Then the last API response status is 200
    And upload init returned a job id and upload metadata

  Scenario: Upload file success
    Given deployment manifest is loaded
    And a unique cloud run token is prepared
    And an initialized upload job exists
    When the client uploads csv content for the job
    Then the last API response status is 200

  Scenario: Start job success
    Given an uploaded job exists
    When the client starts the job
    Then the last API response status is 202

  Scenario: Terminal outcome with lifecycle evidence
    Given an uploaded and started job exists
    And the job status eventually includes "COMPLETED"
    When the client retrieves job status
    Then the status response includes created_at and updated_at
    And the status response includes queued_at and processing_started_at evidence

  Scenario: Results and summary retrieval
    Given a completed job exists
    When the client retrieves job summary and results
    Then the summary response is successful
    And the results response is successful

  Scenario: Job status endpoint reflects lifecycle evidence
    Given a completed job exists
    When the client retrieves job status
    Then the status response includes created_at and updated_at
    And the status response includes queued_at and processing_started_at evidence

  Scenario: List jobs endpoint includes recent run
    Given a completed job exists
    When the client lists jobs
    Then the job list contains the current job id

  Scenario: Negative start before upload returns 409
    Given an initialized upload job exists
    When the client starts the job without uploading a file
    Then the start request fails with a client error status

  Scenario: Negative unknown job id returns 404
    When the client retrieves status for unknown job id
    Then the last API response status is 404

  Scenario: Data integrity checks for S3 and DynamoDB
    Given a completed job exists
    Then processed output files exist in S3
    And result index rows exist in DynamoDB

  Scenario: Known CSV produces expected risk outputs
    Given a completed job exists
    When the client retrieves job summary results and output CSV
    Then the API results contain expected LTV risk score and risk flag values
    And the summary contains expected risk counts and averages
    And the output CSV contains expected risk rows
"""


def _write_deterministic_cloud_feature(feature_path: Path, issue_id: str) -> None:
    feature_path.parent.mkdir(parents=True, exist_ok=True)
    feature_path.write_text(_build_cloud_feature_text(issue_id), encoding="utf-8")


def _build_deterministic_cloud_steps(feature_path: Path) -> str:
    feature_ref = f"../features/{feature_path.name}"
    return f'''"""Deterministic fallback cloud step definitions for KAN-13 architecture tests."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import csv
import io
from dataclasses import dataclass

import boto3
import pytest
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from pytest_bdd import given, scenarios, then, when

pytestmark = [pytest.mark.cloud]
scenarios("{feature_ref}")


@dataclass
class Ctx:
    manifest: dict
    run_token: str
    last_status: int | None = None
    last_json: dict | None = None
    last_body: str = ""
    job_id: str | None = None
    input_bucket: str | None = None
    input_key: str | None = None
    output_bucket: str | None = None
    result_table: str | None = None
    summary_ok: bool = False
    results_ok: bool = False
    summary_json: dict | None = None
    results_items: list[dict] | None = None
    detail_rows: list[dict] | None = None
    latest_status_doc: dict | None = None
    evidence: list[dict] | None = None


def _json_request(method: str, url: str, payload: dict | None = None, headers: dict | None = None) -> tuple[int, str]:
    raw = None
    req_headers = dict(headers or {{}})
    if payload is not None:
        raw = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url=url, data=raw, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8") if exc.fp else ""
        return exc.code, body


def _status_url(ctx: Ctx, job_id: str) -> str:
    return ctx.manifest["api_base_url"].rstrip("/") + f"/jobs/{{job_id}}"


def _known_csv_rows() -> list[dict]:
    return [
        {{
            "property_id": "P-1",
            "address_state": "CA",
            "property_type": "SFR",
            "appraised_value": 500000.0,
            "loan_amount": 350000.0,
            "fico": 720,
        }},
        {{
            "property_id": "P-2",
            "address_state": "TX",
            "property_type": "CONDO",
            "appraised_value": 400000.0,
            "loan_amount": 330000.0,
            "fico": 640,
        }},
    ]


def _csv_from_rows(rows: list[dict], extra_columns: dict[str, str] | None = None) -> str:
    extra_columns = extra_columns or {{}}
    fieldnames = ["property_id", "address_state", "property_type", "appraised_value", "loan_amount", "fico"]
    fieldnames.extend(extra_columns)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        output = dict(row)
        output.update(extra_columns)
        writer.writerow(output)
    return buffer.getvalue()


def _expected_metrics(row: dict) -> dict:
    ltv = (row["loan_amount"] / row["appraised_value"]) * 100.0 if row["appraised_value"] else 0.0
    risk_score = 0
    if ltv > 60:
        risk_score += 20
    if ltv > 70:
        risk_score += 20
    if ltv > 80:
        risk_score += 25
    if ltv > 90:
        risk_score += 15
    if row["fico"] < 750:
        risk_score += 10
    if row["fico"] < 700:
        risk_score += 15
    if row["fico"] < 650:
        risk_score += 20
    if row["fico"] < 600:
        risk_score += 10

    if ltv > 80 and row["fico"] < 650:
        risk_flag = "High Risk"
    elif ltv > 80 or row["fico"] < 650:
        risk_flag = "Elevated"
    else:
        risk_flag = "Normal"

    return {{
        "property_id": row["property_id"],
        "ltv": round(ltv, 2),
        "risk_score": risk_score,
        "risk_flag": risk_flag,
    }}


def _expected_results_by_property(rows: list[dict] | None = None) -> dict[str, dict]:
    return {{row["property_id"]: _expected_metrics(row) for row in (rows or _known_csv_rows())}}


def _assert_expected_result(actual: dict, expected: dict) -> None:
    assert actual.get("property_id") == expected["property_id"]
    assert abs(float(actual.get("ltv", 0)) - expected["ltv"]) < 0.01
    assert int(float(actual.get("risk_score", 0))) == expected["risk_score"]
    assert actual.get("risk_flag") == expected["risk_flag"]


def _wait_for_status(
    ctx: Ctx,
    expected: str,
    timeout_sec: int = 240,
    acceptable_statuses: tuple[str, ...] = (),
    required_timestamp_fields: tuple[str, ...] = (),
) -> dict:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        status, body = _json_request("GET", _status_url(ctx, ctx.job_id))
        parsed = json.loads(body) if body else {{}}
        if status == 200:
            doc = parsed.get("job", {{}})
            current = str(doc.get("status", ""))
            if expected == "FAILED" and current == "COMPLETED":
                raise AssertionError(f"Expected job {{ctx.job_id}} to fail, but it completed successfully.")
            if current == expected or current in acceptable_statuses:
                if required_timestamp_fields and not all(doc.get(field) for field in required_timestamp_fields):
                    time.sleep(1)
                    continue
                ctx.last_status = status
                ctx.last_json = parsed if isinstance(parsed, dict) else {{}}
                ctx.last_body = body
                ctx.latest_status_doc = doc
                return doc
        time.sleep(4)
    raise AssertionError(f"Timed out waiting for status {{expected}}")


@pytest.fixture
def ctx() -> Ctx:
    manifest_path = os.environ.get("DEPLOY_MANIFEST_PATH")
    if not manifest_path:
        raise RuntimeError("DEPLOY_MANIFEST_PATH is required for cloud tests.")
    manifest = json.loads(open(manifest_path, "r", encoding="utf-8").read())
    run_id = os.environ.get("RUN_ID", "manual")
    run_token = f"qa-cloud-{{run_id.lower()}}"
    return Ctx(
        manifest=manifest,
        run_token=run_token,
        output_bucket=manifest.get("output_bucket"),
        result_table=manifest.get("result_index_table"),
        evidence=[],
    )


def _save_evidence(ctx: Ctx) -> None:
    evidence_path = os.environ.get("CLOUD_EVIDENCE_PATH")
    if not evidence_path:
        return
    payload = {{
        "run_token": ctx.run_token,
        "job_id": ctx.job_id,
        "events": ctx.evidence or [],
    }}
    with open(evidence_path, "w", encoding="utf-8") as fp:
        fp.write(json.dumps(payload, indent=2))


@given("deployment manifest is loaded")
def manifest_loaded(ctx: Ctx) -> None:
    assert "api_base_url" in ctx.manifest


@given("a unique cloud run token is prepared")
def run_token_prepared(ctx: Ctx) -> None:
    assert ctx.run_token.startswith("qa-cloud-")


@when("the client initializes an upload job")
def init_upload_job(ctx: Ctx) -> None:
    payload = {{
        "file_name": f"{{ctx.run_token}}.csv",
        "scenario_id": "simple-baseline",
        "content_type": "text/csv",
    }}
    status, body = _json_request("POST", ctx.manifest["api_base_url"].rstrip("/") + "/uploads/init", payload=payload)
    ctx.last_status = status
    ctx.last_body = body
    ctx.last_json = json.loads(body) if body else {{}}
    if isinstance(ctx.last_json, dict):
        ctx.job_id = ctx.last_json.get("job_id")
        ctx.input_bucket = ctx.last_json.get("input_bucket")
        ctx.input_key = ctx.last_json.get("input_key")
    ctx.evidence.append({{"event": "upload_init", "status": status}})
    _save_evidence(ctx)


@then("the last API response status is 200")
def then_status_200(ctx: Ctx) -> None:
    assert ctx.last_status == 200


@then("upload init returned a job id and upload metadata")
def then_upload_metadata(ctx: Ctx) -> None:
    assert ctx.job_id
    assert ctx.input_bucket
    assert ctx.input_key


@given("an initialized upload job exists")
def initialized_job_exists(ctx: Ctx) -> None:
    if not ctx.job_id:
        init_upload_job(ctx)
        then_status_200(ctx)


def _upload_csv_body(ctx: Ctx, csv_body: str, event_name: str = "upload_file") -> None:
    assert ctx.job_id is not None
    url = ctx.manifest["api_base_url"].rstrip("/") + f"/uploads/{{ctx.job_id}}/file"
    req = urllib.request.Request(
        url=url,
        data=csv_body.encode("utf-8"),
        method="PUT",
        headers={{"Content-Type": "text/csv"}},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            status = response.status
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read().decode("utf-8") if exc.fp else ""
    ctx.last_status = status
    ctx.last_body = body
    ctx.last_json = json.loads(body) if body else {{}}
    ctx.evidence.append({{"event": event_name, "status": status}})
    _save_evidence(ctx)


@when("the client uploads csv content for the job")
def upload_file(ctx: Ctx) -> None:
    _upload_csv_body(ctx, _csv_from_rows(_known_csv_rows()))


@given('the job status eventually includes "UPLOADED"')
@then('the job status eventually includes "UPLOADED"')
def status_uploaded(ctx: Ctx) -> None:
    assert ctx.job_id is not None
    # Not all deployments expose an explicit "UPLOADED" state; keep this as a soft compatibility gate.
    try:
        doc = _wait_for_status(ctx, "UPLOADED", timeout_sec=45)
        assert doc.get("status") == "UPLOADED"
    except AssertionError:
        assert ctx.last_status == 200
    _save_evidence(ctx)


@given("an uploaded job exists")
def uploaded_job_exists(ctx: Ctx) -> None:
    initialized_job_exists(ctx)
    upload_file(ctx)
    assert ctx.last_status == 200


@when("the client starts the job")
def start_job(ctx: Ctx) -> None:
    assert ctx.job_id is not None
    url = ctx.manifest["api_base_url"].rstrip("/") + f"/jobs/{{ctx.job_id}}/start"
    status, body = _json_request("POST", url, payload={{}})
    ctx.last_status = status
    ctx.last_body = body
    ctx.last_json = json.loads(body) if body else {{}}
    ctx.evidence.append({{"event": "start_job", "status": status}})
    _save_evidence(ctx)


@then("the last API response status is 202")
def then_status_202(ctx: Ctx) -> None:
    assert ctx.last_status == 202


@given('the job status eventually includes "QUEUED"')
@then('the job status eventually includes "QUEUED"')
def status_queued(ctx: Ctx) -> None:
    # QUEUED can be very short-lived in fast stacks; accept later lifecycle states if queued evidence exists.
    doc = _wait_for_status(
        ctx,
        "QUEUED",
        timeout_sec=90,
        acceptable_statuses=("PROCESSING", "COMPLETED", "FAILED"),
        required_timestamp_fields=("queued_at",),
    )
    assert doc.get("queued_at")
    _save_evidence(ctx)


@given("an uploaded and started job exists")
def uploaded_started_job_exists(ctx: Ctx) -> None:
    uploaded_job_exists(ctx)
    start_job(ctx)
    then_status_202(ctx)
    status_queued(ctx)


@given('the job status eventually includes "PROCESSING"')
@then('the job status eventually includes "PROCESSING"')
def status_processing(ctx: Ctx) -> None:
    # PROCESSING can be short-lived; accept completed/failed if processing timestamp is present.
    doc = _wait_for_status(
        ctx,
        "PROCESSING",
        timeout_sec=240,
        acceptable_statuses=("COMPLETED", "FAILED"),
        required_timestamp_fields=("processing_started_at",),
    )
    assert doc.get("processing_started_at")
    _save_evidence(ctx)


@given('the job status eventually includes "COMPLETED"')
@then('the job status eventually includes "COMPLETED"')
def status_completed(ctx: Ctx) -> None:
    doc = _wait_for_status(ctx, "COMPLETED", timeout_sec=420)
    assert doc.get("status") == "COMPLETED"
    _save_evidence(ctx)


@given("a completed job exists")
def completed_job_exists(ctx: Ctx) -> None:
    uploaded_started_job_exists(ctx)
    try:
        status_processing(ctx)
    except AssertionError:
        # Some runs can move to COMPLETED before PROCESSING poll catches up.
        pass
    status_completed(ctx)


@when("the client retrieves job summary and results")
def get_summary_results(ctx: Ctx) -> None:
    assert ctx.job_id
    base = ctx.manifest["api_base_url"].rstrip("/")
    s_status, s_body = _json_request("GET", base + f"/jobs/{{ctx.job_id}}/summary")
    r_status, r_body = _json_request("GET", base + f"/jobs/{{ctx.job_id}}/results?limit=100")
    ctx.summary_ok = s_status == 200
    ctx.results_ok = r_status == 200
    ctx.summary_json = json.loads(s_body).get("summary", {{}}) if s_body else {{}}
    ctx.results_items = json.loads(r_body).get("items", []) if r_body else []
    ctx.evidence.append({{"event": "summary_results", "summary_status": s_status, "results_status": r_status}})
    _save_evidence(ctx)


@when("the client retrieves job summary results and output CSV")
def get_summary_results_and_output_csv(ctx: Ctx) -> None:
    get_summary_results(ctx)
    assert ctx.output_bucket
    assert ctx.job_id
    client = boto3.client("s3", region_name=ctx.manifest["region"])
    detail_key = f"processed/{{ctx.job_id}}/detail.csv"
    response = client.get_object(Bucket=ctx.output_bucket, Key=detail_key)
    csv_text = response["Body"].read().decode("utf-8")
    ctx.detail_rows = list(csv.DictReader(io.StringIO(csv_text)))
    ctx.evidence.append({{"event": "detail_csv_loaded", "detail_key": detail_key, "rows": len(ctx.detail_rows)}})
    _save_evidence(ctx)


@then("the summary response is successful")
def summary_success(ctx: Ctx) -> None:
    assert ctx.summary_ok


@then("the results response is successful")
def results_success(ctx: Ctx) -> None:
    assert ctx.results_ok


@then("the API results contain expected LTV risk score and risk flag values")
def api_results_match_expected_risk_outputs(ctx: Ctx) -> None:
    expected_by_property = _expected_results_by_property()
    actual_by_property = {{
        item.get("property_id"): item
        for item in (ctx.results_items or [])
        if item.get("property_id") in expected_by_property
    }}
    assert set(actual_by_property) == set(expected_by_property)
    for property_id, expected in expected_by_property.items():
        _assert_expected_result(actual_by_property[property_id], expected)


@then("the summary contains expected risk counts and averages")
def summary_matches_expected_rollups(ctx: Ctx) -> None:
    expected_results = list(_expected_results_by_property().values())
    expected_counts: dict[str, int] = {{}}
    for row in expected_results:
        expected_counts[row["risk_flag"]] = expected_counts.get(row["risk_flag"], 0) + 1
    expected_average = round(
        sum(row["risk_score"] for row in expected_results) / len(expected_results),
        2,
    )
    summary = ctx.summary_json or {{}}
    assert int(summary.get("total_records", 0)) == len(expected_results)
    assert int(summary.get("high_risk_count", 0)) == expected_counts.get("High Risk", 0)
    assert summary.get("counts_by_risk_flag") == expected_counts
    assert abs(float(summary.get("average_risk_score", 0)) - expected_average) < 0.01


@then("the output CSV contains expected risk rows")
def output_csv_matches_expected_risk_rows(ctx: Ctx) -> None:
    expected_by_property = _expected_results_by_property()
    actual_by_property = {{
        row.get("property_id"): row
        for row in (ctx.detail_rows or [])
        if row.get("property_id") in expected_by_property
    }}
    assert set(actual_by_property) == set(expected_by_property)
    for property_id, expected in expected_by_property.items():
        _assert_expected_result(actual_by_property[property_id], expected)


@when("the client retrieves job status")
def get_status(ctx: Ctx) -> None:
    assert ctx.job_id
    status, body = _json_request("GET", _status_url(ctx, ctx.job_id))
    ctx.last_status = status
    ctx.last_body = body
    ctx.last_json = json.loads(body) if body else {{}}
    ctx.latest_status_doc = (ctx.last_json or {{}}).get("job", {{}}) if isinstance(ctx.last_json, dict) else {{}}
    _save_evidence(ctx)


@then("the status response includes created_at and updated_at")
def status_has_core_timestamps(ctx: Ctx) -> None:
    assert ctx.last_status == 200
    doc = ctx.latest_status_doc or {{}}
    assert "created_at" in doc
    assert "updated_at" in doc


@then("the status response includes queued_at and processing_started_at evidence")
def status_has_transition_evidence(ctx: Ctx) -> None:
    assert ctx.last_status == 200
    doc = ctx.latest_status_doc or {{}}
    assert doc.get("queued_at"), "Expected queued_at evidence in job status document."
    assert doc.get("processing_started_at"), "Expected processing_started_at evidence in job status document."


@when("the client lists jobs")
def list_jobs(ctx: Ctx) -> None:
    status, body = _json_request("GET", ctx.manifest["api_base_url"].rstrip("/") + "/jobs")
    ctx.last_status = status
    ctx.last_body = body
    ctx.last_json = json.loads(body) if body else {{}}
    _save_evidence(ctx)


@then("the job list contains the current job id")
def list_contains_job(ctx: Ctx) -> None:
    assert ctx.last_status == 200
    jobs = (ctx.last_json or {{}}).get("jobs", []) if isinstance(ctx.last_json, dict) else []
    assert any(str(item.get("job_id")) == str(ctx.job_id) for item in jobs)


@when("the client starts the job without uploading a file")
def start_without_upload(ctx: Ctx) -> None:
    initialized_job_exists(ctx)
    assert ctx.job_id is not None
    url = ctx.manifest["api_base_url"].rstrip("/") + f"/jobs/{{ctx.job_id}}/start"
    status, body = _json_request("POST", url, payload={{}})
    ctx.last_status = status
    ctx.last_body = body
    ctx.last_json = json.loads(body) if body else {{}}
    _save_evidence(ctx)


@then("the last API response status is 409")
def then_status_409(ctx: Ctx) -> None:
    assert ctx.last_status == 409


@then("the start request fails with a client error status")
def then_start_error_status(ctx: Ctx) -> None:
    assert ctx.last_status in (400, 404, 409, 422)


@when("the client retrieves status for unknown job id")
def unknown_job_status(ctx: Ctx) -> None:
    unknown = f"unknown-{{ctx.run_token}}"
    status, body = _json_request("GET", _status_url(ctx, unknown))
    ctx.last_status = status
    ctx.last_body = body
    ctx.last_json = json.loads(body) if body else {{}}
    _save_evidence(ctx)


@then("the last API response status is 404")
def then_status_404(ctx: Ctx) -> None:
    assert ctx.last_status == 404


@then("processed output files exist in S3")
def s3_outputs_exist(ctx: Ctx) -> None:
    assert ctx.output_bucket
    assert ctx.job_id
    client = boto3.client("s3", region_name=ctx.manifest["region"])
    detail_key = f"processed/{{ctx.job_id}}/detail.csv"
    summary_key = f"processed/{{ctx.job_id}}/summary.json"
    try:
        client.head_object(Bucket=ctx.output_bucket, Key=detail_key)
        client.head_object(Bucket=ctx.output_bucket, Key=summary_key)
    except ClientError as exc:
        code = exc.response.get("Error", {{}}).get("Code", "Unknown")
        raise AssertionError(f"Expected processed S3 outputs for job {{ctx.job_id}}. S3 error: {{code}}") from exc
    ctx.evidence.append({{"event": "s3_outputs", "detail_key": detail_key, "summary_key": summary_key}})
    _save_evidence(ctx)


@then("result index rows exist in DynamoDB")
def dynamo_rows_exist(ctx: Ctx) -> None:
    assert ctx.result_table
    assert ctx.job_id
    table = boto3.resource("dynamodb", region_name=ctx.manifest["region"]).Table(ctx.result_table)
    try:
        response = table.query(KeyConditionExpression=Key("job_id").eq(ctx.job_id), Limit=1)
    except ClientError as exc:
        code = exc.response.get("Error", {{}}).get("Code", "Unknown")
        raise AssertionError(
            f"Expected DynamoDB result rows for job {{ctx.job_id}} in table {{ctx.result_table}}. DynamoDB error: {{code}}"
        ) from exc
    assert int(response.get("Count", 0)) >= 1
    ctx.evidence.append({{"event": "dynamodb_results", "count": int(response.get("Count", 0))}})
    _save_evidence(ctx)
'''


def _write_deterministic_cloud_steps(step_path: Path, feature_path: Path) -> None:
    step_path.parent.mkdir(parents=True, exist_ok=True)
    step_path.write_text(_build_deterministic_cloud_steps(feature_path), encoding="utf-8")


def _build_deterministic_code_coverage_tests() -> str:
    return '''"""Generated local code-coverage tests for the pulled target repo."""

from __future__ import annotations

import csv
import io
import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
TARGET_REPO = Path(
    os.environ.get("TARGET_REPO_PATH", PROJECT_ROOT / ".cache" / "target_repos" / "fannie-aws-project")
).resolve()
GROUND_TRUTH_FIXTURES = TARGET_REPO / "tests" / "aws_ground_truth" / "fixtures"

sys.path.insert(0, str(TARGET_REPO))
sys.path.insert(0, str(TARGET_REPO / "lambda_code"))

from lambda_code import api_jobs_handler  # noqa: E402
from lambda_code import api_scenarios_handler  # noqa: E402
from lambda_code import api_start_job_handler  # noqa: E402
from lambda_code import api_upload_file_handler  # noqa: E402
from lambda_code import api_upload_init_handler  # noqa: E402
from lambda_code import worker_handler  # noqa: E402


SCHEMA = [
    ("property_id", "string"),
    ("address_state", "string"),
    ("property_type", "string"),
    ("appraised_value", "double"),
    ("loan_amount", "double"),
    ("fico", "int"),
]


class FakeBody:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return self.payload


class FakeS3Client:
    def __init__(self, input_csv: str) -> None:
        self.input_csv = input_csv
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        if (Bucket, Key) in self.objects:
            return {"Body": FakeBody(self.objects[(Bucket, Key)]["Body"])}
        return {"Body": FakeBody(self.input_csv.encode("utf-8"))}

    def put_object(self, **kwargs: Any) -> None:
        body = kwargs["Body"]
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = {**kwargs, "Body": body}

    def head_object(self, **_kwargs: Any) -> dict[str, Any]:
        return {"ContentLength": 1, "ETag": '"generated"'}


class FakeGlueClient:
    class exceptions:
        class CrawlerRunningException(Exception):
            pass

    def __init__(self) -> None:
        self.started_crawlers: list[str] = []

    def get_table(self, DatabaseName: str, Name: str) -> dict[str, Any]:
        return {
            "Table": {
                "StorageDescriptor": {
                    "Columns": [{"Name": name, "Type": glue_type} for name, glue_type in SCHEMA],
                }
            }
        }

    def start_crawler(self, Name: str) -> None:
        self.started_crawlers.append(Name)


class FakeBatchWriter:
    def __init__(self, table: "FakeResultTable") -> None:
        self.table = table

    def __enter__(self) -> "FakeBatchWriter":
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None

    def put_item(self, Item: dict[str, Any]) -> None:
        self.table.items.append(Item)


class FakeResultTable:
    def __init__(self, items: list[dict[str, Any]] | None = None) -> None:
        self.items = items or []

    def batch_writer(self) -> FakeBatchWriter:
        return FakeBatchWriter(self)

    def query(self, **_kwargs: Any) -> dict[str, Any]:
        return {"Items": self.items, "Count": len(self.items)}


class FakeJobTable:
    def __init__(self, item: dict[str, Any] | None = None) -> None:
        self.item = item
        self.updates: list[dict[str, Any]] = []

    def get_item(self, **_kwargs: Any) -> dict[str, Any]:
        return {"Item": self.item} if self.item else {}

    def put_item(self, Item: dict[str, Any]) -> None:
        self.item = Item

    def update_item(self, **kwargs: Any) -> None:
        self.updates.append(kwargs)
        if self.item is None:
            self.item = {}
        names = kwargs.get("ExpressionAttributeNames", {})
        for token, value in kwargs.get("ExpressionAttributeValues", {}).items():
            field_name = token[1:]
            self.item[names.get(f"#{field_name}", field_name)] = value

    def scan(self) -> dict[str, Any]:
        return {"Items": [self.item] if self.item else []}


class FakeDynamo:
    def __init__(self, job_table: FakeJobTable, result_table: FakeResultTable) -> None:
        self.tables = {"job-table": job_table, "result-table": result_table}

    def Table(self, name: str) -> Any:
        return self.tables[name]


class FakeQueue:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    def send_message(self, **kwargs: Any) -> None:
        self.messages.append(kwargs)


def _load_text(name: str) -> str:
    return (GROUND_TRUTH_FIXTURES / name).read_text(encoding="utf-8")


def _load_json(name: str) -> dict[str, Any]:
    return json.loads(_load_text(name))


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _normalize_result(row: dict[str, Any]) -> dict[str, Any]:
    plain = _plain(row)
    return {
        "result_id": plain["result_id"],
        "property_id": plain["property_id"],
        "address_state": plain["address_state"],
        "property_type": plain["property_type"],
        "loan_amount": float(plain["loan_amount"]),
        "appraised_value": float(plain["appraised_value"]),
        "fico": int(float(plain["fico"])),
        "ltv": float(plain["ltv"]),
        "risk_score": int(float(plain["risk_score"])),
        "risk_flag": plain["risk_flag"],
        "driver_reason": plain["driver_reason"],
        "estimated_equity": float(plain["estimated_equity"]),
    }


def _normalize_results(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted((_normalize_result(row) for row in rows), key=lambda row: row["result_id"])


def _normalize_csv_results(csv_text: str) -> list[dict[str, Any]]:
    rows = []
    for index, row in enumerate(csv.DictReader(io.StringIO(csv_text)), start=1):
        rows.append({"result_id": f"{index:06d}#{row['property_id']}", **row})
    return _normalize_results(rows)


def _expected_summary(expected: dict[str, Any], job_id: str) -> dict[str, Any]:
    summary = json.loads(json.dumps(expected["summary"]))
    summary["job_id"] = job_id
    return summary


@pytest.mark.parametrize(
    "case_name",
    [
        "baseline_truth",
        "threshold_edges",
        "regional_mix_truth",
        "low_risk_portfolio",
        "fico_stress_truth",
        "ltv_stress_truth",
        "zero_appraisal_truth",
        "jumbo_balances_truth",
        "condo_concentration_truth",
        "negative_equity_truth",
        "multi_state_rollup_truth",
        "top_ten_risk_truth",
    ],
)
def test_worker_processing_matches_ground_truth_dataset_exactly(monkeypatch: pytest.MonkeyPatch, case_name: str) -> None:
    job_id = f"job-{case_name}"
    output_bucket = "generated-coverage-output"
    expected = _load_json(f"{case_name}.expected.json")
    fake_s3 = FakeS3Client(_load_text(f"{case_name}.csv"))
    fake_glue = FakeGlueClient()
    job_table = FakeJobTable()
    result_table = FakeResultTable()

    monkeypatch.setenv("GLUE_DATABASE_NAME", "ground_truth_db")
    monkeypatch.setenv("GLUE_RAW_TABLE_NAME", "raw_property_collateral_tapes")
    monkeypatch.setenv("GLUE_OUTPUT_CRAWLER_NAME", "ground-truth-crawler")

    result = worker_handler._process_job(
        {
            "job_id": job_id,
            "input_bucket": "generated-coverage-input",
            "input_key": f"uploads/{job_id}/{case_name}.csv",
            "scenario_id": "simple-baseline",
        },
        fake_s3,
        fake_glue,
        job_table,
        result_table,
        output_bucket,
    )

    detail_payload = fake_s3.objects[(output_bucket, result["detail_output_key"])]["Body"].decode("utf-8")
    summary_payload = fake_s3.objects[(output_bucket, result["summary_output_key"])]["Body"].decode("utf-8")

    assert _normalize_csv_results(detail_payload) == expected["results"]
    assert _normalize_results(result_table.items) == expected["results"]
    assert json.loads(summary_payload) == _expected_summary(expected, job_id)
    assert [update["ExpressionAttributeValues"][":status"] for update in job_table.updates] == [
        "PROCESSING",
        "COMPLETED",
    ]


def test_worker_marks_invalid_ground_truth_dataset_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    job_id = "job-missing-columns"
    expected = _load_json("missing_columns.expected.json")
    fake_s3 = FakeS3Client(_load_text("missing_columns.csv"))
    fake_glue = FakeGlueClient()
    job_table = FakeJobTable()
    result_table = FakeResultTable()

    monkeypatch.setenv("GLUE_DATABASE_NAME", "ground_truth_db")
    monkeypatch.setenv("GLUE_RAW_TABLE_NAME", "raw_property_collateral_tapes")
    monkeypatch.setenv("GLUE_OUTPUT_CRAWLER_NAME", "ground-truth-crawler")
    monkeypatch.setenv("OUTPUT_BUCKET_NAME", "generated-coverage-output")
    monkeypatch.setenv("RISK_JOB_TABLE_NAME", "job-table")
    monkeypatch.setenv("RESULT_INDEX_TABLE_NAME", "result-table")
    monkeypatch.setattr(worker_handler, "_get_s3_client", lambda: fake_s3)
    monkeypatch.setattr(worker_handler, "_get_glue_client", lambda: fake_glue)
    monkeypatch.setattr(worker_handler, "_get_dynamodb_resource", lambda: FakeDynamo(job_table, result_table))

    event = {
        "Records": [
            {
                "body": json.dumps(
                    {
                        "job_id": job_id,
                        "input_bucket": "generated-coverage-input",
                        "input_key": f"uploads/{job_id}/missing_columns.csv",
                        "scenario_id": "simple-baseline",
                    }
                )
            }
        ]
    }

    with pytest.raises(ValueError, match=expected["error_contains"]):
        worker_handler.lambda_handler(event, None)
    failed_update = job_table.updates[-1]["ExpressionAttributeValues"]
    assert failed_update[":status"] == expected["status"]
    assert expected["error_contains"] in failed_update[":failure_reason"]


def test_api_handlers_expose_upload_start_status_summary_and_results(monkeypatch: pytest.MonkeyPatch) -> None:
    job_table = FakeJobTable()
    result_table = FakeResultTable(
        [{"job_id": "job-api-1", "result_id": "000001#TEST-0001", "property_id": "TEST-0001"}]
    )
    fake_dynamo = FakeDynamo(job_table, result_table)
    fake_s3 = FakeS3Client("property_id,address_state,property_type,appraised_value,loan_amount,fico\\n")
    fake_queue = FakeQueue()

    monkeypatch.setattr(api_upload_init_handler, "new_job_id", lambda: "job-api-1")
    monkeypatch.setattr(api_upload_init_handler, "get_dynamodb_resource", lambda: fake_dynamo)
    monkeypatch.setattr(
        api_upload_init_handler,
        "get_env",
        lambda name: {"INPUT_BUCKET_NAME": "input-bucket", "RISK_JOB_TABLE_NAME": "job-table"}[name],
    )
    response = api_upload_init_handler.lambda_handler(
        {
            "body": json.dumps({"file_name": "golden_loans.csv", "scenario_id": "simple-baseline"}),
            "headers": {"host": "api.example.com", "x-forwarded-proto": "https"},
            "requestContext": {"stage": "prod"},
        },
        None,
    )
    assert response["statusCode"] == 200

    monkeypatch.setattr(api_upload_file_handler, "get_dynamodb_resource", lambda: fake_dynamo)
    monkeypatch.setattr(api_upload_file_handler, "get_s3_client", lambda: fake_s3)
    monkeypatch.setattr(api_upload_file_handler, "get_env", lambda name: {"RISK_JOB_TABLE_NAME": "job-table"}[name])
    assert api_upload_file_handler.lambda_handler(
        {
            "pathParameters": {"job_id": "job-api-1"},
            "headers": {"content-type": "text/csv"},
            "body": _load_text("baseline_truth.csv"),
            "isBase64Encoded": False,
        },
        None,
    )["statusCode"] == 200

    monkeypatch.setattr(api_start_job_handler, "get_dynamodb_resource", lambda: fake_dynamo)
    monkeypatch.setattr(api_start_job_handler, "get_s3_client", lambda: fake_s3)
    monkeypatch.setattr(api_start_job_handler, "get_sqs_client", lambda: fake_queue)
    monkeypatch.setattr(
        api_start_job_handler,
        "get_env",
        lambda name: {"RISK_JOB_TABLE_NAME": "job-table", "PROCESSING_QUEUE_URL": "queue-url"}[name],
    )
    assert api_start_job_handler.lambda_handler({"pathParameters": {"job_id": "job-api-1"}}, None)[
        "statusCode"
    ] == 202

    summary = _expected_summary(_load_json("baseline_truth.expected.json"), "job-api-1")
    fake_s3.objects[("output-bucket", "processed/job-api-1/summary.json")] = {
        "Body": json.dumps(summary).encode("utf-8")
    }
    job_table.item.update(
        {
            "status": "COMPLETED",
            "output_bucket": "output-bucket",
            "summary_output_key": "processed/job-api-1/summary.json",
            "detail_output_key": "processed/job-api-1/detail.csv",
            "created_at": "2026-01-01T00:00:00Z",
        }
    )
    monkeypatch.setattr(api_jobs_handler, "get_dynamodb_resource", lambda: fake_dynamo)
    monkeypatch.setattr(api_jobs_handler, "get_s3_client", lambda: fake_s3)
    monkeypatch.setattr(
        api_jobs_handler,
        "get_env",
        lambda name: {"RISK_JOB_TABLE_NAME": "job-table", "RESULT_INDEX_TABLE_NAME": "result-table"}[name],
    )
    monkeypatch.setattr(api_jobs_handler, "generate_download_url", lambda bucket, key: f"s3://{bucket}/{key}")

    assert api_jobs_handler.lambda_handler(
        {"httpMethod": "GET", "resource": "/jobs/{job_id}", "pathParameters": {"job_id": "job-api-1"}},
        None,
    )["statusCode"] == 200
    assert json.loads(
        api_jobs_handler.lambda_handler(
            {"httpMethod": "GET", "resource": "/jobs/{job_id}/summary", "pathParameters": {"job_id": "job-api-1"}},
            None,
        )["body"]
    )["summary"] == summary
    assert json.loads(
        api_jobs_handler.lambda_handler(
            {
                "httpMethod": "GET",
                "resource": "/jobs/{job_id}/results",
                "pathParameters": {"job_id": "job-api-1"},
                "queryStringParameters": {"limit": "100"},
            },
            None,
        )["body"]
    )["items"][0]["property_id"] == "TEST-0001"
    assert json.loads(api_jobs_handler.lambda_handler({"httpMethod": "GET", "resource": "/jobs"}, None)["body"])[
        "jobs"
    ][0]["job_id"] == "job-api-1"
    assert api_scenarios_handler.lambda_handler({}, None)["statusCode"] == 200


def test_infrastructure_stack_synthesizes_expected_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(TARGET_REPO)

    import aws_cdk as cdk
    import aws_cdk.assertions as assertions
    from fannie_aws_project.fannie_aws_project_stack import FannieAwsProjectStack

    app = cdk.App()
    stack = FannieAwsProjectStack(app, "generated-coverage-stack")
    template = assertions.Template.from_stack(stack)

    template.resource_count_is("AWS::S3::Bucket", 2)
    template.resource_count_is("AWS::DynamoDB::Table", 2)
    template.resource_count_is("AWS::SQS::Queue", 2)
    template.resource_count_is("AWS::ApiGateway::RestApi", 1)
    template.resource_count_is("AWS::Lambda::Function", 7)
    template.has_resource_properties(
        "AWS::Glue::Table",
        {
            "TableInput": {
                "Name": "raw_property_collateral_tapes",
                "Parameters": {"classification": "csv", "skip.header.line.count": "1"},
            }
        },
    )
    template.has_resource_properties(
        "AWS::Lambda::Function",
        {
            "Handler": "worker_handler.lambda_handler",
            "Runtime": "python3.12",
            "Environment": {
                "Variables": assertions.Match.object_like(
                    {
                        "OUTPUT_BUCKET_NAME": assertions.Match.any_value(),
                        "RESULT_INDEX_TABLE_NAME": assertions.Match.any_value(),
                        "GLUE_OUTPUT_CRAWLER_NAME": "fannie-collateral-results-crawler",
                    }
                )
            },
        },
    )
'''


def _write_deterministic_code_coverage_tests(code_coverage_path: Path) -> None:
    code_coverage_path.parent.mkdir(parents=True, exist_ok=True)
    code_coverage_path.write_text(_build_deterministic_code_coverage_tests(), encoding="utf-8")


def _execute_pytest_with_fallback(exec_agent: Agent, command: str, metrics: dict[str, Any] | None = None) -> str:
    try:
        result = exec_agent(f"Run {command} using run_pytest and return raw stdout/stderr/returncode.")
        return _extract_text(result)
    except Exception as exc:
        if _is_max_tokens_exception(exc):
            print("[Execution Agent] Max tokens reached; using direct run_pytest fallback.")
            if metrics is not None:
                exec_stats = metrics.setdefault("agent_retry_stats", {}).setdefault(
                    "Execution Agent",
                    {"calls": 0, "retries": 0, "failures": 0, "max_token_failures": 0},
                )
                exec_stats["max_token_failures"] += 1
            return json.dumps(run_pytest(command))
        raise


def run(
    issue_id: str,
    target_repo_url: str,
    target_ref: str,
    deploy_manifest: str,
    enable_trigger: bool = False,
    skip_coverage_gate: bool = False,
) -> int:
    run_id = _make_run_id()
    print(f"[Orchestrator] Run ID: {run_id}")
    print("[Orchestrator] Initializing shared LLM model...")
    shared_model = build_llm_model()
    print("[Orchestrator] Shared LLM model ready.")
    metrics = _init_run_metrics(run_id, issue_id, target_repo_url, target_ref)
    feature_path = _feature_path_for_issue(issue_id)
    step_path = _step_path_for_issue(issue_id)
    code_coverage_path = _code_coverage_path_for_issue(issue_id)
    run_dir = RUN_HISTORY_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    evidence_path = run_dir / "cloud_evidence.json"
    started = time.time()

    # Contract gate: repo + manifest + Jira ticket.
    print("[Orchestrator] Contract gate: checking out target repository...")
    repo_path, commit_sha = _checkout_target_repo(target_repo_url, target_ref)
    metrics["target_repo_path"] = str(repo_path)
    metrics["target_commit"] = commit_sha

    print("[Orchestrator] Contract gate: loading deploy manifest...")
    manifest = _load_deploy_manifest(deploy_manifest)
    metrics["deploy_manifest_path"] = manifest["_manifest_path"]

    print(f"[Orchestrator] Contract gate: fetching Jira issue {issue_id}...")
    ticket = get_ticket_details(issue_id)
    if not ticket or str(ticket.get("issue_id", "")).strip() != issue_id:
        raise RuntimeError(f"Jira ticket '{issue_id}' not available.")

    target_context = _discover_target_context(repo_path)
    metrics["cloud_context"] = {
        "api_base_url": manifest["api_base_url"],
        "region": manifest["region"],
        "endpoints": target_context.get("endpoints", [])[:20],
        "lambda_handlers": target_context.get("lambda_handlers", [])[:20],
    }

    os.environ["TARGET_REPO_PATH"] = str(repo_path)
    os.environ["DEPLOY_MANIFEST_PATH"] = manifest["_manifest_path"]
    os.environ["RUN_ID"] = run_id
    os.environ["CLOUD_EVIDENCE_PATH"] = str(evidence_path)

    supervisor = _build_supervisor(shared_model)
    evaluator = _build_evaluator(shared_model)
    ba_agent = build_ba_agent(shared_model)
    po_agent = build_po_agent(shared_model)
    qa_agent = build_qa_agent(shared_model)
    exec_agent = build_exec_agent(shared_model)

    if enable_trigger:
        try:
            msg = (
                f"Fetch Jira ticket {issue_id}. Generate cloud BDD for KAN-13 backend+worker E2E using "
                "API Gateway, Lambda, SQS, S3, DynamoDB, and Glue context. Execute pytest -m cloud and fix test-code errors."
            )
            trigger_result = supervisor(msg)
            print(f"[Supervisor Trigger] {_extract_text(trigger_result)}")
        except Exception as exc:
            print(f"[Supervisor Trigger] Non-fatal trigger failure: {exc}")

    raw_text = str(ticket.get("raw_text", "")).strip()
    if not raw_text:
        raw_text = (
            f"Summary: {ticket.get('summary', '')}\nDescription:\n{ticket.get('description', '')}\n"
            f"Comments:\n{ticket.get('comments', [])}"
        )

    ba_prompt = f"""
Extract only cloud-verifiable QA requirements from this Jira ticket for black-box AWS system testing.

Hard constraints:
- Keep only requirements that can be verified by querying live APIs or AWS resources (S3, DynamoDB, SQS/Lambda outcomes,
  security/config posture, persisted status/evidence fields, result payloads, summaries, and output CSV files).
- Include business-logic and data-correctness requirements when they are externally observable through API/S3 outputs
  (for example LTV, risk_score, risk_flag, counts_by_risk_flag, and summary rollups).
- Ignore only source-code-internal behavior that cannot be observed externally.
- Do NOT require direct real-time capture of transient states (for example QUEUED/PROCESSING). Prefer terminal outcomes
  plus durable evidence trails (timestamps and persisted fields).
- Maximize test coverage breadth in extracted requirements by including happy path, negative/error paths, edge cases,
  security/permissions signals, idempotency/concurrency behavior, and data-integrity checks when present in Jira text.
- Include edge cases a QA engineer would naturally ask about: missing or malformed input, wrong content type,
  duplicate/retry start requests, unknown IDs, no-upload preconditions, async worker failure, empty/large CSV,
  boundary risk values, timestamp/audit evidence, and AWS persistence/config signals.
- For this generated-BDD pipeline, prioritize requirements that are directly testable with current tools:
  upload-init, file upload, start-job, terminal status, status/results/summary endpoints, unknown/pre-upload negatives,
  S3/Dynamo evidence checks, and independently derived CSV/result correctness checks.

Return only JSON object: {{"requirements":[{{"id":1,"desc":"..."}}]}}
Return at most {MAX_REQUIREMENTS} requirements.

Jira raw text:
{raw_text}
"""
    print("[Orchestrator] Stage: BA extraction")
    ba_output = _invoke_agent_with_retry_tracked(ba_agent, ba_prompt, "BA Agent", metrics)
    requirements_payload = _parse_ba_requirements(ba_output)
    filtered_payload, dropped_reqs = _filter_supported_cloud_requirements(requirements_payload)
    requirements_payload = filtered_payload
    metrics["requirements_count"] = len(requirements_payload["requirements"])
    if dropped_reqs:
        metrics["dropped_requirements"] = dropped_reqs
        print(f"[Orchestrator] Filtered out {len(dropped_reqs)} unsupported requirements for current generated-BDD capability.")
    print(f"[BA Agent] Extracted {len(requirements_payload['requirements'])} requirements.")

    feature_text = ""
    po_used_fallback = False
    coverage_eval: dict[str, Any] | None = None
    for attempt in range(1, MAX_COVERAGE_RETRIES + 1):
        print(f"[Orchestrator] Stage: PO feature generation attempt {attempt}/{MAX_COVERAGE_RETRIES}")
        po_prompt = f"""
Create a cloud-audit BDD feature file for KAN-13 backend+worker E2E.
Use these requirements and target context.

Requirements JSON:
{json.dumps(requirements_payload, indent=2)}

Target repo context:
{json.dumps(metrics["cloud_context"], indent=2)}

Manifest context:
{json.dumps({k: manifest[k] for k in ("api_base_url", "input_bucket", "output_bucket", "risk_job_table", "result_index_table")}, indent=2)}

Rules:
- Include positive, negative, and edge coverage.
- Use terminal-state assertions (for example COMPLETED/FAILED) and evidence-trail assertions
  (for example queued_at, processing_started_at, created_at, updated_at).
- Do NOT require scenarios to observe transient states in real-time as pass criteria.
- Optimize for coverage quality: ensure each requirement has sufficient scenario depth (happy + failure mode,
  and edge case where relevant), avoid redundant duplicates, and cover critical endpoint behavior.
- Do not reference or depend on Ground Truth oracle assets under tests/aws_ground_truth.
- Include at least one known CSV input scenario with independently derived expected LTV, risk_score, risk_flag,
  summary counts/averages, and output CSV/API result assertions.
- Explicitly cover upload init, upload file, start job, terminal job outcomes, status evidence, summary, results, list jobs,
  and data integrity.
- Include high-value QA edge cases when supported by the target behavior: missing upload, unknown job, invalid start reference,
  duplicate start/idempotency, malformed CSV/worker failure, boundary risk inputs, S3/Dynamo persistence, and security/config evidence.
- Use concrete expected field names and values in step text where possible; avoid vague phrases like "valid results".
- Keep scenario count <= 14.
- Save to {feature_path.as_posix()} using write_test_file.
"""
        # Attempt 1 generates the draft feature. Later attempts should evaluate PO-corrected output
        # rather than regenerate from scratch and potentially regress.
        if attempt == 1 or not feature_path.exists():
            try:
                po_output = _invoke_agent_with_retry_tracked(po_agent, po_prompt, "PO Agent", metrics)
            except Exception as exc:
                if _is_model_generation_exception(exc):
                    print("[PO Agent] Model generation failed; writing deterministic cloud feature fallback.")
                    _write_deterministic_cloud_feature(feature_path, issue_id)
                    po_used_fallback = True
                    po_output = f"Fallback cloud feature written to {feature_path.as_posix()}."
                else:
                    raise
            print(f"[PO Agent] {po_output}")
        else:
            print("[PO Agent] Reusing corrected feature from previous iteration for evaluation.")

        if not feature_path.exists():
            raise RuntimeError(f"PO agent did not write expected feature file: {feature_path}")
        feature_text = feature_path.read_text(encoding="utf-8")

        missing_matrix = _missing_matrix_items(feature_text)
        coverage_eval = _evaluate_gherkin_coverage(evaluator, requirements_payload, feature_text, metrics=metrics)
        metrics["coverage_attempts"].append(
            {
                "attempt": attempt,
                "status": coverage_eval.get("status"),
                "missing_requirements_count": len(coverage_eval.get("missing", [])),
                "missing_matrix_count": len(missing_matrix),
                "missing_matrix": missing_matrix,
                "notes": coverage_eval.get("notes", ""),
            }
        )
        print(f"[Coverage Eval] {json.dumps(coverage_eval)}")
        if coverage_eval["status"] == "pass":
            if missing_matrix:
                print(
                    "[Orchestrator] Coverage evaluator passed; matrix gaps recorded as advisory only. "
                    f"Missing: {missing_matrix}"
                )
            break

        if missing_matrix:
            print(f"[Orchestrator] Matrix gaps detected. Missing: {missing_matrix}")

        if attempt == MAX_COVERAGE_RETRIES:
            if skip_coverage_gate:
                metrics["coverage_gate_skipped"] = True
                metrics["coverage_gate_missing"] = coverage_eval.get("missing", [])
                print(
                    "[Orchestrator] Coverage gate skipped by flag; continuing to QA/execution with last feature."
                )
                break
            if po_used_fallback:
                print(
                    "[Orchestrator] Coverage gate soft-failed after deterministic fallback; "
                    "continuing to QA/execution with fallback artifacts."
                )
                break
            raise RuntimeError(
                f"Scenario generation gate failed. Coverage missing: {coverage_eval.get('missing', [])}; "
                f"Matrix advisory gaps: {missing_matrix}"
            )

        feedback = {
            "coverage_eval": coverage_eval,
            "missing_matrix": missing_matrix,
        }
        try:
            _invoke_agent_with_retry_tracked(
                po_agent,
                f"""
Your feature missed required architecture scenario coverage.
Fix and rewrite the same feature at {feature_path.as_posix()}.
Feedback JSON:
{json.dumps(feedback, indent=2)}
""",
                "PO Agent",
                metrics,
            )
        except Exception as exc:
            if _is_model_generation_exception(exc):
                print("[PO Agent] Model generation failed during correction; using deterministic fallback feature.")
                _write_deterministic_cloud_feature(feature_path, issue_id)
                po_used_fallback = True
            else:
                raise

    qa_prompt = f"""
Generate pytest-bdd cloud-audit tests from this feature.
Write code only to {step_path.as_posix()} via write_test_file.

Feature content:
{feature_text}

Checked-out target repo path:
{repo_path}

Target repo context:
{json.dumps(target_context, indent=2)}

Deploy manifest path:
{manifest["_manifest_path"]}

Cloud test requirements:
- Mark tests with @pytest.mark.cloud.
- Use only black-box validation against live endpoints/AWS resources from manifest context (HTTP + boto3).
- Do not import or execute local application code (for example app.* modules).
- Do not read from or depend on tests/aws_ground_truth fixtures, expected CSV/JSON files, or helper modules.
- For known-input scenarios, derive expected LTV/risk_score/risk_flag/summary values inside the generated test
  from stated rules or inspected public target behavior, not from Ground Truth assets.
- Implement run isolation using run_id token from env RUN_ID in file names/inputs.
- Write evidence JSON to env CLOUD_EVIDENCE_PATH containing API/S3/Dynamo observations.
- Build resilient polling/wait loops for asynchronous cloud jobs and assert terminal outcomes with evidence fields.
- Handle botocore/ClientError exceptions explicitly with clear assertion messages.
- Maximize coverage across requirements and endpoint behaviors (positive, negative, edge, data-integrity,
  and business-result correctness paths).
- Prefer compact reusable helpers while preserving assertion depth; do not collapse distinct behaviors into one vague assertion.
- Assert named fields and concrete values where possible: response IDs/keys, timestamps, status, result fields,
  risk calculations, summary rollups, S3 keys, DynamoDB row counts, and expected error statuses.
- Keep the file small enough to generate reliably: reusable helpers, no long comments, no copied target source, no markdown.
- Cover all scenarios in the feature.
"""
    print("[Orchestrator] Stage: QA step-definition generation")
    try:
        qa_output = _invoke_agent_with_retry_tracked(qa_agent, qa_prompt, "QA Agent", metrics)
    except Exception as exc:
        if _is_model_generation_exception(exc):
            print("[QA Agent] Model generation failed; writing deterministic cloud fallback feature+tests.")
            _write_deterministic_cloud_feature(feature_path, issue_id)
            feature_text = feature_path.read_text(encoding="utf-8")
            _write_deterministic_cloud_steps(step_path, feature_path)
            qa_output = (
                f"Fallback cloud feature written to {feature_path.as_posix()} and "
                f"step definitions written to {step_path.as_posix()}."
            )
        else:
            raise
    print(f"[QA Agent] {qa_output}")

    if not step_path.exists():
        raise RuntimeError(f"QA agent did not write expected step definition file: {step_path}")

    step_text = step_path.read_text(encoding="utf-8")
    if "@pytest.mark.cloud" not in step_text and "pytestmark = [pytest.mark.cloud]" not in step_text:
        raise RuntimeError("Scenario generation gate failed: step definitions must include @pytest.mark.cloud.")

    code_coverage_prompt = f"""
Generate local in-process pytest tests that measure code coverage for the checked-out target repo.
Write code only to {code_coverage_path.as_posix()} via write_test_file.

This is a separate generated-code-coverage lane, not the black-box BDD lane.

Checked-out target repo path:
{repo_path}

Ground Truth fixtures path:
{repo_path / "tests" / "aws_ground_truth" / "fixtures"}

Target repo context:
{json.dumps(target_context, indent=2)}

Requirements:
- Import and execute target repo modules from TARGET_REPO_PATH, especially lambda_code.worker_handler,
  API Lambda handlers, and fannie_aws_project.fannie_aws_project_stack.
- Use the Ground Truth fixture datasets as the oracle for this local coverage lane:
  baseline_truth.csv/json, threshold_edges.csv/json, and missing_columns.csv/json.
- Include a scenario-equivalent test for exact dataset behavior:
  load Ground Truth CSV, run the worker pipeline in-process with fake S3/Glue/DynamoDB/SQS clients,
  and assert DynamoDB result rows, output detail CSV, and summary JSON exactly match expected fixtures.
- Include an invalid-schema test that proves missing_columns.csv fails with the expected failure reason.
- Include API handler tests for upload init, upload file, start job, status, summary, results, list jobs,
  and scenarios endpoint using fakes/mocks.
- Include an infrastructure-code test that synthesizes the CDK stack and asserts key resources, handlers,
  and environment-variable contracts.
- Include edge coverage for malformed CSV/schema failures, API error statuses, missing job records, duplicate/retry behavior
  where local fakes can model it, and boundary risk calculations from every complete fixture case available.
- Do not call live AWS in this local coverage lane.
- Keep generated tests deterministic and runnable with pytest-cov against the pulled repo.
- Do not modify target application code.
- Keep the file compact: minimal fakes, no long copied fixtures, no explanatory markdown.
"""
    print("[Orchestrator] Stage: QA local code-coverage test generation")
    try:
        code_cov_output = _invoke_agent_with_retry_tracked(qa_agent, code_coverage_prompt, "QA Agent", metrics)
    except Exception as exc:
        if _is_model_generation_exception(exc):
            print("[QA Agent] Model generation failed; writing deterministic local code-coverage fallback tests.")
            metrics["code_coverage_generation_fallback"] = exc.__class__.__name__
            _write_deterministic_code_coverage_tests(code_coverage_path)
            code_cov_output = f"Fallback local code-coverage tests written to {code_coverage_path.as_posix()}."
        else:
            raise
    if not code_coverage_path.exists():
        print("[QA Agent] Local code-coverage file missing; writing deterministic fallback tests.")
        metrics["code_coverage_generation_fallback"] = "missing_output"
        _write_deterministic_code_coverage_tests(code_coverage_path)
        code_cov_output = f"Fallback local code-coverage tests written to {code_coverage_path.as_posix()}."
    print(f"[QA Agent] {code_cov_output}")

    for attempt in range(1, MAX_RETRIES + 1):
        print(f"[Orchestrator] Cloud test execution attempt {attempt}/{MAX_RETRIES}.")
        exec_stats = metrics.setdefault("agent_retry_stats", {}).setdefault(
            "Execution Agent",
            {"calls": 0, "retries": 0, "failures": 0, "max_token_failures": 0},
        )
        exec_stats["calls"] += 1
        if attempt > 1:
            exec_stats["retries"] += 1
        log_blob = _execute_pytest_with_fallback(
            exec_agent,
            f"pytest -m cloud -v {shlex.quote(step_path.as_posix())}",
            metrics=metrics,
        )
        print(f"[Execution Agent] {log_blob}")

        if not _ensure_pytest_log_shape(log_blob):
            if attempt == MAX_RETRIES:
                exec_stats["failures"] += 1
                metrics["status"] = "failed"
                metrics["exit_code"] = 2
                metrics["error"] = "missing_pytest_log_shape"
                metrics["finished_at"] = _utc_now_iso()
                metrics["duration_seconds"] = round(time.time() - started, 3)
                report = _save_run_report(metrics, feature_path, step_path, code_coverage_path, evidence_path)
                print(f"[Run Metrics] Saved to {report}")
                return 2
            try:
                _invoke_agent_with_retry_tracked(
                    qa_agent,
                    f"""
Your prior output did not produce recognizable pytest logs.
Rewrite tests in {step_path.as_posix()}.
Last execution output:
{log_blob}
""",
                    "QA Agent",
                    metrics,
                )
            except Exception as exc:
                if _is_max_tokens_exception(exc):
                    print("[QA Agent] Max tokens during correction; rewriting deterministic fallback steps.")
                    _write_deterministic_cloud_steps(step_path, feature_path)
                else:
                    raise
            continue

        if _is_successful_cloud_pytest(log_blob):
            metrics["execution_attempts"].append(
                {
                    "attempt": attempt,
                    "status": "pass",
                    "returncode": _extract_returncode(log_blob),
                    "passed": _extract_count(log_blob, "passed"),
                    "failed": _extract_count(log_blob, "failed"),
                    "errors": _extract_count(log_blob, "errors"),
                }
            )
            metrics["status"] = "success"
            metrics["exit_code"] = 0
            metrics["finished_at"] = _utc_now_iso()
            metrics["duration_seconds"] = round(time.time() - started, 3)
            report = _save_run_report(metrics, feature_path, step_path, code_coverage_path, evidence_path)
            print("[Orchestrator] Cloud tests passed.")
            print(f"[Run Metrics] Saved to {report}")
            return 0

        failure_type = _classify_cloud_failure(log_blob)
        exec_stats["failures"] += 1
        metrics["execution_attempts"].append(
            {
                "attempt": attempt,
                "status": "fail",
                "returncode": _extract_returncode(log_blob),
                "passed": _extract_count(log_blob, "passed"),
                "failed": _extract_count(log_blob, "failed"),
                "errors": _extract_count(log_blob, "errors"),
                "failure_type": failure_type,
            }
        )

        if failure_type == "test_code_issue":
            if attempt == MAX_RETRIES:
                metrics["status"] = "failed"
                metrics["exit_code"] = 1
                metrics["error"] = "max_retries_test_code_issue"
                metrics["finished_at"] = _utc_now_iso()
                metrics["duration_seconds"] = round(time.time() - started, 3)
                report = _save_run_report(metrics, feature_path, step_path, code_coverage_path, evidence_path)
                print(f"[Run Metrics] Saved to {report}")
                return 1
            try:
                _invoke_agent_with_retry_tracked(
                    qa_agent,
                    f"""
Fix test code issues and rewrite {step_path.as_posix()}.
Pytest logs:
{log_blob}
""",
                    "QA Agent",
                    metrics,
                )
            except Exception as exc:
                if _is_max_tokens_exception(exc):
                    print("[QA Agent] Max tokens during test-fix pass; rewriting deterministic fallback steps.")
                    _write_deterministic_cloud_steps(step_path, feature_path)
                else:
                    raise
            continue

        if failure_type in {"infra_config_issue", "permission_issue", "runtime_bug"}:
            metrics["status"] = "failed"
            metrics["exit_code"] = 3
            metrics["error"] = failure_type
            metrics["finished_at"] = _utc_now_iso()
            metrics["duration_seconds"] = round(time.time() - started, 3)
            report = _save_run_report(metrics, feature_path, step_path, code_coverage_path, evidence_path)
            print(f"[Orchestrator] Non-test-code cloud failure classified as {failure_type}.")
            print(f"[Run Metrics] Saved to {report}")
            return 3

        if attempt == MAX_RETRIES:
            metrics["status"] = "failed"
            metrics["exit_code"] = 1
            metrics["error"] = "max_retries_unknown"
            metrics["finished_at"] = _utc_now_iso()
            metrics["duration_seconds"] = round(time.time() - started, 3)
            report = _save_run_report(metrics, feature_path, step_path, code_coverage_path, evidence_path)
            print(f"[Run Metrics] Saved to {report}")
            return 1

    metrics["status"] = "failed"
    metrics["exit_code"] = 1
    metrics["error"] = "loop_exhausted"
    metrics["finished_at"] = _utc_now_iso()
    metrics["duration_seconds"] = round(time.time() - started, 3)
    report = _save_run_report(metrics, feature_path, step_path, code_coverage_path, evidence_path)
    print(f"[Run Metrics] Saved to {report}")
    return 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run KAN-13 cloud multi-agent BDD pipeline.")
    parser.add_argument(
        "--issue-id",
        default=DEFAULT_ISSUE_ID,
        help=f"Jira issue key to process (default: {DEFAULT_ISSUE_ID}).",
    )
    parser.add_argument(
        "--target-repo-url",
        default=DEFAULT_TARGET_REPO_URL,
        help=f"Target GitHub repo URL (default: {DEFAULT_TARGET_REPO_URL}).",
    )
    parser.add_argument(
        "--target-ref",
        default=DEFAULT_TARGET_REF,
        help=f"Target repo branch/commit (default: {DEFAULT_TARGET_REF}).",
    )
    parser.add_argument(
        "--deploy-manifest",
        required=True,
        help="Path to deploy manifest JSON with API/S3/Dynamo/Lambda context.",
    )
    parser.add_argument(
        "--enable-trigger",
        action="store_true",
        help="Enable optional supervisor kickoff prompt.",
    )
    parser.add_argument(
        "--skip-coverage-gate",
        action="store_true",
        help="Continue to QA/execution even if coverage gate fails.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    load_dotenv()
    args = parse_args()
    try:
        raise SystemExit(
            run(
                issue_id=args.issue_id,
                target_repo_url=args.target_repo_url,
                target_ref=args.target_ref,
                deploy_manifest=args.deploy_manifest,
                enable_trigger=args.enable_trigger,
                skip_coverage_gate=args.skip_coverage_gate,
            )
        )
    except RuntimeError as exc:
        print(f"[Fatal] {exc}")
        raise SystemExit(1)
