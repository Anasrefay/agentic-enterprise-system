"""Deterministic structured planner for workflow development cases.

Produces typed Plan objects for the three required execution patterns:
- single_agent
- sequential_specialist
- parallel_read

The planner is offline and rule-based: it maps validated case/context inputs to
explicit node graphs. Unsupported inputs fail with explicit ValueError messages.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from orchestration.contracts.plan import Plan
from orchestration.contracts.plan_node import PlanNode


SUPPORTED_SINGLE_TASKS = {"policy_summary", "order_lookup"}
SUPPORTED_SEQUENTIAL_WORKFLOWS = {"refund_assessment"}
SUPPORTED_PARALLEL_WORKFLOWS = {"order_policy_snapshot"}


@dataclass(frozen=True)
class PlannedCase:
    pattern: str
    plan: Plan


def _clean_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing required input: {field}")
    return value.strip()


def _optional_bool(context: Mapping[str, Any], key: str, default: bool = False) -> bool:
    value = context.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"invalid input type: {key} must be a boolean")
    return value


def _base_node(
    *,
    node_id: str,
    role: str,
    instruction: str,
    depends_on: tuple[str, ...],
    input_refs: list[str],
    output_schema: dict[str, Any],
    params: dict[str, Any],
    side_effect_class: str = "read",
    requires_approval: bool = False,
    preconditions: list[str] | None = None,
    resource_key: str | None = None,
) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        role=role,
        instruction=instruction,
        allowed_tools=[],
        depends_on=depends_on,
        input_refs=input_refs,
        output_schema=output_schema,
        preconditions=preconditions or [],
        side_effect_class=side_effect_class,  # type: ignore[arg-type]
        requires_approval=requires_approval,
        resource_key=resource_key,
        params=params,
    )


class StructuredPlanner:
    """Builds typed plans for the supported offline workflow patterns."""

    def build(self, pattern: str, *, goal: str, context: Mapping[str, Any] | None = None) -> Plan:
        context = dict(context or {})
        goal = _clean_text(goal, "goal")
        pattern = _clean_text(pattern, "pattern")

        if pattern == "single_agent":
            return self._single_agent(goal=goal, context=context)
        if pattern == "sequential_specialist":
            return self._sequential_specialist(goal=goal, context=context)
        if pattern == "parallel_read":
            return self._parallel_read(goal=goal, context=context)
        raise ValueError(f"unsupported pattern: {pattern}")

    def _single_agent(self, *, goal: str, context: Mapping[str, Any]) -> Plan:
        task = _clean_text(context.get("task"), "task")
        if task not in SUPPORTED_SINGLE_TASKS:
            raise ValueError(f"unsupported single_agent task: {task}")

        if task == "policy_summary":
            topic = _clean_text(context.get("topic"), "topic")
            node = _base_node(
                node_id="single_agent",
                role="Support",
                instruction=f"Summarize the {topic} policy from local corpus for: {goal}",
                depends_on=(),
                input_refs=["topic"],
                output_schema={
                    "type": "object",
                    "properties": {"topic": {"type": "string"}, "summary": {"type": "string"}},
                    "required": ["topic", "summary"],
                },
                params={"pattern": "single_agent", "task": task, "topic": topic},
            )
            return Plan(plan_id=f"single_agent_{task}_{topic}", nodes=[node], description="Single-agent policy summary")

        order_id = _clean_text(context.get("order_id"), "order_id")
        node = _base_node(
            node_id="single_agent",
            role="Support",
            instruction=f"Look up order {order_id} and report status.",
            depends_on=(),
            input_refs=["order_id"],
            output_schema={
                "type": "object",
                "properties": {"order_id": {"type": "string"}, "status": {"type": "string"}},
                "required": ["order_id", "status"],
            },
            params={"pattern": "single_agent", "task": task, "order_id": order_id},
        )
        return Plan(plan_id=f"single_agent_{task}_{order_id}", nodes=[node], description="Single-agent order lookup")

    def _sequential_specialist(self, *, goal: str, context: Mapping[str, Any]) -> Plan:
        workflow = _clean_text(context.get("workflow"), "workflow")
        if workflow not in SUPPORTED_SEQUENTIAL_WORKFLOWS:
            raise ValueError(f"unsupported sequential_specialist workflow: {workflow}")

        order_id = _clean_text(context.get("order_id"), "order_id")
        require_approval = _optional_bool(context, "require_approval", False)

        collect = _base_node(
            node_id="collect_order",
            role="Support",
            instruction=f"Collect order facts for {order_id}.",
            depends_on=(),
            input_refs=["order_id"],
            output_schema={
                "type": "object",
                "properties": {"order": {"type": "object"}},
                "required": ["order"],
            },
            params={
                "pattern": "sequential_specialist",
                "workflow": workflow,
                "step": "collect_order",
                "order_id": order_id,
            },
        )

        assess = _base_node(
            node_id="assess_policy",
            role="Policy",
            instruction=f"Assess refund policy eligibility for {order_id}.",
            depends_on=("collect_order",),
            input_refs=["collect_order"],
            output_schema={
                "type": "object",
                "properties": {
                    "eligible": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
                "required": ["eligible", "reason"],
            },
            params={
                "pattern": "sequential_specialist",
                "workflow": workflow,
                "step": "assess_policy",
                "order_id": order_id,
            },
        )

        prepare = _base_node(
            node_id="prepare_refund",
            role="RefundSpecialist",
            instruction=f"Prepare the refund calculation for order {order_id}.",
            depends_on=("assess_policy",),
            input_refs=["collect_order", "assess_policy"],
            output_schema={
                "type": "object",
                "properties": {
                    "prepared": {"type": "boolean"},
                    "refund_amount": {"type": "number"},
                    "currency": {"type": "string"},
                },
                "required": ["prepared"],
            },
            params={
                "pattern": "sequential_specialist",
                "workflow": workflow,
                "step": "prepare_refund",
                "order_id": order_id,
            },
        )

        compose = _base_node(
            node_id="compose_decision",
            role="Support",
            instruction=f"Compose the refund decision for {order_id}. Goal: {goal}",
            depends_on=("prepare_refund",),
            input_refs=["collect_order", "assess_policy", "prepare_refund"],
            output_schema={
                "type": "object",
                "properties": {
                    "decision": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["decision", "reason"],
            },
            params={
                "pattern": "sequential_specialist",
                "workflow": workflow,
                "step": "compose_decision",
                "order_id": order_id,
                "require_approval": require_approval,
            },
        )

        commit = _base_node(
            node_id="commit_refund",
            role="RefundExecutor",
            instruction=f"Commit the approved refund for order {order_id}.",
            depends_on=("compose_decision",),
            input_refs=["prepare_refund", "compose_decision"],
            output_schema={
                "type": "object",
                "properties": {
                    "success": {"type": "boolean"},
                    "refund_id": {"type": "string"},
                    "status": {"type": "string"},
                },
                "required": ["success"],
            },
            params={
                "pattern": "sequential_specialist",
                "workflow": workflow,
                "step": "commit_refund",
                "order_id": order_id,
            },
            side_effect_class="write",
            requires_approval=require_approval,
            resource_key=f"order:{order_id}",
        )

        return Plan(
            plan_id=f"sequential_{workflow}_{order_id}",
            nodes=[collect, assess, prepare, compose, commit],
            description="Sequential refund assessment and execution",
        )

    def _parallel_read(self, *, goal: str, context: Mapping[str, Any]) -> Plan:
        workflow = _clean_text(context.get("workflow"), "workflow")
        if workflow not in SUPPORTED_PARALLEL_WORKFLOWS:
            raise ValueError(f"unsupported parallel_read workflow: {workflow}")

        order_id = _clean_text(context.get("order_id"), "order_id")
        topic = _clean_text(context.get("topic"), "topic")
        simulate_timeout_node = context.get("simulate_timeout_node")
        if simulate_timeout_node is not None and (not isinstance(simulate_timeout_node, str) or not simulate_timeout_node.strip()):
            raise ValueError("invalid input type: simulate_timeout_node must be a non-empty string")

        read_order = _base_node(
            node_id="read_order",
            role="DomainReader",
            instruction=f"Read order {order_id} from the local domain database.",
            depends_on=(),
            input_refs=["order_id"],
            output_schema={"type": "object", "properties": {"order": {"type": "object"}}, "required": ["order"]},
            params={
                "pattern": "parallel_read",
                "workflow": workflow,
                "step": "read_order",
                "order_id": order_id,
                "simulate_timeout": simulate_timeout_node == "read_order",
            },
        )
        read_policy = _base_node(
            node_id="read_policy",
            role="KnowledgeReader",
            instruction=f"Read local {topic} policy evidence.",
            depends_on=(),
            input_refs=["topic"],
            output_schema={"type": "object", "properties": {"topic": {"type": "string"}, "evidence": {"type": "array"}}, "required": ["topic", "evidence"]},
            params={
                "pattern": "parallel_read",
                "workflow": workflow,
                "step": "read_policy",
                "topic": topic,
                "simulate_timeout": simulate_timeout_node == "read_policy",
            },
        )
        merge = _base_node(
            node_id="merge_snapshot",
            role="Merger",
            instruction=f"Merge order and policy reads deterministically for: {goal}",
            depends_on=("read_order", "read_policy"),
            input_refs=["read_order", "read_policy"],
            output_schema={
                "type": "object",
                "properties": {"snapshot": {"type": "object"}, "sources": {"type": "array"}},
                "required": ["snapshot", "sources"],
            },
            params={
                "pattern": "parallel_read",
                "workflow": workflow,
                "step": "merge_snapshot",
                "order_id": order_id,
                "topic": topic,
            },
        )
        return Plan(
            plan_id=f"parallel_{workflow}_{order_id}_{topic}",
            nodes=[read_order, read_policy, merge],
            description="Parallel read with deterministic merge",
        )
