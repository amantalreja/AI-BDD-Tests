"""Execution agent definition."""

from __future__ import annotations

from strands import Agent

from src.config import build_llm_model
from src.tools.terminal_runner import run_pytest

EXEC_SYSTEM_PROMPT = """
You are the Execution Agent in a QA swarm.

Rules:
1. You only execute tests using run_pytest.
2. Do not write or edit code.
3. Return only one JSON object with keys: returncode, stdout, stderr.
4. Do not include markdown or commentary.
"""


def build_exec_agent() -> Agent:
    return Agent(
        model=build_llm_model(),
        tools=[run_pytest],
        system_prompt=EXEC_SYSTEM_PROMPT,
    )
