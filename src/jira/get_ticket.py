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


@tool
def get_ticket_details(issue_id: str) -> dict[str, Any]:
    """Fetch Jira issue details and normalize acceptance criteria into a list."""
    try:
        client = _jira_client()
        issue = client.issue(issue_id)
        description = issue.fields.description or ""
        comments = [
            str(comment.body).strip()
            for comment in getattr(issue.fields, "comment", {}).comments
            if str(comment.body).strip()
        ] if getattr(issue.fields, "comment", None) else []
        acceptance_criteria = [
            line.strip("-* \t")
            for line in str(description).splitlines()
            if line.strip().startswith(("-", "*"))
        ]
        if not acceptance_criteria:
            acceptance_criteria = [line for line in str(description).splitlines() if line.strip()]
        raw_text_parts = [
            f"Summary: {issue.fields.summary}",
            "Description:",
            str(description),
        ]
        if comments:
            raw_text_parts.append("Comments:")
            raw_text_parts.extend([f"- {c}" for c in comments])
        return {
            "mode": "jira",
            "issue_id": issue.key,
            "summary": issue.fields.summary,
            "acceptance_criteria": acceptance_criteria,
            "description": description,
            "comments": comments,
            "raw_text": "\n".join(raw_text_parts),
        }
    except Exception as exc:  # pragma: no cover - depends on external Jira
        raise RuntimeError(f"Failed to fetch Jira issue '{issue_id}': {exc}") from exc
