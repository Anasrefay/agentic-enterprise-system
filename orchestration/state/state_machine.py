"""Functions that mutate TaskState safely (validate -> apply -> record)."""

from collections.abc import Sequence

from orchestration.contracts.plan_node import PlanNode
from orchestration.contracts.step_result import Fact
from orchestration.contracts.task_state import (
    NodeStatus,
    TaskState,
    TaskStatus,
    TransitionRecord,
)
from orchestration.scheduler.dependencies import DependencyError, validate_dependencies
from orchestration.state.transitions import (
    NODE_REASON_REQUIRED,
    TASK_REASON_REQUIRED,
    IllegalTransition,
    MissingReason,
    is_legal_node,
    is_legal_task,
)
from orchestration.scheduler.dag import DAG

def transition_task(state: TaskState, to: TaskStatus, reason: str | None = None) -> None:
    frm = state.status
    if not is_legal_task(frm, to):
        raise IllegalTransition(f"task: {frm.value} -> {to.value} is not allowed")
    if to in TASK_REASON_REQUIRED and not (reason and reason.strip()):
        raise MissingReason(f"task -> {to.value} requires a reason")
    state.status = to
    if to in TASK_REASON_REQUIRED:
        state.reason = reason
    state.history.append(TransitionRecord(
        scope="task", target_id=None, from_status=frm.value,
        to_status=to.value, reason=reason))


def transition_node(state: TaskState, node_id: str, to: NodeStatus,
                    reason: str | None = None) -> None:
    if node_id not in state.node_status:
        raise KeyError(f"unknown node '{node_id}'")
    frm = state.node_status[node_id]
    if not is_legal_node(frm, to):
        raise IllegalTransition(f"node '{node_id}': {frm.value} -> {to.value} is not allowed")
    if to in NODE_REASON_REQUIRED and not (reason and reason.strip()):
        raise MissingReason(f"node '{node_id}' -> {to.value} requires a reason")
    state.node_status[node_id] = to
    if to in NODE_REASON_REQUIRED:
        state.node_reasons[node_id] = reason  # type: ignore[assignment]
    state.history.append(TransitionRecord(
        scope="node", target_id=node_id, from_status=frm.value,
        to_status=to.value, reason=reason))


def load_plan(state: TaskState, nodes: Sequence[PlanNode]) -> None:
    """Install a plan: CREATED -> PLANNING, validate deps, set all nodes PENDING.

    On an invalid plan the task goes to FAILED with the explicit reason and the
    DependencyError is re-raised.
    """
    if state.status is TaskStatus.CREATED:
        transition_task(state, TaskStatus.PLANNING)
    if state.status is not TaskStatus.PLANNING:
        raise IllegalTransition(f"cannot load a plan while task is {state.status.value}")
    try:
        validate_dependencies(nodes)
    except DependencyError as exc:
        transition_task(state, TaskStatus.FAILED, f"invalid plan: {exc}")
        raise
    state.nodes = {n.node_id: n for n in nodes}
    state.node_status = {n.node_id: NodeStatus.PENDING for n in nodes}


def start(state: TaskState) -> None:
    """PLANNING -> RUNNING."""
    transition_task(state, TaskStatus.RUNNING)

def invalidate_downstream(state: TaskState,source_node_id: str,reason: str,) -> list[str]:
    """Invalidate completed descendants after an authoritative change.

    Only the executor/state machine may mutate canonical workflow state.
    Invalidated nodes return to PENDING and can be executed again.
    """
    if state.status is not TaskStatus.RUNNING:
        raise IllegalTransition("dependency invalidation requires a running task")

    if not reason or not reason.strip():
        raise ValueError("invalidation requires a reason")

    if source_node_id not in state.nodes:
        raise KeyError(f"unknown source node '{source_node_id}'")

    dag = DAG(state.nodes.values())
    descendants = sorted(dag.descendants(source_node_id))

    invalidated = []

    for node_id in descendants:
        status = state.node_status[node_id]

        if status in {NodeStatus.RUNNING,NodeStatus.READY,NodeStatus.AWAITING_APPROVAL,}:
            raise IllegalTransition(f"cannot invalidate '{node_id}' while it is {status.value}")

    for node_id in descendants:
        if state.node_status[node_id] is not NodeStatus.COMPLETED:
            continue

        transition_node(state,node_id,NodeStatus.INVALIDATED,reason=f"invalidated: {reason}",)

        transition_node(state,node_id,NodeStatus.PENDING,reason=f"ready for re-execution: {reason}",)

        state.results.pop(node_id, None)
        state.attempts.pop(node_id, None)
        state.approvals.pop(node_id, None)
        state.node_reasons.pop(node_id, None)

        invalidated.append(node_id)

    return invalidated

def update_authoritative_facts(state: TaskState,source_node_id: str,facts: Sequence[Fact],) -> list[str]:
    """Store authoritative facts and invalidate descendants when values change.

    Fact identity is based on source + key.
    Only the state machine updates canonical facts and workflow state.
    """
    if state.status is not TaskStatus.RUNNING:
        raise IllegalTransition("authoritative facts can only be updated while task is running")

    if source_node_id not in state.nodes:
        raise KeyError(f"unknown source node '{source_node_id}'")

    updates: dict[str, str] = {}

    for fact in facts:
        if not fact.authoritative:
            continue

        if not fact.key:
            raise ValueError("authoritative facts require a stable key")

        identity = f"{fact.source}::{fact.key}"

        if identity in updates:
            raise ValueError(f"duplicate authoritative fact: {identity}")

        updates[identity] = fact.claim

    changed = [
        identity
        for identity, claim in updates.items()
        if identity in state.authoritative_facts
        and state.authoritative_facts[identity] != claim
    ]

    invalidated = []

    if changed:
        reason = (f"authoritative facts changed: {', '.join(sorted(changed))}")
        invalidated = invalidate_downstream(state,source_node_id,reason,)

    state.authoritative_facts.update(updates)

    return invalidated
