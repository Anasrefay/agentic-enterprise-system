"""Offline deterministic node runner for workflow development cases.

The runner executes typed PlanNodes by dispatching on `params`. It uses only
local domain/knowledge data and never calls external APIs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from orchestration.contracts.plan_node import PlanNode
from orchestration.contracts.step_result import Fact, StepResult
from orchestration.contracts.task_state import TaskState

# Domain/knowledge imports are local and offline.
from domain.db import SANDBOX_TODAY, make_engine
from domain.seed import reset_and_seed
from domain.tools.refund import check_return_policy, get_order


KNOWLEDGE_CORPUS = Path(__file__).resolve().parents[2] / "knowledge" / "corpus"


def _blocked(node_id: str, reason: str) -> StepResult:
    return StepResult.blocked(node_id, reason)


def _failed(node_id: str, reason: str) -> StepResult:
    return StepResult.failed(node_id, reason)


def _ok(node_id: str, output: dict[str, Any], facts: tuple[Fact, ...] = ()) -> StepResult:
    return StepResult.ok(node_id, output=output, facts=facts)


def _load_policy_text(topic: str) -> tuple[str, str]:
    """Return (filename, text) for a supported local policy topic."""
    mapping = {
        "refund": "refund_policy_v2.md",
        "shipping": "shipping_policy.md",
        "cancellation": "cancellation_policy.md",
        "faq": "faq_summary.md",
        "glossary": "glossary.md",
    }
    filename = mapping.get(topic)
    if not filename:
        raise FileNotFoundError(f"policy document not found for topic '{topic}'")
    path = KNOWLEDGE_CORPUS / filename
    if not path.exists():
        raise FileNotFoundError(f"policy document not found: {filename}")
    return filename, path.read_text(encoding="utf-8")


def _summarize_policy(text: str, max_lines: int = 8) -> str:
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("---") or line.startswith("#"):
            continue
        lines.append(line)
        if len(lines) >= max_lines:
            break
    return " ".join(lines)


def _with_domain_session():
    engine = make_engine()
    reset_and_seed(engine)
    return engine


def _handle_single_agent(node: PlanNode) -> StepResult:
    task = node.params.get("task")
    if task == "policy_summary":
        topic = node.params.get("topic")
        if not isinstance(topic, str) or not topic.strip():
            return _blocked(node.node_id, "missing required input: topic")
        try:
            filename, text = _load_policy_text(topic.strip())
        except FileNotFoundError as exc:
            return _blocked(node.node_id, str(exc))
        summary = _summarize_policy(text)
        return _ok(
            node.node_id,
            {"topic": topic, "summary": summary, "source_file": filename},
            facts=(Fact(claim=f"policy summary for {topic}", source=filename, confidence=1.0),),
        )

    if task == "order_lookup":
        order_id = node.params.get("order_id")
        if not isinstance(order_id, str) or not order_id.strip():
            return _blocked(node.node_id, "missing required input: order_id")
        engine = _with_domain_session()
        from sqlalchemy.orm import Session

        with Session(engine) as session:
            order = get_order(session, order_id.strip())
        if order is None:
            return _failed(node.node_id, f"order not found: {order_id}")
        return _ok(
            node.node_id,
            {"order_id": order["order_id"], "status": order["status"], "order": order},
            facts=(Fact(claim=f"order {order_id} status is {order['status']}", source=f"orders:{order_id}", confidence=1.0),),
        )

    return _failed(node.node_id, f"unsupported single_agent task: {task}")


def _handle_sequential(node: PlanNode, state: TaskState) -> StepResult:
    workflow = node.params.get("workflow")
    if workflow != "refund_assessment":
        return _failed(node.node_id, f"unsupported sequential_specialist workflow: {workflow}")

    step = node.params.get("step")
    order_id = node.params.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        return _blocked(node.node_id, "missing required input: order_id")
    order_id = order_id.strip()

    engine = _with_domain_session()
    from sqlalchemy.orm import Session

    if step == "collect_order":
        with Session(engine) as session:
            order = get_order(session, order_id)
        if order is None:
            return _failed(node.node_id, f"order not found: {order_id}")
        return _ok(
            node.node_id,
            {"order": order},
            facts=(Fact(claim=f"collected order {order_id}", source=f"orders:{order_id}", confidence=1.0),),
        )

    if step == "assess_policy":
        dep = state.results.get("collect_order")
        if dep is None or "order" not in dep.output:
            return _blocked(node.node_id, "missing dependency output: collect_order.order")
        with Session(engine) as session:
            policy = check_return_policy(session, order_id, today=SANDBOX_TODAY)
        return _ok(
            node.node_id,
            {
                "eligible": bool(policy.get("eligible")),
                "reason": str(policy.get("reason", "")),
                "policy": policy,
            },
            facts=(Fact(claim=f"policy assessed for {order_id}", source=f"business_rules:return_window_days", confidence=1.0),),
        )

    if step == "compose_decision":
        collect = state.results.get("collect_order")
        assess = state.results.get("assess_policy")
        if collect is None or assess is None:
            return _blocked(node.node_id, "missing dependency outputs for compose_decision")
        eligible = bool(assess.output.get("eligible"))
        reason = str(assess.output.get("reason", ""))
        decision = "approve_refund_review" if eligible else "decline_refund"
        return _ok(
            node.node_id,
            {
                "order_id": order_id,
                "decision": decision,
                "eligible": eligible,
                "reason": reason,
                "order_status": collect.output.get("order", {}).get("status"),
            },
            facts=(
                Fact(claim=f"decision composed for {order_id}", source="compose_decision", confidence=1.0),
            ),
        )

    return _failed(node.node_id, f"unsupported sequential step: {step}")


def _handle_parallel(node: PlanNode, state: TaskState) -> StepResult:
    workflow = node.params.get("workflow")
    if workflow != "order_policy_snapshot":
        return _failed(node.node_id, f"unsupported parallel_read workflow: {workflow}")

    step = node.params.get("step")

    if step == "read_order":
        order_id = node.params.get("order_id")
        if not isinstance(order_id, str) or not order_id.strip():
            return _blocked(node.node_id, "missing required input: order_id")
        engine = _with_domain_session()
        from sqlalchemy.orm import Session

        with Session(engine) as session:
            order = get_order(session, order_id.strip())
        if order is None:
            return _failed(node.node_id, f"order not found: {order_id}")
        return _ok(
            node.node_id,
            {"order": order},
            facts=(Fact(claim=f"read order {order_id}", source=f"orders:{order_id}", confidence=1.0),),
        )

    if step == "read_policy":
        topic = node.params.get("topic")
        if not isinstance(topic, str) or not topic.strip():
            return _blocked(node.node_id, "missing required input: topic")
        try:
            filename, text = _load_policy_text(topic.strip())
        except FileNotFoundError as exc:
            return _blocked(node.node_id, str(exc))
        # Evidence lines: deterministic selection of section headings/bullets.
        evidence = []
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith("## ") or line.startswith("- "):
                evidence.append(line.lstrip("#- ").strip())
            if len(evidence) >= 6:
                break
        return _ok(
            node.node_id,
            {"topic": topic, "source_file": filename, "evidence": evidence},
            facts=(Fact(claim=f"read policy {topic}", source=filename, confidence=1.0),),
        )

    if step == "merge_snapshot":
        # Deterministic merge: respect declared dependency order.
        missing = [dep for dep in node.depends_on if dep not in state.results]
        if missing:
            return _blocked(node.node_id, f"missing dependency outputs: {', '.join(missing)}")
        merged: dict[str, Any] = {}
        sources: list[str] = []
        for dep in node.depends_on:
            result = state.results[dep]
            merged[dep] = result.output
            sources.append(dep)
        order = merged.get("read_order", {}).get("order", {})
        policy = merged.get("read_policy", {})
        snapshot = {
            "order_id": order.get("order_id"),
            "order_status": order.get("status"),
            "policy_topic": policy.get("topic"),
            "policy_source": policy.get("source_file"),
            "policy_evidence": policy.get("evidence", []),
        }
        return _ok(
            node.node_id,
            {"snapshot": snapshot, "sources": sources, "merged_inputs": merged},
            facts=(
                Fact(claim="merged parallel reads deterministically", source="merge_snapshot", confidence=1.0),
            ),
        )

    return _failed(node.node_id, f"unsupported parallel step: {step}")


async def case_node_runner(node: PlanNode, state: TaskState) -> StepResult:
    """Dispatch a node to an offline deterministic handler."""
    # Optional timeout simulation for test cases.
    if node.params.get("simulate_timeout") is True:
        await asyncio.sleep(0.2)

    pattern = node.params.get("pattern")
    try:
        if pattern == "single_agent":
            return _handle_single_agent(node)
        if pattern == "sequential_specialist":
            return _handle_sequential(node, state)
        if pattern == "parallel_read":
            return _handle_parallel(node, state)
        return _failed(node.node_id, f"unsupported pattern: {pattern}")
    except Exception as exc:  # pragma: no cover - defensive; surfaced as explicit failure
        return _failed(node.node_id, f"handler_error:{type(exc).__name__}:{exc}")
