from prometheus_client import CollectorRegistry, Counter, Histogram

REGISTRY = CollectorRegistry()
INCIDENTS = Counter("netops_incidents_total", "Incidents detected", ["severity"], registry=REGISTRY)
ACTIONS_TOTAL = Counter("netops_actions_total", "Remediation actions", ["action", "status"], registry=REGISTRY)
APPROVALS = Counter("netops_approvals_total", "Human decisions", ["decision"], registry=REGISTRY)
DETECT_DELAY = Histogram("netops_time_to_detect_minutes", "Fault start to detection", registry=REGISTRY,
                         buckets=(1, 2, 3, 5, 10, 15, 30))
