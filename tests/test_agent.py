import pytest
from langgraph.types import Command

import netops.graph as graph_module
from netops import jira, slack
from netops.investigator import Hypothesis, Proposal, parse_hypothesis
from netops.tools import ToolError, get_device_metrics, run_diagnostic, search_runbooks, validate_action
from netops.world import build_world


def run(key, decision=None, seed=7):
    world = build_world(key, seed)
    graph = graph_module.build_graph(world)
    incident_id = next(iter(world.incidents))
    state = graph_module.start(graph, world, incident_id)
    if decision is not None:
        state = graph.invoke(Command(resume=decision), {"configurable": {"thread_id": f"{key}-{seed}-{incident_id}"}})
    return world, state


def test_tools_reject_unknown_devices_and_bad_input():
    world = build_world("quiet", 1)
    with pytest.raises(ToolError):
        get_device_metrics(world, "router-999")
    with pytest.raises(ToolError):
        run_diagnostic(world, "core-1", "reboot")
    with pytest.raises(ToolError):
        search_runbooks(world, "x")


def test_action_validation():
    world = build_world("bad_push_acc1", 7)
    assert validate_action(world, {"action": "rollback_config", "args": {"change_id": "CHG-2041"}}) is None
    assert "Unknown change" in validate_action(world, {"action": "rollback_config", "args": {"change_id": "CHG-9"}})
    assert "Unknown action" in validate_action(world, {"action": "shutdown_network", "args": {}})
    assert "needs exactly" in validate_action(world, {"action": "reroute_traffic", "args": {"device": "agg-2", "x": 1}})


def test_p1_waits_for_approval_and_posts_to_slack_once():
    world, state = run("fiber_cut_agg2")
    assert "__interrupt__" in state and state["trace"][-1] == "notify:outbox"
    assert world.actions == []                                   # nothing executed before approval
    assert len(slack.OUTBOX) == 1
    assert slack.OUTBOX[0]["blocks"][-1]["elements"][0]["action_id"] == "approve"


def test_approval_executes_resolves_and_tickets():
    world, state = run("fiber_cut_agg2", {"decision": "approve", "approver": "aftab"})
    assert state["resolved"] is True
    assert state["ticket"] == "OPS-1" and "resolved" in jira.OUTBOX[0]["fields"]["summary"]
    assert len(slack.OUTBOX) == 1                                # resuming did not re-post
    assert "Approval: **approve** by aftab" in state["report"]


@pytest.mark.parametrize("decision", [{"decision": "reject", "approver": "x"}, {"decision": "maybe"}, "yes"])
def test_reject_or_garbage_executes_nothing(decision):
    world, state = run("cpu_core1", decision)
    assert world.actions == [] and not state.get("resolved")
    assert state["decision"]["decision"] == "reject"
    assert "needs engineer" in jira.OUTBOX[0]["fields"]["summary"]


def test_low_risk_p3_runs_without_approval():
    world, state = run("heat_site105")
    assert "approval" not in state["trace"] and state["resolved"] is True


def test_executing_twice_is_idempotent():
    world, _ = run("heat_site105")
    incident_id = next(iter(world.incidents))
    again = world.apply(incident_id, {"action": "dispatch_field_tech", "args": {"site": "site-105", "reason": "Cooling failure (fan tray 1)"}})
    assert again["status"] == "already_done"


def test_made_up_evidence_and_actions_are_caught(monkeypatch):
    def lying_agent(world, incident_id):
        return Hypothesis(root_cause="fiber_cut", device="agg-2", confidence=0.95, summary="trust me",
                          evidence=["T99"], runbook="made-up-runbook",
                          proposed_actions=[Proposal(action="reroute_traffic", args={"device": "agg-2"})]), []
    monkeypatch.setattr(graph_module, "investigate", lying_agent)
    world, state = run("fiber_cut_agg2")
    notes = " ".join(state["validation_notes"])
    assert "Evidence does not match" in notes and "never retrieved" in notes
    assert state["actions"] == [] and world.actions == []
    assert state["hypothesis"]["confidence"] == 0.3


def test_invalid_actions_are_dropped_but_valid_ones_kept(monkeypatch):
    real = graph_module.investigate

    def sloppy(world, incident_id):
        hypothesis, calls = real(world, incident_id)
        hypothesis.proposed_actions.append(Proposal(action="format_disk", args={"device": "agg-2"}))
        return hypothesis, calls
    monkeypatch.setattr(graph_module, "investigate", sloppy)
    _, state = run("fiber_cut_agg2")
    assert [a["action"] for a in state["actions"]] == ["reroute_traffic", "dispatch_field_tech"]
    assert any("format_disk" in n for n in state["validation_notes"])


def test_hypothesis_parsing():
    assert parse_hypothesis('Here: {"root_cause": "bad_config", "device": "acc-1", "confidence": 0.9, "summary": "s"}').device == "acc-1"
    assert parse_hypothesis('{"root_cause": "aliens", "device": "x", "confidence": 1, "summary": "s"}') is None
    assert parse_hypothesis(None) is None


def test_recent_changes_never_looks_back_less_than_an_hour():
    """The real model once asked for 10 minutes and missed the change made 26 minutes earlier."""
    from netops.tools import get_recent_changes
    from netops.world import build_world
    world = build_world("bad_push_acc1", 7)
    changes = get_recent_changes(world, "acc-1", minutes=10)
    assert [c["id"] for c in changes] == ["CHG-2041"]


def test_runbook_search_returns_whole_runbooks_with_remediation():
    """The real model only saw a Symptoms section and skipped 'reroute_traffic first' for a fiber cut."""
    from netops.world import build_world
    world = build_world("fiber_cut_agg2", 1)
    results = search_runbooks(world, "uplink down 100% packet loss loss of signal")
    assert results[0]["runbook"] == "fiber-cut"
    assert "## Remediate" in results[0]["text"] and "reroute_traffic" in results[0]["text"]
    assert len({r["runbook"] for r in results}) == len(results) <= 2


class ScriptedModel:
    """Stands in for OpenAI: returns the scripted replies in order (tool calls or text)."""

    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.chat = self.completions = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, str):
            message = type("M", (), {"content": reply, "tool_calls": None})()
        else:
            calls = [type("TC", (), {"id": f"c{i}", "function": type("F", (), {"name": name, "arguments": args})()})()
                     for i, (name, args) in enumerate(reply)]
            message = type("M", (), {"content": None, "tool_calls": calls})()
        return type("R", (), {"choices": [type("C", (), {"message": message})()]})()


GOOD = '{"root_cause": "bad_config", "device": "acc-1", "confidence": 0.9, "summary": "s", "evidence": ["T1"]}'


def _run_scripted(monkeypatch, replies):
    from netops import investigator
    from netops.world import build_world
    model = ScriptedModel(replies)
    monkeypatch.setattr(investigator, "llm_mode", lambda: "openai")
    monkeypatch.setattr(investigator, "get_client", lambda: model)
    world = build_world("bad_push_acc1", 7)
    return investigator.investigate(world, "INC-0001"), model


def test_agent_that_runs_out_of_steps_still_gives_a_verdict(monkeypatch):
    from netops.investigator import MAX_STEPS
    looping = [[("get_topology", '{"device": "acc-1"}')]] * MAX_STEPS
    (hypothesis, calls), model = _run_scripted(monkeypatch, looping + [GOOD])
    assert hypothesis.root_cause == "bad_config" and len(calls) == MAX_STEPS
    assert model.requests[-1]["tool_choice"] == "none"          # the final request may not call tools


def test_invalid_answer_gets_one_repair_then_a_recorded_reason(monkeypatch):
    (hypothesis, _), model = _run_scripted(monkeypatch, ["I think it's the config", GOOD])
    assert hypothesis.device == "acc-1" and "not valid (not JSON)" in model.requests[-1]["messages"][-1]["content"]
    (hypothesis, calls), _ = _run_scripted(monkeypatch, ['{"root_cause": "aliens"}', "still nothing"])
    assert hypothesis is None and calls[-1]["tool"] == "_failure" and calls[-1]["result"]["error"] == "not JSON"


def test_long_summary_is_trimmed_not_rejected():
    long = GOOD.replace('"summary": "s"', '"summary": "' + "x" * 900 + '"')
    assert len(parse_hypothesis(long).summary) == 600


def test_actions_outside_the_runbook_are_dropped_by_code(monkeypatch):
    """The real model proposed 'reroute the core' for a CPU runaway every time; only the runbook's restart may pass."""
    from netops import graph as graph_module
    from netops.world import build_world
    from netops.investigator import Proposal

    world = build_world("cpu_core1", 1)
    incident = next(iter(world.incidents.values()))

    def overeager(world_, incident_id):
        from netops.investigator import fake_investigate
        hypothesis, calls = fake_investigate(world_, incident_id)
        hypothesis.proposed_actions.append(Proposal(action="reroute_traffic", args={"device": "core-1"}, why="just in case"))
        return hypothesis, calls

    monkeypatch.setattr(graph_module, "investigate", overeager)
    state = graph_module.start(graph_module.build_graph(world), world, incident.id)
    assert [a["action"] for a in state["actions"]] == ["restart_process"]
    assert any("not a remediation step of runbook high-cpu" in n for n in state["validation_notes"])
