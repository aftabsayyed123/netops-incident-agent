"""Post-incident report in Markdown (blameless format)."""


def postmortem(state: dict) -> str:
    incident, hypothesis = state["incident"], state.get("hypothesis") or {}
    decision = state.get("decision") or {}
    lines = [
        f"# {incident['id']} — {incident['severity']} — {hypothesis.get('root_cause', 'unknown')} on {hypothesis.get('device', incident['suspected_root'])}",
        "",
        "## Impact",
        f"- {incident['blast_radius']} customer sites affected; {len(incident['devices'])} devices alarmed.",
        f"- Detected at minute {incident['start_minute']} of the observation window.",
        "",
        "## Root cause",
        hypothesis.get("summary", "Not determined automatically."),
        f"Confidence: {hypothesis.get('confidence', 0):.0%}. Runbook: {hypothesis.get('runbook') or 'none'}.",
        "",
        "## Evidence",
        *[f"- {e}" for e in incident["evidence"]],
        *[f"- {c['id']} `{c['tool']}` {c['args']}: {str(c['result'])[:200]}" for c in state.get("calls", [])
          if c["id"] in hypothesis.get("evidence", [])],
        "",
        "## Actions",
    ]
    if state.get("validation_notes"):
        lines += [f"- Dropped by policy: {note}" for note in state["validation_notes"]]
    if decision:
        lines.append(f"- Approval: **{decision.get('decision')}** by {decision.get('approver') or 'unknown'}")
    for result in state.get("executed", []):
        lines.append(f"- {result['action']} {result['args']} → {result['status']}")
    lines += ["", "## Outcome",
              "Resolved: service metrics back to normal." if state.get("resolved") else "Not resolved automatically; handed to the on-call engineer.",
              f"Ticket: {state.get('ticket') or 'none'}", "",
              "## Follow-ups",
              "- Review whether detection could have been earlier (thresholds, consecutive-minute rule).",
              "- Add this incident to the evaluation set."]
    return "\n".join(lines)
