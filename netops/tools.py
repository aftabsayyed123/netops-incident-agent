"""The tool layer. Read-only tools for investigation, and a separate catalog of remediation actions
that are only ever PROPOSED by the agent and executed by code after approval (least privilege)."""
from statistics import mean

from netops.rag import search_runbooks as _search_runbooks
from netops.simulator import DEVICES, METRICS, PARENT, ROLE, children
from netops.world import World, incident_dict


class ToolError(ValueError):
    pass


def _device(name: str) -> str:
    if name not in DEVICES:
        raise ToolError(f"Unknown device '{name}'. Known devices: {', '.join(DEVICES)}")
    return name


def get_incident(world: World, incident_id: str) -> dict:
    if incident_id not in world.incidents:
        raise ToolError(f"Unknown incident '{incident_id}'")
    return incident_dict(world.incidents[incident_id])


def get_topology(world: World, device: str) -> dict:
    device = _device(device)
    return {"device": device, "role": ROLE[device], "parent": PARENT.get(device), "children": children(device)}


def get_device_metrics(world: World, device: str, minutes: int = 15) -> dict:
    device = _device(device)
    minutes = max(1, min(int(minutes), 60))
    end = world.now + 1
    baseline_end = 60
    out = {}
    for metric in METRICS:
        series = world.telemetry.series[device][metric]
        recent = series[end - minutes:end]
        out[metric] = {"last": recent[-1], "avg": round(mean(recent), 3), "max": max(recent),
                       "normal_avg": round(mean(series[:baseline_end]), 3)}
    return {"device": device, "window_minutes": minutes, "metrics": out}


MIN_CHANGE_LOOKBACK = 60        # faults often show up a while after the change; never look back less than an hour


def get_recent_changes(world: World, device: str | None = None, minutes: int = 60) -> list[dict]:
    since = world.now - max(MIN_CHANGE_LOOKBACK, min(int(minutes), 24 * 60))
    changes = [c for c in world.telemetry.changes if c["minute"] >= since]
    if device:
        device = _device(device)
        changes = [c for c in changes if c["device"] in (device, PARENT.get(device))]
    return [{**c, "minutes_ago": world.now - c["minute"]} for c in changes]


def search_runbooks(world: World, query: str) -> list[dict]:
    """Best-matching runbooks, each returned WHOLE (symptoms, diagnose, remediate, close).

    Returning only the best-matching section hid the Remediate steps: the real model saw "Symptoms" of the
    fiber-cut runbook, never "reroute_traffic first", and proposed only a field technician."""
    if len(query.strip()) < 3:
        raise ToolError("Query too short")
    results, seen = [], set()
    for hit in _search_runbooks(query, limit=6):
        if hit["runbook"] in seen:
            continue
        seen.add(hit["runbook"])
        results.append({"runbook": hit["runbook"], "matched_section": hit["section"], "score": hit["score"],
                        "text": _runbook_text(hit["runbook"])})
        if len(results) == 2:
            break
    return results


def _runbook_text(name: str) -> str:
    from netops.rag import RUNBOOK_DIR
    return (RUNBOOK_DIR / f"{name}.md").read_text(encoding="utf-8")


DIAGNOSTICS = ("ping", "interface_status", "cpu_top")


def run_diagnostic(world: World, device: str, check: str) -> dict:
    """Read-only checks, simulated from the device's state (in production: SSH/NETCONF show commands)."""
    device = _device(device)
    if check not in DIAGNOSTICS:
        raise ToolError(f"check must be one of {DIAGNOSTICS}")
    scenario = world.telemetry.scenario
    metrics = get_device_metrics(world, device, 5)["metrics"]
    faulty = scenario.root_device == device and world.now >= scenario.start_minute
    if check == "ping":
        loss = metrics["packet_loss_pct"]["last"]
        return {"device": device, "check": check, "output": f"5 packets sent, loss {min(100, round(loss))}%, avg rtt {metrics['latency_ms']['last']} ms"}
    if check == "cpu_top":
        top = "snmpd 87%, bgpd 6%, sshd 1%" if faulty and scenario.cause == "cpu_runaway" else "bgpd 9%, snmpd 4%, sshd 1%"
        return {"device": device, "check": check, "output": f"CPU {metrics['cpu_pct']['last']}% — top: {top}"}
    if faulty and scenario.cause == "fiber_cut":
        text = "Te0/0/1 (uplink to core) DOWN — loss of signal (LOS), rx power -40 dBm; all access ports down (no upstream)"
    elif faulty and scenario.cause == "bad_config":
        text = "Te0/0/1 UP — MTU 1400 (peer 9000) MISMATCH, CRC errors +12k in 5 min, QoS policy QOS-NEW applied"
    elif faulty and scenario.cause == "overheating":
        text = "All interfaces UP — input errors rising; chassis alarm: inlet temperature HIGH, fan tray 1 FAILED"
    else:
        text = "All interfaces UP, no errors"
    return {"device": device, "check": check, "output": text}


READ_TOOLS = {
    "get_incident": get_incident, "get_topology": get_topology, "get_device_metrics": get_device_metrics,
    "get_recent_changes": get_recent_changes, "search_runbooks": search_runbooks, "run_diagnostic": run_diagnostic,
}

# Remediation catalog: name -> (required args, risk). Executed only by code, after the approval policy.
ACTIONS = {
    "reroute_traffic": ({"device"}, "medium"),
    "restart_process": ({"device", "process"}, "medium"),
    "rollback_config": ({"change_id"}, "medium"),
    "dispatch_field_tech": ({"site", "reason"}, "low"),
}


# What each runbook allows the agent to PROPOSE (its unconditional Remediate steps). Conditional steps such as
# "If CPU stays high, reroute_traffic" are left to a human, because the real model proposed them every time.
RUNBOOK_ACTIONS = {
    "fiber-cut": {"reroute_traffic", "dispatch_field_tech"},
    "high-cpu": {"restart_process"},
    "bad-config": {"rollback_config"},
    "overheating": {"dispatch_field_tech"},
    "bgp-flap": set(),            # its fix (dampening / shutting a peer) is not in the catalog: humans only
}


def validate_action(world: World, proposal: dict) -> str | None:
    """Returns a problem description, or None if the proposal is well-formed and safe to put to a human."""
    name, args = proposal.get("action"), proposal.get("args") or {}
    if name not in ACTIONS:
        return f"Unknown action '{name}'"
    required, _ = ACTIONS[name]
    if set(args) != required:
        return f"{name} needs exactly {sorted(required)}"
    if "device" in args and args["device"] not in DEVICES:
        return f"Unknown device {args['device']}"
    if "site" in args and args["site"] not in DEVICES:
        return f"Unknown site {args['site']}"
    if "change_id" in args and args["change_id"] not in {c["id"] for c in world.telemetry.changes}:
        return f"Unknown change {args['change_id']}"
    if "process" in args and args["process"] not in {"snmpd", "bgpd", "sshd"}:
        return f"Unknown process {args['process']}"
    return None


OPENAI_TOOLS = [
    {"type": "function", "function": {"name": "get_incident", "description": "Incident details: devices, suspected root, evidence.",
                                      "parameters": {"type": "object", "properties": {"incident_id": {"type": "string"}}, "required": ["incident_id"]}}},
    {"type": "function", "function": {"name": "get_topology", "description": "Parent, children and role of a device.",
                                      "parameters": {"type": "object", "properties": {"device": {"type": "string"}}, "required": ["device"]}}},
    {"type": "function", "function": {"name": "get_device_metrics", "description": "Recent metrics vs normal for a device.",
                                      "parameters": {"type": "object", "properties": {"device": {"type": "string"}, "minutes": {"type": "integer"}}, "required": ["device"]}}},
    {"type": "function", "function": {"name": "get_recent_changes", "description": "Config changes on a device and its parent. Looks back at least 60 minutes (default 60).",
                                      "parameters": {"type": "object", "properties": {"device": {"type": "string"}, "minutes": {"type": "integer"}}}}},
    {"type": "function", "function": {"name": "search_runbooks", "description": "Search the runbooks. Use the specific findings (e.g. 'MTU mismatch CRC errors after config change'), not metric names.",
                                      "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "run_diagnostic", "description": "Read-only check: ping, interface_status or cpu_top.",
                                      "parameters": {"type": "object", "properties": {"device": {"type": "string"}, "check": {"type": "string", "enum": list(DIAGNOSTICS)}}, "required": ["device", "check"]}}},
]
