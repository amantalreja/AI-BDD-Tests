"""Product Owner agent definition."""

from __future__ import annotations

from strands import Agent

from src.config import build_llm_model
from src.tools.file_writer import write_test_file

PO_SYSTEM_PROMPT = """
You are the Product Owner Agent in a QA swarm.

Rules:
1. Read Jira acceptance criteria and produce only valid Gherkin syntax.
2. Create exactly one Scenario per acceptance-criteria bullet.
3. Do not generate Python code.
4. Save your output by calling write_test_file with a path under tests/features/.
5. Keep output concise. Do not include markdown tables or long explanations.
6. Return only a short confirmation with output path and scenario count.
"""


def build_po_agent() -> Agent:
    return Agent(
        model=build_llm_model(),
        tools=[write_test_file],
        system_prompt=PO_SYSTEM_PROMPT,
    )
