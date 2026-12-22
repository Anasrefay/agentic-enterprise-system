"""Shared data contracts used by all six modules.

Every module talks to the others through these Pydantic models only.
If you change a field here, run the full test suite: every member depends on it.

    Request        -> what the user asked              (created by main.py / M6 runner)
    Understanding  -> structured meaning of a request  (M2 query understanding)
    PlanStep       -> one step of the plan             (M1 planner)
    RouteDecision  -> which model runs a step          (M2 router)
    ModelCall      -> one LLM call with its usage      (M2 executor)
    Fact           -> one verified piece of state      (M3 ledger, filled by M4 tools)
    StepResult     -> what a step produced             (M4 specialists, merged by M1)
    Approval       -> a human decision bound to one exact action (M5)
    Verification   -> which postconditions passed      (M5)
    TraceEvent     -> one observable event             (all modules, read by M6)
"""

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

SCHEMA_VERSION = "2.0"

Intent = Literal["policy_question", "refund", "quote", "replenishment", "restock_plan", "unknown"]
Role = Literal["support", "sales", "operations", "finance"]
Difficulty = Literal["easy", "medium", "hard"]
Risk = Literal["low", "medium", "high"]
StepStatus = Literal["success", "blocked", "failed"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Request(BaseModel):
    """A user request entering the system."""

    request_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    text: str = Field(min_length=1)
    tenant_id: str = "T1"
    actor_id: str = "agent-T1"  # who is asking (a staff member using the system)
    max_model_calls: int = Field(default=12, ge=1)  # budget for LLM calls
    max_cost_usd: float = Field(default=0.50, ge=0)  # budget for paid models


class Understanding(BaseModel):
    """Structured meaning of a request (output of M2 query understanding).

    Rule: every value in `entities` must appear in the original text or come
    from a confirmed clarification answer. Nothing is invented.
    """

    intent: Intent
    entities: dict[str, Any] = Field(default_factory=dict)  # order_id, product_id, quantity...
    requested_action: str = ""
    requirements: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    clarification_question: str | None = None


class PlanStep(BaseModel):
    """One step of a plan. M1 creates it, M4 executes it, M2 routes its LLM part."""

    step_id: str
    role: Role
    action: str  # name of the M4 specialist action, e.g. "prepare_refund"
    depends_on: list[str] = Field(default_factory=list)
    side_effect: Literal["read", "write"] = "read"
    uses_llm: bool = False
    difficulty: Difficulty = "easy"
    capabilities: list[str] = Field(default_factory=list)  # e.g. ["json", "reasoning"]


class RouteDecision(BaseModel):
    step_id: str
    model_alias: str | None  # None = deterministic step, no model needed
    reason: str
    candidates: list[str] = Field(default_factory=list)
    risk: Risk = "low"


class ModelCall(BaseModel):
    step_id: str
    model_alias: str
    model_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float | None = None
    passed: bool = False
    problem: str | None = None  # why verification failed


class Fact(BaseModel):
    """A verified piece of state, e.g. order.status = delivered (source orders:ORD-1001)."""

    key: str
    value: Any
    source: str  # "orders:ORD-1001" (database record) or "refund-policy:2.0:3" (evidence)
    authoritative: bool = True  # database records are authoritative, LLM text never is


class StepResult(BaseModel):
    step_id: str
    status: StepStatus
    output: dict[str, Any] = Field(default_factory=dict)
    facts: list[Fact] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    reason: str | None = None  # required when status is not success
    model_calls: list[ModelCall] = Field(default_factory=list)

    @field_validator("reason")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return value.strip() if isinstance(value, str) else value


class Approval(BaseModel):
    """A human decision bound to one exact action (M5)."""

    step_id: str
    action_hash: str
    approved: bool
    approver_id: str
    tenant_id: str
    policy_version: str
    expires_at: datetime


class Verification(BaseModel):
    passed: bool
    passed_predicates: list[str] = Field(default_factory=list)
    failed_predicates: list[str] = Field(default_factory=list)


class TraceEvent(BaseModel):
    request_id: str
    module: Literal["M1", "M2", "M3", "M4", "M5", "M6"]
    event: str
    step_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    at: datetime = Field(default_factory=utcnow)
