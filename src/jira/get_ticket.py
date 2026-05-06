"""Tool for retrieving Jira ticket requirements."""

from __future__ import annotations

import os
from typing import Any

from jira import JIRA
from strands import tool


def _jira_client() -> JIRA:
    server_url = os.getenv("JIRA_SERVER_URL")
    email = os.getenv("JIRA_EMAIL")
    api_key = os.getenv("JIRA_API_KEY")
    if not server_url or not email or not api_key:
        raise ValueError("Missing Jira env vars. Set JIRA_SERVER_URL, JIRA_EMAIL, JIRA_API_KEY.")
    return JIRA(server=server_url, basic_auth=(email, api_key))


def _mock_ticket(issue_id: str) -> dict[str, Any]:
    return {
        "mode": "mock",
        "issue_id": issue_id,
        "summary": "Bank Account Deposit and Withdrawal",
        "acceptance_criteria": [
            "Account can be created with a starting balance.",
            "Deposit increases balance for positive amounts.",
            "Withdraw decreases balance when sufficient funds exist.",
            "Withdraw raises an error when funds are insufficient.",
            "Get balance returns the current balance.",
        ],
        "description": (
            "As a bank customer, I want software that can manage bank account "
            "deposit and withdrawal operations safely."
        ),
    }


@tool
def get_ticket_details(issue_id: str) -> dict[str, Any]:
    """Fetch Jira issue details and normalize acceptance criteria into a list."""
    try:
        client = _jira_client()
        issue = client.issue(issue_id)
        description = issue.fields.description or ""
        acceptance_criteria = [
            line.strip("-* \t")
            for line in str(description).splitlines()
            if line.strip().startswith(("-", "*"))
        ]
        if not acceptance_criteria:
            acceptance_criteria = [line for line in str(description).splitlines() if line.strip()]
        return {
            "mode": "jira",
            "issue_id": issue.key,
            "summary": issue.fields.summary,
            "acceptance_criteria": acceptance_criteria,
            "description": description,
        }
    except Exception:  # pragma: no cover - depends on external Jira
        return _mock_ticket(issue_id)
