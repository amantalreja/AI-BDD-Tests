"""Cloud integration tools for API/S3/DynamoDB verification."""

from __future__ import annotations

import json
import os
from urllib import error, request

import boto3
from botocore.exceptions import ClientError
from strands import tool


def _aws_region() -> str:
    return os.getenv("AWS_REGION", "us-east-1")


def _build_url(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


@tool
def invoke_http_endpoint(
    base_url: str,
    path: str,
    method: str = "GET",
    json_body: str | None = None,
    headers_json: str | None = None,
    timeout_seconds: int = 20,
) -> dict[str, object]:
    """Invoke an HTTP endpoint and return status/body/headers."""
    url = _build_url(base_url, path)
    body_bytes: bytes | None = None
    headers: dict[str, str] = {}
    if headers_json:
        parsed_headers = json.loads(headers_json)
        if isinstance(parsed_headers, dict):
            headers = {str(k): str(v) for k, v in parsed_headers.items()}
    if json_body is not None:
        body_bytes = json_body.encode("utf-8")
        headers.setdefault("Content-Type", "application/json")

    req = request.Request(url=url, data=body_bytes, method=method.upper(), headers=headers)
    try:
        with request.urlopen(req, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8")
            return {
                "url": url,
                "method": method.upper(),
                "status_code": response.status,
                "headers": dict(response.headers.items()),
                "body": raw,
            }
    except error.HTTPError as exc:
        raw = exc.read().decode("utf-8") if exc.fp else ""
        return {
            "url": url,
            "method": method.upper(),
            "status_code": exc.code,
            "headers": dict(exc.headers.items()) if exc.headers else {},
            "body": raw,
        }
    except Exception as exc:  # pragma: no cover - network dependent
        raise RuntimeError(f"HTTP request failed for {method.upper()} {url}: {exc}") from exc


@tool
def s3_head_object(bucket: str, key: str) -> dict[str, object]:
    """Read S3 object metadata for an exact key."""
    client = boto3.client("s3", region_name=_aws_region())
    try:
        response = client.head_object(Bucket=bucket, Key=key)
        return {
            "bucket": bucket,
            "key": key,
            "content_length": response.get("ContentLength"),
            "etag": str(response.get("ETag", "")).strip('"'),
            "last_modified": str(response.get("LastModified", "")),
        }
    except ClientError as exc:  # pragma: no cover - cloud dependent
        code = exc.response.get("Error", {}).get("Code", "Unknown")
        raise RuntimeError(f"S3 head_object failed for s3://{bucket}/{key}: {code}") from exc


@tool
def s3_list_prefix(bucket: str, prefix: str, max_keys: int = 50) -> dict[str, object]:
    """List S3 objects for a prefix."""
    client = boto3.client("s3", region_name=_aws_region())
    try:
        response = client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=max_keys)
        objects = [
            {
                "key": obj.get("Key"),
                "size": obj.get("Size"),
                "etag": str(obj.get("ETag", "")).strip('"'),
            }
            for obj in response.get("Contents", [])
        ]
        return {"bucket": bucket, "prefix": prefix, "objects": objects}
    except ClientError as exc:  # pragma: no cover - cloud dependent
        code = exc.response.get("Error", {}).get("Code", "Unknown")
        raise RuntimeError(f"S3 list_objects_v2 failed for s3://{bucket}/{prefix}: {code}") from exc


@tool
def dynamodb_get_item(table_name: str, key_json: str) -> dict[str, object]:
    """Get a DynamoDB item by key JSON string (for example: {\"job_id\":\"abc\"})."""
    table = boto3.resource("dynamodb", region_name=_aws_region()).Table(table_name)
    try:
        key = json.loads(key_json)
        if not isinstance(key, dict):
            raise ValueError("key_json must decode to a JSON object.")
        response = table.get_item(Key=key, ConsistentRead=True)
        return {"table_name": table_name, "item": response.get("Item")}
    except ClientError as exc:  # pragma: no cover - cloud dependent
        code = exc.response.get("Error", {}).get("Code", "Unknown")
        raise RuntimeError(f"DynamoDB get_item failed for {table_name}: {code}") from exc


@tool
def dynamodb_query_job_results(
    table_name: str,
    job_id: str,
    limit: int = 25,
) -> dict[str, object]:
    """Query result-index items by job_id partition key."""
    from boto3.dynamodb.conditions import Key

    table = boto3.resource("dynamodb", region_name=_aws_region()).Table(table_name)
    try:
        response = table.query(
            KeyConditionExpression=Key("job_id").eq(job_id),
            Limit=limit,
        )
        return {
            "table_name": table_name,
            "job_id": job_id,
            "count": response.get("Count", 0),
            "items": response.get("Items", []),
        }
    except ClientError as exc:  # pragma: no cover - cloud dependent
        code = exc.response.get("Error", {}).get("Code", "Unknown")
        raise RuntimeError(f"DynamoDB query failed for {table_name} job_id={job_id}: {code}") from exc
