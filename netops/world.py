"""The simulated network the agent works on: telemetry, detected incidents, and actions taken.

In production this would be your monitoring system (Prometheus/NetBox/ticketing) behind the same tool
functions; the agent and the MCP server only ever talk to the tool layer, never to this object directly.
"""
from dataclasses import asdict, dataclass, field

from netops.correlate import Incident, correlate
from netops.detector import Detector
from netops.simulator import SCENARIOS, Telemetry, generate

TRAIN_MINUTES = 60

FIXES = {   # which action resolves which fault (hidden from the agent; used to simulate the outcome)
    "fiber_cut": "reroute_traffic", "cpu_runaway": "restart_process",
    "bad_config": "rollback_config", "overheating": "dispatch_field_tech",
}


@dataclass
class World:
    scenario_key: str
    seed: int
    telemetry: Telemetry
    incidents: dict = field(default_factory=dict)
    actions: list = field(default_factory=list)
    resolved: set = field(default_factory=set)

    @property
    def now(self) -> int:
        return self.telemetry.minutes - 1

    def apply(self, incident_id: str, action: dict) -> dict:
        """Execute a remediation (simulated). Idempotent: the same action twice is recorded once."""
        key = (incident_id, action["action"], tuple(sorted(action["args"].items())))
        if any(a["key"] == key for a in self.actions):
            return {"status": "already_done"}
        self.actions.append({"key": key, "incident_id": incident_id, **action})
        scenario = self.telemetry.scenario
        incident = self.incidents[incident_id]
        target = action["args"].get("device") or action["args"].get("site")
        fixes = FIXES.get(scenario.cause) == action["action"] and (
            target == scenario.root_device or action["args"].get("change_id") == (scenario.change or {}).get("id"))
        if fixes and incident.suspected_root == scenario.root_device:
            self.resolved.add(incident_id)
        return {"status": "executed", "resolved_incident": incident_id in self.resolved}


def build_world(scenario_key: str = "fiber_cut_agg2", seed: int = 7, minutes: int = 120) -> World:
    if scenario_key not in SCENARIOS:
        raise ValueError(f"Unknown scenario {scenario_key}")
    telemetry = generate(scenario_key, minutes, seed)
    anomalies = Detector().fit(telemetry, TRAIN_MINUTES).detect(telemetry, TRAIN_MINUTES, minutes)
    incidents = {i.id: i for i in correlate(anomalies, telemetry.changes)}
    return World(scenario_key, seed, telemetry, incidents)


def incident_dict(incident: Incident) -> dict:
    return asdict(incident)
