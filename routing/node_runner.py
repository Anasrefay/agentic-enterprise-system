
import asyncio

from orchestration.contracts.plan_node import PlanNode
from orchestration.contracts.step_result import StepResult
from orchestration.contracts.task_state import TaskState

from routing.query_only_routing import make_query_only_route_decision
from routing.route_decision import RouteDecision
from routing.routing_rules import make_route_decision
from routing.route_executor import execute_route
from orchestration.integrations.context_packets import build_node_context_packet


QUERY_ONLY_MODE = "query_only"


def get_task_category(node: PlanNode) -> str:
    category = node.params.get("task_category")

    if category:
        return category

    if node.role.lower() == "finance":
        return "analysis"

    return "business_research"


def get_risk_level(node: PlanNode) -> str:
    risk = node.params.get("risk_level")

    if risk:
        return risk

    if node.side_effect_class == "write":
        return "high"

    if node.role.lower() == "finance":
        return "medium"

    return "low"


def uses_query_only_routing(node: PlanNode) -> bool:
    """True when the node asks for text-only routing instead of explicit labels."""
    return node.params.get("routing_mode") == QUERY_ONLY_MODE


def get_query_text(node: PlanNode) -> str:
    """Raw text fed to the query-only policy (question first, instruction fallback)."""
    question = node.params.get("question")

    if isinstance(question, str) and question.strip():
        return question

    return node.instruction


def make_decision(node: PlanNode) -> RouteDecision:
    """Choose the routing policy for a node.

    Query-only nodes are analyzed from their raw text; every other node keeps
    the caller-supplied category/risk behavior.
    """
    if uses_query_only_routing(node):
        return make_query_only_route_decision(
            task_id=node.node_id,
            text=get_query_text(node),
        )

    return make_route_decision(
        task_id=node.node_id,
        task_category=get_task_category(node),
        risk_level=get_risk_level(node),
    )


async def model_node_runner(
    node: PlanNode,
    state: TaskState,
    decision: RouteDecision | None = None,
) -> StepResult:

    if decision is None:
        decision = make_decision(node)

    previous_results = {
        dep: state.results[dep].output
        for dep in node.depends_on
        if dep in state.results
    }

    packet = build_node_context_packet(node, state)
    packet_json = packet.model_dump_json()

    prompt = f"""
Task role: {node.role}
Role-scoped M3 context packet (tenant-filtered facts, evidence, and constraints):
{packet_json}

Task instruction:
{node.instruction}

Task parameters:
{node.params}

Previous results:
{previous_results}

Return a clear result for this task.
"""

    response = await asyncio.to_thread(
        execute_route,
        decision,
        prompt,
        "primary"
    )

    return StepResult.ok(
        node_id=node.node_id,
        output={
            "content": response.content,
            "model": response.resolved_model,
            "requested_model": response.requested_model,
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "total_tokens": response.total_tokens,
            "latency_ms": response.latency_ms,
            "cost_usd": response.cost_usd,
            "routing_mode": QUERY_ONLY_MODE if uses_query_only_routing(node) else "rule_based",
            "selected_model": decision.selected_model,
            "requires_verification": decision.requires_verification,
            "requires_human_approval": decision.requires_human_approval,
            "routing_reason": decision.reason,
        }
    )
