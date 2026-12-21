import pytest

from netops.correlate import correlate
from netops.detector import Detector
from netops.simulator import SCENARIOS, ancestors, descendants, generate


def incidents_for(key, seed):
    t = generate(key, 120, seed)
    return correlate(Detector().fit(t, 60).detect(t, 60, 120), t.changes)


def test_topology_helpers():
    assert set(descendants("agg-2")) == {"acc-3", "acc-4", "site-105", "site-106", "site-107", "site-108"}
    assert ancestors("site-101") == ["acc-1", "agg-1", "core-1"]


def test_generation_is_reproducible():
    assert generate("cpu_core1", 30, 3).series == generate("cpu_core1", 30, 3).series


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_quiet_network_raises_no_incident(seed):
    assert incidents_for("quiet", seed) == []


@pytest.mark.parametrize("key", ["fiber_cut_agg2", "cpu_core1", "heat_site105", "bad_push_acc1"])
@pytest.mark.parametrize("seed", [1, 5, 9])
def test_one_incident_with_the_right_root(key, seed):
    incidents = incidents_for(key, seed)
    assert len(incidents) == 1
    assert incidents[0].suspected_root == SCENARIOS[key].root_device


def test_fiber_cut_is_p1_with_blast_radius_and_hard_rule_evidence():
    incident = incidents_for("fiber_cut_agg2", 7)[0]
    assert incident.severity == "P1" and incident.blast_radius == 4
    assert any("packet_loss_pct 100.0 over 50.0" in e for e in incident.evidence)


def test_change_before_the_fault_is_linked():
    incident = incidents_for("bad_push_acc1", 7)[0]
    assert [c["id"] for c in incident.related_changes] == ["CHG-2041"]
    assert any("CHG-2041" in e for e in incident.evidence)
