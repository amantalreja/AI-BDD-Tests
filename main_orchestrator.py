"""Supervisor orchestrator for the multi-agent QA pipeline."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from strands import Agent

from src.agents.exec_agent import build_exec_agent
from src.agents.po_agent import build_po_agent
from src.agents.qa_agent import build_qa_agent
from src.config import build_llm_model
from src.jira.create_ticket import create_mock_ticket
from src.jira.get_ticket import get_ticket_details

PROJECT_ROOT = Path(__file__).resolve().parent
FEATURE_PATH = PROJECT_ROOT / "tests" / "features" / "generated.feature"
STEP_DEF_PATH = PROJECT_ROOT / "tests" / "step_defs" / "test_generated.py"
MAX_RETRIES = 3
DEFAULT_ISSUE_ID = "TESTING-1"
DEFAULT_TRIGGER_MESSAGE = (
    "Fetch Jira ticket TESTING-1. Read the requirements for the bank account system. "
    "Review the code in app/target_code.py. Generate the Gherkin .feature file, "
    "write the pytest-bdd step definitions, and execute the tests. If they fail, fix them. "
    "Respond in one short sentence only."
)


def _extract_text(result: object) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    try:
        return str(result)
    except Exception:
        return repr(result)


def _scenario_count(feature_text: str) -> int:
    return len(re.findall(r"^\s*Scenario:", feature_text, flags=re.MULTILINE))


def _has_nonzero_failures(logs: str) -> bool:
    lowered = logs.lower()
    if re.search(r"\b([1-9]\d*)\s+failed\b", lowered):
        return True
    if re.search(r"\b([1-9]\d*)\s+errors?\b", lowered):
        return True
    if re.search(r"return\s*code\s*[:=]\s*`?([1-9]\d*)`?", lowered):
        return True
    if re.search(r"[\"']returncode[\"']\s*:\s*([1-9]\d*)", lowered):
        return True
    return False


def _is_successful_pytest(logs: str) -> bool:
    lowered = logs.lower()
    if _has_nonzero_failures(lowered):
        return False
    has_return_code_zero = bool(
        re.search(r"return\s*code\s*[:=]\s*`?0`?", lowered)
        or re.search(r"[\"']returncode[\"']\s*:\s*0", lowered)
    )
    has_pass_count = bool(re.search(r"\b([1-9]\d*)\s+passed\b", lowered))
    return has_return_code_zero or has_pass_count


def _classify_failure(logs: str) -> str:
    lowered = logs.lower()
    if "syntaxerror" in lowered or "modulenotfounderror" in lowered or "importerror" in lowered:
        return "qa_fix"
    if "gherkin" in lowered or "step definition is not found" in lowered or "step definition not found" in lowered:
        return "po_fix"
    if "assertionerror" in lowered:
        return "true_bug"
    if _has_nonzero_failures(lowered):
        return "qa_fix"
    return "unknown"


def _ensure_pytest_log_shape(logs: str) -> bool:
    lowered = logs.lower()
    return any(token in lowered for token in ("passed", "failed", "error"))


def _read_ticket(issue_id: str) -> dict:
    return get_ticket_details(issue_id)  # decorated tool also supports direct call


def _extract_ac_lines(ticket: dict) -> list[str]:
    criteria = ticket.get("acceptance_criteria", [])
    if isinstance(criteria, list):
        return [str(c).strip() for c in criteria if str(c).strip()]
    if isinstance(criteria, str):
        return [line.strip("-* \t") for line in criteria.splitlines() if line.strip()]
    return []


def _build_supervisor() -> Agent:
    return Agent(
        model=build_llm_model(),
        tools=[create_mock_ticket, get_ticket_details],
        system_prompt=(
            "You are the Supervisor Agent. Delegate tasks to specialists and "
            "enforce deterministic QA loop verification."
        ),
    )


def run(issue_id: str, trigger_message: str | None = None) -> int:
    supervisor = _build_supervisor()
    po_agent = build_po_agent()
    qa_agent = build_qa_agent()
    exec_agent = build_exec_agent()

    if trigger_message:
        try:
            supervisor_result = supervisor(trigger_message)
            print(f"[Supervisor Trigger] {_extract_text(supervisor_result)}")
        except Exception as exc:
            print(f"[Supervisor Trigger] Non-fatal trigger failure: {exc}")
            print("[Orchestrator] Continuing with deterministic tool-driven pipeline.")

    print(f"[Orchestrator] Fetching Jira {issue_id}.")
    ticket = _read_ticket(issue_id)
    ac_lines = _extract_ac_lines(ticket)
    if not ac_lines:
        raise RuntimeError("No acceptance criteria were found in Jira ticket details.")

    prompt_po = f"""
Use this Jira ticket context and create a .feature file:
{json.dumps(ticket, indent=2)}

Requirements:
- Write valid Gherkin.
- Exactly one Scenario per acceptance criterion.
- Save to {FEATURE_PATH.as_posix()} by calling write_test_file.
"""
    po_result = po_agent(prompt_po)
    print(f"[PO Agent] {_extract_text(po_result)}")

    if not FEATURE_PATH.exists():
        raise RuntimeError(f"PO agent did not write expected feature file at {FEATURE_PATH}")

    feature_text = FEATURE_PATH.read_text(encoding="utf-8")
    scenarios = _scenario_count(feature_text)
    if scenarios != len(ac_lines):
        raise RuntimeError(
            f"Traceability check failed: AC bullet count={len(ac_lines)} vs Scenario count={scenarios}"
        )
    print(
        "[Orchestrator] Traceability passed: "
        f"{len(ac_lines)} acceptance criteria mapped to {scenarios} scenarios."
    )

    target_code = (PROJECT_ROOT / "app" / "target_code.py").read_text(encoding="utf-8")
    qa_prompt = f"""
Read the feature and target code, then generate pytest-bdd test code.

Feature file path: {FEATURE_PATH.as_posix()}
Feature content:
{feature_text}

Target code path: app/target_code.py
Target code:
{target_code}

Save the step definitions to {STEP_DEF_PATH.as_posix()} via write_test_file.
"""
    qa_result = qa_agent(qa_prompt)
    print(f"[QA Agent] {_extract_text(qa_result)}")

    if not STEP_DEF_PATH.exists():
        raise RuntimeError(f"QA agent did not write expected step definitions at {STEP_DEF_PATH}")

    for attempt in range(1, MAX_RETRIES + 1):
        print(f"[Orchestrator] Test execution attempt {attempt}/{MAX_RETRIES}.")
        exec_result = exec_agent(
            "Run pytest -v tests/ using run_pytest and return raw stdout/stderr/returncode."
        )
        log_blob = _extract_text(exec_result)
        print(f"[Execution Agent] {log_blob}")

        if not _ensure_pytest_log_shape(log_blob):
            print("[Orchestrator] Missing pytest status markers; assuming test did not run.")
            if attempt == MAX_RETRIES:
                return 2
            qa_agent(
                f"""
Your prior output did not produce executable pytest logs.
Fix test issues and rewrite {STEP_DEF_PATH.as_posix()}.
Last execution response:
{log_blob}
"""
            )
            continue

        if _is_successful_pytest(log_blob):
            print("[Orchestrator] Tests passed. Pipeline complete.")
            return 0
        failure_type = _classify_failure(log_blob)

        if failure_type == "qa_fix":
            if attempt == MAX_RETRIES:
                print("[Orchestrator] Max retries reached while fixing test syntax/import errors.")
                return 1
            print("[Orchestrator] Routing traceback to QA Agent for test-file correction.")
            qa_agent(
                f"""
Fix the attached errors and rewrite the test file.
Test file path: {STEP_DEF_PATH.as_posix()}
Pytest logs:
{log_blob}
"""
            )
            continue

        if failure_type == "po_fix":
            if attempt == MAX_RETRIES:
                print("[Orchestrator] Max retries reached while fixing Gherkin mismatch.")
                return 1
            print("[Orchestrator] Routing mismatch back to PO Agent for Gherkin correction.")
            po_agent(
                f"""
The current feature file has a logic mismatch with pytest-bdd execution.
Fix the Gherkin and save again to {FEATURE_PATH.as_posix()}.
Jira ticket context:
{json.dumps(ticket, indent=2)}
Pytest logs:
{log_blob}
"""
            )
            qa_agent(
                f"""
The feature file changed. Regenerate step definitions and save to {STEP_DEF_PATH.as_posix()}.
Feature content:
{FEATURE_PATH.read_text(encoding="utf-8")}
"""
            )
            continue

        if failure_type == "true_bug":
            print("[Orchestrator] BUG FOUND: AssertionError indicates business-logic mismatch.")
            print("[Orchestrator] Jira expected behavior does not match app runtime behavior.")
            return 3

        if attempt == MAX_RETRIES:
            print("[Orchestrator] Unknown failure persisted after retries.")
            return 1

        qa_agent(
            f"""
Pytest failed with unknown classification. Improve robustness and rewrite tests.
Pytest logs:
{log_blob}
"""
        )

    return 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run multi-agent QA pipeline.")
    parser.add_argument("--issue-id", default=DEFAULT_ISSUE_ID, help="Jira issue key to process.")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    raise SystemExit(run(issue_id=args.issue_id, trigger_message=DEFAULT_TRIGGER_MESSAGE))
