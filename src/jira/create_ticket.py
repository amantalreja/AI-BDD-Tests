"""Tool for creating Jira tickets."""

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


@tool
def create_mock_ticket(
    summary: str,
    description: str,
    project_key: str | None = None,
) -> dict[str, Any]:
    """Create a Jira ticket and fail fast if Jira is unavailable."""
    resolved_project_key = (project_key or os.getenv("JIRA_PROJECT_KEY", "")).strip()
    if not resolved_project_key:
        raise ValueError("Missing Jira project key. Set JIRA_PROJECT_KEY or pass project_key explicitly.")
    try:
        client = _jira_client()
        issue = client.create_issue(
            project=resolved_project_key,
            summary=summary,
            description=description,
            issuetype={"name": "Task"},
        )
        return {
            "mode": "jira",
            "issue_id": issue.key,
            "summary": summary,
            "description": description,
        }
    except Exception as exc:  # pragma: no cover - depends on external Jira
        raise ConnectionError(
            f"Failed to create Jira ticket in project '{resolved_project_key}': {exc}"
        ) from exc
