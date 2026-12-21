"""M1 - Orchestration graph (LangGraph). This is where all six modules meet.

    understand ──► clarify? ──► plan ──► execute ◄──► approve
     (M2)          (human)      (M1)    (M4 + M3 + M2 + M5)  (human, M5)
                                          │
                                          ▼
                                        finish ──► result for M6

execute runs ONE ready step per visit:
    M5 permission check → M4 specialist (reads DB, M3 evidence) → M5 tenant check
    → write?  M5 approval check → M5 guarded_write → M5 verify_write
    → LLM?    M2 route → execute → verify → cascade
    → M3 ledger records the step's facts
Human input (clarification answers, approvals) arrives through LangGraph
`interrupt`, and the run is checkpointed so it can pause and resume.
"""

from typing import Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from common.contracts import (
    Approval, PlanStep, Request, StepResult, TraceEvent, Understanding,
)
from m1_orchestration.planner import build_plan, pattern_of
from m2_routing.router import Budget, BudgetExceeded, Router
from m2_routing.understanding import apply_answers, understand
from m3_knowledge.ledger import FactLedger, LedgerError
from m4_business.specialists import ACTIONS, Context, Work
from m5_safety import safety

MAX_CLARIFICATIONS = 2
MAX_EXECUTION_STEPS = 20
CHECKPOINT_TYPES = [("common.contracts", name) for name in (
    "Request", "Understanding", "PlanStep", "StepResult", "Approval", "TraceEvent", "Fact",
    "ModelCall")] + [("m3_knowledge.ledger", "FactLedger"), ("m3_knowledge.ledger", "LedgerEntry")]


class RunState(TypedDict, total=False):
    request: Request
    understanding: Understanding
    clarifications: int
    plan: list[PlanStep]
    execution_steps: int
    pattern: str
    results: dict[str, StepResult]
    approvals: dict[str, Approval]
    awaiting_approval: dict | None  # approval request shown to the human
    ledger: FactLedger
    trace: list[TraceEvent]
    model_calls: int
    cost_usd: float
    status: str  # completed | blocked | failed (set at the end)
    reason: str
    answer: str


def build_graph(engine: Engine, router: Router, faults: dict[str, str] | None = None):
    """Compile the workflow graph. `faults` (step_id -> fault) is only used by M6 tests."""
    faults = faults or {}

    def log(state: RunState, module: str, event: str, step_id: str | None = None, **data):
        return state.get("trace", []) + [TraceEvent(
            request_id=state["request"].request_id, module=module, event=event,
            step_id=step_id, data=data)]

    # ------------------------------------------------------------ understand (M2)
    def understand_node(state: RunState) -> dict:
        try:
            u, calls = understand(state["request"])
        except ValueError as exc:
            return {"status": "failed", "reason": str(exc),
                    "trace": log(state, "M2", "understanding_failed", error=str(exc))}
        return {"understanding": u, "clarifications": 0, "results": {}, "approvals": {}, "execution_steps": 0,
                "ledger": FactLedger(), "model_calls": len(calls),
                "cost_usd": sum(c.cost_usd or 0 for c in calls),
                "trace": log(state, "M2", "understood", intent=u.intent, entities=u.entities,
                             missing=u.missing_fields, models=[c.model_alias for c in calls])}

    # ------------------------------------------------------------ clarify (human)
    def clarify_node(state: RunState) -> dict:
        u = state["understanding"]
        if state["clarifications"] >= MAX_CLARIFICATIONS:
            return {"status": "blocked", "reason": f"missing information: {u.missing_fields}"}
        answers = interrupt({"type": "clarification", "question": u.clarification_question,
                             "missing_fields": u.missing_fields})
        u2 = apply_answers(u, answers or {}, state["request"].text)
        return {"understanding": u2, "clarifications": state["clarifications"] + 1,
                "trace": log(state, "M1", "clarified", answers=answers, still_missing=u2.missing_fields)}

    # ------------------------------------------------------------ plan (M1)
    def plan_node(state: RunState) -> dict:
        try:
            plan = build_plan(state["understanding"])
        except ValueError as exc:
            return {"status": "failed", "reason": str(exc),
                    "trace": log(state, "M1", "planning_failed", error=str(exc))}
        ledger = state["ledger"].model_copy(deep=True)
        for key, value in state["understanding"].entities.items():
            ledger.record(_fact(f"request.{key}", value, "request"))
        return {"plan": plan, "pattern": pattern_of(plan), "ledger": ledger,
                "trace": log(state, "M1", "planned", pattern=pattern_of(plan),
                             steps=[f"{s.step_id}:{s.role}.{s.action}" for s in plan])}

    # ------------------------------------------------------------ execute one step
    def execute_node(state: RunState) -> dict:
        execution_steps = state.get("execution_steps", 0)

        if execution_steps >= MAX_EXECUTION_STEPS:
            reason = "step limit exceeded"

            return {
                "status": "failed",
                "reason": reason,
                "trace": log(
                    state,
                    "M1",
                    "step_limit_exceeded",
                    reason=reason,
                    execution_steps=execution_steps,
                ),
                "execution_steps": execution_steps,
            }

        execution_steps += 1

        step = _next_ready(state)
        request = state["request"]
        results, ledger = dict(state["results"]), state["ledger"].model_copy(deep=True)
        trace = log(state, "M1", "step_started", step.step_id, role=step.role, action=step.action)
        budget = Budget(request.max_model_calls, request.max_cost_usd,
                        state["model_calls"], state["cost_usd"])

        def finish_step(result: StepResult, **updates) -> dict:
            results[step.step_id] = result
            trace.append(TraceEvent(request_id=request.request_id, module="M1",
                                    event=f"step_{result.status}", step_id=step.step_id,
                                    data={"reason": result.reason}))
            return {"results": results, "ledger": ledger, "trace": trace,
                    "model_calls": budget.calls, "cost_usd": budget.cost_usd, "execution_steps": execution_steps, **updates}

        # 1. M5: is this role allowed to run this action?
        if problem := safety.check_permission(step):
            return finish_step(StepResult(step_id=step.step_id, status="blocked", reason=problem))

        # 2. M4 specialist (with M3 packet). Read steps retry once on unexpected errors.
        work = _run_specialist(engine, step, state, ledger)
        if isinstance(work, Exception):
            return finish_step(StepResult(step_id=step.step_id, status="failed",
                                          reason=f"{type(work).__name__}: {work}"))
        # 3. M5: tenant isolation on every record the specialist touched.
        if problem := safety.check_tenant(request, work.tenant_id):
            return finish_step(StepResult(step_id=step.step_id, status="blocked", reason=problem))
        if work.status != "success":
            return finish_step(StepResult(step_id=step.step_id, status=work.status,
                                          reason=work.reason, output=work.output,
                                          evidence_ids=work.evidence_ids))
        output = dict(work.output)

        # 4. Writes: M5 approval -> guarded write -> verification.
        if work.write_action is not None:
            approval = state["approvals"].get(step.step_id)
            if safety.needs_approval(step, work.write_action) and approval is None:
                req = safety.approval_request(step, work.write_action)
                trace.append(TraceEvent(request_id=request.request_id, module="M5",
                                        event="approval_requested", step_id=step.step_id,
                                        data={"action_hash": req["action_hash"]}))
                return {"awaiting_approval": req, "trace": trace, "execution_steps": execution_steps,}
            result = safety.guarded_write(engine, request, step, work.write_action, approval,
                                          faults.get(step.step_id))
            trace.append(TraceEvent(request_id=request.request_id, module="M5", event="write",
                                    step_id=step.step_id, data=result))
            if result.get("blocked"):
                return finish_step(StepResult(step_id=step.step_id, status="blocked",
                                              reason=result["reason"]))
            if not result.get("success"):
                return finish_step(StepResult(step_id=step.step_id, status="failed",
                                              reason=result.get("reason", "write failed")))
            check = safety.verify_write(engine, step, work.write_action, result)
            trace.append(TraceEvent(request_id=request.request_id, module="M5", event="verified",
                                    step_id=step.step_id, data=check.model_dump()))
            if not check.passed:
                return finish_step(StepResult(step_id=step.step_id, status="failed",
                                              reason=f"postconditions failed: {check.failed_predicates}"))
            output.update(result)
            work.facts.append(_fact(f"{step.action}.result_ref", result.get("result_ref")
                                    or result.get("refund_id") or result.get("quote_id")
                                    or result.get("proposal_id"), f"operations:{result['idempotency_key']}"))

        # 5. LLM part: M2 route -> execute -> verify -> cascade.
        calls = []
        if work.llm_task is not None:
            decision = router.decide(step, safety.assess_risk(step))
            trace.append(TraceEvent(request_id=request.request_id, module="M2", event="routed",
                                    step_id=step.step_id, data=decision.model_dump()))
            if decision.model_alias is None:
                return finish_step(StepResult(step_id=step.step_id, status="failed",
                                              reason=decision.reason))
            try:
                llm_out, calls = router.run(step, work.llm_task, decision, budget)
            except BudgetExceeded as exc:
                return finish_step(StepResult(step_id=step.step_id, status="failed", reason=str(exc)))
            for c in calls:
                trace.append(TraceEvent(request_id=request.request_id, module="M2",
                                        event="model_call", step_id=step.step_id,
                                        data=c.model_dump()))
            if llm_out is None and work.llm_task.template_fallback:
                llm_out = work.llm_task.expected  # safe code-built text for a non-critical message
                trace.append(TraceEvent(request_id=request.request_id, module="M2",
                                        event="template_fallback", step_id=step.step_id))
            if llm_out is None:
                return finish_step(StepResult(
                    step_id=step.step_id, status="failed", model_calls=calls,
                    reason=f"model output failed verification on {[c.model_alias for c in calls]}: "
                           f"{calls[-1].problem}"))
            output["llm"] = llm_out

        # 6. M3 ledger: record facts (business records outrank generated text).
        try:
            for fact in work.facts:
                ledger.record(fact, step_id=step.step_id,
                              depends_on=["order.version"] if fact.key.startswith("refund.") else [])
        except LedgerError as exc:
            return finish_step(StepResult(step_id=step.step_id, status="failed", reason=str(exc)))
        return finish_step(StepResult(step_id=step.step_id, status="success", output=output,
                                      facts=work.facts, evidence_ids=work.evidence_ids,
                                      model_calls=calls))

    # ------------------------------------------------------------ approve (human, M5)
    def approve_node(state: RunState) -> dict:
        req = state["awaiting_approval"]
        step = next(s for s in state["plan"] if s.step_id == req["step_id"])
        decision = interrupt({"type": "approval", **req})
        approval = safety.record_approval(state["request"], step, req["details"], decision or {})
        return {"approvals": {**state["approvals"], step.step_id: approval},
                "awaiting_approval": None,
                "trace": log(state, "M5", "approval_recorded", step.step_id,
                             approved=approval.approved, approver=approval.approver_id)}

    # ------------------------------------------------------------ finish
    def finish_node(state: RunState) -> dict:
        if state.get("status"):  # failed/blocked before execution
            return {"trace": log(state, "M1", "finished", status=state["status"])}
        results = state["results"]
        bad = next((r for r in results.values() if r.status != "success"), None)
        status = "completed" if bad is None else bad.status
        reason = "all steps completed" if bad is None else f"{bad.step_id}: {bad.reason}"
        last = results[state["plan"][-1].step_id] if bad is None else bad
        llm = last.output.get("llm", {})
        answer = llm.get("message") or llm.get("answer") or llm.get("justification") \
            or last.output.get("answer") or reason
        return {"status": status, "reason": reason, "answer": answer,
                "trace": log(state, "M1", "finished", status=status, reason=reason)}

    # ------------------------------------------------------------ edges
    def after_understand(state: RunState) -> str:
        if state.get("status"):
            return "finish"
        return "clarify" if state["understanding"].missing_fields else "plan"

    def after_execute(state: RunState) -> str:
        if state.get("status"):
            return "finish"
        if state.get("awaiting_approval"):
            return "approve"
        if any(r.status != "success" for r in state["results"].values()):
            return "finish"
        return "execute" if _next_ready(state) else "finish"

    g = StateGraph(RunState)
    for name, fn in [("understand", understand_node), ("clarify", clarify_node),
                     ("plan", plan_node), ("execute", execute_node),
                     ("approve", approve_node), ("finish", finish_node)]:
        g.add_node(name, fn)
    g.add_edge(START, "understand")
    g.add_conditional_edges("understand", after_understand, ["clarify", "plan", "finish"])
    g.add_conditional_edges("clarify", after_understand, ["clarify", "plan", "finish"])
    g.add_conditional_edges("plan", lambda s: "finish" if s.get("status") else "execute",
                            ["execute", "finish"])
    g.add_conditional_edges("execute", after_execute, ["execute", "approve", "finish"])
    g.add_edge("approve", "execute")
    g.add_edge("finish", END)
    # The checkpointer saves the state after every node, so a run can pause for a
    # human and resume. Our own contract classes are allowed in the checkpoint.
    serde = JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)
    return g.compile(checkpointer=MemorySaver(serde=serde))


# ---------------------------------------------------------------- helpers
def _fact(key: str, value: Any, source: str):
    from common.contracts import Fact
    return Fact(key=key, value=value, source=source)


def _next_ready(state: RunState) -> PlanStep | None:
    done = {sid for sid, r in state["results"].items() if r.status == "success"}
    for step in state["plan"]:
        if step.step_id not in state["results"] and set(step.depends_on) <= done:
            return step
    return None


def _run_specialist(engine: Engine, step: PlanStep, state: RunState, ledger: FactLedger):
    """Run the M4 specialist in a read-only session (rolled back). Retry once (M5 table)."""
    outputs = {s.action: state["results"][s.step_id].output
               for s in state["plan"] if s.step_id in state["results"]}
    last_error: Exception | None = None
    for _ in range(2):
        try:
            with Session(engine) as session:
                ctx = Context(session=session, request=state["request"],
                              entities=state["understanding"].entities, outputs=outputs,
                              packet=ledger.packet(step.role))
                work: Work = ACTIONS[step.action](ctx)
                session.rollback()  # specialists never write
            return work
        except Exception as exc:  # noqa: BLE001 - transient read error: retry once
            last_error = exc
    return last_error


def run_request(request: Request, engine: Engine, router: Router, answer, faults=None,
                ) -> dict:
    """Run one request to the end. `answer(payload)` supplies human input on interrupts."""
    graph = build_graph(engine, router, faults)
    config = {"configurable": {"thread_id": request.request_id}}
    state = graph.invoke({"request": request, "trace": []}, config)
    while "__interrupt__" in state:
        payload = state["__interrupt__"][0].value
        state = graph.invoke(Command(resume=answer(payload)), config)
    return state
