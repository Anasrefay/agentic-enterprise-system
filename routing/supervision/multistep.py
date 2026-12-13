"""Multi-step supervision runs through the real DAG executor.

Each workflow node executed by ``orchestration.scheduler.Executor`` produces
exactly one :class:`StepObservation` -- a real routing decision (forced to
the candidate configuration under evaluation, so candidates stay comparable
on the same task) captured *before* the node runs, plus its actual outcome.
Steps that never became runnable (blocked by an upstream failure) produce no
record: no decision was executed for them. Completed steps of an
infrastructure-interrupted run are preserved with ``run_complete=False``.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from dataclasses import replace
from typing import Any, Callable
from uuid import uuid4

from orchestration.contracts.plan import Plan
from orchestration.contracts.plan_node import PlanNode
from orchestration.contracts.request import Constraints, Request
from orchestration.contracts.step_result import StepResult
from orchestration.contracts.task_state import TaskState
from orchestration.scheduler.dag import DAG
from orchestration.scheduler.executor import Executor, auto_approve
from orchestration.supervisor.builder import build_task_state
from routing.selector.features_stepwise import STEP_FEATURE_NAMES, derive_step_progress
from routing.supervision.failures import exception_details
from routing.supervision.features import extract_state_features
from routing.supervision.types import (
    RunObservation,
    StepObservation,
    TrainingCase,
    CandidateConfig,
)


def _redact_secrets(text: str) -> str:
    """Strip configured API key values from persisted prompts/outputs."""
    try:
        from routing.model_adapter import PROVIDER_ENV_VARS
    except Exception:  # noqa: BLE001 - redaction must never break a run
        return text
    for names in PROVIDER_ENV_VARS.values():
        for name in names:
            value = (os.environ.get(name) or "").strip()
            if value:
                text = text.replace(value, "***")
    return text


def _structural_check(case: TrainingCase, content: str) -> tuple[bool | None, str]:
    needles = [n.lower() for n in case.verify_contains]
    if not needles:
        return None, "not_evaluated"
    haystack = (content or "").lower()
    ok = all(needle in haystack for needle in needles)
    return ok, "structural_checks"


def plan_from_case(case: TrainingCase) -> Plan:
    """Build the real ``Plan`` for a multi-step case from its definition."""
    workflow = case.workflow or {}
    node_dicts = workflow.get("nodes") or []
    if not node_dicts:
        raise ValueError(f"{case.case_id}: multi_step case has no workflow nodes.")
    nodes: list[PlanNode] = []
    for spec in node_dicts:
        nodes.append(PlanNode(
            node_id=str(spec["node_id"]),
            role=str(spec.get("role", "Support")),
            instruction=str(spec["instruction"]),
            allowed_tools=[str(t) for t in spec.get("allowed_tools") or []],
            depends_on=tuple(str(d) for d in spec.get("depends_on") or ()),
            input_refs=[str(r) for r in spec.get("input_refs") or []],
            output_schema=spec.get("output_schema") or {
                "type": "object",
                "properties": {"content": {"type": "string"}},
                "required": ["content"],
            },
            preconditions=[str(p) for p in spec.get("preconditions") or []],
            side_effect_class=spec.get("side_effect_class", "read"),
            requires_approval=bool(spec.get("requires_approval", False)),
            params=dict(spec.get("params") or {}),
        ))
    return Plan(
        plan_id=str(workflow.get("plan_id") or f"{case.case_id}_plan"),
        nodes=nodes,
        description=str(workflow.get("description") or case.text[:120]),
    )


class SupervisionStepRunner:
    """NodeRunner that records one step observation per executed node."""

    def __init__(
        self,
        case: TrainingCase,
        config: CandidateConfig,
        execute_fn: Callable[[Any, str, str], Any],
        *,
        run_id: str,
        batch_id: str = "",
        source: str = "",
    ):
        self.case = case
        self.config = config
        self.execute_fn = execute_fn
        self.run_id = run_id
        self.batch_id = batch_id
        self.source = source
        self._lock = threading.Lock()
        self._records: list[dict[str, Any]] = []
        self._topology: list[str] = []
        self._plan_sink_ids: set[str] = set()

    def _decision(self, node: PlanNode):
        from routing.supervision.runner import decision_for

        base_case = replace(self.case, case_id=self.case.case_id)
        decision = decision_for(base_case, self.config)
        return replace(
            decision,
            task_id=node.node_id,
            reason=(
                f"Supervision multi-step run '{self.run_id}' forced candidate "
                f"'{self.config.config_id}' for step '{node.node_id}'."
            ),
        )

    async def __call__(self, node: PlanNode, state: TaskState) -> StepResult:
        from routing.supervision.io import utc_now

        if not self._topology:
            self._topology = DAG(state.nodes.values()).topological_order()
            # Phase A: sinks come from the full plan, never from the subset
            # of nodes that happened to be recorded before an interruption.
            depended = {
                dep for n in state.nodes.values() for dep in n.depends_on
            }
            self._plan_sink_ids = set(state.nodes) - depended
        topology_index = self._topology.index(node.node_id) if node.node_id in self._topology else 0
        total_steps = len(state.nodes)

        # --- pre-decision state (captured before this node executes) ---
        query_features = extract_state_features(self.case)
        progress = derive_step_progress(state, node.node_id)
        step_progress = {name: float(getattr(progress, name)) for name in STEP_FEATURE_NAMES}
        deps_completed = sum(
            1 for dep in node.depends_on
            if dep in state.results and state.results[dep].status.value == "success"
        )
        pre_features: dict[str, Any] = {
            **query_features,
            **step_progress,
            "total_steps": float(total_steps),
            "remaining_steps": float(total_steps - topology_index - 1),
            "topology_index": float(topology_index),
            "dependency_completed_count": float(deps_completed),
            "side_effect_class": node.side_effect_class,
            "requires_approval": bool(node.requires_approval),
        }
        step_type = str(node.params.get("step_type") or node.role)
        previous_results = {
            dep: state.results[dep].output.get("content")
            for dep in node.depends_on if dep in state.results
        }
        context_data = node.params.get("context_data", "")
        prompt_parts = [
            f"Original request:\n{self.case.text}",
            f"Your step ({node.node_id}, role {node.role}):\n{node.instruction}",
        ]
        if context_data:
            prompt_parts.append(f"Step context data:\n{context_data}")
        if previous_results:
            prompt_parts.append(f"Completed dependency results:\n{previous_results}")
        prompt_parts.append("Return a clear result for this step only.")
        prompt = _redact_secrets("\n\n".join(prompt_parts))

        decision = self._decision(node)
        started = time.perf_counter()
        record: dict[str, Any] = {
            "step_record_id": f"{self.run_id}::{node.node_id}",
            "run_id": self.run_id,
            "case_id": self.case.case_id,
            "config_id": self.config.config_id,
            "node_id": node.node_id,
            "step_index": topology_index,
            "timestamp": utc_now(),
            "role": node.role,
            "step_type": step_type,
            "depends_on": tuple(node.depends_on),
            "step_instruction": node.instruction,
            "pre_decision_features": pre_features,
            "selected_model_tier": decision.selected_model or self.config.model_alias,
            "execution_pattern": self.config.execution_pattern or "single_call",
            "side_effect_class": node.side_effect_class,
            "requires_approval": bool(node.requires_approval),
            "decision_reason": decision.reason,
            "prompt": prompt,
            "_content": "",
        }
        try:
            response = await asyncio.to_thread(
                self.execute_fn, decision, prompt, "supervision-step"
            )
        except asyncio.CancelledError:
            # Phase A: the DAG Executor's wait_for timeout cancels this
            # coroutine while the worker thread keeps running. Record the
            # node as an infrastructure timeout *before* propagating, so a
            # provider-slow node never vanishes or looks like a genuine
            # model failure downstream.
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            record.update({
                "status": "failed",
                "duration_ms": duration_ms,
                "error": "node timeout: DAG Executor wait_for cancelled the step",
                "error_type": "TimeoutError",
                "failure_category": "timeout",
                "http_status": None,
                "retry_count": 0,
                "provider": self.config.provider,
                "output_content": None,
                "structural_pass": None,
            })
            with self._lock:
                self._records.append(record)
            raise
        except Exception as error:  # noqa: BLE001 - recorded, then re-raised for Executor
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            details = exception_details(error)
            record.update({
                "status": "failed",
                "duration_ms": duration_ms,
                "error": _redact_secrets(str(error)),
                "error_type": type(error).__name__,
                "output_content": None,
                "structural_pass": None,
                **details,
            })
            with self._lock:
                self._records.append(record)
            raise

        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        cost = getattr(response, "cost_usd", None)
        record.update({
            "status": "success",
            "duration_ms": duration_ms,
            "cost_usd": cost,
            "cost_status": getattr(response, "cost_status", "") or (
                "measured" if cost is not None else "unavailable"),
            "pricing_source": getattr(response, "pricing_source", "") or "",
            "input_tokens": int(getattr(response, "input_tokens", 0) or 0),
            "output_tokens": int(getattr(response, "output_tokens", 0) or 0),
            "total_tokens": int(getattr(response, "total_tokens", 0) or 0),
            "cached_tokens": int(getattr(response, "cached_tokens", 0) or 0),
            "provider": getattr(response, "provider", "") or self.config.provider,
            "requested_model": getattr(response, "requested_model", None),
            "resolved_model": getattr(response, "resolved_model", None),
            "retry_count": int(getattr(response, "retry_count", 0) or 0),
            "verified_success": None,
            "verification_basis": "not_evaluated",
            "structural_pass": None,
            "_content": getattr(response, "content", "") or "",
        })
        record["output_content"] = _redact_secrets(record["_content"])
        with self._lock:
            self._records.append(record)

        return StepResult.ok(
            node_id=node.node_id,
            output={
                "content": record["_content"],
                "model": record["resolved_model"],
                "requested_model": record["requested_model"],
                "input_tokens": record["input_tokens"],
                "output_tokens": record["output_tokens"],
                "total_tokens": record["total_tokens"],
                "cached_tokens": record["cached_tokens"],
                "latency_ms": getattr(response, "latency_ms", None),
                "cost_usd": record["cost_usd"],
                "cost_status": record["cost_status"],
                "selected_model": decision.selected_model,
                "routing_reason": decision.reason,
            },
        )

    def finish(self, *, run_complete: bool) -> list[StepObservation]:
        with self._lock:
            records = list(self._records)
        # Phase A: sinks are plan-derived. Fall back to recorded subset only
        # if the runner never saw the plan (defensive; normally populated).
        sink_ids = self._plan_sink_ids or self._sink_ids(records)
        steps: list[StepObservation] = []
        for record in records:
            data = dict(record)
            content = data.pop("_content", "")
            if data["status"] == "success" and data["node_id"] in sink_ids:
                verified, basis = _structural_check(self.case, content)
                data["structural_pass"] = verified
                data["verified_success"] = verified
                data["verification_basis"] = basis
            data["run_complete"] = run_complete
            steps.append(StepObservation(
                attempt=1,
                scenario_type="multi_step",
                **data,
            ))
        steps.sort(key=lambda s: s.step_index)
        return steps

    def _sink_ids(self, records: list[dict[str, Any]]) -> set[str]:
        depended = {dep for r in records for dep in r["depends_on"]}
        return {r["node_id"] for r in records} - depended


def _aggregate_steps(steps: list[StepObservation]) -> dict[str, Any]:
    known = [s for s in steps if s.cost_usd is not None]
    if steps and len(known) == len(steps):
        statuses = {s.cost_status for s in steps}
        cost_status = statuses.pop() if len(statuses) == 1 else "partial"
    elif known:
        cost_status = "partial"
    else:
        cost_status = "unavailable"
    return {
        "cost_usd": round(sum(float(s.cost_usd) for s in known), 10) if known else None,
        "cost_status": cost_status,
        "pricing_source": "; ".join(sorted({s.pricing_source for s in steps if s.pricing_source})),
        "input_tokens": sum(s.input_tokens for s in steps),
        "output_tokens": sum(s.output_tokens for s in steps),
        "cached_tokens": sum(s.cached_tokens for s in steps),
        "total_tokens": sum(s.total_tokens for s in steps),
        "retry_count": sum(s.retry_count for s in steps),
    }


async def _run_async(
    case: TrainingCase,
    config: CandidateConfig,
    execute_fn: Callable[[Any, str, str], Any],
    *,
    run_id: str,
    batch_id: str,
    source: str,
    node_timeout_s: float,
    max_parallel: int,
) -> tuple[RunObservation, list[StepObservation], str]:
    from routing.supervision.io import utc_now

    plan = plan_from_case(case)
    runner = SupervisionStepRunner(
        case, config, execute_fn, run_id=run_id, batch_id=batch_id, source=source,
    )
    request = Request(
        goal=case.text,
        context={"case_id": case.case_id, "run_id": run_id},
        constraints=Constraints(
            max_parallel=max_parallel,
            max_retries=0,  # the model adapter already retries/rotates
            node_timeout_s=node_timeout_s,
        ),
    )
    state = build_task_state(request, plan)
    executor = Executor(runner, approval_gate=auto_approve, max_parallel=max_parallel)
    started = time.perf_counter()
    state = await executor.run(state)
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    run_complete = state.status.value == "completed"
    steps = runner.finish(run_complete=run_complete)
    agg = _aggregate_steps(steps)

    # Phase A: plan-derived sinks only (never the recorded subset).
    plan_sink_ids = runner._plan_sink_ids or {
        n.node_id for n in plan.nodes
        if n.node_id not in {d for m in plan.nodes for d in m.depends_on}
    }
    sink_steps = [s for s in steps if s.node_id in plan_sink_ids]
    sink_verified = sink_steps[-1].verified_success if sink_steps else None
    if run_complete and sink_verified is True:
        evaluation = "pass"
    elif run_complete and sink_verified is False:
        evaluation = "fail"
    else:
        evaluation = "not_evaluated"

    infra_step = next((s for s in steps if s.is_infrastructure_failure), None)
    if infra_step is not None:
        failure_category = infra_step.failure_category
    elif not run_complete:
        # Safety net: a DAG-level node timeout with no recorded infra step
        # (e.g. cancellation before the runner could record) is still
        # infrastructure, never a genuine model-quality failure.
        failed_reasons = " ".join(
            str(r.reason or "") for r in state.results.values()
            if r.status.value == "failed"
        ).lower()
        failure_category = (
            "timeout" if "timeout" in failed_reasons else "execution_failure"
        )
    else:
        failure_category = None
    response_text = ""
    if state.results:
        sink_result = next(
            (state.results[s.node_id] for s in reversed(steps) if s.node_id in state.results),
            None,
        )
        response_text = str((sink_result.output or {}).get("content") or "") if sink_result else ""

    observation = RunObservation(
        case_id=case.case_id,
        config_id=config.config_id,
        status="success" if run_complete else "failed",
        timestamp=utc_now(),
        duration_ms=duration_ms,
        cost_usd=agg["cost_usd"],
        cost_status=agg["cost_status"],
        pricing_source=agg["pricing_source"],
        response=response_text or None,
        error=None if run_complete else (state.reason or "workflow did not complete"),
        error_type=None if run_complete else "WorkflowIncomplete",
        evaluation=evaluation,
        structural_pass=sink_verified,
        verification_kind="structural" if sink_verified is not None else "",
        repeat_index=0,
        input_tokens=agg["input_tokens"],
        output_tokens=agg["output_tokens"],
        cached_tokens=agg["cached_tokens"],
        total_tokens=agg["total_tokens"],
        requested_model=(steps[-1].requested_model if steps else None),
        resolved_model=(steps[-1].resolved_model if steps else None),
        provider=(steps[-1].provider if steps else config.provider),
        run_batch_id=batch_id,
        source=source,
        task_id=case.case_id,
        run_id=run_id,
        failure_category=failure_category,
        http_status=infra_step.http_status if infra_step else None,
        retry_count=agg["retry_count"],
        recovery_status="unresolved" if infra_step else "",
        scenario_type="multi_step",
        step_count=len(steps),
    )
    return observation, steps, response_text


def run_workflow_candidate(
    case: TrainingCase,
    config: CandidateConfig,
    *,
    execute_fn: Callable[[Any, str, str], Any] | None = None,
    batch_id: str = "",
    repeat_index: int = 0,
    source: str = "",
    node_timeout_s: float = 180.0,
    max_parallel: int = 1,
    run_id: str = "",
) -> tuple[RunObservation, list[StepObservation]]:
    if execute_fn is None:
        from routing.route_executor import execute_route

        execute_fn = execute_route
    run_id = run_id or uuid4().hex
    observation, steps, _ = asyncio.run(_run_async(
        case, config, execute_fn,
        run_id=run_id, batch_id=batch_id, source=source,
        node_timeout_s=node_timeout_s, max_parallel=max_parallel,
    ))
    if repeat_index:
        observation = replace(observation, repeat_index=repeat_index)
    return observation, steps
