#!/usr/bin/env python3
"""Generate deploy manifest JSON from CloudFormation stack outputs."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import boto3

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGET_REPO = PROJECT_ROOT / ".cache" / "target_repos" / "fannie-aws-project"

OUTPUT_TO_MANIFEST = {
    "ApiUrl": "api_base_url",
    "InputBucketName": "input_bucket",
    "OutputBucketName": "output_bucket",
    "RiskJobTableName": "risk_job_table",
    "ResultIndexTableName": "result_index_table",
    "ProcessingQueueUrl": "processing_queue_url",
    "GlueDatabaseName": "glue_database",
    "GlueRawTableName": "glue_raw_table",
    "GlueOutputCrawlerName": "glue_crawler_name",
}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate deploy_manifest.json from CloudFormation outputs.")
    parser.add_argument("--stack-name", default="FannieAwsProjectStack", help="CloudFormation stack name.")
    parser.add_argument(
        "--out",
        default="deploy_manifest.json",
        help="Output manifest path (default: deploy_manifest.json).",
    )
    parser.add_argument(
        "--region",
        default=None,
        help="AWS region override. If omitted, uses AWS CLI/boto defaults.",
    )
    parser.add_argument(
        "--commit-sha",
        default=None,
        help="Optional commit SHA override. If omitted, script tries repo HEAD.",
    )
    return parser.parse_args()


def _resolve_commit_sha(explicit: str | None) -> str:
    if explicit:
        return explicit
    if not DEFAULT_TARGET_REPO.exists():
        return "unknown"
    try:
        completed = subprocess.run(
            ["git", "-C", str(DEFAULT_TARGET_REPO), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
        return completed.stdout.strip()
    except Exception:
        return "unknown"


def main() -> int:
    args = _parse_args()
    session = boto3.Session(region_name=args.region)
    cf = session.client("cloudformation")
    sts = session.client("sts")
    identity = sts.get_caller_identity()
    account_id = identity.get("Account", "")
    region = session.region_name or "us-east-1"

    stacks = cf.describe_stacks(StackName=args.stack_name).get("Stacks", [])
    if not stacks:
        raise SystemExit(f"Stack not found: {args.stack_name}")
    stack = stacks[0]
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs", [])}

    missing_outputs = [key for key in OUTPUT_TO_MANIFEST if key not in outputs]
    if missing_outputs:
        raise SystemExit(
            f"Stack '{args.stack_name}' is missing expected outputs: {missing_outputs}\n"
            "Run `cdk deploy` and confirm stack outputs are present."
        )

    manifest: dict[str, str] = {
        "account_id": account_id,
        "region": region,
        "stack_name": args.stack_name,
        "commit_sha": _resolve_commit_sha(args.commit_sha),
    }
    for output_key, manifest_key in OUTPUT_TO_MANIFEST.items():
        manifest[manifest_key] = outputs[output_key]

    out_path = Path(args.out).resolve()
    out_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote manifest: {out_path}")
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
