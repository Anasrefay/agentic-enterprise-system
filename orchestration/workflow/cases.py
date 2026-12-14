"""Deterministic development-case catalog for the CLI workflow orchestrator.

Each case is offline and ends as completed, blocked, or failed with an explicit
reason. The catalog covers the three required execution patterns:
single-agent, sequential-specialist, and parallel-read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

PatternName = Literal["single_agent", "sequential_specialist", "parallel_read"]
ExpectedStatus = Literal["completed", "blocked", "failed"]


@dataclass(frozen=True)
class CaseSpec:
    case_id: str
    pattern: PatternName
    goal: str
    context: dict[str, Any] = field(default_factory=dict)
    expected_status: ExpectedStatus = "completed"
    expected_reason_contains: str | None = None
    description: str = ""


CASES: tuple[CaseSpec, ...] = (
    # --- single-agent (deterministic, one node) ---
    CaseSpec(
        case_id="SA-01",
        pattern="single_agent",
        goal="Summarize the refund policy for a customer support reply.",
        context={
            "pattern": "single_agent",
            "task": "policy_summary",
            "topic": "refund",
        },
        expected_status="completed",
        description="Single agent reads local policy corpus and summarizes refund rules.",
    ),
    CaseSpec(
        case_id="SA-02",
        pattern="single_agent",
        goal="Look up order ORD-1001 status for a quick support answer.",
        context={
            "pattern": "single_agent",
            "task": "order_lookup",
            "order_id": "ORD-1001",
        },
        expected_status="completed",
        description="Single agent performs one deterministic domain lookup.",
    ),
    CaseSpec(
        case_id="SA-03",
        pattern="single_agent",
        goal="Look up an order but the order id is missing.",
        context={
            "pattern": "single_agent",
            "task": "order_lookup",
        },
        expected_status="blocked",
        expected_reason_contains="missing required input: order_id",
        description="Single agent blocks when required input is absent.",
    ),
    CaseSpec(
        case_id="SA-04",
        pattern="single_agent",
        goal="Run an unsupported single-agent task.",
        context={
            "pattern": "single_agent",
            "task": "unknown_task",
        },
        expected_status="failed",
        expected_reason_contains="unsupported single_agent task",
        description="Single agent fails explicitly for unknown task type.",
    ),
    CaseSpec(
        case_id="SA-05",
        pattern="single_agent",
        goal="Summarize policy but requested document is unavailable.",
        context={
            "pattern": "single_agent",
            "task": "policy_summary",
            "topic": "nonexistent_policy",
        },
        expected_status="blocked",
        expected_reason_contains="policy document not found",
        description="Single agent blocks when a required local resource is missing.",
    ),
    CaseSpec(
        case_id="SA-06",
        pattern="single_agent",
        goal="Look up a non-existent order.",
        context={
            "pattern": "single_agent",
            "task": "order_lookup",
            "order_id": "ORD-9999",
        },
        expected_status="failed",
        expected_reason_contains="order not found",
        description="Single agent fails when the requested record does not exist.",
    ),
    # --- sequential-specialist (dependent nodes) ---
    CaseSpec(
        case_id="SS-01",
        pattern="sequential_specialist",
        goal="Assess refund eligibility for ORD-1001 and draft a decision.",
        context={
            "pattern": "sequential_specialist",
            "workflow": "refund_assessment",
            "order_id": "ORD-1001",
        },
        expected_status="blocked",
        expected_reason_contains="approval denied",
        description="Sequential refund assessment is blocked at the write step because no approval was supplied.",
    ),
    CaseSpec(
        case_id="SS-02",
        pattern="sequential_specialist",
        goal="Assess refund eligibility for ORD-1003 (already refunded).",
        context={
            "pattern": "sequential_specialist",
            "workflow": "refund_assessment",
            "order_id": "ORD-1003",
        },
        expected_status="blocked",
        expected_reason_contains="approval denied",
        description="Sequential workflow is blocked at the write step because no approval was supplied.",
    ),
    CaseSpec(
        case_id="SS-03",
        pattern="sequential_specialist",
        goal="Assess refund eligibility but order id is missing.",
        context={
            "pattern": "sequential_specialist",
            "workflow": "refund_assessment",
        },
        expected_status="blocked",
        expected_reason_contains="missing required input: order_id",
        description="Sequential workflow blocks at intake when required input is missing.",
    ),
    CaseSpec(
        case_id="SS-04",
        pattern="sequential_specialist",
        goal="Assess refund eligibility for an unknown order.",
        context={
            "pattern": "sequential_specialist",
            "workflow": "refund_assessment",
            "order_id": "ORD-4040",
        },
        expected_status="failed",
        expected_reason_contains="order not found",
        description="Sequential workflow fails when an upstream specialist cannot find data.",
    ),
    CaseSpec(
        case_id="SS-05",
        pattern="sequential_specialist",
        goal="Run a sequential workflow that is not supported.",
        context={
            "pattern": "sequential_specialist",
            "workflow": "unknown_workflow",
            "order_id": "ORD-1001",
        },
        expected_status="failed",
        expected_reason_contains="unsupported sequential_specialist workflow",
        description="Planner/routing rejects unsupported sequential workflow type.",
    ),
    CaseSpec(
        case_id="SS-06",
        pattern="sequential_specialist",
        goal="Prepare refund recommendation for ORD-1005 with approval gate.",
        context={
            "pattern": "sequential_specialist",
            "workflow": "refund_assessment",
            "order_id": "ORD-1005",
            "require_approval": True,
            "approved": False,
        },
        expected_status="blocked",
        expected_reason_contains="approval denied",
        description="Sequential workflow blocks when an approval-gated node is denied.",
    ),
    CaseSpec(
        case_id="SS-07",
        pattern="sequential_specialist",
        goal="Prepare refund recommendation for ORD-1005 with approval granted.",
        context={
            "pattern": "sequential_specialist",
            "workflow": "refund_assessment",
            "order_id": "ORD-1005",
            "require_approval": True,
            "approved": True,
        },
        expected_status="completed",
        description="Sequential workflow completes when approval is granted.",
    ),
    # --- parallel-read (independent reads + deterministic merge) ---
    CaseSpec(
        case_id="PR-01",
        pattern="parallel_read",
        goal="Collect refund policy and order ORD-1001 in parallel, then merge.",
        context={
            "pattern": "parallel_read",
            "workflow": "order_policy_snapshot",
            "order_id": "ORD-1001",
            "topic": "refund",
        },
        expected_status="completed",
        description="Parallel read of domain + knowledge sources with deterministic merge.",
    ),
    CaseSpec(
        case_id="PR-02",
        pattern="parallel_read",
        goal="Collect shipping policy and order ORD-1002 in parallel.",
        context={
            "pattern": "parallel_read",
            "workflow": "order_policy_snapshot",
            "order_id": "ORD-1002",
            "topic": "shipping",
        },
        expected_status="completed",
        description="Parallel read works for another policy/topic.",
    ),
    CaseSpec(
        case_id="PR-03",
        pattern="parallel_read",
        goal="Parallel snapshot with missing order id.",
        context={
            "pattern": "parallel_read",
            "workflow": "order_policy_snapshot",
            "topic": "refund",
        },
        expected_status="blocked",
        expected_reason_contains="missing required input: order_id",
        description="Parallel branch blocks on missing input; merge is blocked by dependency.",
    ),
    CaseSpec(
        case_id="PR-04",
        pattern="parallel_read",
        goal="Parallel snapshot where one read source is missing.",
        context={
            "pattern": "parallel_read",
            "workflow": "order_policy_snapshot",
            "order_id": "ORD-1001",
            "topic": "nonexistent_policy",
        },
        expected_status="blocked",
        expected_reason_contains="policy document not found",
        description="One parallel read blocks; dependent merge is blocked deterministically.",
    ),
    CaseSpec(
        case_id="PR-05",
        pattern="parallel_read",
        goal="Parallel snapshot where order lookup fails.",
        context={
            "pattern": "parallel_read",
            "workflow": "order_policy_snapshot",
            "order_id": "ORD-9999",
            "topic": "refund",
        },
        expected_status="failed",
        expected_reason_contains="order not found",
        description="One parallel read fails; merge is blocked and task fails with explicit reason.",
    ),
    CaseSpec(
        case_id="PR-06",
        pattern="parallel_read",
        goal="Parallel snapshot using an unsupported workflow.",
        context={
            "pattern": "parallel_read",
            "workflow": "unknown_snapshot",
            "order_id": "ORD-1001",
            "topic": "refund",
        },
        expected_status="failed",
        expected_reason_contains="unsupported parallel_read workflow",
        description="Unsupported parallel workflow is rejected explicitly.",
    ),
    CaseSpec(
        case_id="PR-07",
        pattern="parallel_read",
        goal="Parallel snapshot with a simulated slow branch that times out.",
        context={
            "pattern": "parallel_read",
            "workflow": "order_policy_snapshot",
            "order_id": "ORD-1001",
            "topic": "refund",
            "simulate_timeout_node": "read_policy",
            "node_timeout_s": 0.05,
        },
        expected_status="failed",
        expected_reason_contains="timeout",
        description="Timeout produces a failed node and explicit reason; merge is blocked.",
    ),
)


_CASES_BY_ID = {case.case_id: case for case in CASES}


def list_cases() -> list[CaseSpec]:
    return list(CASES)


def get_case(case_id: str) -> CaseSpec:
    try:
        return _CASES_BY_ID[case_id]
    except KeyError as exc:
        available = ", ".join(c.case_id for c in CASES)
        raise KeyError(f"Unknown case '{case_id}'. Available cases: {available}") from exc
