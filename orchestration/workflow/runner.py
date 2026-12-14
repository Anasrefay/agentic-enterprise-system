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
from orchestration.integrations.domain_tools import DomainToolsAdapter
from orchestration.integrations.routing_policy import RoutingPolicyAdapter

from knowledge.retrieve import Retriever
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from policy.verify import verify_refund_postconditions
from evaluation.oracle import score_refund_state

KNOWLEDGE_CORPUS = Path(__file__).resolve().parents[2] / "knowledge" / "corpus"
domain_tools = DomainToolsAdapter()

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


class CaseNodeRunner:
    """Keeps one isolated domain database per running task."""

    def __init__(self):
        self._engines: dict[int, Engine] = {}

    def _engine_for(self, state: TaskState) -> Engine:
        task_key = id(state)

        if task_key not in self._engines:
            engine = make_engine()
            reset_and_seed(engine)
            self._engines[task_key] = engine

        return self._engines[task_key]

    def close(self, state: TaskState) -> None:
        """Dispose the database when the task finishes."""
        engine = self._engines.pop(id(state), None)
        if engine is not None:
            engine.dispose()


def _handle_single_agent(node: PlanNode, engine: Engine, tenant_id: str = "default") -> StepResult:
    task = node.params.get("task")
    if task == "policy_summary":
        topic = node.params.get("topic")
        if not isinstance(topic, str) or not topic.strip():
            return _blocked(node.node_id, "missing required input: topic")
        # Preserve the case contract: unsupported policy topics are reported
        # as a missing local policy document before retrieval is attempted.
        supported_topics = {"refund", "shipping", "cancellation", "faq", "glossary"}
        if topic.strip().lower() not in supported_topics:
            return _blocked(node.node_id, f"policy document not found for topic '{topic.strip()}'")
        try:
            from knowledge.retrieve import retrieve
            packets = retrieve(f"{topic.strip()} policy", as_of=SANDBOX_TODAY, tenant_id=tenant_id, k=5, mode="lexical")
            if not packets:
                return _blocked(node.node_id, f"no knowledge evidence found for topic: {topic.strip()}")
            filename = ",".join(dict.fromkeys(packet.source for packet in packets))
            text = "\n".join(packet.text for packet in packets)
        except (FileNotFoundError, AttributeError) as exc:
            return _blocked(node.node_id, str(exc))
        summary = _summarize_policy(text)
        return _ok(
            node.node_id,
            {"topic": topic, "summary": summary, "source_file": filename, "evidence_ids": [p.evidence_id for p in packets]},
            facts=(Fact(claim=f"policy summary for {topic}", source=filename, confidence=1.0),),
        )

    if task == "order_lookup":
        order_id = node.params.get("order_id")
        if not isinstance(order_id, str) or not order_id.strip():
            return _blocked(node.node_id, "missing required input: order_id")

        with Session(engine) as session:
            order = domain_tools.get_order(session, order_id.strip())
        if order is None:
            return _failed(node.node_id, f"order not found: {order_id}")
        if order.get("tenant_id") != tenant_id:
            return _blocked(node.node_id, "tenant mismatch: order is outside the request tenant")
        return _ok(
            node.node_id,
            {"order_id": order["order_id"], "status": order["status"], "order": order},
            facts=(
                Fact(
                    key="order.status",
                    claim=f"status={order['status']}",
                    source=f"orders:{order_id}",
                    confidence=1.0,
                    authoritative=True,
                ),
            ),        )

    return _failed(node.node_id, f"unsupported single_agent task: {task}")


def _handle_sequential(node: PlanNode, state: TaskState, engine: Engine) -> StepResult:
    workflow = node.params.get("workflow")
    if workflow != "refund_assessment":
        return _failed(node.node_id, f"unsupported sequential_specialist workflow: {workflow}")

    step = node.params.get("step")
    order_id = node.params.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        return _blocked(node.node_id, "missing required input: order_id")
    order_id = order_id.strip()

    if step != "collect_order":
        collected = state.results.get("collect_order")
        if collected is None or not isinstance(collected.output.get("order"), dict):
            return _blocked(node.node_id, "missing authoritative order tenant context")
        order_tenant = collected.output["order"].get("tenant_id")
        requested_tenant = state.request.tenant_id
        if not order_tenant or requested_tenant != order_tenant:
            return _blocked(node.node_id, "tenant mismatch: order is outside the request tenant")

    if step == "collect_order":
        with Session(engine) as session:
            order = domain_tools.get_order(session, order_id)
        if order is None:
            return _failed(node.node_id, f"order not found: {order_id}")
        requested_tenant = state.request.tenant_id
        if requested_tenant != order.get("tenant_id"):
            return _blocked(node.node_id, "tenant mismatch: order is outside the request tenant")
        return _ok(
            node.node_id,
            {"order": order},
            facts=(
                Fact(
                    key="order.status",
                    claim=f"status={order['status']}",
                    source=f"orders:{order_id}",
                    confidence=1.0,
                    authoritative=True,
                ),
            ),        )

    if step == "assess_policy":
        dep = state.results.get("collect_order")
        if dep is None or "order" not in dep.output:
            return _blocked(node.node_id, "missing dependency output: collect_order.order")
        with Session(engine) as session:
            policy = domain_tools.check_return_policy(session, order_id, today=SANDBOX_TODAY)
        return _ok(
            node.node_id,
            {
                "eligible": bool(policy.get("eligible")),
                "reason": str(policy.get("reason", "")),
                "policy": policy,
            },
            facts=(
                Fact(
                    key="refund.eligibility",
                    claim=f"eligible={bool(policy.get('eligible'))}",
                    source="business_rules:return_window_days",
                    confidence=1.0,
                    authoritative=True,
                ),
            ),        )
    if step == "prepare_refund":
        assess = state.results.get("assess_policy")
        if assess is None:
            return _blocked(node.node_id, "missing dependency output: assess_policy")

        if not assess.output.get("eligible"):
            return _ok(
                node.node_id,
                {
                    "prepared": False,
                    "reason": assess.output.get("reason", "refund is not eligible"),
                },
            )

        with Session(engine) as session:
            prepared = domain_tools.prepare_refund(session, order_id)

        if not prepared.get("prepared"):
            return _ok(
                node.node_id,
                {
                    "prepared": False,
                    "reason": prepared.get("reason", "refund preparation failed"),
                },
            )

        return _ok(node.node_id,
            {**prepared,"prepared": True,},
        )

    if step == "compose_decision":
        collect = state.results.get("collect_order")
        assess = state.results.get("assess_policy")
        preparation = state.results.get("prepare_refund")

        if collect is None or assess is None or preparation is None:
            return _blocked(
                node.node_id,
                "missing dependency outputs for compose_decision",
            )

        eligible = bool(assess.output.get("eligible"))
        prepared = bool(preparation.output.get("prepared"))

        decision = (
            "approve_refund_review"
            if eligible and prepared
            else "decline_refund"
        )

        reason = (
            "refund prepared and awaiting approval"
            if eligible and prepared
            else str(
                preparation.output.get(
                    "reason",
                    assess.output.get("reason", "refund is not eligible"),
                )
            )
        )

        return _ok(
            node.node_id,
            {
                "order_id": order_id,
                "decision": decision,
                "eligible": eligible,
                "prepared": prepared,
                "reason": reason,
                "order_status": collect.output.get("order", {}).get("status"),
            },
            facts=(
                Fact(
                    claim=f"decision composed for {order_id}",
                    source="compose_decision",
                    confidence=1.0,
                ),
            ),
        )

    if step == "commit_refund":
        preparation = state.results.get("prepare_refund")
        decision_result = state.results.get("compose_decision")

        if preparation is None or decision_result is None:
            return _blocked(
                node.node_id,
                "missing dependency outputs for commit_refund",
            )

        if decision_result.output.get("decision") != "approve_refund_review":
            return _ok(
                node.node_id,
                {
                    "success": False,
                    "status": "skipped",
                    "reason": "refund was not eligible or prepared",
                },
            )

        prepared = preparation.output
        if not prepared.get("prepared"):
            return _blocked(node.node_id, "refund was not prepared")

        approved = state.approvals.get(
            node.node_id,
            not node.requires_approval,
        )
        if approved is not True:
            return _blocked(node.node_id, "refund approval is required")

        idempotency_key = (
            f"refund:{order_id}:"
            f"{prepared['order_version']}:"
            f"{prepared['policy_version']}"
        )

        verification = None
        try:
            with Session(engine) as session:
                with session.begin():
                    result = domain_tools.commit_refund(
                        session,
                        prepared_refund=prepared,
                        approved=True,
                        idempotency_key=idempotency_key,
                    )
                    if result.get("success"):
                        verification = verify_refund_postconditions(session, prepared, result)
                        if not verification.passed:
                            raise RuntimeError(
                                "refund postcondition verification failed: "
                                + ", ".join(verification.violations)
                            )
        except RuntimeError as exc:
            return _failed(node.node_id, str(exc))

        if not result.get("success"):
            return _failed(
                node.node_id,
                str(result.get("reason", "refund commit failed")),
            )

        if verification is None or not verification.passed:
            return _failed(node.node_id, "refund postcondition verification did not pass")
        result["verification"] = {
            "passed": verification.passed,
            "passed_predicates": list(verification.passed_predicates),
            "violations": list(verification.violations),
        }
        return _ok(
            node.node_id,
            result,
            facts=(
                Fact(
                    key="refund.status",
                    claim=f"status={result.get('status')}",
                    source=f"refunds:{order_id}",
                    confidence=1.0,
                    authoritative=True,
                ),
            ),
        )
    return _failed(node.node_id, f"unsupported sequential step: {step}")


def _handle_parallel(node: PlanNode, state: TaskState, engine: Engine) -> StepResult:
    workflow = node.params.get("workflow")
    if workflow != "order_policy_snapshot":
        return _failed(node.node_id, f"unsupported parallel_read workflow: {workflow}")

    step = node.params.get("step")

    if step == "read_order":
        order_id = node.params.get("order_id")
        if not isinstance(order_id, str) or not order_id.strip():
            return _blocked(node.node_id, "missing required input: order_id")

        with Session(engine) as session:
            order = domain_tools.get_order(session, order_id.strip())
        if order is None:
            return _failed(node.node_id, f"order not found: {order_id}")
        if order.get("tenant_id") != state.request.tenant_id:
            return _blocked(node.node_id, "tenant mismatch: order is outside the request tenant")
        return _ok(
            node.node_id,
            {"order": order},
            facts=(
                Fact(
                    key="order.status",
                    claim=f"status={order['status']}",
                    source=f"orders:{order_id}",
                    confidence=1.0,
                    authoritative=True,
                ),
            ),
        )

    if step == "read_policy":
        topic = node.params.get("topic")
        if not isinstance(topic, str) or not topic.strip():
            return _blocked(node.node_id, "missing required input: topic")

        topic = topic.strip()
        supported_topics = {
            "refund",
            "shipping",
            "cancellation",
            "faq",
            "glossary",
        }

        if topic not in supported_topics:
            return _blocked(
                node.node_id,
                f"policy document not found for topic '{topic}'",
            )
        query = node.params.get("query")

        if not isinstance(query, str) or not query.strip():
            query = f"{topic} policy"

        try:
            retriever = Retriever()
            packets = retriever.retrieve(
                query=query,
                as_of=SANDBOX_TODAY,
                tenant_id=state.request.tenant_id,
                k=5,
                mode="lexical",
            )
        except Exception as exc:
            return _failed(
                node.node_id,
                f"knowledge_retrieval_error:{type(exc).__name__}:{exc}",
            )

        if not packets:
            return _blocked(
                node.node_id,
                f"no knowledge evidence found for topic: {topic}",
            )

        # Preserve the original M3 evidence packets.
        evidence = [
            packet.model_dump(mode="json")
            for packet in packets
        ]

        evidence_ids = [
            packet.evidence_id
            for packet in packets
        ]

        sources = list(dict.fromkeys(
            packet.source for packet in packets
        ))

        return _ok(
            node.node_id,
            {
                "topic": topic,
                "query": query,
                "evidence": evidence,
                "evidence_ids": evidence_ids,
                "sources": sources,
            },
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
            "policy_sources": policy.get("sources", []),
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



class CaseNodeRunner:
    """Dispatch nodes using one database engine per task."""

    def __init__(self):
        self._engines: dict[int, Engine] = {}

    def _engine_for(self, state: TaskState) -> Engine:
        task_key = id(state)

        if task_key not in self._engines:
            engine = make_engine()
            reset_and_seed(engine)
            self._engines[task_key] = engine

        return self._engines[task_key]

    def close(self, state: TaskState) -> None:
        engine = self._engines.pop(id(state), None)

        if engine is not None:
            engine.dispose()

    async def __call__(
        self,node: PlanNode,state: TaskState,) -> StepResult:
        if node.params.get("execution_mode") == "model":
            try:
                return await RoutingPolicyAdapter().run_model_node(node, state)
            except Exception as exc:
                return _failed(node.node_id, f"model_node_error:{type(exc).__name__}:{exc}")

        if node.params.get("simulate_timeout") is True:
            await asyncio.sleep(0.2)

        try:
            engine = self._engine_for(state)
            pattern = node.params.get("pattern")

            if pattern == "single_agent":
                return _handle_single_agent(node, engine, state.request.tenant_id)

            if pattern == "sequential_specialist":
                result = _handle_sequential(node, state, engine)
                # Run an independent database-state oracle immediately after a
                # successful refund commit, while this task's isolated database
                # is still alive. The oracle reads persisted rows, not the tool
                # response alone.
                if node.params.get("step") == "commit_refund" and result.output.get("success"):
                    preparation = state.results.get("prepare_refund")
                    if preparation is not None:
                        with Session(engine) as session:
                            oracle = score_refund_state(
                                session,
                                preparation.output,
                                result.output,
                                run_id=state.request.request_id,
                            )
                        result = result.model_copy(update={
                            "output": {**result.output, "independent_oracle": oracle}
                        })
                return result

            if pattern == "parallel_read":
                return _handle_parallel(node, state, engine)

            return _failed(
                node.node_id,
                f"unsupported pattern: {pattern}",
            )

        except Exception as exc:
            return _failed(
                node.node_id,
                f"handler_error:{type(exc).__name__}:{exc}",
            )


case_node_runner = CaseNodeRunner()
