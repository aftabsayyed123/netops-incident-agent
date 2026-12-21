"""Turn many device anomalies into one incident with a suspected root cause.

Rules (topology-aware, explainable):
1. Group anomalies that start within WINDOW minutes of the previous one (so a slow cascade stays one incident).
2. The suspected root is the highest device in the topology whose own subtree contains the anomalies:
   if agg-2 and everything below it alarms, agg-2 is the suspect, not its 6 sites.
3. A config change on the suspect (or its parent) in the CHANGE_LOOKBACK minutes before the start is evidence.
"""
from dataclasses import dataclass, field

from netops.detector import Anomaly
from netops.simulator import ROLE, ancestors, descendants

WINDOW = 5
OPEN_FOR = 30            # an incident keeps absorbing alarms from below its root for this long
CHANGE_LOOKBACK = 30
RANK = {"core": 0, "agg": 1, "acc": 2, "site": 3}


@dataclass
class Incident:
    id: str
    start_minute: int
    devices: list
    suspected_root: str
    severity: str
    blast_radius: int                 # customer-facing sites affected
    evidence: list = field(default_factory=list)
    related_changes: list = field(default_factory=list)


def _suspect(devices: set[str]) -> str:
    """The highest device such that most alarming devices are it or below it."""
    candidates = sorted(devices, key=lambda d: (RANK[ROLE[d]], d))
    for candidate in candidates:
        covered = {candidate, *descendants(candidate)} & devices
        if len(covered) >= 0.8 * len(devices):
            return candidate
    return candidates[0]


def _severity(blast_radius: int, root: str) -> str:
    if ROLE[root] == "core" or blast_radius >= 4:
        return "P1"
    if blast_radius >= 2:
        return "P2"
    return "P3"


def correlate(anomalies: list[Anomaly], changes: list[dict], start_number: int = 1) -> list[Incident]:
    groups: list[list[Anomaly]] = []
    for anomaly in sorted(anomalies, key=lambda a: a.minute):
        home = None
        for group in groups:
            close_in_time = anomaly.minute - group[-1].minute <= WINDOW
            root = _suspect({a.device for a in group})
            below_open_incident = anomaly.device in {root, *descendants(root)} \
                and anomaly.minute - group[0].minute <= OPEN_FOR
            if close_in_time or below_open_incident:
                home = group
                break
        if home is not None:
            home.append(anomaly)
        else:
            groups.append([anomaly])

    incidents = []
    for number, group in enumerate(groups, start=start_number):
        devices = {a.device for a in group}
        root = _suspect(devices)
        sites = [d for d in devices if ROLE[d] == "site"]
        start = group[0].minute
        nearby = {root, *ancestors(root)[:1]}
        related = [c for c in changes if c["device"] in nearby and start - CHANGE_LOOKBACK <= c["minute"] <= start]
        root_anomaly = next((a for a in group if a.device == root), group[0])
        evidence = [f"{len(devices)} devices alarmed within {WINDOW} min, all at or below {root}"] if len(devices) > 1 else []
        evidence += [f"{root}: {reason}" for reason in root_anomaly.reasons]
        evidence += [f"Change {c['id']} on {c['device']} {start - c['minute']} min before: {c['summary']}" for c in related]
        incidents.append(Incident(id=f"INC-{number:04d}", start_minute=start, devices=sorted(devices, key=lambda d: (RANK[ROLE[d]], d)),
                                  suspected_root=root, severity=_severity(len(sites), root), blast_radius=len(sites),
                                  evidence=evidence, related_changes=related))
    return incidents
