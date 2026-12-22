"""The incident workflow as a LangGraph state machine.

investigate (agent, read-only) → validate (code policy) ─┬─ needs approval → notify (Slack) → approval ⏸ ─┬─ approve → execute
                                                          ├─ low risk only ──────────────────────────────────┘           │
                                                          └─ nothing to do ─────────────────────────────────── reject ──► ticket → report
Side effects (Slack post) live in their own node BEFORE the pause: a resumed node re-runs from its top,
so posting inside the approval node would send the message twice.
"""
import operator
from typing import Annotated, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from netops import jira, slack
from netops.investigator import investigate
from netops.metrics import ACTIONS_TOTAL, APPROVALS
from netops.report import postmortem
from netops.tools import ACTIONS, RUNBOOK_ACTIONS, validate_action
from netops.world import World, incident_dict

MIN_CONFIDENCE = 0.5


class IncidentState(TypedDict, total=False):
    incident: dict
    hypothesis: dict | None
    calls: list
    actions: list
    validation_notes: list
    decision: dict
    executed: list
    resolved: bool
    ticket: str
    report: str
    trace: Annotated[list[str], operator.add]


def build_graph(world: World, checkpointer=None):
    def investigate_node(state: IncidentState) -> dict:
        hypothesis, calls = investigate(world, state["incident"]["id"])
        return {"hypothesis": hypothesis.model_dump() if hypothesis else None, "calls": calls, "trace": ["investigate"]}

    def validate_node(state: IncidentState) -> dict:
        """Code decides what may be proposed: cited evidence must exist, actions must pass the catalog checks."""
        hypothesis = state.get("hypothesis")
        notes, actions = [], []
        if hypothesis is None:
            reason = next((c["result"]["error"] for c in state.get("calls", []) if c["tool"] == "_failure"), None)
            note = "Agent gave no usable hypothesis" + (f" ({reason})" if reason else "") + "; a human investigates"
            return {"actions": [], "validation_notes": [note], "trace": ["validate"]}
        call_ids = {c["id"] for c in state["calls"]}
        missing = [e for e in hypothesis["evidence"] if e not in call_ids]
        searched = {r["runbook"] for c in state["calls"] if c["tool"] == "search_runbooks" and isinstance(c["result"], list)
                    for r in c["result"]}
        if missing or not hypothesis["evidence"]:
            notes.append(f"Evidence does not match tool calls ({missing or 'none cited'}); confidence capped")
            hypothesis = hypothesis | {"confidence": min(hypothesis["confidence"], 0.3)}
        if hypothesis["runbook"] and hypothesis["runbook"] not in searched:
            notes.append(f"Runbook {hypothesis['runbook']} was never retrieved; ignored")
            hypothesis = hypothesis | {"runbook": None}
        if hypothesis["confidence"] < MIN_CONFIDENCE:
            notes.append("Confidence below threshold: no actions proposed, human investigates")
        else:
            allowed = RUNBOOK_ACTIONS.get(hypothesis["runbook"]) if hypothesis["runbook"] else None
            for proposal in hypothesis["proposed_actions"]:
                problem = validate_action(world, proposal)
                if not problem and allowed is not None and proposal["action"] not in allowed:
                    problem = (f"{proposal['action']} is not a remediation step of runbook {hypothesis['runbook']}; "
                               "dropped (a human can still decide to do it)")
                if problem:
                    notes.append(problem)
                else:
                    actions.append(proposal | {"risk": ACTIONS[proposal["action"]][1]})
        return {"hypothesis": hypothesis, "actions": actions, "validation_notes": notes, "trace": ["validate"]}

    def route_after_validate(state: IncidentState) -> str:
        actions = state["actions"]
        if not actions:
            return "ticket"
        if any(a["risk"] != "low" for a in actions) or state["incident"]["severity"] == "P1":
            return "notify"
        return "execute"

    def notify_node(state: IncidentState) -> dict:
        blocks = slack.approval_blocks(state["incident"], state["hypothesis"], state["actions"])
        where = slack.post_message(f"Approval needed for {state['incident']['id']}", blocks)
        return {"trace": [f"notify:{where}"]}

    def approval_node(state: IncidentState) -> dict:
        raw = interrupt({"incident_id": state["incident"]["id"], "actions": state["actions"]})
        decision = raw if isinstance(raw, dict) and raw.get("decision") in ("approve", "reject") else {"decision": "reject"}
        decision = {"decision": decision["decision"], "approver": str(decision.get("approver", ""))[:80]}
        APPROVALS.labels(decision["decision"]).inc()
        return {"decision": decision, "trace": ["approval"]}

    def route_after_approval(state: IncidentState) -> str:
        return "execute" if state["decision"]["decision"] == "approve" else "ticket"

    def execute_node(state: IncidentState) -> dict:
        executed = []
        for action in state["actions"]:
            result = world.apply(state["incident"]["id"], {"action": action["action"], "args": action["args"]})
            ACTIONS_TOTAL.labels(action["action"], result["status"]).inc()
            executed.append({"action": action["action"], "args": action["args"], **result})
        return {"executed": executed, "resolved": state["incident"]["id"] in world.resolved, "trace": ["execute"]}

    def ticket_node(state: IncidentState) -> dict:
        h = state.get("hypothesis") or {}
        status = "resolved" if state.get("resolved") else "needs engineer"
        summary = f"[{state['incident']['severity']}] {state['incident']['id']} {h.get('root_cause', 'unknown')} on {h.get('device', state['incident']['suspected_root'])} ({status})"
        try:
            key = jira.create_issue(summary, h.get("summary", "") + "\n" + "\n".join(state["incident"]["evidence"]),
                                    state["incident"]["severity"])
        except Exception as error:      # the fix already ran: a Jira outage must not lose the record or the report
            key = f"jira-failed ({type(error).__name__}); see postmortem"
        return {"ticket": key, "trace": ["ticket"]}

    def report_node(state: IncidentState) -> dict:
        return {"report": postmortem(state), "trace": ["report"]}

    builder = StateGraph(IncidentState)
    for name, fn in [("investigate", investigate_node), ("validate", validate_node), ("notify", notify_node),
                     ("approval", approval_node), ("execute", execute_node), ("ticket", ticket_node), ("report", report_node)]:
        builder.add_node(name, fn)
    builder.add_edge(START, "investigate")
    builder.add_edge("investigate", "validate")
    builder.add_conditional_edges("validate", route_after_validate, ["notify", "execute", "ticket"])
    builder.add_edge("notify", "approval")
    builder.add_conditional_edges("approval", route_after_approval, ["execute", "ticket"])
    builder.add_edge("execute", "ticket")
    builder.add_edge("ticket", "report")
    builder.add_edge("report", END)
    return builder.compile(checkpointer=checkpointer or InMemorySaver())


def start(graph, world: World, incident_id: str) -> dict:
    config = {"configurable": {"thread_id": f"{world.scenario_key}-{world.seed}-{incident_id}"}}
    return graph.invoke({"incident": incident_dict(world.incidents[incident_id]), "trace": []}, config)
