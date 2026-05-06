"""QA Engineer agent definition."""

from __future__ import annotations

from strands import Agent

from src.config import build_llm_model
from src.tools.file_writer import write_test_file

QA_SYSTEM_PROMPT = """
You are the QA Engineer Agent in a QA swarm.

Rules:
1. Read the provided Gherkin and app/target_code.py behavior.
2. Generate pytest-bdd step definitions and test glue code only.
3. Save generated tests by calling write_test_file under tests/step_defs/.
4. If traceback is provided, fix imports/syntax/assertions in the test file.
5. Do not execute tests and do not modify app/target_code.py.
6. Keep output concise. Do not include markdown tables or long explanations.
7. Return only a short confirmation with output path and key fix summary.
"""


def build_qa_agent() -> Agent:
    return Agent(
        model=build_llm_model(),
        tools=[write_test_file],
        system_prompt=QA_SYSTEM_PROMPT,
    )
