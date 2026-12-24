"""M2 steps 4-6 - Capability-based model routing, execution, verification, cascade.

For each plan step that needs an LLM:
  4. select:   keep models that have the step's capabilities and difficulty level,
               respect risk (from M5) and the request budget, skip models that
               measured badly on this kind of step, then take the cheapest.
  5. execute + verify: call the model, check JSON + required keys + the
               step's own business check (given by the M4 specialist).
  6. cascade:  if verification fails, try the next stronger candidate.
               Never escalate when the answer already passed.

Safety (permissions, approvals) is NOT decided here. M5 does it in the
orchestrator before any write. The router only receives the step's risk.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Callable

from common.contracts import ModelCall, PlanStep, RouteDecision
from m2_routing.llm import LEVEL, PROFILES, call_model, parse_json

MIN_QUALITY_FOR_RISK = {"low": 0.0, "medium": 0.0, "high": 0.8}
MAX_ESCALATIONS = 2
MIN_RUNS_FOR_STATS = 3  # measured pass rate is used only after this many runs
MIN_PASS_RATE = 0.5


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class LLMTask:
    """What a specialist (M4) asks an LLM to do for one step."""

    instruction: str
    context: dict  # facts + evidence given to the model (M3 packet)
    required_keys: list[str]
    check: Callable[[dict], str | None] = lambda out: None  # returns a problem or None
    expected: dict = field(default_factory=dict)  # correct answer built by code (offline mode)
    allowed_citations: list[str] = field(default_factory=list)
    template_fallback: bool = False


@dataclass
class Budget:
    max_calls: int
    max_cost_usd: float
    calls: int = 0
    cost_usd: float = 0.0

    def charge(self, call: ModelCall) -> None:
        self.calls += 1
        self.cost_usd += call.cost_usd or 0.0

    def can_afford(self) -> bool:
        return self.calls < self.max_calls and self.cost_usd < self.max_cost_usd


class Router:
    """mode = "adaptive" (default) or "fixed:<alias>" (baseline for M6 comparisons)."""

    def __init__(self, mode: str = "adaptive"):
        self.mode = mode
        self.stats: dict[tuple[str, str], list[int]] = {}  # (alias, action) -> [passed, runs]

    # ---------------------------------------------------------------- step 4
    def candidates(self, step: PlanStep, risk: str) -> list[str]:
        """Feasible models for this step, cheapest first."""
        if self.mode.startswith("fixed:"):
            return [self.mode.split(":", 1)[1]]
        feasible = []
        for alias, p in PROFILES.items():
            if not set(step.capabilities) <= set(p["capabilities"]):
                continue
            if LEVEL[p["max_difficulty"]] < LEVEL[step.difficulty]:
                continue
            if p["quality"] < MIN_QUALITY_FOR_RISK[risk]:
                continue
            passed, runs = self.stats.get((alias, step.action), [0, 0])
            if runs >= MIN_RUNS_FOR_STATS and passed / runs < MIN_PASS_RATE:
                continue  # measured performance says this model fails this step
            feasible.append(alias)
        return sorted(feasible, key=lambda a: (PROFILES[a]["relative_cost"], -PROFILES[a]["quality"]))

    def decide(self, step: PlanStep, risk: str) -> RouteDecision:
        if not step.uses_llm:
            return RouteDecision(step_id=step.step_id, model_alias=None, risk=risk,
                                 reason="deterministic step: business code only, no model")
        options = self.candidates(step, risk)
        if not options:
            return RouteDecision(step_id=step.step_id, model_alias=None, risk=risk,
                                 reason="no model satisfies the step requirements")
        return RouteDecision(
            step_id=step.step_id, model_alias=options[0], candidates=options, risk=risk,
            reason=f"cheapest model with {step.capabilities or ['text']} at '{step.difficulty}' "
                   f"difficulty and risk '{risk}'",
        )

    # ------------------------------------------------------------- steps 5-6
    def run(self, step: PlanStep, task: LLMTask, decision: RouteDecision,
            budget: Budget) -> tuple[dict | None, list[ModelCall]]:
        """Execute with verification; cascade to stronger models on failure."""
        calls: list[ModelCall] = []
        for alias in decision.candidates[: MAX_ESCALATIONS + 1]:
            if not budget.can_afford():
                raise BudgetExceeded(f"model budget exhausted after {budget.calls} calls")
            prompt = (f"{task.instruction}\n\nReturn a JSON object with keys {task.required_keys}."
                        f"\nUse only these facts and evidence:\n{task.context}")

            if task.allowed_citations:
                prompt += (
                    "\n\nCitation rules:"
                    "\n- The cited_evidence field must be a JSON array of evidence IDs."
                    "\n- Use only these exact IDs:"
                    f"\n{task.allowed_citations}"
                    "\n- Copy each ID exactly as written."
                    "\n- Never put policy text, explanations, or summaries in cited_evidence."
                )
            text, call = call_model(alias, prompt, step_id=step.step_id,
                                    difficulty=step.difficulty, offline_answer=task.expected)
            problem = call.problem or verify_output(parse_json(text), task)
            call = call.model_copy(update={"passed": problem is None, "problem": problem})
            calls.append(call)
            budget.charge(call)
            record = self.stats.setdefault((alias, step.action), [0, 0])
            record[0] += problem is None
            record[1] += 1
            if problem is None:
                return parse_json(text), calls
        return None, calls


def verify_output(output: dict | None, task: LLMTask) -> str | None:
    """Step 5 verification. Returns None when the output is acceptable."""
    if output is None:
        return "answer is not a JSON object"
    missing = [k for k in task.required_keys if k not in output]
    if missing:
        return f"missing keys: {missing}"
    return task.check(output)


# ------------------------------------------------- restock plan summary check
def _summary_text(output) -> str:
    """Flatten LLM summary output (text or JSON-compatible value) to text."""
    if output is None:
        return ""
    if isinstance(output, str):
        return output
    try:
        return json.dumps(output, default=str)
    except (TypeError, ValueError):
        return str(output)


def _quantity_text(quantity) -> str:
    text = str(quantity).strip().replace(",", "")
    try:
        value = float(text)
    except ValueError:
        return text
    return str(int(value)) if value.is_integer() else text


def verify_restock_plan_summary(output, approved_lines) -> str | None:
    """Deterministic restock-plan summary check (M6 / Week 10).

    Passes (``None``) only if every approved line's ``product_id`` and its
    exact ``quantity`` appear in the summary output (text or JSON). A
    quantity counts only as a standalone number token, so the digit inside
    a product id (``P-1``) or a larger number does not count as mentioning
    quantity ``1``/``10``. Empty ``approved_lines`` passes cleanly.
    Otherwise returns a string describing what is missing.
    """
    lines = list(approved_lines or [])
    if not lines:
        return None
    text = _summary_text(output).replace(",", "")
    missing: list[str] = []
    for line in lines:
        pid = str(line.get("product_id") or "").strip() if isinstance(line, dict) else ""
        qty = _quantity_text(line.get("quantity")) if isinstance(line, dict) else ""
        if not pid or not re.search(rf"(?<![A-Za-z0-9-]){re.escape(pid)}(?![A-Za-z0-9-])",
                                     text, re.IGNORECASE):
            missing.append(f"product_id {pid or '?'}")
        if not qty or not re.search(rf"(?<![0-9A-Za-z.\-]){re.escape(qty)}(?![0-9A-Za-z.\-])",
                                     text):
            missing.append(f"quantity {qty or '?'} for {pid or '?'}")
    return f"restock summary does not mention {missing}" if missing else None


def check_restock_plan_summary(approved_lines) -> Callable[[dict], str | None]:
    """Factory for ``LLMTask.check`` on the restock summary step.

    Wire it as ``check=check_restock_plan_summary(approved_lines)`` where
    each approved line is a dict with ``product_id`` and ``quantity``.
    """
    lines = [dict(line) for line in (approved_lines or [])]

    def check(out: dict) -> str | None:
        return verify_restock_plan_summary(out, lines)

    return check
