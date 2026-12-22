import asyncio
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import httpx
import pytest
from fastapi.testclient import TestClient

from netops import jira
from netops.slack import verify_signature

KEY = {"X-API-Key": "k"}
SECRET = "slack-signing-secret"


def sign(body: bytes, ts: int) -> str:
    return "v0=" + hmac.new(SECRET.encode(), f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()


def test_slack_signature_rules():
    body, now = b"payload=x", int(time.time())
    assert verify_signature(SECRET, str(now), body, sign(body, now))
    assert not verify_signature(SECRET, str(now), body + b"tampered", sign(body, now))
    assert not verify_signature(SECRET, str(now - 600), body, sign(body, now - 600))      # replay
    assert not verify_signature(SECRET, "abc", body, "v0=x")


def test_jira_real_mode(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "a@b.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "t")
    monkeypatch.setenv("JIRA_PROJECT", "NET")
    seen = {}

    def handler(request):
        seen.update(path=request.url.path, body=json.loads(request.content))
        return httpx.Response(201, json={"key": "NET-42"})
    key = jira.create_issue("Fiber cut", "line one\nline two", "P1", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert key == "NET-42" and seen["path"] == "/rest/api/3/issue"
    assert seen["body"]["fields"]["priority"]["name"] == "Highest"
    assert seen["body"]["fields"]["description"]["type"] == "doc"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("NETOPS_API_KEY", "k")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SECRET)
    from netops.api import STATE, app
    STATE.update(world=None, graph=None)
    return TestClient(app)


def test_api_flow_with_slack_approval(client):
    assert client.post("/simulate", json={"scenario": "fiber_cut_agg2"}).status_code == 401
    assert client.get("/incidents", headers=KEY).status_code == 409
    incidents = client.post("/simulate", json={"scenario": "fiber_cut_agg2", "seed": 7}, headers=KEY).json()["incidents"]
    incident_id = incidents[0]["id"]
    state = client.post(f"/incidents/{incident_id}/investigate", headers=KEY).json()
    assert state["awaiting_approval"] is True
    assert client.post(f"/incidents/{incident_id}/investigate", headers=KEY).json()["awaiting_approval"] is True   # no re-run

    payload = {"user": {"username": "noc-lead"}, "actions": [{"value": json.dumps({"incident_id": incident_id, "decision": "approve"})}]}
    body = urlencode({"payload": json.dumps(payload)}).encode()
    ts = int(time.time())
    bad = client.post("/slack/actions", content=body, headers={"X-Slack-Request-Timestamp": str(ts), "X-Slack-Signature": "v0=nope",
                                                               "Content-Type": "application/x-www-form-urlencoded"})
    assert bad.status_code == 401
    good = client.post("/slack/actions", content=body, headers={"X-Slack-Request-Timestamp": str(ts), "X-Slack-Signature": sign(body, ts),
                                                                "Content-Type": "application/x-www-form-urlencoded"})
    assert good.status_code == 200 and good.content == b""          # acknowledged at once; work runs after
    from netops import slack as slack_module
    outcome = slack_module.OUTBOX[-1]
    assert outcome["replace_original"] and "approved by slack:noc-lead" in outcome["blocks"][0]["text"]["text"]
    assert "Resolved:* yes" in outcome["blocks"][0]["text"]["text"]
    again = client.post("/slack/actions", content=body, headers={"X-Slack-Request-Timestamp": str(ts), "X-Slack-Signature": sign(body, ts),
                                                                 "Content-Type": "application/x-www-form-urlencoded"})
    assert again.status_code == 200 and "not waiting for approval" in slack_module.OUTBOX[-1]["blocks"][0]["text"]["text"]
    assert client.post(f"/incidents/{incident_id}/decision", json={"decision": "approve", "approver": "x"}, headers=KEY).status_code == 409
    report = client.get(f"/incidents/{incident_id}/report", headers=KEY).text
    assert report.startswith(f"# {incident_id}") and "Resolved" in report
    assert "netops_incidents_total" in client.get("/metrics").text


def test_mcp_server_tools():
    from mcp import Client

    from netops.mcp_server import PROPOSALS, create_server
    from netops.world import build_world

    async def scenario():
        async with Client(create_server(build_world("bad_push_acc1", 7))) as mcp:
            names = {t.name for t in (await mcp.list_tools()).tools}
            assert {"list_incidents", "run_diagnostic", "propose_remediation"} <= names
            assert not any("execute" in n or "rollback" == n for n in names)
            listed = await mcp.call_tool("list_incidents", {})
            assert "acc-1" in listed.content[0].text
            diag = await mcp.call_tool("run_diagnostic", {"device": "acc-1", "check": "interface_status"})
            assert "MTU" in diag.content[0].text
            bad = await mcp.call_tool("propose_remediation", {"incident_id": "INC-0001", "action": "rollback_config",
                                                                "args": {"change_id": "CHG-0000"}, "why": "x"})
            assert "Unknown change" in bad.content[0].text
            ok = await mcp.call_tool("propose_remediation", {"incident_id": "INC-0001", "action": "rollback_config",
                                                               "args": {"change_id": "CHG-2041"}, "why": "errors after change"})
            assert "awaiting human approval" in ok.content[0].text
    asyncio.run(scenario())
    assert PROPOSALS[-1]["args"] == {"change_id": "CHG-2041"}


def test_eval_harness_runs():
    from eval_incidents import evaluate
    result = evaluate(2)
    assert result["root_cause"] == 1.0 and result["no_false_alarm"] == 1.0


def test_jira_without_priority_field_and_jira_outage(monkeypatch):
    """Team-managed Jira projects reject 'priority'; a Jira outage must not break the workflow after the fix ran."""
    import httpx
    from netops import jira
    monkeypatch.setenv("JIRA_BASE_URL", "https://example.atlassian.net")
    monkeypatch.setenv("JIRA_PROJECT", "KAN")
    monkeypatch.setenv("JIRA_EMAIL", "a@b.c")
    monkeypatch.setenv("JIRA_API_TOKEN", "t")
    sent = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body["fields"])
        if "priority" in body["fields"]:
            return httpx.Response(400, json={"errors": {"priority": "Field 'priority' cannot be set."}})
        return httpx.Response(201, json={"key": "KAN-7"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert jira.create_issue("s", "d", "P1", client=client) == "KAN-7"
    assert "priority" in sent[0] and "priority" not in sent[1] and "p1" in sent[1]["labels"]

    from netops import graph as graph_module
    from netops.world import build_world
    monkeypatch.setattr(graph_module.jira, "create_issue", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("down")))
    world = build_world("heat_site105", 1)
    incident = next(iter(world.incidents.values()))
    state = graph_module.start(graph_module.build_graph(world), world, incident.id)
    assert state["resolved"] and state["ticket"].startswith("jira-failed") and state.get("report")
