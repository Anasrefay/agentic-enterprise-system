
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from orchestration.contracts.request import Request
from orchestration.contracts.task_state import TaskState
from orchestration.scheduler.executor import Executor
from orchestration.state.state_machine import load_plan
from orchestration.supervisor.builder import build_task_state
from orchestration.supervisor.patterns import (
    InvalidPatternParamsError,
    make_plan,
)
from orchestration.supervisor.routing import (
    READ_STYLE_RE as SUPERVISOR_READ_STYLE_RE,
    route,
)
from routing.node_runner import make_decision, model_node_runner
from routing.query_only_routing import (
    READ_STYLE_PREFIXES,
    READ_STYLE_RE as ANALYZER_READ_STYLE_RE,
)


def test_route_question_to_query_pattern():
    request = Request(goal="What are the opening hours?")

    result = route(request)

    assert result.pattern == "query"
    assert result.params == {"question": "What are the opening hours?"}


def test_route_explicit_query_pattern_keeps_context_params():
    request = Request(
        goal="Answer this for me.",
        context={
            "pattern": "query",
            "question": "What is the delivery time?",
        },
    )

    result = route(request)

    assert result.pattern == "query"
    assert result.params == {"question": "What is the delivery time?"}


def test_query_plan_is_single_read_only_node():
    plan = make_plan("query", {"question": "What is the status?"})

    assert len(plan.nodes) == 1
    node = plan.nodes[0]
    assert node.node_id == "answer_query"
    assert node.side_effect_class == "read"
    assert node.requires_approval is False
    assert node.params["routing_mode"] == "query_only"
    assert node.params["question"] == "What is the status?"


def test_query_plan_rejects_empty_question():
    with pytest.raises(InvalidPatternParamsError):
        make_plan("query", {"question": "   "})


def test_query_pattern_runs_end_to_end_with_text_only_routing():
    request = Request(goal="What are the opening hours?")
    routed = route(request)
    plan = make_plan("query", routed.params)
    state = build_task_state(request, plan)

    fake_response = SimpleNamespace(
        content="Open daily from 9 to 5.",
        requested_model="openrouter/liquid/lfm-3-1.7b:free",
        resolved_model="liquid/lfm-3-1.7b:free",
        input_tokens=5,
        output_tokens=8,
        total_tokens=13,
        latency_ms=12.5,
        cost_usd=0.0,
    )

    with patch(
        "routing.node_runner.execute_route",
        return_value=fake_response,
    ) as mock_execute:
        final_state = asyncio.run(Executor(runner=model_node_runner).run(state))

    assert final_state.status.value == "completed"

    decision = mock_execute.call_args.args[0]
    assert decision.selected_model == "low"
    assert decision.policy_version == "query-only-1.0"

    result = final_state.results["answer_query"]
    assert result.output["content"] == "Open daily from 9 to 5."
    assert result.output["routing_mode"] == "query_only"
    assert result.output["selected_model"] == "low"


def test_critical_query_routes_through_the_approval_gate():
    goal = "Approve the $50,000 payment now."
    request = Request(goal=goal, context={"pattern": "query", "question": goal})
    routed = route(request)
    plan = make_plan("query", routed.params)
    state = build_task_state(request, plan)

    assert state.nodes["answer_query"].requires_approval is True

    fake_response = SimpleNamespace(
        content="Approval recorded.",
        requested_model="openrouter/example/high:free",
        resolved_model="example/high:free",
        input_tokens=5,
        output_tokens=8,
        total_tokens=13,
        latency_ms=12.5,
        cost_usd=0.0,
    )
    gate_calls: list[tuple[str, bool]] = []

    async def recording_gate(node, current_state):
        gate_calls.append((node.node_id, node.requires_approval))
        return True

    with patch(
        "routing.node_runner.execute_route",
        return_value=fake_response,
    ) as mock_execute:
        final_state = asyncio.run(
            Executor(runner=model_node_runner, approval_gate=recording_gate).run(state)
        )

    assert gate_calls == [("answer_query", True)]
    assert final_state.approvals["answer_query"] is True
    assert final_state.status.value == "completed"

    decision = mock_execute.call_args.args[0]
    assert decision.requires_human_approval is True
    assert decision.selected_model == "high"


def test_critical_query_approval_works_without_build_task_state():
    goal = "Approve the $50,000 payment now."
    request = Request(goal=goal, context={"pattern": "query", "question": goal})
    plan = make_plan("query", route(request).params)

    # Direct make_plan -> TaskState -> Executor path; build_task_state is not used.
    assert plan.nodes[0].requires_approval is True

    state = TaskState.new(request)
    load_plan(state, plan.nodes)
    assert state.nodes["answer_query"].requires_approval is True

    fake_response = SimpleNamespace(
        content="Approval recorded.",
        requested_model="openrouter/example/high:free",
        resolved_model="example/high:free",
        input_tokens=5,
        output_tokens=8,
        total_tokens=13,
        latency_ms=12.5,
        cost_usd=0.0,
    )
    gate_calls: list[str] = []

    async def recording_gate(node, current_state):
        gate_calls.append(node.node_id)
        return True

    with patch(
        "routing.node_runner.execute_route",
        return_value=fake_response,
    ):
        final_state = asyncio.run(
            Executor(runner=model_node_runner, approval_gate=recording_gate).run(state)
        )

    assert gate_calls == ["answer_query"]
    assert final_state.approvals["answer_query"] is True
    assert final_state.status.value == "completed"


def test_supervisor_reuses_analyzer_read_style_detector():
    assert SUPERVISOR_READ_STYLE_RE is ANALYZER_READ_STYLE_RE
    assert "compare" in READ_STYLE_PREFIXES


@pytest.mark.parametrize("text", [
    "Compare suppliers using price and payment terms.",
    "What is the profit margin?",
    "query: What are the delivery terms?",
])
def test_supervisor_query_pattern_never_routes_to_medium_analysis(text):
    routed = route(Request(goal=text))

    assert routed.pattern == "query"
    assert routed.params == {"question": text}

    decision = make_decision(make_plan("query", routed.params).nodes[0])

    assert decision.task_category == "query"
    assert decision.risk_level == "low"
    assert decision.selected_model == "low"
