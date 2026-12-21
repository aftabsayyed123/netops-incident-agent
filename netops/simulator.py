"""A small simulated telecom network: topology, per-minute device metrics, config changes, and injected faults.

core-1 ─┬─ agg-1 ─┬─ acc-1 ─┬─ site-101, site-102
        │         │         └─ ...
        │         └─ acc-2 ─── site-103, site-104
        └─ agg-2 ─┬─ acc-3 ─── site-105, site-106
                  └─ acc-4 ─── site-107, site-108
Everything is generated from a seed, so a scenario is reproducible for tests and evals.
"""
import random
from dataclasses import dataclass, field

METRICS = ["latency_ms", "packet_loss_pct", "cpu_pct", "temperature_c", "error_rate", "traffic_mbps"]

PARENT = {
    "agg-1": "core-1", "agg-2": "core-1",
    "acc-1": "agg-1", "acc-2": "agg-1", "acc-3": "agg-2", "acc-4": "agg-2",
    "site-101": "acc-1", "site-102": "acc-1", "site-103": "acc-2", "site-104": "acc-2",
    "site-105": "acc-3", "site-106": "acc-3", "site-107": "acc-4", "site-108": "acc-4",
}
DEVICES = ["core-1"] + list(PARENT)
ROLE = {d: d.split("-")[0] for d in DEVICES}
BASE = {   # normal mean per role: latency, loss, cpu, temp, errors, traffic
    "core": (2.0, 0.01, 35, 45, 0.1, 8000), "agg": (4.0, 0.02, 30, 42, 0.1, 2500),
    "acc": (6.0, 0.05, 25, 40, 0.2, 600), "site": (12.0, 0.1, 20, 38, 0.3, 120),
}


def children(device: str) -> list[str]:
    return [d for d, p in PARENT.items() if p == device]


def descendants(device: str) -> list[str]:
    result = []
    for child in children(device):
        result += [child] + descendants(child)
    return result


def ancestors(device: str) -> list[str]:
    chain = []
    while device in PARENT:
        device = PARENT[device]
        chain.append(device)
    return chain


@dataclass
class Scenario:
    name: str
    root_device: str
    cause: str                      # fiber_cut | cpu_runaway | overheating | bad_config | none
    start_minute: int
    change: dict | None = None      # a config change that caused it, if any
    expected_runbook: str = ""


SCENARIOS = {
    "fiber_cut_agg2": Scenario("Fiber cut on agg-2 uplink", "agg-2", "fiber_cut", 90, expected_runbook="fiber-cut"),
    "cpu_core1": Scenario("CPU runaway on core-1", "core-1", "cpu_runaway", 100, expected_runbook="high-cpu"),
    "heat_site105": Scenario("Overheating at site-105", "site-105", "overheating", 80, expected_runbook="overheating"),
    "bad_push_acc1": Scenario("Bad config push to acc-1", "acc-1", "bad_config", 95,
                              change={"id": "CHG-2041", "device": "acc-1", "minute": 93,
                                      "summary": "Updated QoS policy and MTU on uplink", "author": "netauto-bot"},
                              expected_runbook="bad-config"),
    "quiet": Scenario("Normal day", "", "none", 10_000),
}

BACKGROUND_CHANGES = [
    {"id": "CHG-2033", "device": "agg-1", "minute": 20, "summary": "Rotated SNMP credentials", "author": "alice"},
    {"id": "CHG-2038", "device": "site-107", "minute": 55, "summary": "Updated NTP servers", "author": "netauto-bot"},
]


@dataclass
class Telemetry:
    minutes: int
    series: dict = field(default_factory=dict)       # device -> metric -> list[float]
    changes: list = field(default_factory=list)
    scenario: Scenario | None = None


def _normal(rng: random.Random, role: str) -> list[float]:
    latency, loss, cpu, temp, errors, traffic = BASE[role]
    return [max(0.1, rng.gauss(latency, latency * 0.08)), max(0.0, rng.gauss(loss, loss * 0.5)),
            min(100, max(1, rng.gauss(cpu, 3))), rng.gauss(temp, 1.0), max(0.0, rng.gauss(errors, errors * 0.4)),
            max(1, rng.gauss(traffic, traffic * 0.05))]


def _apply_fault(values: list[float], device: str, scenario: Scenario, minute: int) -> list[float]:
    if minute < scenario.start_minute or not scenario.root_device:
        return values
    latency, loss, cpu, temp, errors, traffic = values
    root = scenario.root_device
    downstream = device in descendants(root)
    if scenario.cause == "fiber_cut" and (device == root or downstream):
        return [latency * 1.1, 100.0, cpu * 0.6 if device == root else cpu, temp, errors, traffic * 0.01]
    if scenario.cause == "cpu_runaway":
        ramp = min(1.0, (minute - scenario.start_minute) / 10)
        if device == root:
            return [latency * (1 + 6 * ramp), loss + 2 * ramp, min(99.5, cpu + 60 * ramp), temp + 6 * ramp, errors, traffic]
        if downstream:
            return [latency * (1 + 2 * ramp), loss + 0.5 * ramp, cpu, temp, errors, traffic * (1 - 0.1 * ramp)]
    if scenario.cause == "overheating" and device == root:
        ramp = min(1.0, (minute - scenario.start_minute) / 15)
        return [latency * (1 + ramp), loss + 3 * ramp, cpu + 10 * ramp, temp + 35 * ramp, errors * (1 + 5 * ramp), traffic]
    if scenario.cause == "bad_config" and (device == root or downstream):
        return [latency * 2.5, loss + 8, cpu + 15 if device == root else cpu, temp, errors * 40 + 5, traffic * 0.7]
    return values


def generate(scenario_key: str = "quiet", minutes: int = 120, seed: int = 42) -> Telemetry:
    rng = random.Random(seed)
    scenario = SCENARIOS[scenario_key]
    telemetry = Telemetry(minutes=minutes, scenario=scenario,
                          changes=[c for c in BACKGROUND_CHANGES if c["minute"] < minutes])
    if scenario.change and scenario.change["minute"] < minutes:
        telemetry.changes.append(scenario.change)
    for device in DEVICES:
        rows = [_apply_fault(_normal(rng, ROLE[device]), device, scenario, minute) for minute in range(minutes)]
        telemetry.series[device] = {m: [round(r[i], 3) for r in rows] for i, m in enumerate(METRICS)}
    return telemetry
