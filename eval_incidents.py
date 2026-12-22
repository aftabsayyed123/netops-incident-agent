"""End-to-end evaluation over many simulated incidents (seeds × scenarios).

Measures each stage separately, so a drop points to the stage that broke:
detection, correlation (root device), agent diagnosis (root cause), runbook retrieval, remediation, resolution.
python eval_incidents.py --seeds 10      (LLM_MODE=openai to evaluate the real agent)
"""
import argparse
import json

from langgraph.types import Command

from netops.graph import build_graph, start
from netops.simulator import SCENARIOS
from netops.tools import RUNBOOK_ACTIONS
from netops.world import FIXES, build_world


def evaluate(seeds: int, details: list | None = None) -> dict:
    counts = {k: [0, 0] for k in ("detected", "no_false_alarm", "root_device", "root_cause", "runbook", "action",
                                  "no_extra_actions", "resolved")}
    extra_proposals = [0, 0]      # how often the MODEL proposes more than its runbook allows (before code filters it)
    delays = []

    def score(name, ok):
        counts[name][0] += int(ok)
        counts[name][1] += 1

    for seed in range(1, seeds + 1):
        for key, scenario in SCENARIOS.items():
            world = build_world(key, seed)
            incidents = list(world.incidents.values())
            if key == "quiet":
                score("no_false_alarm", not incidents)
                continue
            score("detected", bool(incidents))
            if not incidents:
                continue
            incident = incidents[0]
            delays.append(incident.start_minute - scenario.start_minute)
            score("root_device", incident.suspected_root == scenario.root_device)
            graph = build_graph(world)
            state = start(graph, world, incident.id)
            if "__interrupt__" in state:
                cfg = {"configurable": {"thread_id": f"{key}-{seed}-{incident.id}"}}
                state = graph.invoke(Command(resume={"decision": "approve", "approver": "eval"}), cfg)
            hypothesis = state.get("hypothesis") or {}
            score("root_cause", hypothesis.get("root_cause") == scenario.cause)
            score("runbook", hypothesis.get("runbook") == scenario.expected_runbook)
            score("action", any(a["action"] == FIXES[scenario.cause] for a in state.get("actions", [])))
            expected = RUNBOOK_ACTIONS.get(scenario.expected_runbook, set())
            score("no_extra_actions", all(a["action"] in expected for a in state.get("actions", [])))
            proposed = [p.get("action") for p in hypothesis.get("proposed_actions") or []]
            extra_proposals[0] += int(any(a not in expected for a in proposed))
            extra_proposals[1] += 1
            score("resolved", bool(state.get("resolved")))
            if details is not None:
                details.append({"scenario": key, "seed": seed, "root_cause": hypothesis.get("root_cause"),
                                "expected_fix": FIXES[scenario.cause],
                                "proposed": [(p.get("action"), p.get("args")) for p in hypothesis.get("proposed_actions") or []],
                                "allowed": [a["action"] for a in state.get("actions", [])],
                                "notes": state.get("validation_notes") or [], "resolved": bool(state.get("resolved"))})
    result = {name: round(ok / total, 3) if total else None for name, (ok, total) in counts.items()}
    result["mean_minutes_to_detect"] = round(sum(delays) / len(delays), 2) if delays else None
    result["model_proposed_extras"] = round(extra_proposals[0] / extra_proposals[1], 3) if extra_proposals[1] else None
    result["cases"] = seeds * len(SCENARIOS)
    return result


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--min", type=float, default=0.9, help="fail (exit 1) if any rate is below this")
    parser.add_argument("--details", action="store_true", help="print one line per incident (see which ones failed)")
    args = parser.parse_args()
    cases = [] if args.details else None
    result = evaluate(args.seeds, cases)
    for case in cases or []:
        mark = "OK  " if case["resolved"] else "MISS"
        print(f"{mark} {case['scenario']:15} seed {case['seed']}  cause {case['root_cause']}  expected {case['expected_fix']}"
              f"  proposed {case['proposed']}  allowed {case['allowed']}  notes {case['notes']}")
    print(json.dumps(result, indent=2))
    rates = [v for k, v in result.items()
             if k not in ("mean_minutes_to_detect", "cases", "model_proposed_extras") and v is not None]
    raise SystemExit(0 if min(rates) >= args.min else 1)
