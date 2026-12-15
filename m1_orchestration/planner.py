"""M1 - Planner: turns an Understanding into a validated plan (a small DAG of steps).

Plans are built from fixed templates in code, not invented by an LLM, so a
plan can never skip a safety step. `validate_plan` rejects cycles, unknown
dependencies and writes that do not depend on their required checks
(e.g. a refund can never be committed before eligibility and preparation).
"""

from common.contracts import PlanStep, Understanding

S = PlanStep  # short alias for the templates below

WORKFLOWS: dict[str, list[PlanStep]] = {
    # Simple policy question: one agent cites the active policy.
    "policy_question": [
        S(step_id="answer", role="support", action="answer_policy_question",
          uses_llm=True, difficulty="easy", capabilities=["json"]),
    ],
    # Workflow A: support -> operations -> finance -> approval -> guarded commit -> reply.
    "refund": [
        S(step_id="resolve", role="support", action="resolve_order"),
        S(step_id="eligibility", role="operations", action="check_refund_eligibility",
          depends_on=["resolve"]),
        S(step_id="prepare", role="finance", action="prepare_refund", depends_on=["eligibility"],
          uses_llm=True, difficulty="medium", capabilities=["json"]),
        S(step_id="commit", role="finance", action="commit_refund", depends_on=["prepare"],
          side_effect="write"),
        S(step_id="reply", role="support", action="reply_to_customer", depends_on=["commit"],
          uses_llm=True, difficulty="easy", capabilities=["text"]),
    ],
    # Workflow B: sales gathers -> operations stock + finance discount (independent reads)
    #             -> quote with reservation (approval only above the discount limit).
    "quote": [
        S(step_id="gather", role="sales", action="gather_quote_details"),
        S(step_id="stock", role="operations", action="check_stock", depends_on=["gather"]),
        S(step_id="discount", role="finance", action="check_discount", depends_on=["gather"]),
        S(step_id="create", role="sales", action="create_quote", depends_on=["stock", "discount"],
          side_effect="write"),
        S(step_id="reply", role="support", action="reply_to_customer", depends_on=["create"],
          uses_llm=True, difficulty="easy", capabilities=["text"]),
    ],
    # Workflow C: operations shortage + sales demand -> finance spend limit -> approved proposal.
    "replenishment": [
        S(step_id="shortage", role="operations", action="check_shortage"),
        S(step_id="demand", role="sales", action="recent_demand"),
        S(step_id="spend", role="finance", action="check_spend_limit",
          depends_on=["shortage", "demand"]),
        S(step_id="propose", role="operations", action="create_purchase_proposal",
          depends_on=["spend"], side_effect="write"),
        S(step_id="summary", role="operations", action="summarize_purchase", depends_on=["propose"],
          uses_llm=True, difficulty="medium", capabilities=["json", "reasoning"]),
    ],
}

# A write may only run after these checks (directly or indirectly).
REQUIRED_BEFORE = {
    "commit_refund": {"check_refund_eligibility", "prepare_refund"},
    "create_quote": {"check_stock", "check_discount"},
    "create_purchase_proposal": {"check_shortage", "check_spend_limit"},
}


def ancestors(plan: list[PlanStep], step_id: str) -> set[str]:
    by_id = {s.step_id: s for s in plan}
    seen, stack = set(), list(by_id[step_id].depends_on)
    while stack:
        current = stack.pop()
        if current not in seen:
            seen.add(current)
            stack.extend(by_id[current].depends_on)
    return seen


def validate_plan(plan: list[PlanStep]) -> None:
    ids = [s.step_id for s in plan]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate step ids")
    for s in plan:
        unknown = set(s.depends_on) - set(ids)
        if unknown:
            raise ValueError(f"step '{s.step_id}' depends on unknown steps {sorted(unknown)}")
    # Cycle check: repeatedly remove steps whose dependencies are all removed.
    remaining = {s.step_id: set(s.depends_on) for s in plan}
    while remaining:
        free = [sid for sid, deps in remaining.items() if not deps & remaining.keys()]
        if not free:
            raise ValueError(f"cycle between steps {sorted(remaining)}")
        for sid in free:
            del remaining[sid]
    by_id = {s.step_id: s for s in plan}
    for s in plan:
        if s.side_effect == "write":
            done_before = {by_id[a].action for a in ancestors(plan, s.step_id)}
            missing = REQUIRED_BEFORE.get(s.action, set()) - done_before
            if missing:
                raise ValueError(f"write '{s.step_id}' must come after {sorted(missing)}")


def pattern_of(plan: list[PlanStep]) -> str:
    """single_agent, sequential_specialists, or parallel_reads (independent reads exist)."""
    if len(plan) == 1:
        return "single_agent"
    deps = [tuple(s.depends_on) for s in plan if s.side_effect == "read"]
    return "parallel_reads" if len(deps) != len(set(deps)) else "sequential_specialists"


def build_plan(u: Understanding) -> list[PlanStep]:
    if u.intent not in WORKFLOWS:
        raise ValueError(f"unsupported request type '{u.intent}'")
    plan = [s.model_copy() for s in WORKFLOWS[u.intent]]
    validate_plan(plan)
    return plan
