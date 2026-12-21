"""M1: plans are valid DAGs, writes can never skip their checks, and loops stop."""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from common.contracts import PlanStep, Request, Understanding
from m1_orchestration import graph
from m1_orchestration.planner import WORKFLOWS, build_plan, pattern_of, validate_plan


@pytest.mark.parametrize("intent", sorted(WORKFLOWS))
def test_every_workflow_template_is_valid(intent):
    plan = build_plan(Understanding(intent=intent))
    validate_plan(plan)


def test_patterns():
    assert pattern_of(build_plan(Understanding(intent="policy_question"))) == "single_agent"
    assert pattern_of(build_plan(Understanding(intent="refund"))) == "sequential_specialists"
    assert pattern_of(build_plan(Understanding(intent="quote"))) == "parallel_reads"


def test_unknown_intent_is_rejected():
    with pytest.raises(ValueError, match="unsupported"):
        build_plan(Understanding(intent="unknown"))


def test_cycle_is_rejected():
    plan = [PlanStep(step_id="a", role="support", action="resolve_order", depends_on=["b"]),
            PlanStep(step_id="b", role="support", action="resolve_order", depends_on=["a"])]
    with pytest.raises(ValueError, match="cycle"):
        validate_plan(plan)


def test_refund_cannot_be_committed_before_eligibility_check():
    plan = [PlanStep(step_id="prepare", role="finance", action="prepare_refund"),
            PlanStep(step_id="commit", role="finance", action="commit_refund",
                     depends_on=["prepare"], side_effect="write")]
    with pytest.raises(ValueError, match="check_refund_eligibility"):
        validate_plan(plan)


def test_forced_loop_stops_at_step_limit(monkeypatch):
    request = Request.model_construct(
        request_id="loop-test", text="loop", max_model_calls=10, max_cost_usd=1.0)
    understanding = Understanding(intent="policy_question")
    step = PlanStep(step_id="s1", role="support", action="loop_action")
    executions = []

    def fake_action(ctx):
        executions.append(1)
        return SimpleNamespace(
            status="success", reason="", tenant_id="t", output={},
            write_action=None, llm_task=None, facts=[], evidence_ids=[])

    monkeypatch.setattr(graph, "understand", lambda req: (understanding, []))
    monkeypatch.setattr(graph, "build_plan", lambda u: [step])
    monkeypatch.setattr(graph, "pattern_of", lambda plan: "single_agent")
    monkeypatch.setitem(graph.ACTIONS, "loop_action", fake_action)
    monkeypatch.setattr(graph.safety, "check_permission", lambda s: None)
    monkeypatch.setattr(graph.safety, "check_tenant", lambda req, tenant: None)
    monkeypatch.setattr(graph, "_next_ready", lambda state: step)  # forced loop

    state = graph.run_request(
        request, create_engine("sqlite://"), router=None, answer=lambda payload: {})

    assert state["status"] == "failed"
    assert "step limit" in state["reason"]
    assert len(executions) == graph.MAX_EXECUTION_STEPS
    assert any(e.event == "step_limit_exceeded" for e in state["trace"])