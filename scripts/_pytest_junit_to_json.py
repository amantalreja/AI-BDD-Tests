"""Convert pytest JUnit XML into a compact JSON summary."""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def _parse_junit(path: Path) -> dict[str, object]:
    if not path.exists():
        raise FileNotFoundError(f"JUnit XML not found: {path}")

    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    if not suites:
        raise ValueError(f"No testsuite nodes found in: {path}")

    tests = failures = errors = skipped = 0
    duration_seconds = 0.0
    for suite in suites:
        tests += int(float(suite.attrib.get("tests", "0")))
        failures += int(float(suite.attrib.get("failures", "0")))
        errors += int(float(suite.attrib.get("errors", "0")))
        skipped += int(float(suite.attrib.get("skipped", "0")))
        duration_seconds += float(suite.attrib.get("time", "0") or 0)

    passed = max(tests - failures - errors - skipped, 0)
    return {
        "tests": tests,
        "passed": passed,
        "failed": failures,
        "errors": errors,
        "skipped": skipped,
        "duration_seconds": round(duration_seconds, 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Parse pytest JUnit XML into JSON.")
    parser.add_argument("--junit", required=True, help="Path to pytest JUnit XML file.")
    parser.add_argument("--exit-code", type=int, required=True, help="Pytest process exit code.")
    parser.add_argument("--suite", required=True, help="Logical suite label (generated_bdd or ground_truth).")
    parser.add_argument("--out", required=True, help="Output JSON path.")
    args = parser.parse_args()

    junit_path = Path(args.junit).resolve()
    out_path = Path(args.out).resolve()

    summary = _parse_junit(junit_path)
    payload = {
        "suite": args.suite,
        "exit_code": args.exit_code,
        "status": "pass" if args.exit_code == 0 else "fail",
        **summary,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
