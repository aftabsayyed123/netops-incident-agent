import json
import os
import secrets
from urllib.parse import parse_qs

from dotenv import load_dotenv

load_dotenv()          # .env: OpenAI key, NETOPS_API_KEY, Slack and Jira settings (tests force offline mode anyway)

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from langgraph.types import Command
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from netops import slack
from netops.graph import build_graph, start
from netops.metrics import DETECT_DELAY, INCIDENTS, REGISTRY
from netops.simulator import SCENARIOS
from netops.world import build_world, incident_dict

app = FastAPI(title="NetOps Incident Agent", version="1.0.0")
STATE = {"world": None, "graph": None}


def api_key(x_api_key: str | None = Header(default=None)):
    expected = os.getenv("NETOPS_API_KEY")
    if not expected:
        raise HTTPException(500, "Server is missing NETOPS_API_KEY")
    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(401, "Invalid or missing API key")


def world():
    if STATE["world"] is None:
        raise HTTPException(409, "Run POST /simulate first")
    return STATE["world"]


def config(incident_id: str) -> dict:
    w = world()
    return {"configurable": {"thread_id": f"{w.scenario_key}-{w.seed}-{incident_id}"}}


def view(state: dict) -> dict:
    calls = [{"id": c["id"], "tool": c["tool"], "args": c["args"]} for c in state.get("calls") or []]
    return {k: state.get(k) for k in ("incident", "hypothesis", "actions", "validation_notes", "decision",
                                      "executed", "resolved", "ticket", "trace")} | {
        "tool_calls": calls, "awaiting_approval": "__interrupt__" in state}


class SimulateIn(BaseModel):
    scenario: str = Field(pattern=r"^[a-z0-9_]+$")
    seed: int = Field(default=7, ge=0, le=10_000)


class DecisionIn(BaseModel):
    decision: str = Field(pattern=r"^(approve|reject)$")
    approver: str = Field(min_length=1, max_length=80)


@app.get("/health")
def health():
    return {"status": "ok", "scenario": STATE["world"].scenario_key if STATE["world"] else None}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


@app.post("/simulate", dependencies=[Depends(api_key)])
def simulate(body: SimulateIn):
    if body.scenario not in SCENARIOS:
        raise HTTPException(422, f"scenario must be one of {sorted(SCENARIOS)}")
    w = build_world(body.scenario, body.seed)
    STATE["world"], STATE["graph"] = w, build_graph(w)
    for incident in w.incidents.values():
        INCIDENTS.labels(incident.severity).inc()
        if w.telemetry.scenario.root_device:
            DETECT_DELAY.observe(max(0, incident.start_minute - w.telemetry.scenario.start_minute))
    return {"scenario": body.scenario, "incidents": [incident_dict(i) for i in w.incidents.values()]}


@app.get("/incidents", dependencies=[Depends(api_key)])
def incidents():
    return {"incidents": [incident_dict(i) for i in world().incidents.values()]}


@app.post("/incidents/{incident_id}/investigate", dependencies=[Depends(api_key)])
def investigate(incident_id: str):
    w = world()
    if incident_id not in w.incidents:
        raise HTTPException(404, "Incident not found")
    snapshot = STATE["graph"].get_state(config(incident_id))
    if snapshot.values:
        return view(dict(snapshot.values) | ({"__interrupt__": True} if snapshot.next else {}))
    return view(start(STATE["graph"], w, incident_id))


def resume(incident_id: str, decision: dict) -> dict:
    snapshot = STATE["graph"].get_state(config(incident_id))
    if snapshot.next != ("approval",):
        raise HTTPException(409, "Incident is not waiting for approval")
    return view(STATE["graph"].invoke(Command(resume=decision), config(incident_id)))


@app.post("/incidents/{incident_id}/decision", dependencies=[Depends(api_key)])
def decide(incident_id: str, body: DecisionIn):
    return resume(incident_id, body.model_dump())


@app.post("/slack/actions")
async def slack_actions(request: Request, background: BackgroundTasks):
    """Slack interactivity callback, authenticated by Slack's signature (not our API key).

    Slack wants an answer within 3 seconds, but executing the fix, opening the Jira ticket and writing the report
    can take longer. So we acknowledge at once and do the work in the background, then replace the message's
    buttons with the outcome (via response_url), which also stops anyone from clicking twice."""
    body = await request.body()
    secret = os.getenv("SLACK_SIGNING_SECRET", "")
    if not secret or not slack.verify_signature(secret, request.headers.get("X-Slack-Request-Timestamp", ""), body,
                                                request.headers.get("X-Slack-Signature", "")):
        raise HTTPException(401, "Bad Slack signature")
    payload = json.loads(parse_qs(body.decode())["payload"][0])
    choice = json.loads(payload["actions"][0]["value"])
    user = payload.get("user", {}).get("username") or payload.get("user", {}).get("id", "slack-user")
    background.add_task(_decide_from_slack, choice["incident_id"], choice["decision"], f"slack:{user}",
                        payload.get("response_url"))
    return Response(status_code=200)


def _decide_from_slack(incident_id: str, decision: str, approver: str, response_url: str | None) -> None:
    try:
        state = resume(incident_id, {"decision": decision, "approver": approver})
        blocks = slack.outcome_blocks(incident_id, state, approver)
    except HTTPException as error:
        blocks = slack.outcome_blocks(incident_id, None, approver, error=str(error.detail))
    slack.update_message(response_url, f"{incident_id}: {decision}", blocks)


@app.get("/incidents/{incident_id}/report", response_class=PlainTextResponse, dependencies=[Depends(api_key)])
def report(incident_id: str):
    snapshot = STATE["graph"].get_state(config(incident_id)) if STATE["graph"] else None
    if not snapshot or not snapshot.values.get("report"):
        raise HTTPException(404, "No report yet")
    return snapshot.values["report"]
