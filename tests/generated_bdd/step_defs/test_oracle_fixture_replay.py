"""BDD replay of an externally supplied oracle fixture through the deployed workflow."""

from __future__ import annotations

import csv
import io
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3
import pytest
from pytest_bdd import given, scenario, then, when

pytestmark = [pytest.mark.cloud]

CUSTOM_FIXTURE_CASE = "__custom__"
SKIP_FIXTURE_CASE = "__skip__"


@dataclass
class OracleCtx:
    manifest: dict[str, Any] | None = None
    run_token: str = ""
    fixture_case: str = ""
    input_csv_path: Path | None = None
    expected_detail_csv_path: Path | None = None
    expected_summary_json_path: Path | None = None
    input_csv: str = ""
    expected_detail_rows: list[dict[str, Any]] | None = None
    expected_payload: dict[str, Any] | None = None
    job_id: str | None = None
    summary_json: dict[str, Any] | None = None
    results_items: list[dict[str, Any]] | None = None
    detail_rows: list[dict[str, Any]] | None = None
    evidence: list[dict[str, Any]] | None = None


def _default_fixture_root() -> Path:
    target_repo = Path(
        os.environ.get(
            "TARGET_REPO_PATH",
            Path(__file__).resolve().parents[3] / ".cache" / "target_repos" / "fannie-aws-project",
        )
    )
    return Path(os.environ.get("BDD_FIXTURE_ROOT", target_repo / "tests" / "aws_ground_truth" / "fixtures"))


def _discover_complete_fixture_cases(root: Path) -> list[str]:
    cases: list[str] = []
    if not root.exists():
        return cases
    for csv_path in sorted(root.glob("*.csv")):
        case = csv_path.stem
        if case.endswith(".expected"):
            continue
        if (root / f"{case}.expected.csv").exists() and (root / f"{case}.expected.json").exists():
            cases.append(case)
    return cases


def _configured_fixture_cases() -> list[str]:
    if os.environ.get("BDD_ORACLE_REPLAY_ENABLED") != "1":
        return [SKIP_FIXTURE_CASE]

    custom_paths = (
        os.environ.get("BDD_INPUT_CSV_PATH"),
        os.environ.get("BDD_EXPECTED_DETAIL_CSV_PATH"),
        os.environ.get("BDD_EXPECTED_SUMMARY_JSON_PATH"),
    )
    if all(custom_paths):
        return [CUSTOM_FIXTURE_CASE]

    if os.environ.get("BDD_FIXTURE_CASES"):
        cases = [case.strip() for case in os.environ["BDD_FIXTURE_CASES"].split(",") if case.strip()]
        return cases or [SKIP_FIXTURE_CASE]

    if os.environ.get("BDD_FIXTURE_CASE"):
        return [os.environ["BDD_FIXTURE_CASE"].strip()]

    cases = _discover_complete_fixture_cases(_default_fixture_root())
    return cases or [SKIP_FIXTURE_CASE]


def _fixture_case_ids(cases: list[str]) -> list[str]:
    return ["custom" if case == CUSTOM_FIXTURE_CASE else case for case in cases]


_FIXTURE_CASES = _configured_fixture_cases()


@pytest.mark.parametrize("oracle_case", _FIXTURE_CASES, ids=_fixture_case_ids(_FIXTURE_CASES))
@scenario("../features/oracle_fixture_replay.feature", "Available oracle fixture input produces expected outputs")
def test_available_oracle_fixture_input_produces_expected_outputs(oracle_case: str) -> None:
    pass


@pytest.fixture
def oracle_ctx(oracle_case: str) -> OracleCtx:
    run_id = os.environ.get("RUN_ID", "manual")
    run_token = f"qa-oracle-{run_id.lower()}-{oracle_case.lower().replace('_', '-')}"
    return OracleCtx(run_token=run_token, fixture_case=oracle_case, evidence=[])


def _json_request(method: str, url: str, payload: dict[str, Any] | None = None) -> tuple[int, str]:
    raw = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url=url, data=raw, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8") if exc.fp else ""
        return exc.code, body


def _put_csv(url: str, csv_text: str) -> tuple[int, str]:
    req = urllib.request.Request(
        url=url,
        data=csv_text.encode("utf-8"),
        method="PUT",
        headers={"Content-Type": "text/csv"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8") if exc.fp else ""
        return exc.code, body


def _read_csv_rows(csv_text: str) -> list[dict[str, Any]]:
    return list(csv.DictReader(io.StringIO(csv_text)))


def _save_evidence(ctx: OracleCtx) -> None:
    evidence_path = os.environ.get("CLOUD_EVIDENCE_PATH")
    if not evidence_path:
        return
    case_payload = {
        "run_token": ctx.run_token,
        "job_id": ctx.job_id,
        "fixture_case": ctx.fixture_case,
        "events": ctx.evidence or [],
    }
    path = Path(evidence_path)
    aggregate: dict[str, Any] = {"cases": {}}
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("cases"), dict):
                aggregate = existing
        except json.JSONDecodeError:
            pass
    aggregate["cases"][ctx.fixture_case] = case_payload
    path.write_text(json.dumps(aggregate, indent=2), encoding="utf-8")


def _as_number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _values_match(actual: Any, expected: Any) -> bool:
    actual_num = _as_number(actual)
    expected_num = _as_number(expected)
    if actual_num is not None and expected_num is not None:
        return abs(actual_num - expected_num) < 0.01
    return str(actual) == str(expected)


def _rows_by_property(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(row.get("property_id")): row for row in rows}


def _assert_rows_match(actual_rows: list[dict[str, Any]], expected_rows: list[dict[str, Any]]) -> None:
    actual_by_property = _rows_by_property(actual_rows)
    expected_by_property = _rows_by_property(expected_rows)
    assert set(actual_by_property) == set(expected_by_property)
    for property_id, expected in expected_by_property.items():
        actual = actual_by_property[property_id]
        for field, expected_value in expected.items():
            if field == "result_id":
                continue
            assert field in actual, f"Missing field {field} for property {property_id}"
            assert _values_match(actual[field], expected_value), (
                f"Mismatch for {property_id}.{field}: expected {expected_value!r}, got {actual[field]!r}"
            )


def _assert_summary_value(actual: Any, expected: Any, path: str) -> None:
    if isinstance(expected, dict):
        assert isinstance(actual, dict), f"Expected object at {path}"
        for key, expected_value in expected.items():
            if key == "job_id":
                continue
            assert key in actual, f"Missing summary key {path}.{key}"
            _assert_summary_value(actual[key], expected_value, f"{path}.{key}")
        return
    if isinstance(expected, list):
        assert isinstance(actual, list), f"Expected list at {path}"
        if expected and isinstance(expected[0], dict):
            sort_key = "property_id" if "property_id" in expected[0] else next(iter(expected[0]))
            actual = sorted(actual, key=lambda item: str(item.get(sort_key)))
            expected = sorted(expected, key=lambda item: str(item.get(sort_key)))
        assert len(actual) == len(expected), f"Length mismatch at {path}"
        for index, expected_value in enumerate(expected):
            _assert_summary_value(actual[index], expected_value, f"{path}[{index}]")
        return
    assert _values_match(actual, expected), f"Mismatch at {path}: expected {expected!r}, got {actual!r}"


def _wait_for_completed(ctx: OracleCtx) -> dict[str, Any]:
    assert ctx.manifest
    assert ctx.job_id
    deadline = time.time() + int(os.environ.get("BDD_ORACLE_TIMEOUT_SECONDS", "420"))
    status_url = ctx.manifest["api_base_url"].rstrip("/") + f"/jobs/{ctx.job_id}"
    while time.time() < deadline:
        status, body = _json_request("GET", status_url)
        parsed = json.loads(body) if body else {}
        job = parsed.get("job", {}) if isinstance(parsed, dict) else {}
        current = job.get("status")
        if status == 200 and current == "COMPLETED":
            ctx.evidence.append({"event": "oracle_completed", "status": current})
            _save_evidence(ctx)
            return job
        if current == "FAILED":
            raise AssertionError(f"Oracle fixture job failed: {job.get('failure_reason')}")
        time.sleep(4)
    raise AssertionError(f"Timed out waiting for oracle fixture job {ctx.job_id} to complete")


@given("deployment manifest is loaded for oracle fixture replay")
def manifest_loaded(oracle_ctx: OracleCtx) -> None:
    manifest_path = os.environ.get("DEPLOY_MANIFEST_PATH")
    if not manifest_path:
        pytest.skip("DEPLOY_MANIFEST_PATH is required for oracle fixture replay.")
    oracle_ctx.manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    assert oracle_ctx.manifest.get("api_base_url")


@given("an available oracle fixture input file is configured")
def oracle_fixture_configured(oracle_ctx: OracleCtx) -> None:
    if oracle_ctx.fixture_case == SKIP_FIXTURE_CASE:
        pytest.skip("No complete oracle success fixture triples are configured or discoverable.")

    if oracle_ctx.fixture_case == CUSTOM_FIXTURE_CASE:
        input_path = os.environ.get("BDD_INPUT_CSV_PATH")
        expected_detail_path = os.environ.get("BDD_EXPECTED_DETAIL_CSV_PATH")
        expected_summary_path = os.environ.get("BDD_EXPECTED_SUMMARY_JSON_PATH")
        if not input_path or not expected_detail_path or not expected_summary_path:
            pytest.skip("Custom oracle fixture replay paths are not fully configured.")
    else:
        fixture_root = _default_fixture_root()
        input_path = str(fixture_root / f"{oracle_ctx.fixture_case}.csv")
        expected_detail_path = str(fixture_root / f"{oracle_ctx.fixture_case}.expected.csv")
        expected_summary_path = str(fixture_root / f"{oracle_ctx.fixture_case}.expected.json")

    oracle_ctx.input_csv_path = Path(input_path)
    oracle_ctx.expected_detail_csv_path = Path(expected_detail_path)
    oracle_ctx.expected_summary_json_path = Path(expected_summary_path)
    for path in (
        oracle_ctx.input_csv_path,
        oracle_ctx.expected_detail_csv_path,
        oracle_ctx.expected_summary_json_path,
    ):
        assert path.exists(), f"Missing oracle fixture artifact: {path}"

    oracle_ctx.fixture_case = oracle_ctx.input_csv_path.stem
    oracle_ctx.input_csv = oracle_ctx.input_csv_path.read_text(encoding="utf-8")
    oracle_ctx.expected_detail_rows = _read_csv_rows(
        oracle_ctx.expected_detail_csv_path.read_text(encoding="utf-8")
    )
    oracle_ctx.expected_payload = json.loads(
        oracle_ctx.expected_summary_json_path.read_text(encoding="utf-8")
    )


@when("the client submits the oracle fixture through the BDD workflow")
def submit_oracle_fixture(oracle_ctx: OracleCtx) -> None:
    assert oracle_ctx.manifest
    base_url = oracle_ctx.manifest["api_base_url"].rstrip("/")
    file_name = f"{oracle_ctx.run_token}-{oracle_ctx.fixture_case}.csv"
    status, body = _json_request(
        "POST",
        base_url + "/uploads/init",
        {
            "file_name": file_name,
            "scenario_id": "simple-baseline",
            "content_type": "text/csv",
        },
    )
    assert status == 200
    init_payload = json.loads(body)
    oracle_ctx.job_id = init_payload["job_id"]
    oracle_ctx.evidence.append({"event": "oracle_upload_init", "status": status, "job_id": oracle_ctx.job_id})

    status, body = _put_csv(base_url + f"/uploads/{oracle_ctx.job_id}/file", oracle_ctx.input_csv)
    assert status == 200, body
    oracle_ctx.evidence.append({"event": "oracle_upload_file", "status": status})

    status, body = _json_request("POST", base_url + f"/jobs/{oracle_ctx.job_id}/start", {})
    assert status == 202, body
    oracle_ctx.evidence.append({"event": "oracle_start_job", "status": status})
    _save_evidence(oracle_ctx)


@then("the oracle fixture job completes successfully")
def oracle_job_completed(oracle_ctx: OracleCtx) -> None:
    _wait_for_completed(oracle_ctx)
    assert oracle_ctx.manifest
    assert oracle_ctx.job_id
    base_url = oracle_ctx.manifest["api_base_url"].rstrip("/")
    summary_status, summary_body = _json_request("GET", base_url + f"/jobs/{oracle_ctx.job_id}/summary")
    results_status, results_body = _json_request("GET", base_url + f"/jobs/{oracle_ctx.job_id}/results?limit=500")
    assert summary_status == 200, summary_body
    assert results_status == 200, results_body
    oracle_ctx.summary_json = json.loads(summary_body).get("summary", {})
    oracle_ctx.results_items = json.loads(results_body).get("items", [])

    client = boto3.client("s3", region_name=oracle_ctx.manifest["region"])
    detail_key = f"processed/{oracle_ctx.job_id}/detail.csv"
    response = client.get_object(Bucket=oracle_ctx.manifest["output_bucket"], Key=detail_key)
    oracle_ctx.detail_rows = _read_csv_rows(response["Body"].read().decode("utf-8"))
    oracle_ctx.evidence.append({"event": "oracle_outputs_loaded", "detail_key": detail_key})
    _save_evidence(oracle_ctx)


@then("the API results match the oracle fixture expected rows")
def api_results_match_expected(oracle_ctx: OracleCtx) -> None:
    assert oracle_ctx.expected_payload
    _assert_rows_match(oracle_ctx.results_items or [], oracle_ctx.expected_payload["results"])


@then("the output CSV matches the oracle fixture expected rows")
def output_csv_matches_expected(oracle_ctx: OracleCtx) -> None:
    _assert_rows_match(oracle_ctx.detail_rows or [], oracle_ctx.expected_detail_rows or [])


@then("the summary matches the oracle fixture expected rollups")
def summary_matches_expected(oracle_ctx: OracleCtx) -> None:
    assert oracle_ctx.expected_payload
    _assert_summary_value(oracle_ctx.summary_json or {}, oracle_ctx.expected_payload["summary"], "summary")
