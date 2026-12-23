# Agentic Network Incident Assistant

An AI operations assistant for a telecom network. It **detects** anomalies in device telemetry (Isolation Forest plus hard rules), **correlates** alarms into one incident with a topology-aware root-cause suspect, lets an **agent investigate** with read-only tools and runbook retrieval, puts the proposed fix to a human in **Slack**, then **executes** it, opens a **Jira** ticket and writes a **postmortem**. The same tools are exposed as an **MCP server**, so Claude Desktop or any MCP client can investigate too.

**▶ [Watch the 1:46 demo video](#demo-video)**: it plays right here on this page

```
telemetry ─► detector (Isolation Forest per role + hard rules, 3-minute confirmation)
          ─► correlator (time window + topology + recent changes) ─► incident (severity, blast radius, evidence)
                                   │
                                   ▼  LangGraph
 investigate (agent, read-only tools, ≤ 8 steps) → validate (code policy) ─┬─ medium/high risk or P1 → notify (Slack) → approval ⏸
                                                                          ├─ low risk only ─────────────────────────────┐   │ approve
                                                                          └─ nothing valid ───► ticket (Jira) ◄── reject┘   ▼
                                                                                                   ▲               execute (idempotent)
                                                                                                   └───────────────────────┘
                                                                                     ticket → report (postmortem)
```

## Demo video

https://github.com/user-attachments/assets/92fc8ca5-4741-4835-a3e7-08b33a2e81f5

**What you see (1:46, [download the file](docs/video/netops_demo.mp4)):** A simulated fiber cut handled end to end with a real GPT model, a real Slack approval and a real Jira ticket.

| Time | What you see |
| --- | --- |
| 0:05 | A fiber is cut: 4 customer sites lose service |
| 0:09 | ML detects the anomalies and the topology turns 7 alarms into one incident with a suspected root |
| 0:13 | The GPT agent investigates with read-only tools only, so it can look but never change anything |
| 0:34 | It concludes "fiber cut" and must cite its evidence; plain code checks every claim and drops actions outside the runbook |
| 0:46 | P1 with risky actions: the workflow pauses and asks a human in Slack |
| 0:52 | I approve; the click is signature-checked and the paused workflow resumes |
| 0:58 | Traffic rerouted, technician dispatched, resolved, and the buttons are removed so nobody approves twice |
| 1:14 | A Jira ticket (KAN-8) is opened with the diagnosis, evidence, priority and labels |
| 1:23 | …and the postmortem is written for the team |

## What it demonstrates

| Area | Detail |
|---|---|
| **ML anomaly detection** | One Isolation Forest per device role, trained on a known-normal hour with per-role scaling; hard rules for unambiguous states (100% loss, 70 °C); an alarm needs 3 consecutive minutes. **0 false incidents** on quiet days across 30 seeds. |
| **Correlation** | Alarms join an incident when close in time *or* below its root in the topology. The suspect is the highest device covering ≥ 80% of the alarms; config changes in the 30 minutes before become evidence. Root device right on **150/150** simulated incidents. |
| **Agent with least privilege** | The agent's tools are read-only (`get_device_metrics`, `get_topology`, `get_recent_changes`, `run_diagnostic`, `search_runbooks`). It can only *propose* actions from a fixed catalog. |
| **Code checks the agent** | Cited evidence must be real tool-call ids; the runbook must have been retrieved; every action is validated (known device, known change id, exact args). Otherwise confidence is capped and actions are dropped, and a test proves it with a "lying" agent. |
| **Human in the loop** | Medium/high-risk actions or P1 incidents pause with `interrupt()`. Slack Block Kit buttons call `/slack/actions`, which is authenticated with Slack's **HMAC signature + 5-minute replay window**. Invalid decisions count as reject. |
| **Safe side effects** | The Slack post lives in its own node *before* the pause, so resuming never re-posts. Execution is idempotent. |
| **RAG** | Runbooks are split into sections and ranked with IDF-weighted keyword search; the agent must follow a retrieved runbook. |
| **MCP** | `python -m netops.mcp_server` (stdio) exposes 8 tools; there is no tool that executes a change. |
| **Evaluation** | `eval_incidents.py` scores each stage separately: detection, false alarms, root device, root cause, runbook, action, resolution, time to detect. CI fails below 90%. |
| **Ops** | FastAPI, Prometheus metrics (incidents, actions, approvals, time to detect), Docker, CI. |

## Scenarios

| Key | Fault | Expected fix |
|---|---|---|
| `fiber_cut_agg2` | Uplink of agg-2 cut → 4 sites down (P1) | `reroute_traffic` + field tech |
| `cpu_core1` | snmpd runaway on the core → latency everywhere (P1) | `restart_process snmpd` |
| `heat_site105` | Cooling failure at one site (P3) | `dispatch_field_tech` (low risk, no approval) |
| `bad_push_acc1` | MTU/QoS change CHG-2041 breaks acc-1 (P2) | `rollback_config CHG-2041` |
| `quiet` | Normal day | nothing |

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
python -m pytest -q                         # 36 tests, offline
python eval_incidents.py --seeds 10         # stage-by-stage scores
python run_incident.py                      # watch one incident: tool calls, validation, your approval, postmortem

export NETOPS_API_KEY=dev-key
uvicorn netops.api:app --reload
curl -X POST localhost:8000/simulate -H "X-API-Key: dev-key" -H "Content-Type: application/json" -d '{"scenario":"bad_push_acc1"}'
curl -X POST localhost:8000/incidents/INC-0001/investigate -H "X-API-Key: dev-key"
curl -X POST localhost:8000/incidents/INC-0001/decision -H "X-API-Key: dev-key" -H "Content-Type: application/json" -d '{"decision":"approve","approver":"aftab"}'
curl localhost:8000/incidents/INC-0001/report -H "X-API-Key: dev-key"
```

With `OPENAI_API_KEY` set, the investigation runs a real tool-calling model (`MODEL`, default `gpt-4o`). Without it, a deterministic playbook-style investigator runs, so everything works offline and in CI. Run `LLM_MODE=openai python eval_incidents.py` to score the real agent.

**Slack / Jira:** fill in `.env` (see `.env.example`). Without credentials, messages and issues go to in-memory outboxes.
**MCP in Claude Desktop:** add `{"mcpServers": {"netops": {"command": "python", "args": ["-m", "netops.mcp_server"], "cwd": "<this folder>"}}}`.

See [`docs/example_postmortem.md`](docs/example_postmortem.md) for a generated report.

## Layout

```
netops/
  simulator.py   topology, telemetry, scenarios          detector.py   Isolation Forest + rules
  correlate.py   incidents, suspect, change evidence     world.py      simulated state + action effects
  tools.py       read-only tools, action catalog, validation
  investigator.py agent loop (OpenAI tools) / offline playbook, Hypothesis schema
  graph.py       LangGraph workflow                      rag.py        runbook retrieval
  slack.py jira.py report.py metrics.py api.py mcp_server.py
runbooks/        5 runbooks (Markdown)
eval_incidents.py
```

## Honest limits

- The network and its faults are simulated. In production the tool functions would call Prometheus, NetBox and the devices (read-only show commands), behind the same signatures.
- Execution is simulated; real remediation would go through your automation platform (Ansible/NSO) with its own change control.
- Keyword retrieval works for 5 runbooks; for hundreds, use embeddings.

## Demo video (automatic)
`demo/record_demo.py` records the whole story with captions: a P1 fiber cut is detected and correlated → the GPT agent's
read-only tool calls → code validation → the approval in Slack is clicked → the fix runs → the Jira ticket → the postmortem.
Needs the agent, the tunnel (Slack Request URL pointing at it), Slack and Jira configured, and `SLACK_TEAM_ID` in `.env`.

```bash
pip install playwright imageio-ffmpeg
python demo/record_demo.py --setup        # once: sign in to Slack and Jira in the window that opens
python demo/record_demo.py --pace 1.3     # → demo/output/netops_demo.mp4 + timeline.txt (voice-over script)
```
