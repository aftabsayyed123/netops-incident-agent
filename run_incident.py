"""Watch one incident end to end in the terminal: detection → correlation → the agent's investigation (every tool
call) → code validation → your approval → execution → ticket → postmortem.

python run_incident.py                          # bad_push_acc1 (a config push breaks an access switch)
python run_incident.py fiber_cut_agg2 --seed 3  # other scenarios: cpu_core1, heat_site105, quiet
Uses the real model when LLM_MODE=openai (see .env); otherwise the offline playbook investigator.
"""
import argparse
import json
import time

from dotenv import load_dotenv
from langgraph.types import Command

from netops.graph import build_graph, start
from netops.llm import llm_mode
from netops.simulator import SCENARIOS
from netops.world import build_world


def short(value, limit: int = 110) -> str:
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[: limit - 1] + "…"


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", nargs="?", default="bad_push_acc1", choices=sorted(SCENARIOS))
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--auto", choices=["approve", "reject"], help="answer the approval without asking")
    args = parser.parse_args()

    print(f"\n== Scenario {args.scenario} (seed {args.seed}) · investigator: {llm_mode()}")
    world = build_world(args.scenario, args.seed)
    if not world.incidents:
        print("No incident detected: the network looks normal. (That is the right answer for 'quiet'.)")
        return
    incident = next(iter(world.incidents.values()))
    print(f"\n1. DETECTED + CORRELATED  {incident.id}  severity {incident.severity}  "
          f"blast radius {incident.blast_radius} sites")
    print(f"   {len(incident.devices)} alarming devices → suspected root: {incident.suspected_root}")
    for line in incident.evidence[:4]:
        print(f"   evidence: {short(line)}")
    for change in incident.related_changes:
        print(f"   recent change: {short(change)}")

    graph = build_graph(world)
    began = time.perf_counter()
    state = start(graph, world, incident.id)
    print(f"\n2. AGENT INVESTIGATION (read-only tools, {time.perf_counter() - began:.1f}s)")
    for call in state.get("calls") or []:
        print(f"   {call['id']}  {call['tool']}({short(call['args'], 60)})  →  {short(call['result'], 80)}")
    hypothesis = state.get("hypothesis") or {}
    print(f"\n3. HYPOTHESIS  root cause: {hypothesis.get('root_cause')}  device: {hypothesis.get('device')}  "
          f"confidence: {hypothesis.get('confidence')}")
    print(f"   {hypothesis.get('summary')}")
    print(f"   cites evidence {hypothesis.get('evidence')}  · runbook: {hypothesis.get('runbook')}")

    print("\n4. CODE VALIDATION (the agent is not trusted blindly)")
    for note in state.get("validation_notes") or ["all checks passed"]:
        print(f"   - {note}")
    for action in state.get("actions") or []:
        print(f"   allowed action: {action['action']} {action['args']}  risk: {action.get('risk')}")

    if "__interrupt__" in state:
        print("\n5. HUMAN APPROVAL REQUIRED (posted to Slack, or to the local outbox without a Slack token)")
        answer = args.auto or input("   Approve these actions? [approve/reject]: ").strip().lower()
        decision = "approve" if answer.startswith("a") else "reject"
        config = {"configurable": {"thread_id": f"{world.scenario_key}-{world.seed}-{incident.id}"}}
        state = graph.invoke(Command(resume={"decision": decision, "approver": "you"}), config)
        print(f"   decision: {decision}")
    else:
        print("\n5. No approval needed (low-risk actions only, or nothing to do)")

    print(f"\n6. RESULT  executed: {[e.get('action') if isinstance(e, dict) else e for e in state.get('executed') or []]}"
          f"  resolved: {state.get('resolved')}  ticket: {state.get('ticket')}")
    print(f"   workflow: {' → '.join(state.get('trace') or [])}")
    print("\n7. POSTMORTEM\n")
    print(state.get("report") or "(no report)")


if __name__ == "__main__":
    main()
