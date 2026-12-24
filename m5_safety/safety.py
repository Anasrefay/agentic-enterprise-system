"""M5 - Safety: permissions, risk, approvals, guarded writes, verification, recovery.

Everything here is plain Python code. Model output can never grant itself
permission or approval: an approval only comes from a human decision that
the orchestrator (M1) receives through a LangGraph interrupt.

Recovery table (bounded, no infinite retries):
    transient error in a read step   -> retry the step once
    timeout after a write            -> reconcile: look up the idempotency key;
                                        if committed, use that result (never write twice);
                                        if not found, retry the write once
    write refused by business checks -> stop (failed), nothing written
    verification failed              -> stop (failed) with the failed predicates
    permission / tenant / approval   -> stop (blocked), nothing written
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from common.contracts import Approval, PlanStep, Request, Verification
from m4_business import tools
from m4_business.database import (
    POLICY_VERSION, Invoice, LedgerEntry, Operation, Order, PurchaseProposal, Quote, Refund,
    Reservation,
)

# Which specialist actions each role may run (least privilege).
ROLE_PERMISSIONS = {
    "support": {"resolve_order", "answer_policy_question", "reply_to_customer"},
    "operations": {"check_refund_eligibility", "check_stock", "check_shortage",
                   "create_purchase_proposal", "summarize_purchase",
                   "check_stock_levels", "compute_sales_rates",
                   "fit_restock_budget","create_restock_proposals",},
    "finance": {"prepare_refund", "commit_refund", "check_discount", "check_spend_limit"},
    "sales": {"gather_quote_details", "recent_demand", "create_quote"},
}
WRITE_TOOLS = {
    "commit_refund": tools.commit_refund,
    "create_quote": tools.create_quote,
    "create_purchase_proposal": tools.create_purchase_proposal,
    "create_restock_proposals": tools.create_restock_proposals,
}
APPROVERS = {"manager-T1": "T1", "manager-T2": "T2"}
APPROVAL_TTL = timedelta(minutes=30)
BATCH_PLAN_ACTIONS = {"create_restock_proposals"}

# ------------------------------------------------------------ checks
def assess_risk(step: PlanStep) -> str:
    if step.side_effect == "write":
        return "high"
    return "medium" if step.role == "finance" else "low"


def check_permission(step: PlanStep) -> str | None:
    if step.action not in ROLE_PERMISSIONS.get(step.role, set()):
        return f"role '{step.role}' is not allowed to run '{step.action}'"
    if step.side_effect == "write" and step.action not in WRITE_TOOLS:
        return f"'{step.action}' is not a registered guarded write"
    return None


def check_tenant(request: Request, record_tenant: str | None) -> str | None:
    if record_tenant is not None and record_tenant != request.tenant_id:
        return f"tenant violation: record belongs to {record_tenant}, request is from {request.tenant_id}"
    return None


def plan_action_hash(action: dict) -> str:
    """Canonical hash for a single action or an entire batch restock plan."""
    return tools.action_hash(action)


def needs_approval(step: PlanStep, action: dict) -> bool:
    """Approve once per action/plan; restock batches require one exact plan approval."""
    if step.action in ("commit_refund", "create_purchase_proposal", "create_restock_proposals"):
        return True
    if step.action == "create_quote":
        return bool(action.get("discount_needs_approval"))
    return False


# ------------------------------------------------------------ approvals
def approval_request(step: PlanStep, action: dict) -> dict:
    digest = plan_action_hash(action) if step.action in BATCH_PLAN_ACTIONS else tools.action_hash(action)
    return {
        "step_id": step.step_id,
        "action": step.action,
        "details": action,
        "action_hash": digest,
        "policy_version": POLICY_VERSION,
        "approval_scope": "plan_batch" if step.action in BATCH_PLAN_ACTIONS else "single_step",
    }


def record_approval(request: Request, step: PlanStep, action: dict, decision: dict) -> Approval:
    digest = plan_action_hash(action) if step.action in BATCH_PLAN_ACTIONS else tools.action_hash(action)
    return Approval(
        step_id=step.step_id,
        action_hash=digest,
        approved=bool(decision.get("approved")),
        approver_id=str(decision.get("approver_id", "")),
        tenant_id=request.tenant_id,
        policy_version=POLICY_VERSION,
        expires_at=datetime.now(timezone.utc) + APPROVAL_TTL,
    )


def validate_approval(approval: Approval | None, request: Request, step: PlanStep,
                      action: dict,expected_hash: str | None = None) -> str | None:
    """None if this approval allows exactly this action now, else the reason."""
    if approval is None:
        return "no approval recorded"
    if not approval.approved:
        return f"approval refused by {approval.approver_id or 'approver'}"
    target_hash = expected_hash or (plan_action_hash(action) if step.action in BATCH_PLAN_ACTIONS else tools.action_hash(action))
    if approval.step_id != step.step_id or approval.action_hash != target_hash:
        return "approval does not match this exact action or plan (lines, amounts, or version changed)"
    if APPROVERS.get(approval.approver_id) != request.tenant_id:
        return f"'{approval.approver_id}' is not an approver for tenant {request.tenant_id}"
    if approval.approver_id == request.actor_id:
        return "the requester cannot approve their own action"
    if approval.policy_version != POLICY_VERSION:
        return "approval was given under another policy version"
    if datetime.now(timezone.utc) > approval.expires_at:
        return "approval expired"
    return None


# ------------------------------------------------------------ guarded write
def guarded_write(engine: Engine, request: Request, step: PlanStep, action: dict,
                  approval: Approval | None, fault: str | None = None) -> dict:
    """The ONLY way a write tool is executed. Returns the tool result plus `recovered`.

    `fault` is used by M6 tests to inject failures:
      "timeout_after_commit"  - the write succeeds but the response is lost
      "order_changed"         - someone changes the order after approval
      "replay"                - same idempotency key already exists → return first result
      "lost_write"            - write times out and nothing committed → bounded retry once
    """
    if needs_approval(step, action):
        problem = validate_approval(approval, request, step, action)
        if problem:
            return {"success": False, "blocked": True, "reason": problem}
    key = f"{request.request_id}:{step.step_id}:{tools.action_hash(action)[:16]}"
    tool = WRITE_TOOLS[step.action]

    if fault == "order_changed":
        with Session(engine) as s, s.begin():
            order = s.get(Order, action["order_id"])
            if order is not None:
                order.version += 1
    def attempt() -> dict:
        with Session(engine) as s:
            result = tool(s, action, key)
            s.commit() if result.get("success") else s.rollback()
        return result
    if fault == "replay":
        with Session(engine) as s:
            done = tools.find_operation(s,key)
        if done and done.get("status") == "committed":
            return {"success": True,"idempotency_key": key,"recovered": True,"duplicate": True,**done}

    try:
        if fault == "lost_write":
            raise TimeoutError("write timed out before commit (injected lost_write)")
        result = attempt()
        if fault == "timeout_after_commit":
            raise TimeoutError("write response lost after commit (injected fault)")
        return {**result, "idempotency_key": key, "recovered": False}
    except TimeoutError:
        with Session(engine) as s:  # reconcile before any replay
            done = tools.find_operation(s, key)
        if done and done["status"] == "committed":
            return {"success": True, "idempotency_key": key, "recovered": True, **done}
        if fault == "lost_write":
            retry_result = attempt()
            return {**retry_result, "idempotency_key": key,"recovered": True,"retried": True}
        return {"success": False, "idempotency_key": key, "recovered": True,"reason": "timeout without commit"}


# ------------------------------------------------------------ verification
def verify_write(engine: Engine, step: PlanStep, action: dict, result: dict) -> Verification:
    checks: dict[str, bool] = {}
    ref = (result.get("result_ref")or result.get("refund_id")or result.get("quote_id")or result.get("proposal_id"))
    idem_key = result.get("idempotency_key")

    with Session(engine) as s:
        ops = s.scalar(select(func.count()).select_from(Operation).where(Operation.idempotency_key == idem_key))
        checks["exactly_one_operation"] = ops == 1
        op_row = s.scalar(select(Operation).where(Operation.idempotency_key == idem_key))

        if step.action == "commit_refund":
            refund = s.get(Refund, ref)
            order = s.get(Order, action["order_id"])
            invoice = s.scalar(select(Invoice).where(Invoice.order_id == action["order_id"]))
            checks["refund_recorded"] = refund is not None
            checks["amount_matches_approval"] = bool(refund) and refund.amount == action["refund_amount"]
            checks["order_status_updated"] = bool(order) and order.status in ("refunded", "partially_refunded")
            checks["ledger_entry_written"] = bool(refund) and s.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.operation_id == refund.operation_id)) == 1
            checks["invoice_reconciled"] = (bool(invoice)and tools.money(invoice.refunded_amount) >= tools.money(action["refund_amount"]))

        elif step.action == "create_quote":
            quote = s.get(Quote, ref)
            checks["quote_active"] = quote is not None and quote.status == "active"
            checks["total_matches_code"] = bool(quote) and quote.total_amount == action["total_amount"]
            checks["stock_reserved"] = bool(quote) and s.scalar(select(func.count()).select_from(Reservation).where(Reservation.quote_id == quote.quote_id,Reservation.status == "held",)) == 1

        elif step.action in ("create_purchase_proposal", "create_restock_proposals"):
            if "lines" in action:
                lines = action.get("lines") or []
                approved_lines = [l for l in lines if l.get("status", "approved") == "approved"]
                expected_count = len(approved_lines)
                expected_total = tools.money(action.get("total_cost", 0))
                spend_limit = tools.money(action.get("spend_limit", 0))
                tenant_id = action.get("tenant_id")
                proposal_ids = result.get("proposal_ids")
                query = select(PurchaseProposal)
                if proposal_ids:
                    query = query.where(PurchaseProposal.proposal_id.in_(proposal_ids))
                elif op_row is not None and hasattr(PurchaseProposal, "operation_id"):
                    query = query.where(PurchaseProposal.operation_id == op_row.operation_id)
                elif tenant_id is not None:
                    query = query.where(PurchaseProposal.tenant_id == tenant_id)

                proposals = list(s.scalars(query).all())
                actual_count = len(proposals)
                actual_total = tools.money(
                    sum((tools.money(p.estimated_total) for p in proposals), tools.money(0))
                )
                checks["proposal_count_matches"] = actual_count == expected_count
                checks["total_cost_matches"] = actual_total == expected_total
                checks["within_spend_limit"] = (expected_total <= spend_limit and actual_total <= spend_limit)
                checks["no_extra_proposals"] = actual_count <= expected_count
            else:
                proposal = s.get(PurchaseProposal, ref)
                checks["proposal_recorded"] = proposal is not None
                checks["quantity_matches"] = (bool(proposal) and proposal.quantity == action.get("quantity"))
    return Verification(
        passed=all(checks.values()),
        passed_predicates=[k for k, ok in checks.items() if ok],
        failed_predicates=[k for k, ok in checks.items() if not ok],
    )

