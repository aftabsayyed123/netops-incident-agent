"""Jira Cloud: create an incident issue (REST API v3, Atlassian Document Format description).
Real mode needs JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT; otherwise issues go to OUTBOX."""
import os

import httpx

OUTBOX: list[dict] = []
PRIORITY = {"P1": "Highest", "P2": "High", "P3": "Medium"}


def adf(text: str) -> dict:
    return {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": line}]} for line in text.splitlines() if line.strip()]}


def create_issue(summary: str, description: str, severity: str, client: httpx.Client | None = None) -> str:
    fields = {"summary": summary[:250], "description": adf(description), "issuetype": {"name": "Task"},
              "priority": {"name": PRIORITY.get(severity, "Medium")}, "labels": ["netops-agent", severity.lower()]}
    base = os.getenv("JIRA_BASE_URL")
    if not base:
        key = f"OPS-{len(OUTBOX) + 1}"
        OUTBOX.append({"key": key, "fields": fields})
        return key
    fields["project"] = {"key": os.environ["JIRA_PROJECT"]}
    client = client or httpx.Client(timeout=10)
    auth = (os.environ["JIRA_EMAIL"], os.environ["JIRA_API_TOKEN"])
    response = client.post(f"{base}/rest/api/3/issue", json={"fields": fields}, auth=auth)
    if response.status_code == 400 and "priority" in response.text:
        # Team-managed projects often have no Priority field; the severity is still in the labels.
        fields.pop("priority")
        response = client.post(f"{base}/rest/api/3/issue", json={"fields": fields}, auth=auth)
    response.raise_for_status()
    return response.json()["key"]
