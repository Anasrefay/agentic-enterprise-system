"""LangGraph-based workflow orchestrator for offline development cases.

The graph is deterministic:
  route -> plan -> execute -> finalize

- Routing is rule-based (explicit case/pattern/context first, then keywords).
- Planning produces a typed orchestration Plan.
- Execution uses the existing DAG async Executor (ready nodes only).
- Every run ends as completed, blocked, or failed with an explicit reason.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from orchestration.contracts.request import Request
from orchestration.contracts.task_state import TaskState, TaskStatus
from orchestration.scheduler.executor import Executor
from orchestration.state.state_machine import load_plan
from orchestration.workflow.cases import CaseSpec, get_case
from orchestration.workflow.planner import StructuredPlanner
from orchestration.workflow.runner import case_node_runner
from orchestration.integrations.routing_policy import RoutingPolicyAdapter
from datetime import datetime, timedelta, timezone
from policy.approval import action_hash, validate_approval
from knowledge.ledger import FactLedger
from knowledge.adapters import ingest_step_result
from evaluation.trace import export_trace


class WorkflowGraphState(TypedDict, total=False):
    case_id: str
    goal: str
    context: dict[str, Any]
    pattern: str
    plan: Any
    task_state: Any
    status: str
    reason: str
    result: dict[str, Any]
    error: str
    ledger_ids: dict[str, list[str]]
    trace_info: dict[str, Any]


@dataclass(frozen=True)
class WorkflowRunResult:
    case_id: str
    pattern: str
    status: str
    reason: str
    goal: str
    node_statuses: dict[str, str]
    node_reasons: dict[str, str]
    outputs: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "pattern": self.pattern,
            "status": self.status,
            "reason": self.reason,
            "goal": self.goal,
            "node_statuses": self.node_statuses,
            "node_reasons": self.node_reasons,
            "outputs": self.outputs,
        }


def _normalize_status(status: TaskStatus | str) -> str:
    value = status.value if isinstance(status, TaskStatus) else str(status)
    if value == "completed":
        return "completed"
    if value == "blocked":
        return "blocked"
    if value == "failed":
        return "failed"
    # Defensive fallback: any non-terminal/internal state is reported as failed.
    return "failed"


def route_pattern(goal: str, context: dict[str, Any] | None = None) -> str:
    """Deterministic rule-based routing.

    Priority:
    1. explicit context["pattern"]
    2. known workflow/task hints
    3. goal keywords
    """
    context = dict(context or {})
    explicit = context.get("pattern")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    workflow = str(context.get("workflow", "")).strip()
    task = str(context.get("task", "")).strip()

    if task in {"policy_summary", "order_lookup"}:
        return "single_agent"
    if workflow == "refund_assessment":
        return "sequential_specialist"
    if workflow == "order_policy_snapshot":
        return "parallel_read"

    g = (goal or "").lower()
    if "parallel" in g or "snapshot" in g or ("policy" in g and "order" in g and "merge" in g):
        return "parallel_read"
    if "assess" in g or "eligibility" in g or "decision" in g or "sequential" in g:
        return "sequential_specialist"
    if "lookup" in g or "summarize" in g or "summary" in g:
        return "single_agent"
    raise ValueError("unable to route request: no deterministic pattern rule matched")


class WorkflowOrchestrator:
    def __init__(self) -> None:
        self._planner = StructuredPlanner()
        self._routing_policy = RoutingPolicyAdapter()
        self._graph = self._build_graph()

    def _build_graph(self):
        graph = StateGraph(WorkflowGraphState)
        graph.add_node("route", self._route_node)
        graph.add_node("plan", self._plan_node)
        graph.add_node("execute", self._execute_node)
        graph.add_node("finalize", self._finalize_node)

        graph.set_entry_point("route")
        graph.add_conditional_edges(
            "route",
            lambda s: "finalize" if s.get("error") else "plan",
            {"plan": "plan", "finalize": "finalize"},
        )
        graph.add_conditional_edges(
            "plan",
            lambda s: "finalize" if s.get("error") else "execute",
            {"execute": "execute", "finalize": "finalize"},
        )
        graph.add_edge("execute", "finalize")
        graph.add_edge("finalize", END)
        return graph.compile()

    def get_langgraph(self):
        """Return the compiled LangGraph workflow graph (for inspection/drawing)."""
        return self._graph

    def _route_node(self, state: WorkflowGraphState) -> WorkflowGraphState:
        try:
            pattern = route_pattern(state.get("goal", ""), state.get("context", {}))
            return {"pattern": pattern}
        except Exception as exc:
            return {
                "pattern": str(state.get("context", {}).get("pattern", "unknown")),
                "error": f"routing_error:{exc}",
                "status": "failed",
                "reason": str(exc),
            }

    def _plan_node(self, state: WorkflowGraphState) -> WorkflowGraphState:
        try:
            plan = self._planner.build(
                state["pattern"],
                goal=state.get("goal", ""),
                context=state.get("context", {}),
            )
            return {"plan": plan}
        except Exception as exc:
            reason = str(exc)
            # Missing required inputs are reported as blocked (cannot proceed).
            # Unsupported/invalid planning inputs are reported as failed.
            status = "blocked" if "missing required input:" in reason else "failed"
            return {
                "error": f"planning_error:{exc}",
                "status": status,
                "reason": reason,
            }

    def _execute_node(self, state: WorkflowGraphState) -> WorkflowGraphState:
        context = dict(state.get("context", {}))
        goal = state.get("goal", "")
        request = Request(
            goal=goal, context=context,
            tenant_id=str(context.get("tenant_id", "default")),
            actor_id=str(context.get("actor_id", "cli-user")),
        )
        task_state = TaskState.new(request)
        plan = state["plan"]
        try:
            routed_nodes = []

            for node in plan.nodes:
                decision = self._routing_policy.decide(node)

                if decision.requires_human_approval and not node.requires_approval:
                    node = node.model_copy(
                        update={"requires_approval": True}
                    )

                routed_nodes.append(node)

            routed_plan = plan.model_copy(
                update={"nodes": routed_nodes}
            )

            load_plan(task_state, routed_plan.nodes)

        except Exception as exc:
            reason = str(exc)
            return {
                "task_state": task_state,
                "status": "failed",
                "reason": f"invalid plan or routing decision: {reason}",
            }

        async def approval_gate(node, current_state):
            # Validate approval against the exact prepared action. The boolean
            # `approved=True` path is retained only as an explicit offline-case
            # fixture for SS-07; it is converted into a short-lived exact-action
            # approval and is not a production identity/approval mechanism.
            prepared_result = current_state.results.get("prepare_refund")
            if prepared_result is None or not prepared_result.output.get("prepared"):
                return False
            prepared = prepared_result.output
            collected = current_state.results.get("collect_order")
            order = collected.output.get("order", {}) if collected else {}
            tenant_id = current_state.request.tenant_id
            if order.get("tenant_id") != tenant_id:
                return False
            if not isinstance(tenant_id, str) or not tenant_id:
                return False

            approvals = context.get("approvals", {})
            approval = approvals.get(node.node_id) if isinstance(approvals, dict) else None
            if approval is None and context.get("approved") is True:
                approval = {
                    "approver_id": "offline-case-fixture",
                    "tenant_id": tenant_id,
                    "action_hash": action_hash(prepared),
                    "policy_version": prepared["policy_version"],
                    "order_version": prepared["order_version"],
                    "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
                }
            if approval is None:
                return False
            return validate_approval(approval, prepared, tenant_id=tenant_id)

        # Per-case timeout can be set via context; default keeps cases fast/offline.
        timeout_s = context.get("node_timeout_s")
        if timeout_s is not None:
            try:
                task_state.request = task_state.request.model_copy(
                    update={"constraints": task_state.request.constraints.model_copy(update={"node_timeout_s": float(timeout_s)})}
                )
            except Exception:
                pass

        try:
            final_state = asyncio.run(
                Executor(runner=case_node_runner, approval_gate=approval_gate).run(task_state)
            )
        except Exception as exc:
            return {
                "task_state": task_state,
                "status": "failed",
                "reason": f"executor_error:{type(exc).__name__}:{exc}",
            }

        # Ingest completed real StepResults into a tenant-scoped M3 ledger.
        ledger = FactLedger()
        ledger_ids = {}
        pending = dict(final_state.results)
        processed = set()
        while pending:
            ready = []
            for node_id in pending:
                node = final_state.nodes.get(node_id)
                dependencies = tuple(node.depends_on) if node else ()
                if all(dep_id in processed or dep_id not in pending for dep_id in dependencies):
                    ready.append(node_id)
            if not ready:
                raise RuntimeError("cannot ingest workflow facts: unresolved dependency cycle")
            for node_id in ready:
                step_result = pending.pop(node_id)
                node = final_state.nodes.get(node_id)
                dependency_nodes = tuple(node.depends_on) if node else ()
                dependency_fact_ids = tuple(
                    fact_id
                    for dep_id in dependency_nodes
                    for fact_id in ledger_ids.get(dep_id, ())
                )
                entries = ingest_step_result(
                    ledger, step_result, tenant_id=request.tenant_id,
                    depends_on=dependency_fact_ids,
                )
                ledger_ids[node_id] = [entry.fact.fact_id for entry in entries]
                processed.add(node_id)
        trace_info = export_trace(final_state, state.get("case_id", "unknown"), context.get("trace_dir"))
        final_state.request = final_state.request.model_copy(update={"tenant_id": request.tenant_id, "actor_id": request.actor_id})
        final_state._week8_ledger_ids = ledger_ids if hasattr(final_state, "__dict__") else {}
        return {"task_state": final_state, "ledger_ids": ledger_ids, "trace_info": trace_info}

    def _finalize_node(self, state: WorkflowGraphState) -> WorkflowGraphState:
        task_state = state.get("task_state")
        if task_state is None:
            status = state.get("status", "failed")
            reason = state.get("reason") or "workflow ended without execution state"
            result = {
                "case_id": state.get("case_id", "unknown"),
                "pattern": state.get("pattern", "unknown"),
                "status": status,
                "reason": reason,
                "goal": state.get("goal", ""),
                "node_statuses": {},
                "node_reasons": {},
                "outputs": {},
            }
            return {"status": status, "reason": reason, "result": result}

        status = _normalize_status(task_state.status)
        reason = task_state.reason
        if not reason:
            if status == "completed":
                reason = "all nodes completed successfully"
            else:
                # Should not happen because state machine requires reasons, but keep explicit.
                reason = f"task ended with status '{status}' without explicit reason"

        outputs = {nid: res.output for nid, res in task_state.results.items()}
        # Keep the persisted trace rich, but expose only stable metadata in the
        # workflow result. Run IDs and file paths are unique per execution and
        # would make otherwise deterministic case outputs differ.
        trace_info = state.get("trace_info", {})
        outputs["_week8_integration"] = {
            "ledger_fact_ids": state.get("ledger_ids", {}),
            "trace": {"trace_events": trace_info.get("trace_events", 0)},
        }
        result = {
            "case_id": state.get("case_id", "unknown"),
            "pattern": state.get("pattern", "unknown"),
            "status": status,
            "reason": reason,
            "goal": state.get("goal", ""),
            "node_statuses": {k: v.value for k, v in task_state.node_status.items()},
            "node_reasons": dict(task_state.node_reasons),
            "outputs": outputs,
        }
        return {"status": status, "reason": reason, "result": result}

    def run_case(self, case: CaseSpec) -> WorkflowRunResult:
        case_context = dict(case.context)
        # Built-in CLI cases are seeded against tenant T1. Real requests must
        # provide their own tenant_id through the Request contract.
        case_context.setdefault("tenant_id", "T1")
        case_context.setdefault("actor_id", "cli-user")
        initial: WorkflowGraphState = {
            "case_id": case.case_id,
            "goal": case.goal,
            "context": case_context,
        }
        final = self._graph.invoke(initial)
        payload = final.get("result") or {}
        return WorkflowRunResult(
            case_id=payload.get("case_id", case.case_id),
            pattern=payload.get("pattern", case.pattern),
            status=payload.get("status", "failed"),
            reason=payload.get("reason", "missing workflow result"),
            goal=payload.get("goal", case.goal),
            node_statuses=payload.get("node_statuses", {}),
            node_reasons=payload.get("node_reasons", {}),
            outputs=payload.get("outputs", {}),
        )

    def run_case_id(self, case_id: str) -> WorkflowRunResult:
        return self.run_case(get_case(case_id))
