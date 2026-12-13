import pytest

from orchestration.contracts.plan_node import PlanNode
from orchestration.contracts.request import Request
from orchestration.contracts.task_state import (
    TERMINAL_NODE,
    TERMINAL_TASK,
    NodeStatus,
    TaskState,
    TaskStatus,
)
from orchestration.scheduler.dependencies import CycleError
from orchestration.state.state_machine import (
    invalidate_downstream,
    load_plan,
    start,
    transition_node,
    transition_task,
)
from orchestration.state.transitions import (
    NODE_TRANSITIONS,
    TASK_TRANSITIONS,
    IllegalTransition,
    MissingReason,
)


def N(i, *deps):
    return PlanNode(
        node_id=i,
        role="stub",
        instruction=i,
        depends_on=deps,
        output_schema={"type": "object"},
        side_effect_class="read",
    )

def fresh():
    return TaskState.new(Request(goal="x"))


def test_tables_cover_every_status():
    assert set(TASK_TRANSITIONS) == set(TaskStatus)
    assert set(NODE_TRANSITIONS) == set(NodeStatus)


def test_terminal_states_have_no_outgoing_transitions():
    for s in TERMINAL_TASK:
        assert TASK_TRANSITIONS[s] == frozenset()
    for s in TERMINAL_NODE:
        assert NODE_TRANSITIONS[s] == frozenset()


def test_task_happy_path_and_history():
    s = fresh()
    load_plan(s, [N("a")])
    assert s.status is TaskStatus.PLANNING
    start(s)
    transition_task(s, TaskStatus.COMPLETED)
    assert s.is_terminal
    assert [(h.from_status, h.to_status) for h in s.history if h.scope == "task"] == [
        ("created", "planning"), ("planning", "running"), ("running", "completed")]


@pytest.mark.parametrize("frm,to", [
    (TaskStatus.CREATED, TaskStatus.RUNNING),
    (TaskStatus.CREATED, TaskStatus.COMPLETED),
    (TaskStatus.PLANNING, TaskStatus.COMPLETED),
])
def test_illegal_task_transitions(frm, to):
    s = fresh()
    s.status = frm
    with pytest.raises(IllegalTransition):
        transition_task(s, to, "r")


def test_cannot_leave_terminal_task_state():
    s = fresh()
    s.status = TaskStatus.COMPLETED
    with pytest.raises(IllegalTransition):
        transition_task(s, TaskStatus.RUNNING)


def test_failed_and_blocked_task_need_reason():
    for target in (TaskStatus.FAILED, TaskStatus.BLOCKED):
        s = fresh()
        s.status = TaskStatus.RUNNING
        with pytest.raises(MissingReason):
            transition_task(s, target)
        transition_task(s, target, "because")
        assert s.reason == "because"


def test_node_happy_path_with_approval():
    s = fresh()
    load_plan(s, [N("a")])
    for to in (NodeStatus.READY, NodeStatus.AWAITING_APPROVAL, NodeStatus.READY,
               NodeStatus.RUNNING, NodeStatus.COMPLETED):
        transition_node(s, "a", to)
    assert s.node_status["a"] is NodeStatus.COMPLETED


def test_illegal_node_transitions():
    s = fresh()
    load_plan(s, [N("a")])
    with pytest.raises(IllegalTransition):
        transition_node(s, "a", NodeStatus.RUNNING)  # PENDING -> RUNNING
    with pytest.raises(IllegalTransition):
        transition_node(s, "a", NodeStatus.COMPLETED)
    transition_node(s, "a", NodeStatus.BLOCKED, "why")
    with pytest.raises(IllegalTransition):
        transition_node(s, "a", NodeStatus.READY)  # terminal


def test_node_failed_blocked_need_reason_and_it_is_stored():
    s = fresh()
    load_plan(s, [N("a"), N("b")])
    transition_node(s, "a", NodeStatus.BLOCKED, "no input")
    assert s.node_reasons["a"] == "no input"
    transition_node(s, "b", NodeStatus.READY)
    transition_node(s, "b", NodeStatus.RUNNING)
    with pytest.raises(MissingReason):
        transition_node(s, "b", NodeStatus.FAILED)
    # a failed attempt must not have changed anything
    assert s.node_status["b"] is NodeStatus.RUNNING


def test_unknown_node():
    s = fresh()
    load_plan(s, [N("a")])
    with pytest.raises(KeyError):
        transition_node(s, "zzz", NodeStatus.READY)


def test_load_plan_invalid_fails_task_with_reason():
    s = fresh()
    with pytest.raises(CycleError):
        load_plan(s, [N("a", "b"), N("b", "a")])
    assert s.status is TaskStatus.FAILED
    assert "cycle" in s.reason


def test_load_plan_sets_all_pending():
    s = fresh()
    load_plan(s, [N("a"), N("b", "a")])
    assert set(s.node_status.values()) == {NodeStatus.PENDING}


def test_load_plan_rejected_when_running():
    s = fresh()
    load_plan(s, [N("a")])
    start(s)
    with pytest.raises(IllegalTransition):
        load_plan(s, [N("a")])

def test_invalidate_downstream_resets_completed_descendants():
    s = fresh()

    load_plan(s, [
        N("a"),
        N("b", "a"),
        N("c", "b"),
        N("unrelated"),
    ])
    start(s)

    # Complete all nodes.
    for node_id in ("a", "b", "c", "unrelated"):
        transition_node(s, node_id, NodeStatus.READY)
        transition_node(s, node_id, NodeStatus.RUNNING)
        transition_node(s, node_id, NodeStatus.COMPLETED)

    # Simulate previous results and approvals.
    s.results["b"] = None
    s.results["c"] = None
    s.attempts["b"] = 1
    s.attempts["c"] = 1
    s.approvals["b"] = True
    s.approvals["c"] = True

    invalidated = invalidate_downstream(
        s,
        source_node_id="a",
        reason="authoritative order data changed",
    )

    assert invalidated == ["b", "c"]

    assert s.node_status["a"] is NodeStatus.COMPLETED
    assert s.node_status["b"] is NodeStatus.PENDING
    assert s.node_status["c"] is NodeStatus.PENDING

    # Unrelated node must remain completed.
    assert s.node_status["unrelated"] is NodeStatus.COMPLETED

    # Old data must be removed.
    assert "b" not in s.results
    assert "c" not in s.results
    assert "b" not in s.attempts
    assert "c" not in s.attempts
    assert "b" not in s.approvals
    assert "c" not in s.approvals

    # Both transitions must be recorded in history.
    b_transitions = [
        (h.from_status, h.to_status)
        for h in s.history
        if h.scope == "node" and h.target_id == "b"
    ]

    assert b_transitions[-2:] == [
        ("completed", "invalidated"),
        ("invalidated", "pending"),
    ]


def test_invalidate_downstream_rejects_unknown_source():
    s = fresh()
    load_plan(s, [N("a")])
    start(s)

    with pytest.raises(KeyError):
        invalidate_downstream(s, "unknown", "data changed")


def test_invalidate_downstream_requires_reason():
    s = fresh()
    load_plan(s, [N("a"), N("b", "a")])
    start(s)

    with pytest.raises(ValueError):
        invalidate_downstream(s, "a", "  ")


def test_invalidate_downstream_rejects_running_descendant():
    s = fresh()
    load_plan(s, [N("a"), N("b", "a")])
    start(s)

    transition_node(s, "a", NodeStatus.READY)
    transition_node(s, "a", NodeStatus.RUNNING)
    transition_node(s, "a", NodeStatus.COMPLETED)

    transition_node(s, "b", NodeStatus.READY)
    transition_node(s, "b", NodeStatus.RUNNING)

    with pytest.raises(IllegalTransition):
        invalidate_downstream(s, "a", "data changed")

    assert s.node_status["b"] is NodeStatus.RUNNING